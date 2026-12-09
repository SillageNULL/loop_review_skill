# -*- coding: utf-8 -*-
"""学术厚度与防过删护栏门禁（compression_gate.py）。"""
from __future__ import annotations

import pathlib
from typing import Any

from .convention_gate import scan_document


def run_compression_gate(
    baseline: dict[str, Any],
    current_path: pathlib.Path,
    *,
    stop_heading: str | None = None,
    intro_max_drop: float = 30.0,
    ch1_max_drop: float = 25.0,
    body_max_drop: float = 40.0,
    min_cites_for_density: int = 10,
    min_cjk_per_cite: float = 25.0,
    pre_scan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    eff_stop = stop_heading if stop_heading is not None else baseline.get("stop_heading")
    cur = pre_scan or scan_document(current_path, eff_stop)

    base_map = {s["heading_line"]: s for s in baseline["sections"]}
    cur_map = {s["heading_line"]: s for s in cur["sections"]}
    alerts: list[dict[str, Any]] = []

    ch1_base = baseline.get("by_chapter", {}).get("第1章", {}).get("cjk", 0)
    ch1_cur = cur.get("by_chapter", {}).get("第1章", {}).get("cjk", 0)
    if ch1_base >= 500:
        drop_pct = (ch1_base - ch1_cur) / ch1_base * 100.0
        if drop_pct > ch1_max_drop:
            alerts.append(
                {
                    "severity": "HIGH",
                    "code": "OVER_COMPRESSION:CH1_TOTAL",
                    "target": "第1章",
                    "message": f"第1章整章净缩减 {drop_pct:.1f}%（{ch1_base}->{ch1_cur}）超过 {ch1_max_drop:.1f}%",
                }
            )

    for hline, bsec in base_map.items():
        csec = cur_map.get(hline)
        if not csec or bsec.get("is_empty"):
            continue
        bcjk, ccjk = bsec["cjk"], csec["cjk"]
        drop_pct = ((bcjk - ccjk) / bcjk * 100.0) if bcjk > 0 else 0.0
        if csec["section_class"] == "INTRO_REVIEW":
            if bcjk >= 200 and drop_pct > intro_max_drop:
                alerts.append(
                    {
                        "severity": "HIGH",
                        "code": "OVER_COMPRESSION:INTRO_RATIO",
                        "target": hline,
                        "message": f"绪论/综述 [{hline}] 净缩减 {drop_pct:.1f}%（{bcjk}->{ccjk}）超过 {intro_max_drop:.1f}%",
                    }
                )
            if (
                csec["citation_occurrences"] >= min_cites_for_density
                and csec["cjk_per_citation"] is not None
                and csec["cjk_per_citation"] < min_cjk_per_cite
            ):
                alerts.append(
                    {
                        "severity": "HIGH",
                        "code": "OVER_COMPRESSION:CITATION_DENSITY",
                        "target": hline,
                        "message": f"绪论/综述 [{hline}] 引文过密（{csec['cjk_per_citation']} 汉字/引文 < {min_cjk_per_cite}）",
                    }
                )
        elif bcjk >= 400 and drop_pct > body_max_drop:
            alerts.append(
                {
                    "severity": "HIGH",
                    "code": "OVER_COMPRESSION:BODY_RATIO",
                    "target": hline,
                    "message": f"正文小节 [{hline}] 净缩减 {drop_pct:.1f}%（{bcjk}->{ccjk}）超过 {body_max_drop:.1f}%",
                }
            )

    base_total = baseline["totals"]["cjk"]
    cur_total = cur["totals"]["cjk"]
    delta = cur_total - base_total
    passed = len(alerts) == 0
    return {
        "gate": "compression_gate",
        "passed": passed,
        "summary": f"cjk {base_total}->{cur_total} ({delta:+d}) alerts={len(alerts)}",
        "alerts": alerts,
        "data": {"baseline_cjk": base_total, "current_cjk": cur_total, "delta_cjk": delta},
    }
