# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — 确定性硬门禁插件库（engine/gates/）

统一入口：run_gates(gate_names, current_path, baseline_metrics, ...)
所有门禁均返回统一结构：
  {"gate": str, "passed": bool, "summary": str, "alerts": list, "data": dict}
"""
from __future__ import annotations

import pathlib
from typing import Any

from .compression_gate import run_compression_gate
from .convention_gate import run_convention_gate, scan_document
from .readability_gate import run_readability_gate
from .regression_gate import run_regression_gate

GATE_REGISTRY = {
    "convention_gate": run_convention_gate,
    "regression_gate": run_regression_gate,
    "compression_gate": run_compression_gate,
    "readability_gate": run_readability_gate,
}


def run_gates(
    gate_names: list[str],
    current_path: pathlib.Path,
    *,
    baseline_metrics: dict[str, Any] | None = None,
    before_path: pathlib.Path | None = None,
    stop_heading: str | None = None,
    exempt_empty: list[str] | None = None,
    allow_outline_edit: bool = False,
) -> dict[str, Any]:
    """按维度声明顺序执行全部确定性硬门禁并汇总。"""
    results: list[dict[str, Any]] = []
    cur_scan = scan_document(current_path, stop_heading)

    for gname in gate_names:
        if gname not in GATE_REGISTRY:
            raise ValueError(f"未知门禁名: {gname!r}，支持: {sorted(GATE_REGISTRY)}")
        if gname == "convention_gate":
            res = run_convention_gate(current_path, stop_heading=stop_heading, pre_scan=cur_scan)
        elif gname == "regression_gate":
            if baseline_metrics is None:
                res = {
                    "gate": "regression_gate",
                    "passed": True,
                    "summary": "无基线快照，跳过回归比对",
                    "alerts": [],
                    "data": {},
                }
            else:
                res = run_regression_gate(
                    baseline_metrics,
                    current_path,
                    stop_heading=stop_heading,
                    exempt_empty=exempt_empty,
                    allow_outline_edit=allow_outline_edit,
                    pre_scan=cur_scan,
                )
        elif gname == "compression_gate":
            if baseline_metrics is None:
                res = {
                    "gate": "compression_gate",
                    "passed": True,
                    "summary": "无基线快照，跳过防过删检查",
                    "alerts": [],
                    "data": {},
                }
            else:
                res = run_compression_gate(
                    baseline_metrics,
                    current_path,
                    stop_heading=stop_heading,
                    pre_scan=cur_scan,
                )
        elif gname == "readability_gate":
            res = run_readability_gate(
                current_path,
                before_path=before_path,
                stop_heading=stop_heading,
            )
        else:
            continue
        results.append(res)

    all_passed = all(r["passed"] for r in results)
    return {
        "all_passed": all_passed,
        "failed_gates": [r["gate"] for r in results if not r["passed"]],
        "results": results,
        "current_scan": cur_scan,
    }


__all__ = [
    "GATE_REGISTRY",
    "run_gates",
    "scan_document",
    "run_convention_gate",
    "run_regression_gate",
    "run_compression_gate",
    "run_readability_gate",
]
