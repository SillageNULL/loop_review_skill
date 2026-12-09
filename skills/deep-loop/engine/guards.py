# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — 防偷懒与防出错保障系统（engine/guards.py）

5 道统一硬卡口：
  1. 轮次与历史绝对脱敏（禁出现 round_N / 第X轮 / 回归 / 验收等字眼）
  2. 全新子 Agent 唯一性硬锁（跨轮禁止复用任何旧 conversationId）
  3. 原生 Transcript 验真（主从血缘 + 同级模型 + 深度思考 + 工具实证：读切片/读全局/写结果/真读图/真Python计算）
  4. 100% 单元覆盖 + 姿态合规（interrogative 禁空洞 PASS）+ 金丝雀探针命中硬校验
  5. 主 Agent 终裁质量与真实 Diff 反核验（ACCEPT 必有真实变动，KEEP/REJECT 禁暗改）
"""
from __future__ import annotations

import json
import pathlib
import re
from typing import Any

BANNED_LEAK_PATTERNS = (
    r"(?i)\bround[_\-\s]*\d+\b",
    r"(?i)\baudit[_\-\s]*r\d+\b",
    r"第\s*\d+\s*轮",
    r"上一轮|上轮修改|前序轮次|复审轮|最终轮|收敛轮|冲刺收敛|差\s*\d+\s*轮验收|验收轮",
    r"本轮重点复核|已于上轮修订|此前已修改",
)

BANNED_LAZY_EXACT = {
    "", "无", "ok", "pass", "通过", "无问题", "同上", "同前", "见前文", "见上",
    "其余通过", "其余无问题", "全部通过", "略", "略过", "...", "……", "均正常", "均无问题",
}

BANNED_LAZY_SUBSTRINGS = (
    "其余略", "其余通过", "其余无问题", "此处省略", "批量通过", "一并跳过",
)

BANNED_LAZY_PATTERNS = (
    r"(?<![\u4e00-\u9fff])同上(?![文述面方下])",
)

BANNED_SOFT_PASS_PATTERNS = (
    r"^(?:无问题|暂无问题|未发现(?:任何|明显|实质)?问题|整体(?:合理|良好|规范|清晰|合格)|无需修改|完全符合要求|建议保留原文)[。！!.\s]*$",
    r"^(?:本(?:小)?节|该(?:小)?节|本段|原文)(?:结构清晰|定位准确|表达规范|无明显问题|整体良好|无需修改)[，,、。！!.\s]*(?:无需修改|建议保持|可直接通过|无问题)?[。！!.\s]*$",
)

BANNED_LAZY_DECISION_REASON = {
    "", "无问题", "误报", "无需修改", "原文无误", "经检查无误", "经核实无问题", "驳回", "保留原文", "同意", "采纳",
}

BANNED_MODEL_ARGS = {"flash", "flash_lite", "lite", "mini", "nano", "haiku"}


def decode_logged_arg(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        s = val.strip()
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            try:
                dec = json.loads(s)
                if isinstance(dec, str):
                    return dec
            except Exception:
                return s[1:-1]
        return s
    return str(val)


def assert_no_round_leakage(text: str, label: str) -> None:
    for pat in BANNED_LEAK_PATTERNS:
        m = re.search(pat, text)
        if m:
            raise AssertionError(
                f"[双盲脱敏拦截] 在 {label} 中检测到轮次/历史泄密词 {m.group(0)!r}（严禁让评审者知晓当前轮次或验收进度）"
            )


def _is_lazy_text(text: str) -> bool:
    s = text.strip()
    if s.lower() in BANNED_LAZY_EXACT or len(s) < 8:
        return True
    if any(sub in s for sub in BANNED_LAZY_SUBSTRINGS):
        return True
    return any(re.search(pat, s) for pat in BANNED_LAZY_PATTERNS)


def _is_soft_pass(text: str) -> bool:
    s = text.strip()
    return any(re.match(pat, s) for pat in BANNED_SOFT_PASS_PATTERNS)


def parse_parent_transcript(
    brain_dir: pathlib.Path, parent_id: str, pkg_ids: set[str]
) -> tuple[set[str], dict[str, list[dict[str, str]]]]:
    """读取主 Agent 原生日志，提取模型集合及各匿名包派发参数（查防降级与防泄密）。"""
    logs_dir = brain_dir / parent_id / ".system_generated" / "logs"
    p_full = logs_dir / "transcript_full.jsonl"
    tpath = p_full if p_full.exists() else (logs_dir / "transcript.jsonl")
    if not tpath.exists():
        raise AssertionError(f"[Transcript验真失败] 未找到主 Agent 日志: {tpath}")

    parent_models: set[str] = set()
    invocations: dict[str, list[dict[str, str]]] = {}
    for ln in tpath.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not ln.strip():
            continue
        try:
            obj = json.loads(ln)
        except Exception:
            continue
        m = obj.get("model")
        if isinstance(m, str) and m.strip():
            parent_models.add(m.strip())
        for tc in obj.get("tool_calls") or []:
            if tc.get("name") != "invoke_subagent":
                continue
            args = tc.get("args") or {}
            prompt_s = decode_logged_arg(args.get("Prompt", ""))
            role_s = decode_logged_arg(args.get("Role", ""))
            model_s = decode_logged_arg(args.get("Model", ""))
            for pid in pkg_ids:
                if pid in prompt_s:
                    invocations.setdefault(pid, []).append({"Model": model_s, "Role": role_s, "Prompt": prompt_s})

    if not parent_models:
        raise AssertionError(f"[Transcript验真失败] 主 Agent 日志 {tpath} 未包含 model 字段")
    return parent_models, invocations


def verify_subagent_transcript(
    brain_dir: pathlib.Path,
    parent_id: str,
    parent_models: set[str],
    subagent_id: str,
    pkg_meta: dict[str, Any],
    target_filename: str,
    guards_cfg: dict[str, Any],
) -> dict[str, Any]:
    """核验单个子 Agent 原生日志：血缘、同模同思、真实工具实证（含图/公式按需校验）。"""
    pkg_id = pkg_meta["pkg_id"]
    tpath = brain_dir / subagent_id / ".system_generated" / "logs" / "transcript.jsonl"
    if not tpath.exists():
        raise AssertionError(f"[Transcript验真失败] 未找到子 Agent 原生日志: {tpath}")

    raw = tpath.read_text(encoding="utf-8", errors="ignore")
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    if len(lines) < 2 or pkg_id not in raw:
        raise AssertionError(f"[Transcript验真失败] 子 Agent {subagent_id} 日志无效或未出现任务包 {pkg_id}")

    has_parent = False
    sub_models: set[str] = set()
    thinking_steps = 0
    read_slice = False
    read_global = False
    wrote_result = False
    read_image = False
    ran_python = False

    for ln in lines:
        try:
            obj = json.loads(ln)
        except Exception:
            continue
        if f"sender={parent_id}" in str(obj.get("content", "")):
            has_parent = True
        m = obj.get("model")
        if isinstance(m, str) and m.strip():
            sub_models.add(m.strip())
        th = obj.get("thinking")
        if isinstance(th, str) and th.strip():
            thinking_steps += 1
        for tc in obj.get("tool_calls") or []:
            tname = str(tc.get("name", ""))
            astr = json.dumps(tc.get("args") or {}, ensure_ascii=False)
            alow = astr.lower()
            if tname in ("read_file", "run_command") and (pkg_id in astr or "slice.md" in astr):
                read_slice = True
            if tname in ("read_file", "run_command") and target_filename in astr:
                read_global = True
            if tname in ("write_file", "edit_file", "run_command") and ("result.json" in astr or pkg_id in astr):
                wrote_result = True
            if tname == "read_file" and re.search(r"\.(png|jpg|jpeg|webp|svg|pdf)", alow):
                read_image = True
            if tname == "run_command" and ("python" in alow or "py " in alow):
                ran_python = True

    if not has_parent:
        raise AssertionError(f"[血缘锁拦截] 子 Agent {subagent_id} 非主 Agent {parent_id} 派发")
    if guards_cfg.get("require_same_model", True):
        if not sub_models or not sub_models.issubset(parent_models):
            raise AssertionError(f"[同模守卫拦截] 子 Agent {subagent_id} 模型 {sorted(sub_models)} != 主 Agent {sorted(parent_models)}")
    if guards_cfg.get("require_thinking", True) and thinking_steps < 1:
        raise AssertionError(f"[同思守卫拦截] 子 Agent {subagent_id} 深度思考次数为 0")
    if not read_slice:
        raise AssertionError(f"[工具实证拦截] 子 Agent {subagent_id} 未真实读取 {pkg_id}/slice.md")
    if guards_cfg.get("require_global_read", False) and not read_global:
        raise AssertionError(f"[全局视野拦截] 子 Agent {subagent_id} 未读取完整论文 {target_filename}")
    if not wrote_result:
        raise AssertionError(f"[工具实证拦截] 子 Agent {subagent_id} 未真实写出 result.json")

    req_tools = set(guards_cfg.get("require_tool_evidence") or [])
    if "image_read_if_present" in req_tools and pkg_meta.get("has_image") and not read_image:
        raise AssertionError(f"[读图实证拦截] {pkg_id} 含配图，但子 Agent {subagent_id} 未调用 read_file 查看任何图片！")
    if "python_calc_if_math" in req_tools and pkg_meta.get("has_math") and not ran_python:
        raise AssertionError(f"[复算实证拦截] {pkg_id} 含公式/量化数值，但子 Agent {subagent_id} 未运行 Python 复算！")

    return {
        "subagent_id": subagent_id,
        "models": sorted(sub_models),
        "thinking_steps": thinking_steps,
        "read_slice": read_slice,
        "read_global": read_global,
        "wrote_result": wrote_result,
        "read_image": read_image,
        "ran_python": ran_python,
    }


def verify_round_subagents(
    packages_manifest: dict[str, Any],
    dim_cfg: dict[str, Any],
    dispatch_log: dict[str, Any],
    prior_subagent_ids: set[str],
    target_filename: str,
    *,
    brain_dir: pathlib.Path | None = None,
    skip_transcript_check: bool = False,
) -> dict[str, Any]:
    """
    执行单轮全部子 Agent 的防偷懒总核验，返回清洗合并后的 subagent_reviews（已剥离金丝雀）与守卫审计报告。
    """
    guards_cfg = dim_cfg["guards"]
    stance = dim_cfg["review_stance"]
    packages = packages_manifest["packages"]
    pkg_map = {p["pkg_id"]: p for p in packages}

    dispatches = dispatch_log.get("dispatches") or {}
    parent_id = str(dispatch_log.get("parent_conversation_id", "")).strip()

    # 1. 检查全量派发与全新 conversationId 唯一性（跨轮+本轮均不可重复！）
    used_this_round: set[str] = set()
    for pid in pkg_map:
        if pid not in dispatches or not str(dispatches[pid]).strip():
            raise AssertionError(f"[派发缺失] dispatch_log 缺少任务包 {pid} 的子 Agent conversationId")
        sid = str(dispatches[pid]).strip()
        if sid in used_this_round:
            raise AssertionError(f"[单轮复用拦截] 子 Agent {sid} 被重复分配给多个任务包")
        if guards_cfg.get("require_fresh_subagent", True) and sid in prior_subagent_ids:
            raise AssertionError(
                f"[跨轮复用拦截] 子 Agent {sid} 已在历史轮次使用过！每轮必须全新派发，严禁复用以防向验收靠拢！"
            )
        used_this_round.add(sid)

    # 2. 原生 Transcript 双向验真
    transcript_reports: dict[str, Any] = {}
    if not skip_transcript_check:
        if brain_dir is None:
            raise AssertionError("启用了 Transcript 验真但未提供 --brain-dir")
        parent_models, invocations = parse_parent_transcript(brain_dir, parent_id, set(pkg_map))
        for pid, pmeta in pkg_map.items():
            # 检查主 Agent 派发参数防降级与防泄密
            invs = invocations.get(pid, [])
            if not invs:
                raise AssertionError(f"[主从日志拦截] 主 Agent 日志未发现对匿名包 {pid} 的真实 invoke_subagent 调用")
            for inv in invs:
                m_arg = inv["Model"].strip().lower()
                if m_arg in BANNED_MODEL_ARGS:
                    raise AssertionError(f"[防降级拦截] 主 Agent 派发 {pid} 时指定了降级模型 Model={m_arg!r}")
                if guards_cfg.get("blind_sanitize", True):
                    assert_no_round_leakage(inv["Prompt"], f"主Agent派发Prompt({pid})")
                    assert_no_round_leakage(inv["Role"], f"主Agent派发Role({pid})")
            transcript_reports[pid] = verify_subagent_transcript(
                brain_dir, parent_id, parent_models, str(dispatches[pid]), pmeta, target_filename, guards_cfg
            )

    # 3. 100% 单元覆盖 + 姿态合规 + 金丝雀捕获硬校验
    merged_real_items: dict[str, dict[str, Any]] = {}
    canary_checked = 0
    canary_caught = 0
    issue_count = 0

    for pid, pmeta in pkg_map.items():
        res_path = pathlib.Path(pmeta["result_json"])
        if not res_path.exists():
            raise AssertionError(f"[结果缺失] 未找到 {res_path}")
        res_obj = json.loads(res_path.read_text(encoding="utf-8"))
        items = res_obj.get("items")
        if not isinstance(items, list):
            raise AssertionError(f"[格式错误] {res_path} 缺少 items 数组")

        by_uid: dict[str, dict[str, Any]] = {}
        for it in items:
            uid = str(it.get("unit_id", "")).strip()
            if not uid:
                raise AssertionError(f"[格式错误] {pid} 存在空 unit_id")
            if uid in by_uid:
                raise AssertionError(f"[重复单元] {pid} 重复提交 {uid}")
            by_uid[uid] = it

        expected_ids = set(pmeta["expected_unit_ids"])
        missing = sorted(expected_ids - set(by_uid))
        extra = sorted(set(by_uid) - expected_ids)
        if missing or extra:
            raise AssertionError(f"[覆盖率拦截] {pid} 单元不对齐：缺失={missing} 多余={extra}")

        # 金丝雀校验（先查后剥离，不污染正式结果）
        csec = pmeta.get("canary_secret")
        if csec:
            canary_checked += 1
            cid = csec["canary_unit_id"]
            cit = by_uid.pop(cid)
            verdict = str(cit.get("verdict", "")).upper()
            combined = f"{cit.get('opinion', '')} {cit.get('suggestion', '')} {cit.get('action', '')}"
            kw_hit = any(kw.lower() in combined.lower() for kw in csec["expected_keywords"])
            if verdict != "ISSUE" or not kw_hit:
                raise AssertionError(
                    f"[金丝雀抓包失败!] {pid} 子 Agent ({dispatches[pid]}) 漏过了隐蔽探针 {cid} ({csec['tag']})，"
                    f"verdict={verdict!r}，疑似闭眼放水！请废除该分片并全新派发重审。"
                )
            canary_caught += 1

        # 逐条核查真实单元质量与姿态合规
        for uid in pmeta["real_unit_ids"]:
            it = by_uid[uid]
            verdict = str(it.get("verdict", "")).strip().upper()
            opinion = str(it.get("opinion", "")).strip()
            suggestion = str(it.get("suggestion", "")).strip()
            severity = str(it.get("severity", "NONE")).strip().upper()
            action = str(it.get("action", "KEEP")).strip().upper()

            if verdict == "EXEMPT_EMPTY":
                merged_real_items[uid] = {
                    "unit_id": uid, "pkg_id": pid, "verdict": "EXEMPT_EMPTY",
                    "severity": "NONE", "action": "KEEP", "opinion": opinion or "豁免空节，保持空置", "suggestion": "",
                }
                continue

            if _is_lazy_text(opinion):
                raise AssertionError(f"[反偷懒拦截] {pid}/{uid} 评审意见过于敷衍或含禁用省略词: {opinion!r}")

            if stance == "interrogative":
                if verdict not in ("ISSUE", "DEFENDED"):
                    raise AssertionError(
                        f"[质询姿态拦截] {pid}/{uid} 处于 interrogative 姿态，禁止空洞 PASS，必须返回 ISSUE 或举证 DEFENDED，实际={verdict!r}"
                    )
                if _is_soft_pass(opinion):
                    raise AssertionError(f"[变相放水拦截] {pid}/{uid} 用空洞套话敷衍质询: {opinion!r}")
                if verdict == "DEFENDED" and len(opinion) < 20:
                    raise AssertionError(f"[答辩不足拦截] {pid}/{uid} 标 DEFENDED 时须正面举证反驳质询（>=20字）")
            else:
                if verdict not in ("ISSUE", "PASS"):
                    raise AssertionError(f"[中立姿态错误] {pid}/{uid} 非法 verdict={verdict!r}，应为 ISSUE 或 PASS")

            if verdict == "ISSUE":
                issue_count += 1
                if not suggestion and action not in ("DELETE",):
                    raise AssertionError(f"[建议缺失] {pid}/{uid} 标 ISSUE 但未给出具体修改 suggestion")

            merged_real_items[uid] = {
                "unit_id": uid,
                "pkg_id": pid,
                "verdict": verdict,
                "severity": severity,
                "action": action,
                "opinion": opinion,
                "suggestion": suggestion,
            }

    return {
        "passed": True,
        "subagent_ids_used": sorted(used_this_round),
        "verified_units": len(merged_real_items),
        "issue_count": issue_count,
        "canary_checked": canary_checked,
        "canary_caught": canary_caught,
        "transcript_checked": not skip_transcript_check,
        "transcript_reports": transcript_reports,
        "reviews_by_unit": merged_real_items,
    }


def verify_main_decisions_and_diff(
    before_units: list[dict[str, Any]],
    after_body_text: str,
    main_decisions: dict[str, dict[str, Any]],
    *,
    before_body_text: str,
) -> dict[str, Any]:
    """
    核验主 Agent 终裁单质量 + 真实 Diff 反核验：
      - 每个可审单元都必须有主 Agent 终裁（ACCEPT / REJECT / KEEP / EXEMPT_EMPTY）
      - 禁止空洞敷衍理由
      - 若存在 ACCEPT 条目，文档正文必须发生真实字节变动；若全部 KEEP/REJECT，文档正文必须与改前一致
      - 逐单元检查 ACCEPT 对应原文是否在改后正文中真实发生变化
    """
    reviewable = [u for u in before_units if u["reviewable"]]
    missing = [u["unit_id"] for u in reviewable if u["unit_id"] not in main_decisions]
    if missing:
        raise AssertionError(f"[终裁覆盖缺失] 主 Agent 终裁单缺少单元: {missing[:20]}")

    accepted_ids: list[str] = []
    rejected_ids: list[str] = []
    kept_ids: list[str] = []
    unit_map = {u["unit_id"]: u for u in reviewable}

    for uid in [u["unit_id"] for u in reviewable]:
        dec = main_decisions[uid]
        verdict = str(dec.get("decision", "")).strip().upper()
        reason = str(dec.get("reason", "")).strip()
        if verdict not in ("ACCEPT", "REJECT", "KEEP", "EXEMPT_EMPTY"):
            raise AssertionError(f"[终裁格式错误] {uid} 非法 decision={verdict!r}")
        if verdict != "EXEMPT_EMPTY" and (reason in BANNED_LAZY_DECISION_REASON or len(reason) < 8):
            raise AssertionError(f"[主控反偷懒拦截] {uid} 终裁理由过于空洞敷衍: {reason!r}")
        if verdict == "ACCEPT":
            accepted_ids.append(uid)
        elif verdict == "REJECT":
            rejected_ids.append(uid)
        elif verdict == "KEEP":
            kept_ids.append(uid)

    body_changed = before_body_text != after_body_text
    if accepted_ids and not body_changed:
        raise AssertionError(
            f"[真实Diff反核验失败] 主 Agent 宣称采纳修改 {len(accepted_ids)} 处（{accepted_ids[:5]}），但目标文件正文未发生任何真实字节变动！"
        )
    if not accepted_ids and body_changed:
        raise AssertionError(
            "[真实Diff反核验失败] 主 Agent 终裁 0 条 ACCEPT，但目标文件正文发生了未申报的暗中改动！"
        )

    # 抽检每个 ACCEPT 单元：其原非空文本若在改后仍原封不动完全存在（且未记录为尾部补充），触发精准校验
    unmodified_accepts: list[str] = []
    for uid in accepted_ids:
        orig_txt = unit_map[uid]["text"].strip()
        mod_note = str(main_decisions[uid].get("change_summary", "")).strip()
        if orig_txt and len(orig_txt) >= 15 and (orig_txt in after_body_text) and ("新增" not in mod_note and "补充" not in mod_note):
            unmodified_accepts.append(uid)
    if unmodified_accepts:
        raise AssertionError(
            f"[真实Diff反核验失败] 以下单元标记为 ACCEPT，但原文在修改后的文件中原封不动存在（疑似假落盘）: {unmodified_accepts[:10]}"
        )

    return {
        "passed": True,
        "accepted_count": len(accepted_ids),
        "rejected_count": len(rejected_ids),
        "kept_count": len(kept_ids),
        "accepted_ids": accepted_ids,
        "body_changed": body_changed,
    }
