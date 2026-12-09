# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — Codex 联席适配系统（engine/codex_bridge.py）

严格落实：
  1. 三层流向：子 Agent 评审 -> Codex 独立判断 -> 主 Agent 独立终裁；
  2. 按章聚合零拷贝直读：每章生成 1 份盲化请求包（含原文章节切片路径 + 子 Agent 逐单元意见，不粘正文进 MCP 文本，不碎尸）；
  3. 每轮使用全新匿名 task_id，且请求包经过双盲脱敏检查，杜绝 Codex 跨轮复用旧线程产生收敛锚定；
  4. 将 Codex 返回的逐条判断（AGREE / OVERRULE / NEW_ISSUE / PASS）精准回填到每个 unit_id，供主 Agent 终裁与四列过程表消费。
"""
from __future__ import annotations

import json
import pathlib
import re
import secrets
from typing import Any

from .guards import assert_no_round_leakage


def _safe_slug(name: str, fallback: str) -> str:
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", name).strip("_")
    return s[:28] or fallback


def pack_codex_requests(
    split_result: dict[str, Any],
    subagent_verify: dict[str, Any],
    dim_cfg: dict[str, Any],
    out_dir: pathlib.Path,
    *,
    interrogation_questions: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """
    按章聚合生成零拷贝脱敏请求文件与 codex_review_batch 并发载荷清单（最多每章 1 项）。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    reviews = subagent_verify["reviews_by_unit"]
    units = split_result["units"]

    # 按章分组（同时保留整章完整原文与该章可审单元）
    by_chapter: dict[str, list[dict[str, Any]]] = {}
    for u in units:
        by_chapter.setdefault(u["chapter"], []).append(u)

    batch_items: list[dict[str, Any]] = []
    chapter_packs: list[dict[str, Any]] = []

    for idx, (ch_name, ch_units) in enumerate(by_chapter.items(), 1):
        rev_units = [u for u in ch_units if u["reviewable"] and u["unit_id"] in reviews]
        if not rev_units:
            continue

        # 全新匿名 task_id（绝不含 round 字样，防止跨轮线程复用与锚定！）
        anon_task_id = f"dl_cx_{secrets.token_hex(4)}"
        slug = _safe_slug(ch_name, f"ch{idx}")
        ch_dir = out_dir / f"pack_{idx:02d}_{slug}"
        ch_dir.mkdir(parents=True, exist_ok=True)

        # 1. 写出该章纯净原文副本（供 Codex 零拷贝 target_paths 直读）
        ch_orig_path = ch_dir / "chapter_text.md"
        ch_orig_path.write_text("".join(u["raw"] for u in ch_units), encoding="utf-8")

        # 2. 写出子 Agent 逐单元评审汇总文件（供 Codex 零拷贝 context_paths 直读）
        findings_lines = [
            f"# 子 Agent 独立评审清单 — {ch_name}",
            "",
            f"- **审查维度**：{dim_cfg['name']}（`{dim_cfg['id']}`，姿态 `{dim_cfg['review_stance']}`）",
            f"- **涵盖单元数**：{len(rev_units)}",
            "",
            "## 你的独立裁决职责（Comment-Only Reviewer）",
            "1. 你不代表任何既有结论，请对照 `chapter_text.md` 原文，独立判断下方子 Agent 对每个单元的评审是否成立：",
            "   - 子 Agent 提的 `ISSUE` 是真问题（`AGREE`）还是误报/吹毛求疵（`OVERRULE`）？",
            "   - 子 Agent 放行（`PASS` / `DEFENDED`）的单元中，是否存在被子 Agent 遗漏的 P0/P1 硬伤（`NEW_ISSUE`）？",
            "2. 请按如下 JSON 键结构逐条标注（只需列出存在争议、认可的 ISSUE、推翻的误报以及你新补漏的单元；其余无异议单元可一并标 `AGREE_PASS`）：",
            "   `{\"unit_id\": \"U0001\", \"codex_verdict\": \"AGREE | OVERRULE | NEW_ISSUE | AGREE_PASS\", \"severity\": \"P0|P1|P2|NONE\", \"comment\": \"独立判断理由与依据\"}`",
            "",
        ]
        if dim_cfg["review_stance"] == "interrogative":
            qs = list((interrogation_questions or {}).get(ch_name, [])) + list((interrogation_questions or {}).get("*", []))
            if not qs:
                qs = list(dim_cfg.get("interrogation_seeds", []))
            if qs:
                findings_lines.extend(["## 本维度专项质询关注点", ""])
                for qi, q in enumerate(dict.fromkeys(qs), 1):
                    findings_lines.append(f"{qi}. {q}")
                findings_lines.append("")

        findings_lines.extend(["## 逐单元子 Agent 评审记录", ""])
        for u in rev_units:
            rv = reviews[u["unit_id"]]
            findings_lines.extend(
                [
                    f"### [{u['unit_id']}] {u['section_path']}（L{u['line_start']}-L{u['line_end']}）",
                    f"- **子Agent判定**：`{rv['verdict']}` | 级别：`{rv['severity']}` | 动作：`{rv['action']}`",
                    f"- **子Agent意见**：{rv['opinion']}",
                ]
            )
            if rv.get("suggestion"):
                findings_lines.append(f"- **子Agent建议**：{rv['suggestion']}")
            findings_lines.append("")

        findings_md = "\n".join(findings_lines)
        if dim_cfg["guards"].get("blind_sanitize", True):
            assert_no_round_leakage(findings_md, f"codex_findings({ch_name})")

        findings_path = ch_dir / "subagent_findings.md"
        findings_path.write_text(findings_md, encoding="utf-8")

        # 3. 构造 codex_review_batch 标准项（严格走 target_paths + context_paths 零拷贝！）
        batch_items.append(
            {
                "task_id": anon_task_id,
                "profile": "deep" if dim_cfg["id"] in ("fact", "content", "figure") else "standard",
                "adversarial": dim_cfg["review_stance"] == "interrogative",
                "target_paths": [str(ch_orig_path)],
                "context_paths": [str(findings_path)],
                "focus": (
                    f"独立裁决《{ch_name}》在【{dim_cfg['name']}】维度的子 Agent 评审清单："
                    f"逐条判别 AGREE/OVERRULE 并补漏子 Agent 遗漏的 P0/P1 硬伤，按 unit_id 标注。"
                ),
            }
        )
        chapter_packs.append(
            {
                "chapter": ch_name,
                "task_id": anon_task_id,
                "unit_ids": [u["unit_id"] for u in rev_units],
                "chapter_text_path": str(ch_orig_path),
                "subagent_findings_path": str(findings_path),
            }
        )

    manifest = {
        "dimension_id": dim_cfg["id"],
        "chapter_pack_count": len(chapter_packs),
        "chapter_packs": chapter_packs,
        "codex_review_batch_items": batch_items,
    }
    (out_dir / "codex_batch_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def ingest_codex_verdicts(
    codex_manifest: dict[str, Any],
    subagent_verify: dict[str, Any],
    raw_verdicts: dict[str, Any],
) -> dict[str, Any]:
    """
    解析并校验 Codex 联席裁决，补全所有 unit_id 映射（支持显式逐条 + 章节级默认无异议回填）。

    raw_verdicts 接受两种清晰格式：
      {
        "verdicts": {
          "U0001": {"codex_verdict": "AGREE|OVERRULE|NEW_ISSUE|AGREE_PASS", "severity": "...", "comment": "..."},
          ...
        },
        "chapter_defaults": {
          "第1章 绪论": "已复核本章全部其余单元，未见遗漏 P0/P1 硬伤，同意子 Agent 放行结论。"
        }
      }
    """
    explicit = raw_verdicts.get("verdicts") or {}
    ch_defaults = raw_verdicts.get("chapter_defaults") or {}
    reviews = subagent_verify["reviews_by_unit"]
    valid_v = {"AGREE", "OVERRULE", "NEW_ISSUE", "AGREE_PASS"}

    by_unit: dict[str, dict[str, Any]] = {}
    stats = {"AGREE": 0, "OVERRULE": 0, "NEW_ISSUE": 0, "AGREE_PASS": 0}

    for pack in codex_manifest["chapter_packs"]:
        ch_name = pack["chapter"]
        default_msg = str(ch_defaults.get(ch_name, "")).strip()
        for uid in pack["unit_ids"]:
            rv = reviews[uid]
            if uid in explicit:
                ev = explicit[uid]
                cv = str(ev.get("codex_verdict", "")).strip().upper()
                if cv not in valid_v:
                    raise AssertionError(f"[Codex裁决非法] {uid} codex_verdict={cv!r}，可选 {sorted(valid_v)}")
                comment = str(ev.get("comment", "")).strip()
                if len(comment) < 4:
                    raise AssertionError(f"[Codex裁决过短] {uid} comment 不能为空或过短")
                sev = str(ev.get("severity", "NONE")).strip().upper()
            else:
                # 凡子 Agent 提了 ISSUE 的单元，Codex 必须显式给出 AGREE 或 OVERRULE，禁止省略！
                if rv["verdict"] == "ISSUE":
                    raise AssertionError(
                        f"[Codex裁决缺失] 子 Agent 在 {uid} 提出了 ISSUE，Codex 必须显式裁决 AGREE 或 OVERRULE！"
                    )
                if not default_msg:
                    raise AssertionError(
                        f"[Codex裁决缺失] 单元 {uid} 未在 verdicts 中显式列出，且 chapter_defaults 缺少《{ch_name}》的整章核复说明！"
                    )
                cv = "AGREE_PASS"
                sev = "NONE"
                comment = default_msg

            stats[cv] += 1
            by_unit[uid] = {
                "unit_id": uid,
                "chapter": ch_name,
                "codex_verdict": cv,
                "severity": sev,
                "comment": comment,
            }

    return {
        "passed": True,
        "total_units": len(by_unit),
        "stats": stats,
        "verdicts_by_unit": by_unit,
    }
