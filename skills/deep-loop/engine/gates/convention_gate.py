# -*- coding: utf-8 -*-
"""
全局约定与基线扫描门禁（convention_gate.py）

纯 Python 3 标准库：
  1. 无损解析标题树与最小章节指标（纯汉字、近似 Word 词数、引文密度、空节标记）。
  2. 专杀 XY 互换 / 双轨冗余坐标系 / 跨轴换算补丁（DUAL_OR_SWAPPED_AXIS_ALERT）。
  3. 盘点图片存在性、图/表/编号公式单调性、公式主体哈希、参考文献首次出现顺序与断号。
  4. 扫描违禁占位词与修稿/防御性话术残留。
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
from typing import Any

DEFAULT_FORBIDDEN_PATTERNS: list[tuple[str, str]] = [
    (
        "PLACEHOLDER",
        r"待完成|待检查|待更新|待补充|待确认|待核验|待验证|\bTODO\b|\bFIXME\b|\bTBD\b|占位符",
    ),
    (
        "PROCESS_OR_DEFENSIVE",
        r"修复后|当前资料|不应写成|不能据此宣称|以最终实装为准|经核查|本轮修改|上轮审查|提示词|思考过程",
    ),
]

INTRO_TITLE_KEYWORDS: tuple[str, ...] = ("绪论", "背景", "意义", "现状", "综述", "文献")


def strip_md_for_word_count(text: str) -> str:
    s = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    s = re.sub(r"\[\[([0-9,\-–]+)\]\]\(#ref-[^)]+\)", r"[\1]", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"(?m)^\s*\|?[\s:\-]+\|[\s:\-\|]+\s*$", "", s)
    s = re.sub(r"(?m)^#+\s*", "", s)
    s = re.sub(r"[*`|>]+", " ", s)
    return s


def compute_text_metrics(text: str) -> dict[str, int]:
    nonspace = len(re.sub(r"\s+", "", text))
    cleaned = strip_md_for_word_count(text)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", cleaned))
    en_words = len(re.findall(r"[A-Za-z0-9]+(?:[.\-_/][A-Za-z0-9]+)*", cleaned))
    return {"nonspace": nonspace, "cjk": cjk, "word_like": cjk + en_words}


def slice_before_stop_heading(full_text: str, stop_heading: str | None) -> tuple[str, int]:
    if not stop_heading:
        return full_text, len(full_text.splitlines())
    lines = full_text.splitlines(keepends=True)
    target = stop_heading.strip()
    for idx, line in enumerate(lines):
        if line.strip() == target or line.strip().startswith(target + " "):
            return "".join(lines[:idx]), idx
    return full_text, len(lines)


def extract_citations_in_text(text: str, use_anchor_style: bool) -> list[int]:
    nums: list[int] = []
    if use_anchor_style:
        for m in re.finditer(r"\[\[(\d+)\]\]\(#ref-(\d+)\)", text):
            nums.append(int(m.group(1)))
        return nums

    cleaned = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    cleaned = re.sub(r"\[[^\]]+\]\([^)]+\)", "", cleaned)
    for m in re.finditer(r"\[(\d+(?:\s*[,，\-–]\s*\d+)*)\]", cleaned):
        expr = m.group(1)
        for part in re.split(r"[,，]", expr):
            part = part.strip()
            if "-" in part or "–" in part:
                bounds = re.split(r"[\-–]", part)
                if len(bounds) == 2 and bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                    lo, hi = int(bounds[0].strip()), int(bounds[1].strip())
                    if 0 < lo <= hi <= 5000 and (hi - lo) <= 50:
                        nums.extend(range(lo, hi + 1))
            elif part.isdigit():
                val = int(part)
                if 0 < val <= 5000:
                    nums.append(val)
    return nums


def parse_sections(body_text: str, use_anchor_style: bool) -> tuple[list[str], list[dict[str, Any]]]:
    lines = body_text.splitlines()
    headings: list[dict[str, Any]] = []
    in_code = False
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = re.match(r"^(#{1,4})\s+(.+?)\s*$", line)
        if m:
            headings.append(
                {"line_no": idx + 1, "level": len(m.group(1)), "title": m.group(2).strip(), "raw_line": stripped}
            )

    locked_headings = [h["raw_line"] for h in headings]
    stack: list[tuple[int, str]] = []
    sections: list[dict[str, Any]] = []

    for i, h in enumerate(headings):
        lvl = h["level"]
        while stack and stack[-1][0] >= lvl:
            stack.pop()
        stack.append((lvl, h["title"]))
        path = " > ".join(item[1] for item in stack)

        start_idx = h["line_no"]
        end_idx = headings[i + 1]["line_no"] - 1 if i + 1 < len(headings) else len(lines)
        raw_body = "\n".join(lines[start_idx:end_idx])
        body_no_hr = re.sub(r"(?m)^\s*---+\s*$", "", raw_body).strip()
        is_empty = len(re.sub(r"\s+", "", body_no_hr)) == 0

        chap_no = 0
        m_chap = re.search(r"第\s*(\d+)\s*章", stack[0][1])
        if m_chap:
            chap_no = int(m_chap.group(1))
        else:
            m_num = re.match(r"^(\d+)(?:\.|\s)", h["title"])
            if m_num:
                chap_no = int(m_num.group(1))

        next_lvl = headings[i + 1]["level"] if i + 1 < len(headings) else 0
        is_leaf = next_lvl <= lvl
        if not is_leaf and is_empty:
            continue

        metrics = compute_text_metrics(body_no_hr)
        cites = extract_citations_in_text(body_no_hr, use_anchor_style)
        cite_count = len(cites)
        cjk_per_cite = round(metrics["cjk"] / cite_count, 2) if cite_count > 0 else None
        is_intro_review = (chap_no == 1) or any(kw in h["title"] for kw in INTRO_TITLE_KEYWORDS)
        num_tokens = sorted(set(re.findall(r"(?<![A-Za-z0-9_])[-+]?\d+(?:\.\d+)?(?![A-Za-z0-9_])", body_no_hr)))

        sections.append(
            {
                "heading_line": h["raw_line"],
                "level": lvl,
                "title": h["title"],
                "section_path": path,
                "chapter_no": chap_no,
                "line_start": h["line_no"],
                "line_end": end_idx,
                "is_leaf": is_leaf,
                "is_empty": is_empty,
                "section_class": "INTRO_REVIEW" if is_intro_review else "BODY_SECTION",
                "nonspace": metrics["nonspace"],
                "cjk": metrics["cjk"],
                "word_like": metrics["word_like"],
                "citation_occurrences": cite_count,
                "unique_citations": sorted(set(cites)),
                "cjk_per_citation": cjk_per_cite,
                "body_sha256": hashlib.sha256(body_no_hr.encode("utf-8")).hexdigest(),
                "numeric_tokens": num_tokens,
            }
        )

    return locked_headings, sections


def scan_coordinate_conventions(body_text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    alerts: list[dict[str, Any]] = []
    mentions: list[dict[str, Any]] = []
    lines = body_text.splitlines()
    coord_system_names: dict[str, list[int]] = {}
    subscript_xy_vars: dict[str, list[int]] = {}

    swap_x_from_y = re.compile(
        r"(?<![A-Za-z])X(?:_\{?\\?mathrm\{?[A-Za-z0-9]+\}?\}?|_[A-Za-z0-9]+)?\s*=\s*[^,;\n$]{0,24}(?<![A-Za-z])Y(?:_\{?\\?mathrm\{?[A-Za-z0-9]+\}?\}?|_[A-Za-z0-9]+)?(?![A-Za-z])"
    )
    swap_y_from_x = re.compile(
        r"(?<![A-Za-z])Y(?:_\{?\\?mathrm\{?[A-Za-z0-9]+\}?\}?|_[A-Za-z0-9]+)?\s*=\s*[^,;\n$]{0,24}(?<![A-Za-z])X(?:_\{?\\?mathrm\{?[A-Za-z0-9]+\}?\}?|_[A-Za-z0-9]+)?(?![A-Za-z])"
    )
    verbal_swaps = (
        re.compile(r"X(?:_\{?\\?mathrm\{?[A-Za-z0-9]+\}?\}?|_[A-Za-z0-9]+)?[^。\n;；]{0,35}由[^。\n;；]{0,12}Y\s*轴驱动"),
        re.compile(r"Y(?:_\{?\\?mathrm\{?[A-Za-z0-9]+\}?\}?|_[A-Za-z0-9]+)?[^。\n;；]{0,35}由[^。\n;；]{0,12}X\s*轴驱动"),
        re.compile(r"纵向[^。\n;；]{0,15}Y[12/]*\s*轴[^。\n;；]{0,12}沿\s*\$?X(?:_|\\|\b)"),
        re.compile(r"横向[^。\n;；]{0,15}X\s*轴[^。\n;；]{0,12}沿\s*\$?Y(?:_|\\|\b)"),
    )
    coord_name_pat = re.compile(r"([\u4e00-\u9fff]{2,8}坐标系)")
    sub_xy_pat = re.compile(r"([XY]_\{?\\?mathrm\{([A-Za-z0-9]+)\}\}?|[XY]_([A-Za-z]{2,8}))")

    for idx, line in enumerate(lines, 1):
        if any(k in line for k in ("坐标系", "为正", "映射", "驱动轴", "工作台", "右手")):
            mentions.append({"line_no": idx, "snippet": line.strip()[:220]})

        for m in coord_name_pat.finditer(line):
            cname = re.sub(
                r"^(?:建立全篇统一的|全篇统一的|篇统一的|沿用全篇统一的|沿用统一|采用统一|构成标准|沿用第|沿用|采用|建立|构成|标准|统一|本节|节)",
                "",
                m.group(1),
            )
            if len(cname) < 4 or cname in (
                "直角坐标系", "笛卡尔坐标系", "右手直角坐标系", "统一坐标系",
                "该坐标系", "上述坐标系", "二维坐标系", "三维坐标系",
            ):
                continue
            coord_system_names.setdefault(cname, []).append(idx)

        for m in sub_xy_pat.finditer(line):
            tag = m.group(2) or m.group(3) or ""
            if tag.lower() in ("work", "drv", "drive", "stage", "cmd", "ctrl", "motor"):
                subscript_xy_vars.setdefault(f"{m.group(1)[0]}_{tag}", []).append(idx)

        if swap_x_from_y.search(line) or swap_y_from_x.search(line):
            alerts.append(
                {
                    "severity": "HIGH",
                    "code": "DUAL_OR_SWAPPED_AXIS_ALERT",
                    "line_no": idx,
                    "message": "检测到显式 X/Y 跨轴互换映射公式（疑似存在两套 XY 颠倒的冗余坐标系）",
                    "evidence": line.strip()[:240],
                }
            )
        if any(p.search(line) for p in verbal_swaps):
            alerts.append(
                {
                    "severity": "HIGH",
                    "code": "DUAL_OR_SWAPPED_AXIS_ALERT",
                    "line_no": idx,
                    "message": "检测到坐标轴命名与物理驱动轴反配（X/Y 轴驱动错位）",
                    "evidence": line.strip()[:240],
                }
            )

    if any("工作台" in k for k in coord_system_names) and any("驱动" in k for k in coord_system_names):
        alerts.append(
            {
                "severity": "HIGH",
                "code": "DUAL_OR_SWAPPED_AXIS_ALERT",
                "line_no": 0,
                "message": "全文并存“工作台坐标系”与“驱动轴坐标系”双轨命名，须合并为单一运动坐标系",
                "evidence": json.dumps(
                    {k: v[:5] for k, v in coord_system_names.items() if ("工作台" in k or "驱动" in k)},
                    ensure_ascii=False,
                ),
            }
        )
    if subscript_xy_vars:
        alerts.append(
            {
                "severity": "HIGH",
                "code": "DUAL_OR_SWAPPED_AXIS_ALERT",
                "line_no": min(v[0] for v in subscript_xy_vars.values()),
                "message": "检测到双轨下标水平坐标变量（如 X_work/Y_work/X_drv），须核实是否存在冗余坐标系",
                "evidence": json.dumps(
                    {k: f"{len(v)}处(首见L{v[0]})" for k, v in sorted(subscript_xy_vars.items())},
                    ensure_ascii=False,
                ),
            }
        )
    if len(coord_system_names) >= 2:
        alerts.append(
            {
                "severity": "INFO",
                "code": "MULTI_COORDINATE_SYSTEM_INVENTORY",
                "line_no": 0,
                "message": "全文识别到多类命名坐标系，请核对各系职责正交且无反号",
                "evidence": json.dumps(
                    {k: f"{len(v)}处(首见L{v[0]})" for k, v in sorted(coord_system_names.items())},
                    ensure_ascii=False,
                ),
            }
        )
    return alerts, mentions


def check_monotonic_pairs(pairs: list[tuple[int, int]]) -> list[str]:
    issues: list[str] = []
    seen: set[tuple[int, int]] = set()
    prev: tuple[int, int] | None = None
    per_chap_expected: dict[int, int] = {}
    for ch, num in pairs:
        if (ch, num) in seen:
            issues.append(f"重复编号 {ch}-{num}")
        seen.add((ch, num))
        if prev is not None and (ch, num) <= prev:
            issues.append(f"顺序倒置：{prev[0]}-{prev[1]} 之后出现 {ch}-{num}")
        expected = per_chap_expected.get(ch, 1)
        if num != expected:
            issues.append(f"编号跳号：第 {ch} 章期望 {ch}-{expected}，实际出现 {ch}-{num}")
        per_chap_expected[ch] = num + 1
        prev = (ch, num)
    return issues


def scan_assets_and_formulas(
    body_text: str, full_text: str, target_path: pathlib.Path, use_anchor_style: bool
) -> dict[str, Any]:
    lines = body_text.splitlines()
    image_links: list[dict[str, Any]] = []
    fig_captions: list[dict[str, Any]] = []
    tab_captions: list[dict[str, Any]] = []
    missing_images: list[str] = []

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        for m in re.finditer(r"!\[([^\]]*)\]\(([^)]+)\)", stripped):
            alt, rel = m.group(1), m.group(2).strip()
            exists = (target_path.parent / rel).resolve().exists()
            image_links.append({"line_no": idx, "alt": alt, "path": rel, "exists": exists})
            if not exists:
                missing_images.append(f"L{idx}: {rel}")

        m_fig = re.match(r"^(?:\*{0,2})图\s*(\d+)[-\u2013](\d+)\s+(.+?)(?:\*{0,2})$", stripped)
        if m_fig:
            fig_captions.append(
                {"line_no": idx, "chapter": int(m_fig.group(1)), "seq": int(m_fig.group(2)),
                 "label": f"{m_fig.group(1)}-{m_fig.group(2)}", "caption": stripped}
            )
        m_tab = re.match(r"^(?:\*{0,2})表\s*(\d+)[-\u2013](\d+)\s+(.+?)(?:\*{0,2})$", stripped)
        if m_tab:
            tab_captions.append(
                {"line_no": idx, "chapter": int(m_tab.group(1)), "seq": int(m_tab.group(2)),
                 "label": f"{m_tab.group(1)}-{m_tab.group(2)}", "caption": stripped}
            )

    equations: list[dict[str, Any]] = []
    for m in re.finditer(r"\$\$(.*?)\$\$", body_text, flags=re.DOTALL):
        expr = m.group(1)
        m_tag = re.search(r"\\tag\{([^}]+)\}", expr)
        if m_tag:
            tag = m_tag.group(1).strip()
            line_no = body_text[: m.start()].count("\n") + 1
            norm_expr = re.sub(r"\s+", "", expr)
            m_pair = re.match(r"^(\d+)[-\u2013](\d+)$", tag)
            equations.append(
                {
                    "line_no": line_no,
                    "tag": tag,
                    "chapter": int(m_pair.group(1)) if m_pair else 0,
                    "seq": int(m_pair.group(2)) if m_pair else 0,
                    "norm_sha256": hashlib.sha256(norm_expr.encode("utf-8")).hexdigest(),
                    "snippet": expr.strip().replace("\n", " ")[:180],
                }
            )

    all_cites = extract_citations_in_text(body_text, use_anchor_style)
    seen_set: set[int] = set()
    cite_order_issues: list[str] = []
    max_seen = 0
    for c in all_cites:
        if c not in seen_set:
            seen_set.add(c)
            if c < max_seen:
                cite_order_issues.append(f"参考文献首次出现倒序：在 [{max_seen}] 之后首次出现 [{c}]")
            if c > max_seen:
                max_seen = c

    unique_cites = sorted(seen_set)
    missing_cites = [n for n in range(1, max_seen + 1) if n not in seen_set] if max_seen > 0 else []

    ref_list_count = 0
    m_ref_sec = re.search(r"(?m)^#{1,2}\s*参考文献", full_text)
    if m_ref_sec:
        ref_ids = re.findall(r"(?m)^(?:<a[^>]*></a>\s*)?\[(\d+)\]", full_text[m_ref_sec.start() :])
        ref_list_count = len(set(int(x) for x in ref_ids))

    return {
        "image_links": image_links,
        "image_count": len(image_links),
        "missing_images": missing_images,
        "fig_captions": fig_captions,
        "fig_count": len(fig_captions),
        "fig_order_issues": check_monotonic_pairs([(x["chapter"], x["seq"]) for x in fig_captions]),
        "tab_captions": tab_captions,
        "tab_count": len(tab_captions),
        "tab_order_issues": check_monotonic_pairs([(x["chapter"], x["seq"]) for x in tab_captions]),
        "equations": equations,
        "equation_count": len(equations),
        "equation_order_issues": check_monotonic_pairs([(x["chapter"], x["seq"]) for x in equations if x["chapter"] > 0]),
        "citation_total_occurrences": len(all_cites),
        "citation_unique_count": len(unique_cites),
        "citation_unique_ids": unique_cites,
        "citation_missing_in_body": missing_cites,
        "citation_order_issues": cite_order_issues,
        "ref_list_defined_count": ref_list_count,
    }


def scan_forbidden_terms(body_text: str) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for idx, line in enumerate(body_text.splitlines(), 1):
        for kind, pat in DEFAULT_FORBIDDEN_PATTERNS:
            for m in re.finditer(pat, line):
                hits.append(
                    {
                        "severity": "HIGH",
                        "code": f"FORBIDDEN_{kind}",
                        "line_no": idx,
                        "matched": m.group(0),
                        "message": f"违禁/占位或过程词 '{m.group(0)}'",
                        "evidence": line.strip()[:200],
                    }
                )
    return hits


def scan_document(target_path: pathlib.Path, stop_heading: str | None = None) -> dict[str, Any]:
    full_text = target_path.read_text(encoding="utf-8")
    body_text, line_count = slice_before_stop_heading(full_text, stop_heading)
    use_anchor_style = bool(re.search(r"\[\[\d+\]\]\(#ref-\d+\)", body_text))
    locked_headings, sections = parse_sections(body_text, use_anchor_style)
    coord_alerts, coord_mentions = scan_coordinate_conventions(body_text)
    assets = scan_assets_and_formulas(body_text, full_text, target_path, use_anchor_style)
    forbidden_hits = scan_forbidden_terms(body_text)

    by_chapter: dict[str, dict[str, int]] = {}
    totals = {"nonspace": 0, "cjk": 0, "word_like": 0, "citation_occurrences": 0}
    for sec in sections:
        ch_key = f"第{sec['chapter_no']}章" if sec["chapter_no"] > 0 else "其他"
        entry = by_chapter.setdefault(
            ch_key, {"nonspace": 0, "cjk": 0, "word_like": 0, "citation_occurrences": 0, "section_count": 0}
        )
        for k in totals:
            entry[k] += sec[k]
            totals[k] += sec[k]
        entry["section_count"] += 1

    alerts: list[dict[str, Any]] = []
    alerts.extend(coord_alerts)
    alerts.extend(forbidden_hits)
    for miss in assets["missing_images"]:
        alerts.append({"severity": "HIGH", "code": "MISSING_IMAGE_FILE", "line_no": 0, "message": f"图片文件缺失: {miss}", "evidence": miss})
    for key, code in (
        ("fig_order_issues", "FIG_ORDER_ISSUE"),
        ("tab_order_issues", "TAB_ORDER_ISSUE"),
        ("equation_order_issues", "EQ_ORDER_ISSUE"),
        ("citation_order_issues", "CITE_ORDER_ISSUE"),
    ):
        for issue in assets[key]:
            alerts.append({"severity": "HIGH", "code": code, "line_no": 0, "message": issue, "evidence": issue})
    if assets["citation_missing_in_body"]:
        alerts.append(
            {
                "severity": "HIGH",
                "code": "CITE_GAP_IN_BODY",
                "line_no": 0,
                "message": f"正文文献引用编号断号: {assets['citation_missing_in_body'][:20]}",
                "evidence": str(assets["citation_missing_in_body"][:20]),
            }
        )
    for sec in sections:
        if sec["section_class"] == "INTRO_REVIEW" and sec["citation_occurrences"] >= 10:
            if sec["cjk_per_citation"] is not None and sec["cjk_per_citation"] < 25.0:
                alerts.append(
                    {
                        "severity": "WARN",
                        "code": "INTRO_HIGH_CITATION_DENSITY",
                        "line_no": sec["line_start"],
                        "message": f"绪论/综述小节引文过密（{sec['cjk_per_citation']} 汉字/引文 < 25）",
                        "evidence": sec["section_path"],
                    }
                )

    return {
        "target_file": str(target_path.resolve()),
        "target_sha256": hashlib.sha256(full_text.encode("utf-8")).hexdigest(),
        "body_sha256": hashlib.sha256(body_text.encode("utf-8")).hexdigest(),
        "stop_heading": stop_heading,
        "scanned_lines": line_count,
        "use_anchor_citation_style": use_anchor_style,
        "locked_headings": locked_headings,
        "totals": totals,
        "by_chapter": by_chapter,
        "sections": sections,
        "assets": assets,
        "coordinate_mentions": coord_mentions,
        "alerts": alerts,
    }


def run_convention_gate(
    current_path: pathlib.Path,
    *,
    stop_heading: str | None = None,
    pre_scan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scan = pre_scan or scan_document(current_path, stop_heading)
    high_alerts = [a for a in scan["alerts"] if a["severity"] == "HIGH"]
    warn_alerts = [a for a in scan["alerts"] if a["severity"] == "WARN"]
    passed = len(high_alerts) == 0
    a = scan["assets"]
    summary = (
        f"cjk={scan['totals']['cjk']} figs={a['fig_count']} tabs={a['tab_count']} "
        f"eqs={a['equation_count']} cites={a['citation_unique_count']} "
        f"HIGH={len(high_alerts)} WARN={len(warn_alerts)}"
    )
    return {
        "gate": "convention_gate",
        "passed": passed,
        "summary": summary,
        "alerts": high_alerts + warn_alerts,
        "data": {"high_count": len(high_alerts), "warn_count": len(warn_alerts)},
    }
