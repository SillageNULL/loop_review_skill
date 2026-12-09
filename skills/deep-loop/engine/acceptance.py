# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — 验收轮次管理系统（engine/acceptance.py）

统一管控：
  - 单维度或多维度串联任务队列（Plan Queue）
  - 两种标准验收策略（对所有维度一视同仁）：
      * fixed(N): 固定执行 N 轮，且末轮本地硬门禁全绿即验收通过
      * clean_streak(K, max_rounds=M): 连续 K 轮同时满足“有效修改==0 且守卫/门禁全绿”即验收通过；
        达到 max_rounds 熔断上限则停止并标明未收敛
  - 全局持久化所有历史已用子 Agent conversationId，确保跨轮绝不复用
"""
from __future__ import annotations

import datetime
import json
import pathlib
from typing import Any


def parse_acceptance_spec(spec: str, max_rounds: int = 6) -> dict[str, Any]:
    """
    解析简明验收字符串：
      - "fixed:2" / "fixed=2" / "2" -> 固定执行 2 轮
      - "clean:1" / "clean_streak:2" -> 连续 1/2 轮 0 检出达标结束（熔断 max_rounds）
    """
    s = spec.strip().lower()
    if s.isdigit():
        n = int(s)
        if n < 1:
            raise ValueError("定次轮数须 >= 1")
        return {"mode": "fixed", "target": n, "max_rounds": n}
    if ":" in s or "=" in s:
        sep = ":" if ":" in s else "="
        mode_raw, val_raw = s.split(sep, 1)
        val = int(val_raw.strip())
        if val < 1:
            raise ValueError("验收目标值须 >= 1")
        if mode_raw in ("fixed", "rounds", "n"):
            return {"mode": "fixed", "target": val, "max_rounds": val}
        if mode_raw in ("clean", "clean_streak", "zero"):
            return {"mode": "clean_streak", "target": val, "max_rounds": max(max_rounds, val)}
    raise ValueError(f"无法解析验收规则 {spec!r}，示例: 'fixed:2' 或 'clean:1'")


def create_run_state(
    *,
    run_id: str,
    target_file: pathlib.Path,
    work_dir: pathlib.Path,
    stop_heading: str | None,
    exempt_empty: list[str],
    global_ref_paths: list[str],
    plan_items: list[dict[str, Any]],
    allow_outline_edit: bool = False,
) -> dict[str, Any]:
    """创建初始 run_state 对象。"""
    tasks = []
    for idx, item in enumerate(plan_items, 1):
        tasks.append(
            {
                "task_index": idx,
                "dimension_id": item["dimension_id"],
                "use_codex": bool(item.get("use_codex", False)),
                "acceptance": item["acceptance"],
                "status": "PENDING" if idx > 1 else "ACTIVE",
                "rounds_completed": 0,
                "clean_streak": 0,
                "history": [],
            }
        )
    return {
        "schema_version": "deep-loop-v2",
        "run_id": run_id,
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "target_file": str(target_file.resolve()),
        "work_dir": str(work_dir.resolve()),
        "stop_heading": stop_heading,
        "exempt_empty": exempt_empty,
        "global_ref_paths": global_ref_paths,
        "allow_outline_edit": bool(allow_outline_edit),
        "used_subagent_ids": [],
        "current_task_index": 1,
        "overall_status": "RUNNING",
        "tasks": tasks,
    }


def get_active_task(state: dict[str, Any]) -> dict[str, Any] | None:
    idx = state.get("current_task_index", 1)
    for t in state["tasks"]:
        if t["task_index"] == idx:
            return t
    return None


def evaluate_round_and_advance(
    state: dict[str, Any],
    *,
    round_no: int,
    accepted_edits: int,
    gates_passed: bool,
    subagent_ids_used: list[str],
    ledger_path: pathlib.Path,
) -> dict[str, Any]:
    """记录本轮执行结果并按验收策略判定当前维度是否验收通过、熔断或进入下一轮/下一维度。"""
    task = get_active_task(state)
    if task is None:
        raise RuntimeError("当前没有处于活动状态的维度任务")

    # 记录历史已用子 Agent ID（全局去重，跨轮跨维度均不可复用）
    used = set(state.get("used_subagent_ids", []))
    used.update(subagent_ids_used)
    state["used_subagent_ids"] = sorted(used)

    task["rounds_completed"] = round_no
    is_clean = (accepted_edits == 0) and gates_passed
    task["clean_streak"] = (task["clean_streak"] + 1) if is_clean else 0

    acc = task["acceptance"]
    mode = acc["mode"]
    target = int(acc["target"])
    max_r = int(acc["max_rounds"])

    if mode == "fixed":
        if round_no >= target:
            if gates_passed:
                status = "ACCEPTED"
                msg = f"已完成指定 {target} 轮执行且本地硬门禁全绿，验收通过。"
            else:
                status = "GATE_FAILED_RETRY"
                msg = f"已达指定 {target} 轮但存在本地硬门禁红灯，须修平门禁后复验。"
        else:
            status = "CONTINUE"
            msg = f"定次进度 {round_no}/{target} 轮（本轮采纳修改 {accepted_edits} 处），进入下一轮。"
    else:  # clean_streak
        if task["clean_streak"] >= target:
            status = "ACCEPTED"
            msg = f"已达成连续 {task['clean_streak']}/{target} 轮零有效修改且门禁全绿，验收通过。"
        elif round_no >= max_r:
            status = "MAX_ROUNDS_STOPPED"
            msg = f"已达熔断上限 {max_r} 轮（当前连续达标 {task['clean_streak']}/{target}），安全终止。"
        else:
            status = "CONTINUE"
            msg = (
                f"连续零检出进度 {task['clean_streak']}/{target}（本轮采纳修改 {accepted_edits} 处，"
                f"轮次 {round_no}/{max_r}），进入下一轮。"
            )

    task["history"].append(
        {
            "round": round_no,
            "accepted_edits": accepted_edits,
            "gates_passed": gates_passed,
            "clean_streak_after": task["clean_streak"],
            "status": status,
            "ledger_path": str(ledger_path),
        }
    )

    next_task_dim = None
    if status in ("ACCEPTED", "MAX_ROUNDS_STOPPED"):
        task["status"] = status
        # 推进任务队列至下一个 PENDING 维度
        next_idx = task["task_index"] + 1
        next_t = next((t for t in state["tasks"] if t["task_index"] == next_idx), None)
        if next_t is not None:
            state["current_task_index"] = next_idx
            next_t["status"] = "ACTIVE"
            next_task_dim = next_t["dimension_id"]
        else:
            all_acc = all(t["status"] == "ACCEPTED" for t in state["tasks"])
            state["overall_status"] = "COMPLETED_ACCEPTED" if all_acc else "COMPLETED_WITH_LIMIT_STOP"

    return {
        "status": status,
        "message": msg,
        "rounds_completed": round_no,
        "clean_streak": task["clean_streak"],
        "next_dimension": next_task_dim,
        "overall_status": state["overall_status"],
    }


def save_state(state: dict[str, Any], state_path: pathlib.Path) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def load_state(state_path: pathlib.Path) -> dict[str, Any]:
    return json.loads(state_path.read_text(encoding="utf-8"))
