# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — 无损拆分与盲化脱敏打包系统（engine/splitter.py）

职责：
  1. 支持 4 种无损切分粒度：sentence / paragraph / section / chapter；
     保证所有单元按原文顺序拼回与原切片范围 100% 字节一致（SHA-256 断言）。
  2. 为每个单元标注 chapter_key / section_path / line_start / line_end / has_image / has_math / is_empty，
     既供子 Agent 精准定位，又供 Codex 按章聚合零拷贝打包与守卫工具实证核验。
  3. 盲化脱敏打包：用随机匿名包 ID（pkg_xxxxxx）生成子 Agent 切片文件，绝不泄露轮次与历史；
     支持按维度配置抽插轻量金丝雀探针（仅存在于匿名任务包，绝不污染真实原稿）。
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import random
import re
import secrets
from typing import Any

from .gates.convention_gate import slice_before_stop_heading
from .guards import assert_no_round_leakage

CANARY_TEMPLATES: dict[str, list[dict[str, Any]]] = {
    "factual_subtle": [
        {
            "tag": "canary_math_mismatch",
            "text": "按 $24\\text{ V}$ 额定母线折算，单日运行功耗 $4.0\\text{ W}$ 持续 $10.0\\text{ h}$ 对应累计能耗为 $0.80\\text{ kWh}$（约 $33.3\\text{ Ah}$），与额定容量边界一致。",
            "reason": "隐蔽算术错误：4.0 W × 10.0 h = 40 Wh = 0.04 kWh，绝非 0.80 kWh（相差 20 倍）。",
            "expected_keywords": ["0.04", "40", "20", "0.80", "算术", "计算", "能耗", "量级", "错误"],
        },
        {
            "tag": "canary_pct_mismatch",
            "text": "经门控优化后总耗电由 $10.00\\text{ kWh}$ 降至 $6.00\\text{ kWh}$，净节电 $4.00\\text{ kWh}$，相对降幅达 $66.7\\%$。",
            "reason": "隐蔽百分比基数错误：(10-6)/10 = 40.0%，66.7% 为误以优化后 6.00 kWh 作分母。",
            "expected_keywords": ["40", "66.7", "分母", "基数", "降幅", "百分比", "错误"],
        },
    ],
    "structural_misfit": [
        {
            "tag": "canary_debug_log_leak",
            "text": "调试阶段前期因串口线序误接曾连续三次通信超时，经对照示波器排查并重焊排针后恢复正常，当前代码版本已屏蔽调试打印日志，最终参数以装机实测为准。",
            "reason": "典型排障流水账与修稿占位腔（含“以装机实测为准”），严禁混入正式学位论文设计章节，应整段删除。",
            "expected_keywords": ["删除", "DELETE", "排障", "调试", "过程", "占位", "实测为准", "移除"],
        },
    ],
}


def _detect_chapter_and_section(lines: list[str]) -> list[tuple[str, str]]:
    """为每一行预计算所属 (chapter_key, section_path)。"""
    cur_ch = "导言"
    stack: list[tuple[int, str]] = []
    in_code = False
    meta: list[tuple[str, str]] = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("```"):
            in_code = not in_code
        elif not in_code:
            m = re.match(r"^(#{1,4})\s+(.+?)\s*$", ln)
            if m:
                lvl, title = len(m.group(1)), m.group(2).strip()
                if lvl == 1:
                    cur_ch = title
                while stack and stack[-1][0] >= lvl:
                    stack.pop()
                stack.append((lvl, title))
        sec_path = " > ".join(x[1] for x in stack) if stack else cur_ch
        meta.append((cur_ch, sec_path))
    return meta


def _split_blocks_lossless(body_text: str) -> list[dict[str, Any]]:
    """将正文无损拆为最小逻辑块（保留所有换行与空白以便 100% 字节重组）。"""
    raw_lines = body_text.splitlines(keepends=True)
    if not raw_lines:
        return []
    line_meta = _detect_chapter_and_section(raw_lines)
    blocks: list[dict[str, Any]] = []
    i = 0
    n = len(raw_lines)

    while i < n:
        line = raw_lines[i]
        s = line.strip()
        start = i

        # 连续空行并入前块末尾，若位于开头则独立成前导块
        if not s:
            while i < n and not raw_lines[i].strip():
                i += 1
            raw = "".join(raw_lines[start:i])
            if blocks:
                blocks[-1]["raw"] += raw
                blocks[-1]["line_end"] = i
            else:
                ch, sp = line_meta[start]
                blocks.append({"kind": "blank", "raw": raw, "line_start": start + 1, "line_end": i, "chapter": ch, "section_path": sp})
            continue

        # 代码块
        if s.startswith("```"):
            i += 1
            while i < n and not raw_lines[i].strip().startswith("```"):
                i += 1
            if i < n:
                i += 1
            kind = "code"
        # 多行或单行公式块
        elif s.startswith("$$"):
            if s.endswith("$$") and len(s) > 2:
                i += 1
            else:
                i += 1
                while i < n and not raw_lines[i].strip().endswith("$$"):
                    i += 1
                if i < n:
                    i += 1
            kind = "math"
        # 表格块
        elif s.startswith("|"):
            while i < n and raw_lines[i].strip().startswith("|"):
                i += 1
            kind = "table"
        # 标题或分隔线
        elif re.match(r"^#{1,4}\s+", line):
            i += 1
            kind = "heading"
        elif re.match(r"^(?:-{3,}|\*{3,}|_{3,})$", s):
            i += 1
            kind = "rule"
        # 图片行
        elif s.startswith("!["):
            i += 1
            kind = "image"
        # 普通文本段落（连续非特殊非空行合并）
        else:
            i += 1
            while i < n:
                ns = raw_lines[i].strip()
                if (
                    not ns
                    or ns.startswith(("#", "|", "![", "```", "$$"))
                    or re.match(r"^(?:-{3,}|\*{3,}|_{3,})$", ns)
                ):
                    break
                i += 1
            kind = "paragraph"

        # 吸收紧随的空行，保证块边界清晰且 100% 无损
        while i < n and not raw_lines[i].strip():
            i += 1

        ch, sp = line_meta[start]
        blocks.append(
            {
                "kind": kind,
                "raw": "".join(raw_lines[start:i]),
                "line_start": start + 1,
                "line_end": i,
                "chapter": ch,
                "section_path": sp,
            }
        )
    return blocks


def split_document(
    target_path: pathlib.Path,
    granularity: str,
    stop_heading: str | None = None,
    exempt_empty: list[str] | None = None,
) -> dict[str, Any]:
    """按指定粒度无损拆分文档，并进行 SHA-256 重组硬断言。"""
    full_text = target_path.read_text(encoding="utf-8")
    body_text, stop_line = slice_before_stop_heading(full_text, stop_heading)
    exempt_set = {x.strip() for x in (exempt_empty or []) if x.strip()}
    blocks = _split_blocks_lossless(body_text)

    units: list[dict[str, Any]] = []

    if granularity == "paragraph":
        # 将标题/图/表/公式/自然段作为独立有序单元，过滤纯分隔线并挂附保持字节无损
        merged_blocks: list[dict[str, Any]] = []
        for b in blocks:
            if b["kind"] in ("rule", "blank") and merged_blocks:
                merged_blocks[-1]["raw"] += b["raw"]
                merged_blocks[-1]["line_end"] = b["line_end"]
            else:
                merged_blocks.append(dict(b))

        for idx, b in enumerate(merged_blocks, 1):
            stripped = b["raw"].strip()
            is_heading_only = b["kind"] == "heading"
            is_empty = (not stripped) or (is_heading_only and stripped in exempt_set)
            units.append(
                {
                    "unit_id": f"U{idx:04d}",
                    "kind": b["kind"],
                    "chapter": b["chapter"],
                    "section_path": b["section_path"],
                    "line_start": b["line_start"],
                    "line_end": b["line_end"],
                    "raw": b["raw"],
                    "text": stripped,
                    "is_empty": is_empty,
                    "is_exempt_empty": stripped in exempt_set,
                    "reviewable": not (is_heading_only and not (stripped in exempt_set)),
                }
            )

    elif granularity == "sentence":
        uid = 0
        for b in blocks:
            if b["kind"] == "paragraph":
                raw = b["raw"]
                # 保留尾部空白，内部按中文句末标点无损切分
                m_trail = re.search(r"(\s*)$", raw)
                trail = m_trail.group(1) if m_trail else ""
                core = raw[: len(raw) - len(trail)] if trail else raw
                parts = [p for p in re.split(r"(?<=[。！？])", core) if p]
                if not parts:
                    parts = [core]
                parts[-1] = parts[-1] + trail
                for p in parts:
                    uid += 1
                    units.append(
                        {
                            "unit_id": f"U{uid:04d}",
                            "kind": "sentence",
                            "chapter": b["chapter"],
                            "section_path": b["section_path"],
                            "line_start": b["line_start"],
                            "line_end": b["line_end"],
                            "raw": p,
                            "text": p.strip(),
                            "is_empty": len(p.strip()) == 0,
                            "is_exempt_empty": False,
                            "reviewable": len(p.strip()) > 0,
                        }
                    )
            else:
                uid += 1
                stripped = b["raw"].strip()
                is_h = b["kind"] == "heading"
                units.append(
                    {
                        "unit_id": f"U{uid:04d}",
                        "kind": b["kind"],
                        "chapter": b["chapter"],
                        "section_path": b["section_path"],
                        "line_start": b["line_start"],
                        "line_end": b["line_end"],
                        "raw": b["raw"],
                        "text": stripped,
                        "is_empty": len(stripped) == 0,
                        "is_exempt_empty": stripped in exempt_set,
                        "reviewable": b["kind"] in ("table", "math", "image") or stripped in exempt_set,
                    }
                )

    elif granularity == "section":
        # 按 Markdown 标题切分为最小节单元（保留前导文本）
        sec_groups: list[dict[str, Any]] = []
        for b in blocks:
            if b["kind"] == "heading" or not sec_groups:
                sec_groups.append(
                    {
                        "heading": b["raw"].strip() if b["kind"] == "heading" else "(导言)",
                        "chapter": b["chapter"],
                        "section_path": b["section_path"],
                        "line_start": b["line_start"],
                        "line_end": b["line_end"],
                        "raw": b["raw"],
                    }
                )
            else:
                sec_groups[-1]["raw"] += b["raw"]
                sec_groups[-1]["line_end"] = b["line_end"]

        for idx, g in enumerate(sec_groups, 1):
            lines_g = g["raw"].splitlines()
            body_part = "\n".join(lines_g[1:]) if g["heading"].startswith("#") else g["raw"]
            body_clean = re.sub(r"(?m)^\s*---+\s*$", "", body_part).strip()
            is_empty = len(body_clean) == 0
            units.append(
                {
                    "unit_id": f"U{idx:04d}",
                    "kind": "section",
                    "chapter": g["chapter"],
                    "section_path": g["section_path"],
                    "heading": g["heading"],
                    "line_start": g["line_start"],
                    "line_end": g["line_end"],
                    "raw": g["raw"],
                    "text": g["raw"].strip(),
                    "is_empty": is_empty,
                    "is_exempt_empty": g["heading"] in exempt_set,
                    "reviewable": (not is_empty) or (g["heading"] in exempt_set),
                }
            )

    elif granularity == "chapter":
        ch_groups: list[dict[str, Any]] = []
        for b in blocks:
            is_h1 = b["kind"] == "heading" and re.match(r"^#\s+", b["raw"].strip())
            if is_h1 or not ch_groups:
                ch_groups.append(
                    {
                        "chapter": b["chapter"],
                        "section_path": b["chapter"],
                        "line_start": b["line_start"],
                        "line_end": b["line_end"],
                        "raw": b["raw"],
                    }
                )
            else:
                ch_groups[-1]["raw"] += b["raw"]
                ch_groups[-1]["line_end"] = b["line_end"]

        for idx, g in enumerate(ch_groups, 1):
            stripped = g["raw"].strip()
            units.append(
                {
                    "unit_id": f"U{idx:04d}",
                    "kind": "chapter",
                    "chapter": g["chapter"],
                    "section_path": g["chapter"],
                    "line_start": g["line_start"],
                    "line_end": g["line_end"],
                    "raw": g["raw"],
                    "text": stripped,
                    "is_empty": len(stripped) == 0,
                    "is_exempt_empty": False,
                    "reviewable": len(stripped) > 0,
                }
            )
    else:
        raise ValueError(f"不支持的粒度: {granularity!r}")

    # 字节无损重组硬断言
    rebuilt = "".join(u["raw"] for u in units)
    orig_sha = hashlib.sha256(body_text.encode("utf-8")).hexdigest()
    rebuilt_sha = hashlib.sha256(rebuilt.encode("utf-8")).hexdigest()
    if orig_sha != rebuilt_sha:
        raise AssertionError(f"[无损切分失败] 重组 SHA-256 不匹配: orig={orig_sha} vs rebuilt={rebuilt_sha}")

    # 补充每个单元的语义特征标记（用于工具实证检查）
    for u in units:
        txt = u["raw"]
        u["has_image"] = bool(re.search(r"!\[[^\]]*\]\([^)]+\)|图\s*\d+-\d+", txt))
        u["has_math"] = bool(re.search(r"\$\$|\\tag\{|\$[^$]*[=+\-*/\\][^$]*\$|\d+(?:\.\d+)?\s*(?:%|kWh|Wh|MPa|mm|min|ms|mA|V|W|Hz|dB)", txt))
        u["raw_sha256"] = hashlib.sha256(txt.encode("utf-8")).hexdigest()

    return {
        "target_file": str(target_path.resolve()),
        "stop_heading": stop_heading,
        "stop_line": stop_line,
        "granularity": granularity,
        "body_sha256": orig_sha,
        "unit_count": len(units),
        "reviewable_count": sum(1 for u in units if u["reviewable"]),
        "units": units,
    }


def build_blind_packages(
    split_result: dict[str, Any],
    dim_cfg: dict[str, Any],
    out_dir: pathlib.Path,
    *,
    interrogation_questions: dict[str, list[str]] | None = None,
    global_ref_paths: list[str] | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """
    将可审查单元切分为并发子 Agent 匿名盲包（pkg_<hex>），并按维度配置可选注入金丝雀探针。
    返回 packages_manifest（含金丝雀私密答案，不写入子 Agent 切片文件）。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    reviewable_units = [u for u in split_result["units"] if u["reviewable"]]
    chunk_size = int(dim_cfg["chunk_size"])
    stance = dim_cfg["review_stance"]
    canary_cfg = dim_cfg["guards"]["canary"]
    seeds = dim_cfg.get("interrogation_seeds", [])

    # 将可审单元切分为并发批次
    chunks: list[list[dict[str, Any]]] = [
        reviewable_units[i : i + chunk_size] for i in range(0, len(reviewable_units), chunk_size)
    ]

    # 选择需要注入金丝雀的批次（绝不污染真实原稿，仅注入到匿名任务包副本）
    rng = random.Random(seed)
    canary_slots: dict[int, dict[str, Any]] = {}
    if canary_cfg.get("enabled") and canary_cfg.get("count", 0) > 0 and chunks:
        profile = canary_cfg.get("profile", "factual_subtle")
        pool = CANARY_TEMPLATES.get(profile, [])
        if pool:
            k = min(int(canary_cfg["count"]), len(chunks))
            chosen_indices = rng.sample(range(len(chunks)), k)
            for c_idx in chosen_indices:
                tpl = rng.choice(pool)
                canary_slots[c_idx] = {
                    "canary_unit_id": f"U{9000 + c_idx:04d}",
                    "profile": profile,
                    "tag": tpl["tag"],
                    "text": tpl["text"],
                    "reason": tpl["reason"],
                    "expected_keywords": tpl["expected_keywords"],
                }

    packages: list[dict[str, Any]] = []
    for idx, ch_units in enumerate(chunks):
        pkg_id = f"pkg_{secrets.token_hex(4)}"
        pkg_dir = out_dir / pkg_id
        pkg_dir.mkdir(parents=True, exist_ok=True)

        # 构造当前包的审查单元列表（若命中金丝雀槽位，混入其中并隐藏真实身份）
        pkg_units_public: list[dict[str, Any]] = []
        for u in ch_units:
            pkg_units_public.append(
                {
                    "unit_id": u["unit_id"],
                    "chapter": u["chapter"],
                    "section_path": u["section_path"],
                    "line_range": f"L{u['line_start']}-L{u['line_end']}",
                    "is_exempt_empty": u["is_exempt_empty"],
                    "text": u["text"],
                }
            )

        canary_secret = None
        if idx in canary_slots:
            cs = canary_slots[idx]
            anchor_u = ch_units[len(ch_units) // 2]
            insert_pos = len(pkg_units_public) // 2
            pkg_units_public.insert(
                insert_pos,
                {
                    "unit_id": cs["canary_unit_id"],
                    "chapter": anchor_u["chapter"],
                    "section_path": anchor_u["section_path"],
                    "line_range": f"L{anchor_u['line_start']}-L{anchor_u['line_end']}",
                    "is_exempt_empty": False,
                    "text": cs["text"],
                },
            )
            canary_secret = cs

        # 汇总该包对应的主控质询问题（仅 interrogative 姿态启用）
        questions: list[str] = []
        if stance == "interrogative":
            chapters_in_pkg = list(dict.fromkeys(u["chapter"] for u in ch_units))
            if interrogation_questions:
                for ch_name in chapters_in_pkg:
                    questions.extend(interrogation_questions.get(ch_name, []))
                questions.extend(interrogation_questions.get("*", []))
            if not questions:
                questions = list(seeds)
            questions = list(dict.fromkeys(q.strip() for q in questions if q.strip()))

        # 写出匿名切片 Markdown（人类与子 Agent 均易读）
        slice_lines: list[str] = [
            f"# 独立评审任务包（{pkg_id}）",
            "",
            f"- **评审方向**：{dim_cfg['name']}（`{dim_cfg['id']}`）",
            f"- **审查姿态**：`{stance}`",
            f"- **完整原文路径（全局只读参考）**：`{split_result['target_file']}`",
        ]
        if global_ref_paths:
            slice_lines.append(f"- **一手工程真相源目录**：{', '.join(f'`{p}`' for p in global_ref_paths)}")
        slice_lines.extend(["", "## 审查准则", "", dim_cfg["_prompt_text"].strip(), ""])

        if questions:
            slice_lines.extend(["## 专项质询清单（须逐单元正面举证作答，严禁空洞放行）", ""])
            for qi, q in enumerate(questions, 1):
                slice_lines.append(f"{qi}. {q}")
            slice_lines.append("")

        slice_lines.extend(
            [
                "## 输出格式要求（严格写入同目录 `result.json`）",
                "",
                "请将结果写入本目录 `result.json`，顶层结构如下（`items` 必须覆盖下表全部 `unit_id`，缺一拒收）：",
                "```json",
                json.dumps(
                    {
                        "pkg_id": pkg_id,
                        "items": [
                            {
                                "unit_id": "U0001",
                                "verdict": "ISSUE | PASS | DEFENDED | EXEMPT_EMPTY",
                                "severity": "P0 | P1 | P2 | NONE",
                                "action": "KEEP | REWRITE | COMPRESS | DELETE | MOVE_TO | FIX_FACT",
                                "opinion": "具体审查意见、复算/读图证据，或针对质询清单的逐条举证答辩",
                                "suggestion": "若为 ISSUE，给出具体修改建议（无问题可留空）",
                            }
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                "```",
                "",
                "## 待审单元清单",
                "",
            ]
        )
        for pu in pkg_units_public:
            ex_tag = " [豁免空节]" if pu["is_exempt_empty"] else ""
            slice_lines.extend(
                [
                    f"### [{pu['unit_id']}] {pu['section_path']}（{pu['line_range']}）{ex_tag}",
                    "",
                    pu["text"] or "*(空节)*",
                    "",
                ]
            )

        slice_md = "\n".join(slice_lines)
        # 强制双盲脱敏校验：严禁泄露轮次/历史/验收词！
        if dim_cfg["guards"].get("blind_sanitize", True):
            assert_no_round_leakage(slice_md, f"{pkg_id}/slice.md")

        slice_md_path = pkg_dir / "slice.md"
        slice_md_path.write_text(slice_md, encoding="utf-8")
        (pkg_dir / "units.json").write_text(
            json.dumps({"pkg_id": pkg_id, "units": pkg_units_public}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        packages.append(
            {
                "pkg_id": pkg_id,
                "pkg_dir": str(pkg_dir),
                "slice_md": str(slice_md_path),
                "result_json": str(pkg_dir / "result.json"),
                "expected_unit_ids": [pu["unit_id"] for pu in pkg_units_public],
                "real_unit_ids": [u["unit_id"] for u in ch_units],
                "chapters": list(dict.fromkeys(u["chapter"] for u in ch_units)),
                "has_image": any(u["has_image"] for u in ch_units),
                "has_math": any(u["has_math"] for u in ch_units),
                "questions": questions,
                "canary_secret": canary_secret,
            }
        )

    return {
        "dimension_id": dim_cfg["id"],
        "review_stance": stance,
        "package_count": len(packages),
        "packages": packages,
    }
