# -*- coding: utf-8 -*-
"""可读性与去AI腔定量硬门禁（readability_gate.py）。"""
from __future__ import annotations

import pathlib
import re
from typing import Any

from .convention_gate import slice_before_stop_heading

AI_NONTERM_PATTERN = re.compile(r"确立|构建|依托|链路|收束|兜底|统筹")
CROSS_REF_PATTERN = re.compile(r"第\s*\d+(?:\.\d+)*\s*[章节]")
CAPTION_LINE_PATTERN = re.compile(r"^(?:\*\*)?(?:图|表)\s*\d+-\d+")
NOTE_LINE_PATTERN = re.compile(r"^(?:\*|_)?注[：:]")
RULE_LINE_PATTERN = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")


def _clean_visible_text(text: str) -> str:
    s = re.sub(r"\[\[(\d+)\]\]\(#[^)]+\)", r"[\1]", text)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = s.replace("**", "").replace("`", "")

    def _math_rep(m: re.Match[str]) -> str:
        inner = m.group(1)
        inner = re.sub(r"\\text\{([^}]*)\}", r"\1", inner)
        inner = re.sub(r"\\mathrm\{([^}]*)\}", r"\1", inner)
        inner = re.sub(r"\\[a-zA-Z]+", "X", inner)
        inner = re.sub(r"[{}\\^_\s]", "", inner)
        return inner

    return re.sub(r"\$([^$]+)\$", _math_rep, s)


def _compute_bucket(prose_items: list[tuple[int, str]], raw_body: str) -> dict[str, Any]:
    sents: list[tuple[int, str]] = []
    long_hits: list[dict[str, Any]] = []
    brick_hits: list[dict[str, Any]] = []
    ai_hits: list[dict[str, Any]] = []
    max_para, brick_350, brick_400, cross_refs = 0, 0, 0, 0

    for line_no, raw_line in prose_items:
        vis = _clean_visible_text(raw_line)
        plen = len(vis)
        max_para = max(max_para, plen)
        if plen >= 350:
            brick_350 += 1
        if plen >= 400:
            brick_400 += 1
            brick_hits.append({"line": line_no, "visible_len": plen, "preview": vis[:80]})
        cross_refs += len(CROSS_REF_PATTERN.findall(raw_line))
        for m in AI_NONTERM_PATTERN.finditer(raw_line):
            st, ed = max(0, m.start() - 8), min(len(raw_line), m.end() + 10)
            ai_hits.append({"line": line_no, "word": m.group(0), "context": raw_line[st:ed]})
        for part in re.split(r"(?<=[。！？])", vis):
            part = part.strip()
            if len(part) >= 6:
                sents.append((line_no, part))
                if len(part) >= 150:
                    long_hits.append({"line": line_no, "visible_len": len(part), "preview": part[:80]})

    slens = [len(p) for _, p in sents]
    return {
        "cjk": len(re.findall(r"[\u4e00-\u9fff]", raw_body)),
        "prose_paragraphs": len(prose_items),
        "sentence_count": len(sents),
        "avg_sentence_len": round(sum(slens) / len(slens), 1) if slens else 0.0,
        "max_sentence_len": max(slens, default=0),
        "ge_150_count": sum(1 for n in slens if n >= 150),
        "ge_200_count": sum(1 for n in slens if n >= 200),
        "max_paragraph_len": max_para,
        "brick_350_count": brick_350,
        "brick_400_count": brick_400,
        "cross_ref_count": cross_refs,
        "ai_nonterm_count": len(ai_hits),
        "long_sent_hits": long_hits[:20],
        "brick_para_hits": brick_hits[:15],
        "ai_nonterm_hits": ai_hits[:30],
    }


def analyze_readability(md_path: pathlib.Path, stop_heading: str | None = None) -> dict[str, Any]:
    full_text = md_path.read_text(encoding="utf-8")
    body_text, _ = slice_before_stop_heading(full_text, stop_heading)
    scoped_lines = body_text.splitlines()
    prose_all: list[tuple[int, str]] = []
    in_math = False
    in_code = False

    for idx, line in enumerate(scoped_lines, 1):
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if s.startswith("$$"):
            if not (s.endswith("$$") and len(s) > 2):
                in_math = not in_math
            continue
        if in_math or not s:
            continue
        if (
            s.startswith("#")
            or s.startswith("|")
            or s.startswith("![")
            or RULE_LINE_PATTERN.match(s)
            or CAPTION_LINE_PATTERN.match(s)
            or NOTE_LINE_PATTERN.match(s)
        ):
            continue
        prose_all.append((idx, s))

    return {"file": str(md_path), "totals": _compute_bucket(prose_all, "\n".join(scoped_lines))}


def run_readability_gate(
    current_path: pathlib.Path,
    *,
    before_path: pathlib.Path | None = None,
    stop_heading: str | None = None,
    max_avg_sent: float = 78.0,
    max_ge200: int = 0,
    max_ge150: int = 2,
    max_brick400: int = 0,
    max_ai_nonterm: int = 3,
) -> dict[str, Any]:
    cur = analyze_readability(current_path, stop_heading)
    t = cur["totals"]
    alerts: list[dict[str, Any]] = []
    if t["avg_sentence_len"] > max_avg_sent:
        alerts.append({"severity": "HIGH", "code": "AVG_SENT_HIGH", "message": f"平均句长 {t['avg_sentence_len']} > {max_avg_sent}"})
    if t["ge_200_count"] > max_ge200:
        alerts.append({"severity": "HIGH", "code": "SENT_GE200", "message": f"存在 {t['ge_200_count']} 句 >=200 字巨句", "samples": [x for x in t["long_sent_hits"] if x["visible_len"] >= 200][:10]})
    if t["ge_150_count"] > max_ge150:
        alerts.append({"severity": "HIGH", "code": "SENT_GE150", "message": f"存在 {t['ge_150_count']} 句 >=150 字长句（阈值 <= {max_ge150}）", "samples": t["long_sent_hits"][:10]})
    if t["brick_400_count"] > max_brick400:
        alerts.append({"severity": "HIGH", "code": "BRICK_GE400", "message": f"存在 {t['brick_400_count']} 个 >=400 字砖块段（阈值 <= {max_brick400}）", "samples": t["brick_para_hits"][:10]})
    if t["ai_nonterm_count"] > max_ai_nonterm:
        alerts.append({"severity": "HIGH", "code": "AI_BUZZWORDS", "message": f"存在 {t['ai_nonterm_count']} 处非术语 AI 词（阈值 <= {max_ai_nonterm}）", "samples": t["ai_nonterm_hits"][:15]})

    before_cmp = None
    if before_path and before_path.exists():
        bt = analyze_readability(before_path, stop_heading)["totals"]
        before_cmp = {
            k: {"before": bt[k], "current": t[k]}
            for k in ("avg_sentence_len", "ge_150_count", "ge_200_count", "brick_400_count", "cross_ref_count", "ai_nonterm_count")
        }

    passed = len(alerts) == 0
    summary = (
        f"cjk={t['cjk']} sents={t['sentence_count']} avg_sent={t['avg_sentence_len']} "
        f"max_sent={t['max_sentence_len']} ge150={t['ge_150_count']} brick400={t['brick_400_count']} "
        f"ai_nonterm={t['ai_nonterm_count']} alerts={len(alerts)}"
    )
    return {
        "gate": "readability_gate",
        "passed": passed,
        "summary": summary,
        "alerts": alerts,
        "data": {"totals": t, "before_vs_current": before_cmp},
    }
