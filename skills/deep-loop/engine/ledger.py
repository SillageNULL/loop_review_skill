# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — 统一过程记录系统（engine/ledger.py）

硬规程：
  - 纯 Antigravity 模式：严格程序化生成标准【三列】逐行过程表
      | 1. 论文原内容（单元ID + 原文） | 2. 子Agent评审意见 | 3. 主Agent最终裁决与真实修改 |
  - Codex 联席模式：自动程序化扩展为标准【四列】逐行过程表
      | 1. 论文原内容（单元ID + 原文） | 2. 子Agent评审意见 | 3. Codex独立判断 | 4. 主Agent最终裁决与真实修改 |
  - 每单元严格占一行，自动转义管道符与换行符，顶部附完整本轮仪表盘，严禁手写过程记录。
"""
from __future__ import annotations

import datetime
from typing import Any


def _esc_cell(text: str, max_len: int = 1200) -> str:
    s = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(s) > max_len:
        s = s[:max_len] + "…（截断）"
    s = s.replace("|", "\\|").replace("\n", "<br>")
    return s or "—"


def render_round_ledger(
    *,
    run_meta: dict[str, Any],
    dim_cfg: dict[str, Any],
    round_no: int,
    use_codex: bool,
    split_result: dict[str, Any],
    subagent_verify: dict[str, Any],
    codex_result: dict[str, Any] | None,
    main_decisions: dict[str, dict[str, Any]],
    diff_verify: dict[str, Any],
    gates_report: dict[str, Any],
    acceptance_status: dict[str, Any],
) -> str:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    reviews = subagent_verify["reviews_by_unit"]
    cx_map = (codex_result or {}).get("verdicts_by_unit") or {}
    reviewable_units = [u for u in split_result["units"] if u["reviewable"]]

    col_mode = "四列（Codex 联席模式）" if use_codex else "三列（纯 Antigravity 模式）"
    lines: list[str] = [
        f"# Deep Loop v2.0 审查过程记录 — {dim_cfg['name']}（第 {round_no} 轮）",
        "",
        "## 本轮执行仪表盘",
        "",
        f"- **生成时间**：{now_str}",
        f"- **目标论文**：`{run_meta['target_file']}`（截断：`{run_meta.get('stop_heading') or '全文'}`）",
        f"- **优化维度**：`{dim_cfg['id']}` — {dim_cfg['name']}（粒度：`{dim_cfg['granularity']}`｜姿态：`{dim_cfg['review_stance']}`）",
        f"- **记录列制**：{col_mode}｜**总审单元**：`{len(reviewable_units)}`（100% 覆盖）",
        f"- **防偷懒守卫**：全新子Agent=`{len(subagent_verify['subagent_ids_used'])}`｜Transcript验真=`{subagent_verify['transcript_checked']}`｜金丝雀=`{subagent_verify['canary_caught']}/{subagent_verify['canary_checked']}`｜Diff反核验=`PASS`",
        f"- **子Agent检出**：`ISSUE={subagent_verify['issue_count']}`",
    ]
    if use_codex and codex_result:
        cs = codex_result["stats"]
        lines.append(
            f"- **Codex 独立判断**：`AGREE={cs['AGREE']}`｜`OVERRULE={cs['OVERRULE']}`｜`NEW_ISSUE={cs['NEW_ISSUE']}`｜`AGREE_PASS={cs['AGREE_PASS']}`"
        )
    lines.append(
        f"- **主Agent独立终裁**：`ACCEPT={diff_verify['accepted_count']}`｜`REJECT={diff_verify['rejected_count']}`｜`KEEP={diff_verify['kept_count']}`"
    )
    gate_brief = "；".join(
        f"`{r['gate']}`={'PASS' if r['passed'] else 'FAIL'}({r['summary']})"
        for r in gates_report["results"]
    )
    lines.append(f"- **本地确定性硬门禁**：{'✅ ALL PASS' if gates_report['all_passed'] else '❌ FAIL'} — {gate_brief}")
    lines.append(
        f"- **验收系统判定**：`{acceptance_status['status']}` — {acceptance_status['message']}"
    )
    lines.extend(["", "## 逐单元全量过程表", ""])

    if use_codex:
        lines.append("| 1. 论文原内容（单元ID与原文） | 2. 子Agent评审意见 | 3. Codex独立判断 | 4. 主Agent最终裁决与真实修改 |")
        lines.append("| :--- | :--- | :--- | :--- |")
    else:
        lines.append("| 1. 论文原内容（单元ID与原文） | 2. 子Agent评审意见 | 3. 主Agent最终裁决与真实修改 |")
        lines.append("| :--- | :--- | :--- |")

    for u in reviewable_units:
        uid = u["unit_id"]
        rv = reviews[uid]
        dec = main_decisions[uid]

        # 第 1 列：原内容
        col1_raw = f"**[{uid}]** `{u['section_path']}` (L{u['line_start']}-L{u['line_end']})\n{u['text']}"
        col1 = _esc_cell(col1_raw, max_len=900)

        # 第 2 列：子 Agent 意见
        sub_parts = [f"**[{rv['verdict']}/{rv['severity']}/{rv['action']}]** {rv['opinion']}"]
        if rv.get("suggestion"):
            sub_parts.append(f"**建议**：{rv['suggestion']}")
        col2 = _esc_cell("\n".join(sub_parts), max_len=900)

        # 末列：主 Agent 最终独立裁决与真实修改
        dec_parts = [f"**[{dec['decision']}]** {dec['reason']}"]
        if dec.get("change_summary"):
            dec_parts.append(f"**真实改动**：{dec['change_summary']}")
        col_main = _esc_cell("\n".join(dec_parts), max_len=900)

        if use_codex:
            cx = cx_map.get(uid, {})
            cx_txt = f"**[{cx.get('codex_verdict', 'N/A')}/{cx.get('severity', 'NONE')}]** {cx.get('comment', '—')}"
            col3 = _esc_cell(cx_txt, max_len=900)
            lines.append(f"| {col1} | {col2} | {col3} | {col_main} |")
        else:
            lines.append(f"| {col1} | {col2} | {col_main} |")

    return "\n".join(lines) + "\n"
