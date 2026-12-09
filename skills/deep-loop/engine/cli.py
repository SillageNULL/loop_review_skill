# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — 唯一统一命令行入口（engine/cli.py）

子命令一览（极简正交，零记忆负担）：
  1. dim       — 审查维度管理（list / show / validate / add / remove）
  2. gate      — 独立秒级运行本地确定性硬门禁（convention / regression / compression / readability / all）
  3. init      — 初始化单维度或多维度串联优化任务（生成基线快照与 run_state.json）
  4. prepare   — 开始新一轮：无损拆分 + 盲化脱敏打包 +（可选）质询注入 +（可选）金丝雀注入
  5. verify-sub— 验真本轮全部子 Agent：全新ID唯一性 + Transcript同模/工具验真 + 100%覆盖 + 姿态 + 金丝雀
  6. pack-codex— [Codex 模式] 按章聚合零拷贝盲打包并输出 codex_batch_manifest.json
  7. apply-codex— [Codex 模式] 校验并入库 Codex 独立判断结果（映射至逐行 unit_id）
  8. finalize  — 主 Agent 终裁落盘后：真实 Diff 反核验 + 本地门禁 + 渲染三/四列过程表 + 验收器推进
  9. status    — 查看当前任务队列、验收进度与历史过程表路径
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import shutil
import sys
from typing import Any

# 允许直接 `python engine/cli.py ...` 运行
ENGINE_DIR = pathlib.Path(__file__).resolve().parent
SKILL_ROOT = ENGINE_DIR.parent
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from engine.acceptance import (  # noqa: E402
    create_run_state,
    evaluate_round_and_advance,
    get_active_task,
    load_state,
    parse_acceptance_spec,
    save_state,
)
from engine.codex_bridge import ingest_codex_verdicts, pack_codex_requests  # noqa: E402
from engine.gates import run_gates, scan_document  # noqa: E402
from engine.gates.convention_gate import slice_before_stop_heading  # noqa: E402
from engine.guards import verify_main_decisions_and_diff, verify_round_subagents  # noqa: E402
from engine.ledger import render_round_ledger  # noqa: E402
from engine.registry import (  # noqa: E402
    DIMENSIONS_DIR,
    load_all_dimensions,
    remove_dimension,
    resolve_dimension,
    upsert_dimension,
    validate_dimension_obj,
)
from engine.splitter import build_blind_packages, split_document  # noqa: E402


def _round_dir(work_dir: pathlib.Path, task: dict[str, Any], round_no: int) -> pathlib.Path:
    return work_dir / f"t{task['task_index']:02d}_{task['dimension_id']}" / f"r{round_no:02d}"


def cmd_dim(args: argparse.Namespace) -> int:
    dims_dir = pathlib.Path(args.dims_dir) if args.dims_dir else DIMENSIONS_DIR
    if args.action == "list":
        dims = load_all_dimensions(dims_dir)
        print(f"=== Deep Loop v2.0 审查维度注册表（共 {len(dims)} 个） ===")
        print(f"{'ID':14s} {'名称':18s} {'粒度':10s} {'姿态':14s} {'金丝雀':8s} {'门禁'}")
        for d in dims.values():
            cn = "ON" if d["guards"]["canary"]["enabled"] else "OFF"
            print(
                f"{d['id']:14s} {d['name']:18s} {d['granularity']:10s} "
                f"{d['review_stance']:14s} {cn:8s} {','.join(d['gates'])}"
            )
        return 0

    if args.action == "show":
        d = resolve_dimension(args.name, dims_dir)
        clean = {k: v for k, v in d.items() if not k.startswith("_")}
        print(json.dumps(clean, ensure_ascii=False, indent=2))
        return 0

    if args.action == "validate":
        dims = load_all_dimensions(dims_dir)
        print(f"[DIM_VALIDATE:PASS] 全部 {len(dims)} 个维度配置与 Prompt 校验通过。")
        return 0

    if args.action == "add":
        cfg_obj = json.loads(pathlib.Path(args.config).read_text(encoding="utf-8"))
        prompt_txt = pathlib.Path(args.prompt).read_text(encoding="utf-8") if args.prompt else None
        out = upsert_dimension(cfg_obj, prompt_txt, dims_dir)
        print(f"[DIM_UPSERT:OK] 已写入维度配置: {out}")
        return 0

    if args.action == "remove":
        ok = remove_dimension(args.name, dims_dir, remove_prompt=args.remove_prompt)
        print(f"[DIM_REMOVE:{'OK' if ok else 'NOT_FOUND'}] {args.name}")
        return 0 if ok else 1

    return 1


def cmd_gate(args: argparse.Namespace) -> int:
    target = pathlib.Path(args.target)
    baseline = json.loads(pathlib.Path(args.baseline).read_text(encoding="utf-8")) if args.baseline else None
    before = pathlib.Path(args.before) if args.before else None
    if args.gates == ["all"]:
        gate_list = ["convention_gate", "regression_gate", "compression_gate", "readability_gate"]
    else:
        mapping = {
            "convention": "convention_gate",
            "regression": "regression_gate",
            "compression": "compression_gate",
            "readability": "readability_gate",
        }
        gate_list = [mapping.get(g, g) for g in args.gates]

    report = run_gates(
        gate_list,
        target,
        baseline_metrics=baseline,
        before_path=before,
        stop_heading=args.stop_heading,
        exempt_empty=args.exempt_empty,
        allow_outline_edit=args.allow_outline_edit,
    )
    if args.out:
        out_p = pathlib.Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        save_obj = {k: v for k, v in report.items() if k != "current_scan"}
        out_p.write_text(json.dumps(save_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    for r in report["results"]:
        tag = "PASS" if r["passed"] else "FAIL"
        print(f"[{r['gate'].upper()}:{tag}] {r['summary']}")
        for a in r["alerts"][:10]:
            print(f"  - [{a.get('severity', 'WARN')}] {a.get('code', '')}: {a.get('message', '')}")
    return 0 if report["all_passed"] else 2


def cmd_init(args: argparse.Namespace) -> int:
    dims_dir = pathlib.Path(args.dims_dir) if args.dims_dir else DIMENSIONS_DIR
    target = pathlib.Path(args.target)
    if not target.exists():
        print(f"[ERROR] 目标文件不存在: {target}", file=sys.stderr)
        return 1
    work_dir = pathlib.Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    # 解析一个或多个维度点单（格式: "fact" 或 "fact:clean:1" 或 "logic:fixed:2:codex"）
    plan_items: list[dict[str, Any]] = []
    default_acc = parse_acceptance_spec(args.acceptance, max_rounds=args.max_rounds)
    for raw_spec in args.dimensions:
        parts = [p.strip() for p in raw_spec.split(":") if p.strip()]
        dim = resolve_dimension(parts[0], dims_dir)
        use_cx = args.codex
        acc = dict(default_acc)
        rest = parts[1:]
        if rest and rest[-1].lower() in ("codex", "cx"):
            use_cx = True
            rest = rest[:-1]
        if len(rest) == 1:
            acc = parse_acceptance_spec(rest[0], max_rounds=args.max_rounds)
        elif len(rest) >= 2:
            acc = parse_acceptance_spec(f"{rest[0]}:{rest[1]}", max_rounds=args.max_rounds)
        plan_items.append({"dimension_id": dim["id"], "use_codex": use_cx, "acceptance": acc})

    # 固化初始基线快照
    baseline = scan_document(target, args.stop_heading)
    (work_dir / "baseline_metrics.json").write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    shutil.copy2(target, work_dir / "initial_snapshot.md")

    run_id = args.run_id or datetime.datetime.now().strftime("dl_%Y%m%d_%H%M%S")
    state = create_run_state(
        run_id=run_id,
        target_file=target,
        work_dir=work_dir,
        stop_heading=args.stop_heading,
        exempt_empty=args.exempt_empty or [],
        global_ref_paths=args.ref_paths or [],
        plan_items=plan_items,
        allow_outline_edit=bool(args.allow_outline_edit),
    )
    save_state(state, work_dir / "run_state.json")

    plan_str = " -> ".join(
        f"{p['dimension_id']}({p['acceptance']['mode']}:{p['acceptance']['target']}{'+codex' if p['use_codex'] else ''})"
        for p in plan_items
    )
    print(
        f"[INIT:OK] run_id={run_id} cjk={baseline['totals']['cjk']} "
        f"sections={len(baseline['sections'])} plan=[{plan_str}] work_dir={work_dir}"
    )
    return 0


def cmd_prepare(args: argparse.Namespace) -> int:
    dims_dir = pathlib.Path(args.dims_dir) if args.dims_dir else DIMENSIONS_DIR
    work_dir = pathlib.Path(args.work_dir)
    state = load_state(work_dir / "run_state.json")
    task = get_active_task(state)
    if task is None or state["overall_status"] != "RUNNING":
        print(f"[INFO] 无待执行任务（overall_status={state['overall_status']}）")
        return 0

    dim = resolve_dimension(task["dimension_id"], dims_dir)
    round_no = task["rounds_completed"] + 1
    rdir = _round_dir(work_dir, task, round_no)
    rdir.mkdir(parents=True, exist_ok=True)

    target = pathlib.Path(state["target_file"])
    shutil.copy2(target, rdir / "before.md")

    # 若是新维度的第 1 轮，同步刷新该维度基线快照
    dim_base_path = rdir.parent / "dim_baseline.json"
    if not dim_base_path.exists():
        dim_base = scan_document(target, state.get("stop_heading"))
        dim_base_path.write_text(json.dumps(dim_base, ensure_ascii=False, indent=2), encoding="utf-8")

    # 读取可选主控定制质询问题 JSON
    questions = None
    if args.questions:
        questions = json.loads(pathlib.Path(args.questions).read_text(encoding="utf-8"))

    split_res = split_document(
        target,
        dim["granularity"],
        stop_heading=state.get("stop_heading"),
        exempt_empty=state.get("exempt_empty"),
    )
    (rdir / "split.json").write_text(json.dumps(split_res, ensure_ascii=False, indent=2), encoding="utf-8")

    # 盲包放独立匿名池，路径不带 round_N 以确保脱敏
    anon_pool = work_dir / "blind_inbox"
    pkg_manifest = build_blind_packages(
        split_res,
        dim,
        anon_pool,
        interrogation_questions=questions,
        global_ref_paths=state.get("global_ref_paths"),
        seed=args.seed,
    )
    (rdir / "packages_manifest.json").write_text(
        json.dumps(pkg_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"[PREPARE:OK] task={task['task_index']}({dim['id']}) round={round_no} "
        f"granularity={dim['granularity']} stance={dim['review_stance']} "
        f"units={split_res['reviewable_count']} packages={pkg_manifest['package_count']} "
        f"manifest={rdir / 'packages_manifest.json'}"
    )
    return 0


def cmd_verify_sub(args: argparse.Namespace) -> int:
    dims_dir = pathlib.Path(args.dims_dir) if args.dims_dir else DIMENSIONS_DIR
    work_dir = pathlib.Path(args.work_dir)
    state = load_state(work_dir / "run_state.json")
    task = get_active_task(state)
    assert task is not None
    dim = resolve_dimension(task["dimension_id"], dims_dir)
    round_no = args.round if args.round else (task["rounds_completed"] + 1)
    rdir = _round_dir(work_dir, task, round_no)

    pkg_manifest = json.loads((rdir / "packages_manifest.json").read_text(encoding="utf-8"))
    dispatch_log = json.loads(pathlib.Path(args.dispatch_log).read_text(encoding="utf-8"))
    brain_dir = pathlib.Path(args.brain_dir) if args.brain_dir else None

    verify_res = verify_round_subagents(
        pkg_manifest,
        dim,
        dispatch_log,
        set(state.get("used_subagent_ids", [])),
        pathlib.Path(state["target_file"]).name,
        brain_dir=brain_dir,
        skip_transcript_check=args.skip_transcript_check,
    )
    (rdir / "subagent_verified.json").write_text(
        json.dumps(verify_res, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"[VERIFY_SUB:PASS] task={dim['id']} round={round_no} units={verify_res['verified_units']} "
        f"issues={verify_res['issue_count']} canary={verify_res['canary_caught']}/{verify_res['canary_checked']} "
        f"transcript={verify_res['transcript_checked']}"
    )
    return 0


def cmd_pack_codex(args: argparse.Namespace) -> int:
    dims_dir = pathlib.Path(args.dims_dir) if args.dims_dir else DIMENSIONS_DIR
    work_dir = pathlib.Path(args.work_dir)
    state = load_state(work_dir / "run_state.json")
    task = get_active_task(state)
    assert task is not None
    dim = resolve_dimension(task["dimension_id"], dims_dir)
    round_no = args.round if args.round else (task["rounds_completed"] + 1)
    rdir = _round_dir(work_dir, task, round_no)

    split_res = json.loads((rdir / "split.json").read_text(encoding="utf-8"))
    sub_ver = json.loads((rdir / "subagent_verified.json").read_text(encoding="utf-8"))
    questions = json.loads(pathlib.Path(args.questions).read_text(encoding="utf-8")) if args.questions else None

    cx_dir = work_dir / "codex_inbox" / f"cx_{task['task_index']:02d}_{round_no:02d}"
    manifest = pack_codex_requests(split_res, sub_ver, dim, cx_dir, interrogation_questions=questions)
    (rdir / "codex_batch_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"[PACK_CODEX:OK] chapters={manifest['chapter_pack_count']} "
        f"manifest={rdir / 'codex_batch_manifest.json'}"
    )
    return 0


def cmd_apply_codex(args: argparse.Namespace) -> int:
    work_dir = pathlib.Path(args.work_dir)
    state = load_state(work_dir / "run_state.json")
    task = get_active_task(state)
    assert task is not None
    round_no = args.round if args.round else (task["rounds_completed"] + 1)
    rdir = _round_dir(work_dir, task, round_no)

    cx_manifest = json.loads((rdir / "codex_batch_manifest.json").read_text(encoding="utf-8"))
    sub_ver = json.loads((rdir / "subagent_verified.json").read_text(encoding="utf-8"))
    raw_verdicts = json.loads(pathlib.Path(args.verdicts).read_text(encoding="utf-8"))

    ingested = ingest_codex_verdicts(cx_manifest, sub_ver, raw_verdicts)
    (rdir / "codex_ingested.json").write_text(
        json.dumps(ingested, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    s = ingested["stats"]
    print(
        f"[APPLY_CODEX:PASS] units={ingested['total_units']} "
        f"AGREE={s['AGREE']} OVERRULE={s['OVERRULE']} NEW_ISSUE={s['NEW_ISSUE']} AGREE_PASS={s['AGREE_PASS']}"
    )
    return 0


def cmd_finalize(args: argparse.Namespace) -> int:
    dims_dir = pathlib.Path(args.dims_dir) if args.dims_dir else DIMENSIONS_DIR
    work_dir = pathlib.Path(args.work_dir)
    state = load_state(work_dir / "run_state.json")
    task = get_active_task(state)
    assert task is not None
    dim = resolve_dimension(task["dimension_id"], dims_dir)
    round_no = args.round if args.round else (task["rounds_completed"] + 1)
    rdir = _round_dir(work_dir, task, round_no)

    split_res = json.loads((rdir / "split.json").read_text(encoding="utf-8"))
    sub_ver = json.loads((rdir / "subagent_verified.json").read_text(encoding="utf-8"))
    main_dec_obj = json.loads(pathlib.Path(args.decisions).read_text(encoding="utf-8"))
    main_decisions = main_dec_obj.get("decisions", main_dec_obj)

    use_codex = bool(task["use_codex"])
    codex_res = None
    if use_codex:
        cx_p = rdir / "codex_ingested.json"
        if not cx_p.exists():
            raise AssertionError(f"[Codex缺失] 本任务开启了 Codex 联席，但未找到 {cx_p}，请先执行 pack-codex 与 apply-codex！")
        codex_res = json.loads(cx_p.read_text(encoding="utf-8"))

    # 1. 真实 Diff 反核验
    target = pathlib.Path(state["target_file"])
    before_text = (rdir / "before.md").read_text(encoding="utf-8")
    after_text = target.read_text(encoding="utf-8")
    before_body, _ = slice_before_stop_heading(before_text, state.get("stop_heading"))
    after_body, _ = slice_before_stop_heading(after_text, state.get("stop_heading"))

    diff_res = verify_main_decisions_and_diff(
        split_res["units"], after_body, main_decisions, before_body_text=before_body
    )
    (rdir / "diff_verified.json").write_text(json.dumps(diff_res, ensure_ascii=False, indent=2), encoding="utf-8")

    # 2. 运行该维度声明的全部本地确定性硬门禁
    dim_base = json.loads((rdir.parent / "dim_baseline.json").read_text(encoding="utf-8"))
    eff_allow_outline = bool(dim["allow_outline_edit"]) or bool(state.get("allow_outline_edit", False))
    gates_rep = run_gates(
        dim["gates"],
        target,
        baseline_metrics=dim_base,
        before_path=rdir / "before.md",
        stop_heading=state.get("stop_heading"),
        exempt_empty=state.get("exempt_empty"),
        allow_outline_edit=eff_allow_outline,
    )
    gates_save = {k: v for k, v in gates_rep.items() if k != "current_scan"}
    (rdir / "gates_report.json").write_text(json.dumps(gates_save, ensure_ascii=False, indent=2), encoding="utf-8")

    # 3. 验收系统推进
    ledger_path = work_dir / f"t{task['task_index']:02d}_{dim['id']}_r{round_no:02d}_过程记录.md"
    acc_res = evaluate_round_and_advance(
        state,
        round_no=round_no,
        accepted_edits=diff_res["accepted_count"],
        gates_passed=gates_rep["all_passed"],
        subagent_ids_used=sub_ver["subagent_ids_used"],
        ledger_path=ledger_path,
    )

    # 4. 渲染逐行三列/四列过程文档
    ledger_md = render_round_ledger(
        run_meta=state,
        dim_cfg=dim,
        round_no=round_no,
        use_codex=use_codex,
        split_result=split_res,
        subagent_verify=sub_ver,
        codex_result=codex_res,
        main_decisions=main_decisions,
        diff_verify=diff_res,
        gates_report=gates_rep,
        acceptance_status=acc_res,
    )
    ledger_path.write_text(ledger_md, encoding="utf-8")
    save_state(state, work_dir / "run_state.json")

    print(
        f"[FINALIZE:{acc_res['status']}] dim={dim['id']} round={round_no} "
        f"accept={diff_res['accepted_count']} gates={'PASS' if gates_rep['all_passed'] else 'FAIL'} "
        f"overall={acc_res['overall_status']} ledger={ledger_path}"
    )
    print(f"  {acc_res['message']}")
    return 0 if gates_rep["all_passed"] else 2


def cmd_status(args: argparse.Namespace) -> int:
    work_dir = pathlib.Path(args.work_dir)
    state = load_state(work_dir / "run_state.json")
    print(f"=== Run {state['run_id']} ({state['overall_status']}) ===")
    print(f"目标论文: {state['target_file']} | 已用唯一子Agent数: {len(state['used_subagent_ids'])}")
    for t in state["tasks"]:
        acc = t["acceptance"]
        cx = "+Codex(4列)" if t["use_codex"] else "(3列)"
        print(
            f"  [{t['task_index']}] {t['dimension_id']:12s} {cx:12s} "
            f"验收={acc['mode']}:{acc['target']}(max={acc['max_rounds']}) "
            f"已完成={t['rounds_completed']}轮 连续达标={t['clean_streak']} 状态={t['status']}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Deep Loop v2.0 统一论文优化引擎 CLI")
    p.add_argument("--dims-dir", default=None, help="自定义维度注册表目录（默认 dimensions/）")
    sub = p.add_subparsers(dest="cmd", required=True)

    # dim
    p_dim = sub.add_parser("dim", help="审查维度管理系统")
    p_dim.add_argument("action", choices=["list", "show", "validate", "add", "remove"])
    p_dim.add_argument("name", nargs="?", default=None, help="维度 ID 或中文别名")
    p_dim.add_argument("--config", default=None, help="新增/修改维度的 JSON 文件路径")
    p_dim.add_argument("--prompt", default=None, help="配套 Prompt Markdown 路径")
    p_dim.add_argument("--remove-prompt", action="store_true")

    # gate
    p_gate = sub.add_parser("gate", help="独立秒级运行本地确定性硬门禁")
    p_gate.add_argument("--target", required=True)
    p_gate.add_argument("--gates", nargs="+", default=["all"])
    p_gate.add_argument("--baseline", default=None)
    p_gate.add_argument("--before", default=None)
    p_gate.add_argument("--stop-heading", default=None)
    p_gate.add_argument("--exempt-empty", nargs="*", default=[])
    p_gate.add_argument("--allow-outline-edit", action="store_true")
    p_gate.add_argument("--out", default=None)

    # init
    p_init = sub.add_parser("init", help="初始化单维度或多维度串联优化任务")
    p_init.add_argument("--target", required=True)
    p_init.add_argument("--work-dir", required=True)
    p_init.add_argument("--dimensions", nargs="+", required=True, help="如: fact 或 logic:fixed:1 fact:clean:1:codex")
    p_init.add_argument("--acceptance", default="clean:1", help="默认验收策略，如 fixed:2 或 clean:1")
    p_init.add_argument("--max-rounds", type=int, default=6, help="clean_streak 模式熔断轮次上限")
    p_init.add_argument("--codex", action="store_true", help="全局开启 Codex 联席四列模式")
    p_init.add_argument("--allow-outline-edit", action="store_true", help="允许调整大纲与章节标题（默认锁死大纲）")
    p_init.add_argument("--stop-heading", default=None)
    p_init.add_argument("--exempt-empty", nargs="*", default=[])
    p_init.add_argument("--ref-paths", nargs="*", default=[])
    p_init.add_argument("--run-id", default=None)

    # prepare
    p_prep = sub.add_parser("prepare", help="无损拆分并生成本轮脱敏盲包")
    p_prep.add_argument("--work-dir", required=True)
    p_prep.add_argument("--questions", default=None, help="可选：主控定制的按章质询问题 JSON")
    p_prep.add_argument("--seed", type=int, default=None)

    # verify-sub
    p_vsub = sub.add_parser("verify-sub", help="防偷懒守卫核验全部子 Agent 输出")
    p_vsub.add_argument("--work-dir", required=True)
    p_vsub.add_argument("--dispatch-log", required=True)
    p_vsub.add_argument("--round", type=int, default=0)
    p_vsub.add_argument("--brain-dir", default=None)
    p_vsub.add_argument("--skip-transcript-check", action="store_true")

    # pack-codex
    p_pcx = sub.add_parser("pack-codex", help="按章聚合零拷贝打包 Codex 联席裁决请求")
    p_pcx.add_argument("--work-dir", required=True)
    p_pcx.add_argument("--round", type=int, default=0)
    p_pcx.add_argument("--questions", default=None)

    # apply-codex
    p_acx = sub.add_parser("apply-codex", help="校验并入库 Codex 独立裁决结果")
    p_acx.add_argument("--work-dir", required=True)
    p_acx.add_argument("--verdicts", required=True)
    p_acx.add_argument("--round", type=int, default=0)

    # finalize
    p_fin = sub.add_parser("finalize", help="真实Diff核验 + 本地门禁 + 渲染三/四列过程表 + 验收器推进")
    p_fin.add_argument("--work-dir", required=True)
    p_fin.add_argument("--decisions", required=True)
    p_fin.add_argument("--round", type=int, default=0)

    # status
    p_st = sub.add_parser("status", help="查看当前任务进度")
    p_st.add_argument("--work-dir", required=True)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "dim": cmd_dim,
        "gate": cmd_gate,
        "init": cmd_init,
        "prepare": cmd_prepare,
        "verify-sub": cmd_verify_sub,
        "pack-codex": cmd_pack_codex,
        "apply-codex": cmd_apply_codex,
        "finalize": cmd_finalize,
        "status": cmd_status,
    }
    try:
        return dispatch[args.cmd](args)
    except AssertionError as e:
        print(f"[GUARD_BLOCKED] {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
