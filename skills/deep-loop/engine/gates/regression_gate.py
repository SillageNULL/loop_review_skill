# -*- coding: utf-8 -*-
"""终态正确性回归硬门禁（regression_gate.py）。"""
from __future__ import annotations

import pathlib
from typing import Any

from .convention_gate import scan_document


def run_regression_gate(
    baseline: dict[str, Any],
    current_path: pathlib.Path,
    *,
    stop_heading: str | None = None,
    exempt_empty: list[str] | None = None,
    allow_outline_edit: bool = False,
    pre_scan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    eff_stop = stop_heading if stop_heading is not None else baseline.get("stop_heading")
    cur = pre_scan or scan_document(current_path, eff_stop)
    failures: list[dict[str, Any]] = []

    # 1. 锁定大纲标题一致性（除非维度显式允许 allow_outline_edit）
    if not allow_outline_edit and baseline["locked_headings"] != cur["locked_headings"]:
        missing_h = [h for h in baseline["locked_headings"] if h not in cur["locked_headings"]]
        extra_h = [h for h in cur["locked_headings"] if h not in baseline["locked_headings"]]
        failures.append(
            {
                "severity": "HIGH",
                "code": "LOCKED_HEADINGS",
                "message": "锁定大纲标题发生增删、改序或文字变动",
                "missing": missing_h,
                "extra": extra_h,
            }
        )

    # 2. 豁免空节保持空置
    cur_sec_map = {s["heading_line"]: s for s in cur["sections"]}
    ex_list = list(exempt_empty or [])
    if not ex_list:
        ex_list = [s["heading_line"] for s in baseline["sections"] if s.get("is_empty")]
    for hline in ex_list:
        csec = cur_sec_map.get(hline)
        if csec is None:
            if not allow_outline_edit:
                failures.append({"severity": "HIGH", "code": "EXEMPT_EMPTY_SECTIONS", "message": f"豁免空节丢失: {hline}"})
        elif not csec["is_empty"]:
            failures.append(
                {
                    "severity": "HIGH",
                    "code": "EXEMPT_EMPTY_SECTIONS",
                    "message": f"豁免空节被非授权填充: {hline}（{csec['nonspace']} 非空字符）",
                }
            )

    # 3. 图/表/编号公式/唯一文献零无故丢失
    ba, ca = baseline["assets"], cur["assets"]
    base_figs = {x["label"] for x in ba["fig_captions"]}
    cur_figs = {x["label"] for x in ca["fig_captions"]}
    if not allow_outline_edit and (base_figs - cur_figs):
        failures.append({"severity": "HIGH", "code": "ASSET_LOSS", "message": f"图题注丢失: {sorted(base_figs - cur_figs)}"})
    if not allow_outline_edit and ca["image_count"] < ba["image_count"]:
        failures.append({"severity": "HIGH", "code": "ASSET_LOSS", "message": f"图片数减少: {ba['image_count']}->{ca['image_count']}"})
    if ca["missing_images"]:
        failures.append({"severity": "HIGH", "code": "MISSING_IMAGE", "message": f"失效图片路径: {ca['missing_images']}"})

    base_tabs = {x["label"] for x in ba["tab_captions"]}
    cur_tabs = {x["label"] for x in ca["tab_captions"]}
    if not allow_outline_edit and (base_tabs - cur_tabs):
        failures.append({"severity": "HIGH", "code": "ASSET_LOSS", "message": f"表题注丢失: {sorted(base_tabs - cur_tabs)}"})

    base_eqs = {x["tag"]: x for x in ba["equations"]}
    cur_eqs = {x["tag"]: x for x in ca["equations"]}
    if not allow_outline_edit and (set(base_eqs) - set(cur_eqs)):
        failures.append({"severity": "HIGH", "code": "ASSET_LOSS", "message": f"编号公式丢失: {sorted(set(base_eqs) - set(cur_eqs))}"})

    base_cites = set(ba["citation_unique_ids"])
    cur_cites = set(ca["citation_unique_ids"])
    if not allow_outline_edit and (base_cites - cur_cites):
        failures.append({"severity": "HIGH", "code": "ASSET_LOSS", "message": f"正文唯一文献丢失: {sorted(base_cites - cur_cites)[:20]}"})

    # 4. 编号严格单调
    for label, key in (
        ("图题注", "fig_order_issues"),
        ("表题注", "tab_order_issues"),
        ("编号公式", "equation_order_issues"),
        ("参考文献首次出现", "citation_order_issues"),
    ):
        if ca[key]:
            failures.append({"severity": "HIGH", "code": "MONOTONIC_ORDER", "message": f"{label}顺序异常: {ca[key][:8]}"})
    if ca["citation_missing_in_body"]:
        failures.append({"severity": "HIGH", "code": "CITE_GAP", "message": f"文献编号断号: {ca['citation_missing_in_body'][:20]}"})

    # 5. 编号公式主体变异检测
    mutated_eqs = []
    for tag, beq in base_eqs.items():
        ceq = cur_eqs.get(tag)
        if ceq and ceq["norm_sha256"] != beq["norm_sha256"]:
            mutated_eqs.append({"tag": tag, "baseline": beq["snippet"], "current": ceq["snippet"]})
    if mutated_eqs:
        failures.append(
            {
                "severity": "HIGH",
                "code": "FORMULA_MUTATION",
                "message": f"检测到 {len(mutated_eqs)} 个编号公式主体变动（{[x['tag'] for x in mutated_eqs]}）",
                "details": mutated_eqs,
            }
        )

    # 6. 变动小节清单
    base_sec_map = {s["heading_line"]: s for s in baseline["sections"]}
    changed_sections = []
    for hline, csec in cur_sec_map.items():
        bsec = base_sec_map.get(hline)
        if not bsec or bsec["body_sha256"] != csec["body_sha256"]:
            changed_sections.append(
                {
                    "heading_line": hline,
                    "delta_cjk": csec["cjk"] - (bsec["cjk"] if bsec else 0),
                }
            )

    passed = len(failures) == 0
    return {
        "gate": "regression_gate",
        "passed": passed,
        "summary": f"failures={len(failures)} changed_sections={len(changed_sections)}",
        "alerts": failures,
        "data": {"changed_sections": changed_sections},
    }
