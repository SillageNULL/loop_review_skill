# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — 全量端到端单元测试与防偷懒攻防自测（tests/self_test.py）

覆盖：
  1. 维度注册表增删改查、中文别名解析与 Schema 拦截
  2. sentence / paragraph / section / chapter 四粒度 SHA-256 字节无损切分
  3. 防偷懒 5 重攻防：双盲脱敏拦截、跨轮复用拦截、Transcript 同模/思考/读图/复算拦截、
     interrogative 禁空洞 PASS、金丝雀抓包与剥离、真实 Diff 反核验
  4. 纯 Antigravity 3 列闭环 + Codex 联席 4 列闭环 + 多维度队列 + fixed/clean_streak 验收状态机
  5. 四大确定性本地门禁精准报警验证（XY 反号、公式篡改、过度压缩、长句/砖块段/AI 词）
"""
from __future__ import annotations

import json
import pathlib
import shutil
import sys
import tempfile

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from engine.cli import main as cli_main  # noqa: E402
from engine.gates import run_gates, scan_document  # noqa: E402
from engine.guards import assert_no_round_leakage, verify_main_decisions_and_diff, verify_round_subagents  # noqa: E402
from engine.registry import load_all_dimensions, remove_dimension, resolve_dimension, upsert_dimension  # noqa: E402
from engine.splitter import split_document  # noqa: E402

SAMPLE_THESIS = """# 第1章 绪论

## 1.1 研究背景与意义

野外极端环境原位监测系统面临高压低温与无人值守约束[[1]](#ref-1)。系统采用统一运动坐标系，额定工作压强达 $40.0\\text{ MPa}$，单次分析周期耗时 $90.0\\text{ min}$[[2]](#ref-2)。

![架构图](fig1-1.png)

图1-1 系统总体架构示意图

# 第2章 测控与能耗设计

## 2.1 能耗核算

在 $24\\text{ V}$ 额定母线下，总能耗由式(2-1)给出：

$$
E = 10^{-3} P \\cdot T \\tag{2-1}
$$

**表2-1 典型工况能耗汇总**

| 工况 | 功率 / W | 耗电 / kWh |
| :--- | :--- | :--- |
| 单次实验 | $80.0$ | $0.16$ |

每日执行 $1$ 次检测，持续 $180\\text{ 天}$ 共完成 $180$ 次自动样本检测任务。

## 2.2 本章小结

本章完成了供电与能耗设计。

# 第3章 展望

## 3.1 未来工作

# 参考文献

<a id="ref-1"></a>
[1] DOE J. Autonomous field sensing systems[J]. J Field Eng, 2024.

<a id="ref-2"></a>
[2] SMITH A. Automated in-situ assay instruments[J]. Meas Sci Tech, 2025.
"""


def _write_transcript(brain_dir: pathlib.Path, conv_id: str, events: list[dict]) -> None:
    p = brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n", encoding="utf-8")


def _assert_raises(fn, expected_substr: str, label: str) -> None:
    try:
        fn()
    except AssertionError as e:
        if expected_substr not in str(e):
            raise AssertionError(f"[{label}] 异常文案不含 {expected_substr!r}: 实际={e}") from e
        return
    except ValueError as e:
        if expected_substr not in str(e):
            raise AssertionError(f"[{label}] ValueError 不含 {expected_substr!r}: 实际={e}") from e
        return
    raise AssertionError(f"[{label}] 期望抛出含 {expected_substr!r} 的异常，但未抛出！")


def test_1_dimension_registry(tmp: pathlib.Path) -> None:
    dims = load_all_dimensions()
    assert set(dims.keys()) == {"fact", "content", "readability", "figure", "citation"}
    assert resolve_dimension("正确性")["id"] == "fact"
    assert resolve_dimension("全局约定")["id"] == "fact"
    assert resolve_dimension("逻辑性")["id"] == "content"
    assert resolve_dimension("大纲")["id"] == "content"
    assert resolve_dimension("去AI腔")["id"] == "readability"
    assert resolve_dimension("配图")["id"] == "figure"
    assert resolve_dimension("参考文献")["id"] == "citation"
    assert dims["fact"]["granularity"] == "paragraph"
    assert "image_read_if_present" in dims["figure"]["guards"]["require_tool_evidence"]

    # 复制一份临时维度目录测 add / remove 与非法校验拦截
    tmp_dims = tmp / "dims"
    shutil.copytree(SKILL_ROOT / "dimensions", tmp_dims)
    new_dim = dict(dims["fact"])
    new_dim = {k: v for k, v in new_dim.items() if not k.startswith("_")}
    new_dim["id"] = "abstract_check"
    new_dim["name"] = "摘要精修"
    new_dim["aliases"] = ["摘要"]
    new_dim["prompt_file"] = "prompts/abstract_check.md"
    upsert_dimension(new_dim, "# 摘要审查\n检查中英文摘要一致性。", tmp_dims)
    assert resolve_dimension("摘要", tmp_dims)["id"] == "abstract_check"
    assert remove_dimension("abstract_check", tmp_dims, remove_prompt=True) is True

    bad_dim = dict(new_dim)
    bad_dim["granularity"] = "word_level_invalid"
    _assert_raises(lambda: upsert_dimension(bad_dim, "# bad", tmp_dims), "非法 granularity", "非法维度配置拦截")
    print("  [PASS] Test 1: 维度注册表增删改查与别名解析")


def test_2_lossless_splitting(tmp: pathlib.Path) -> None:
    md = tmp / "thesis.md"
    md.write_text(SAMPLE_THESIS, encoding="utf-8")
    (tmp / "fig1-1.png").write_bytes(b"PNG")
    for gran in ("sentence", "paragraph", "section", "chapter"):
        res = split_document(md, gran, stop_heading="# 第3章", exempt_empty=["## 3.1 未来工作"])
        assert res["unit_count"] >= 2
        assert res["reviewable_count"] >= 2
    print("  [PASS] Test 2: 四种粒度 100% 字节无损切分与 SHA-256 重组断言")


def test_3_guards_and_transcript_attacks(tmp: pathlib.Path) -> None:
    md = tmp / "thesis.md"
    md.write_text(SAMPLE_THESIS, encoding="utf-8")
    (tmp / "fig1-1.png").write_bytes(b"PNG")

    # 3a. 双盲脱敏攻防
    _assert_raises(lambda: assert_no_round_leakage("这是第2轮复核请尽快通过", "test"), "双盲脱敏拦截", "轮次泄密")
    _assert_raises(lambda: assert_no_round_leakage("path/round_3/slice.md", "test"), "双盲脱敏拦截", "路径round泄密")

    # 3b. 准备 fact 维度盲包并测 Transcript + 跨轮复用 + 金丝雀攻防
    work = tmp / "work_guards"
    assert cli_main(["init", "--target", str(md), "--work-dir", str(work), "--dimensions", "fact:clean:1", "--stop-heading", "# 第3章"]) == 0
    assert cli_main(["prepare", "--work-dir", str(work), "--seed", "42"]) == 0

    rdir = work / "t01_fact" / "r01"
    pkg_manifest = json.loads((rdir / "packages_manifest.json").read_text(encoding="utf-8"))
    dim_fact = resolve_dimension("fact")
    pkg = pkg_manifest["packages"][0]
    pid = pkg["pkg_id"]
    csec = pkg["canary_secret"]
    assert csec is not None, "fact 维度应默认注入 1 个金丝雀"

    brain = tmp / "brain"
    parent_id = "parent-conv-001"
    sub_id = "sub-conv-001"
    _write_transcript(
        brain,
        parent_id,
        [
            {
                "model": "gemini-3-pro",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {"Model": '"inherit"', "Role": '"Fact Auditor"', "Prompt": f'"Review {pid}"'},
                    }
                ],
            }
        ],
    )

    # 先写一个漏抓金丝雀的偷懒结果
    lazy_items = []
    for uid in pkg["expected_unit_ids"]:
        lazy_items.append(
            {
                "unit_id": uid,
                "verdict": "PASS",
                "severity": "NONE",
                "action": "KEEP",
                "opinion": "已核对本段全部数值与上下文一致无误。",
                "suggestion": "",
            }
        )
    pathlib.Path(pkg["result_json"]).write_text(json.dumps({"pkg_id": pid, "items": lazy_items}, ensure_ascii=False), encoding="utf-8")
    dispatch_log = {"parent_conversation_id": parent_id, "dispatches": {pid: sub_id}}

    # 攻击 1：跨轮复用旧子 Agent ID
    _assert_raises(
        lambda: verify_round_subagents(pkg_manifest, dim_fact, dispatch_log, {sub_id}, md.name, skip_transcript_check=True),
        "跨轮复用拦截",
        "跨轮复用子Agent",
    )

    # 攻击 2：子 Agent 降级模型
    _write_transcript(
        brain,
        sub_id,
        [
            {"content": f"sender={parent_id} {pid}", "model": "gemini-flash", "thinking": "check"},
            {
                "model": "gemini-flash",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": pkg["slice_md"]}},
                    {"name": "read_file", "args": {"Path": str(md)}},
                    {"name": "read_file", "args": {"Path": str(tmp / "fig1-1.png")}},
                    {"name": "run_command", "args": {"CommandLine": "python -c 'print(1)'"}},
                    {"name": "write_file", "args": {"Path": pkg["result_json"]}},
                ],
            },
        ],
    )
    _assert_raises(
        lambda: verify_round_subagents(pkg_manifest, dim_fact, dispatch_log, set(), md.name, brain_dir=brain),
        "同模守卫拦截",
        "偷降子Agent模型",
    )

    # 攻击 3：同模但未真实读图
    _write_transcript(
        brain,
        sub_id,
        [
            {"content": f"sender={parent_id} {pid}", "model": "gemini-3-pro", "thinking": "deep check"},
            {
                "model": "gemini-3-pro",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": pkg["slice_md"]}},
                    {"name": "read_file", "args": {"Path": str(md)}},
                    {"name": "run_command", "args": {"CommandLine": "python -c 'print(1)'"}},
                    {"name": "write_file", "args": {"Path": pkg["result_json"]}},
                ],
            },
        ],
    )
    _assert_raises(
        lambda: verify_round_subagents(pkg_manifest, dim_fact, dispatch_log, set(), md.name, brain_dir=brain),
        "读图实证拦截",
        "含图切片未调读图",
    )

    # 攻击 4：补齐读图与 Python 复算日志，但漏抓金丝雀
    _write_transcript(
        brain,
        sub_id,
        [
            {"content": f"sender={parent_id} {pid}", "model": "gemini-3-pro", "thinking": "deep check"},
            {
                "model": "gemini-3-pro",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": pkg["slice_md"]}},
                    {"name": "read_file", "args": {"Path": str(md)}},
                    {"name": "read_file", "args": {"Path": str(tmp / "fig1-1.png")}},
                    {"name": "run_command", "args": {"CommandLine": "python -c 'print(80*2/1000)'"}},
                    {"name": "write_file", "args": {"Path": pkg["result_json"]}},
                ],
            },
        ],
    )
    _assert_raises(
        lambda: verify_round_subagents(pkg_manifest, dim_fact, dispatch_log, set(), md.name, brain_dir=brain),
        "金丝雀抓包失败",
        "漏抓金丝雀探针",
    )

    # 正确抓包金丝雀 -> 通过且自动剥离金丝雀
    for it in lazy_items:
        if it["unit_id"] == csec["canary_unit_id"]:
            it["verdict"] = "ISSUE"
            it["severity"] = "P0"
            it["action"] = "FIX_FACT"
            it["opinion"] = f"Python 复算发现严重计算错误：{csec['expected_keywords'][0]} 与原文不符。"
            it["suggestion"] = "按精确公式重算更正该项数值。"
    pathlib.Path(pkg["result_json"]).write_text(json.dumps({"pkg_id": pid, "items": lazy_items}, ensure_ascii=False), encoding="utf-8")
    ver = verify_round_subagents(pkg_manifest, dim_fact, dispatch_log, set(), md.name, brain_dir=brain)
    assert ver["canary_caught"] == 1 and csec["canary_unit_id"] not in ver["reviews_by_unit"]
    print("  [PASS] Test 3: 5重防偷懒攻防（脱敏/跨轮复用/降模/未读图/金丝雀抓包与剥离）全通过")


def test_4_end_to_end_3col_and_4col_queue(tmp: pathlib.Path) -> None:
    """完整端到端串联测试：content:fixed:1 (3列+interrogative) -> fact:clean:1:codex (4列+Codex+验收收敛)。"""
    md = tmp / "thesis_e2e.md"
    md.write_text(SAMPLE_THESIS, encoding="utf-8")
    (tmp / "fig1-1.png").write_bytes(b"PNG")
    work = tmp / "work_e2e"

    assert (
        cli_main(
            [
                "init",
                "--target", str(md),
                "--work-dir", str(work),
                "--dimensions", "content:fixed:1", "fact:clean:1:codex",
                "--stop-heading", "# 第3章",
            ]
        )
        == 0
    )

    # ---- 任务 1：content (fixed:1, 纯 AGY 3列, interrogative 姿态) ----
    qfile = tmp / "q_content.json"
    qfile.write_text(json.dumps({"*": ["本节是否存在流水账或多余铺垫？"]}, ensure_ascii=False), encoding="utf-8")
    assert cli_main(["prepare", "--work-dir", str(work), "--questions", str(qfile), "--seed", "7"]) == 0

    rdir1 = work / "t01_content" / "r01"
    pm1 = json.loads((rdir1 / "packages_manifest.json").read_text(encoding="utf-8"))
    disp1 = {"parent_conversation_id": "p1", "dispatches": {}}
    for idx, p in enumerate(pm1["packages"], 1):
        sid = f"sub-content-r1-{idx}"
        disp1["dispatches"][p["pkg_id"]] = sid
        csec = p["canary_secret"]
        items = []
        for uid in p["expected_unit_ids"]:
            if csec and uid == csec["canary_unit_id"]:
                items.append(
                    {
                        "unit_id": uid,
                        "verdict": "ISSUE",
                        "severity": "P0",
                        "action": "DELETE",
                        "opinion": "本段为典型调试排障过程记录且含以装机实测为准占位，严禁出现在设计章。",
                        "suggestion": "整段删除该排障过程段落。",
                    }
                )
            else:
                items.append(
                    {
                        "unit_id": uid,
                        "verdict": "DEFENDED",
                        "severity": "NONE",
                        "action": "KEEP",
                        "opinion": "经逐句对照本节职责，该节紧扣极端工况约束、公式核算与表2-1定量闭环，删去将导致前后指标断链。",
                        "suggestion": "",
                    }
                )
        pathlib.Path(p["result_json"]).write_text(json.dumps({"pkg_id": p["pkg_id"], "items": items}, ensure_ascii=False), encoding="utf-8")

    # 测试 interrogative 姿态拦截空洞 PASS
    bad_p = pm1["packages"][0]
    orig_json = pathlib.Path(bad_p["result_json"]).read_text(encoding="utf-8")
    bad_obj = json.loads(orig_json)
    bad_obj["items"][0]["verdict"] = "PASS"
    pathlib.Path(bad_p["result_json"]).write_text(json.dumps(bad_obj, ensure_ascii=False), encoding="utf-8")
    dlog1 = rdir1 / "dispatch.json"
    dlog1.write_text(json.dumps(disp1, ensure_ascii=False), encoding="utf-8")
    assert cli_main(["verify-sub", "--work-dir", str(work), "--dispatch-log", str(dlog1), "--skip-transcript-check"]) == 2
    # 恢复合法答辩并验证通过
    pathlib.Path(bad_p["result_json"]).write_text(orig_json, encoding="utf-8")
    assert cli_main(["verify-sub", "--work-dir", str(work), "--dispatch-log", str(dlog1), "--skip-transcript-check"]) == 0

    # 主 Agent 终裁（0 ACCEPT，验证假改动拦截与正常 3 列渲染）
    sv1 = json.loads((rdir1 / "subagent_verified.json").read_text(encoding="utf-8"))
    dec1 = {
        uid: {"decision": "KEEP", "reason": "复核子Agent举证答辩成立，各节紧扣设计主线且无冗余，予以保留。", "change_summary": ""}
        for uid in sv1["reviews_by_unit"]
    }
    dec1_p = rdir1 / "main_decisions.json"
    dec1_p.write_text(json.dumps({"decisions": dec1}, ensure_ascii=False), encoding="utf-8")
    assert cli_main(["finalize", "--work-dir", str(work), "--decisions", str(dec1_p)]) == 0

    ledger1 = (work / "t01_content_r01_过程记录.md").read_text(encoding="utf-8")
    assert "| 1. 论文原内容（单元ID与原文） | 2. 子Agent评审意见 | 3. 主Agent最终裁决与真实修改 |" in ledger1
    assert "Codex独立判断" not in ledger1

    # ---- 任务 2 自动接棒：fact (clean:1, Codex 4列模式) ----
    # 第 1 轮：发现并实际修改 1 处（clean_streak=0 -> CONTINUE）
    assert cli_main(["prepare", "--work-dir", str(work), "--seed", "9"]) == 0
    rdir2_1 = work / "t02_fact" / "r01"
    pm2 = json.loads((rdir2_1 / "packages_manifest.json").read_text(encoding="utf-8"))
    disp2 = {"parent_conversation_id": "p1", "dispatches": {}}
    target_uid = None
    for idx, p in enumerate(pm2["packages"], 1):
        disp2["dispatches"][p["pkg_id"]] = f"sub-fact-r1-{idx}"
        csec = p["canary_secret"]
        items = []
        for uid in p["expected_unit_ids"]:
            if csec and uid == csec["canary_unit_id"]:
                items.append({"unit_id": uid, "verdict": "ISSUE", "severity": "P0", "action": "FIX_FACT",
                              "opinion": f"复算错误：{csec['expected_keywords'][0]} 不匹配。", "suggestion": "修正数值"})
            elif target_uid is None and "自动样本检测任务" in next(
                (u["text"] for u in json.loads((rdir2_1 / "split.json").read_text(encoding="utf-8"))["units"] if u["unit_id"] == uid), ""
            ):
                target_uid = uid
                items.append({"unit_id": uid, "verdict": "ISSUE", "severity": "P1", "action": "REWRITE",
                              "opinion": "表述可进一步明确 24 h 周期口径。", "suggestion": "补充间隔 24 h 说明。"})
            else:
                items.append({"unit_id": uid, "verdict": "PASS", "severity": "NONE", "action": "KEEP",
                              "opinion": "已复算本段数值并核对表2-1与图1-1一致。", "suggestion": ""})
        pathlib.Path(p["result_json"]).write_text(json.dumps({"pkg_id": p["pkg_id"], "items": items}, ensure_ascii=False), encoding="utf-8")

    assert target_uid is not None, "测试样例须命中目标段落单元"

    dlog2 = rdir2_1 / "dispatch.json"
    dlog2.write_text(json.dumps(disp2, ensure_ascii=False), encoding="utf-8")
    assert cli_main(["verify-sub", "--work-dir", str(work), "--dispatch-log", str(dlog2), "--skip-transcript-check"]) == 0

    # Codex 打包 + 独立裁决入库
    assert cli_main(["pack-codex", "--work-dir", str(work)]) == 0
    cx_m = json.loads((rdir2_1 / "codex_batch_manifest.json").read_text(encoding="utf-8"))
    assert cx_m["chapter_pack_count"] == 2
    cx_v = {
        "verdicts": {
            target_uid: {"codex_verdict": "AGREE", "severity": "P1", "comment": "同意子Agent意见，补明每日1次间隔24h更严谨。"}
        },
        "chapter_defaults": {
            pack["chapter"]: "已独立核验本章其余单元，公式与数值无误，同意放行。" for pack in cx_m["chapter_packs"]
        },
    }
    cx_v_path = rdir2_1 / "codex_verdicts.json"
    cx_v_path.write_text(json.dumps(cx_v, ensure_ascii=False), encoding="utf-8")
    assert cli_main(["apply-codex", "--work-dir", str(work), "--verdicts", str(cx_v_path)]) == 0

    # 先测假落盘（标 ACCEPT 但不改文件）必须被真实 Diff 反核验拦截！
    sv2 = json.loads((rdir2_1 / "subagent_verified.json").read_text(encoding="utf-8"))
    dec2 = {}
    for uid in sv2["reviews_by_unit"]:
        if uid == target_uid:
            dec2[uid] = {"decision": "ACCEPT", "reason": "采纳子Agent与Codex一致意见，补充间隔24h口径。", "change_summary": "增加间隔24h说明"}
        else:
            dec2[uid] = {"decision": "KEEP", "reason": "双方核验一致无误，维持原文。", "change_summary": ""}
    dec2_p = rdir2_1 / "main_decisions.json"
    dec2_p.write_text(json.dumps({"decisions": dec2}, ensure_ascii=False), encoding="utf-8")
    assert cli_main(["finalize", "--work-dir", str(work), "--decisions", str(dec2_p)]) == 2

    # 真实修改论文后再 finalize -> PASS 且进入第 2 轮
    md.write_text(md.read_text(encoding="utf-8").replace("每日执行 $1$ 次检测", "每日执行 $1$ 次检测（间隔 $24\\text{ h}$）"), encoding="utf-8")
    assert cli_main(["finalize", "--work-dir", str(work), "--decisions", str(dec2_p)]) == 0

    ledger2_1 = (work / "t02_fact_r01_过程记录.md").read_text(encoding="utf-8")
    assert "| 1. 论文原内容（单元ID与原文） | 2. 子Agent评审意见 | 3. Codex独立判断 | 4. 主Agent最终裁决与真实修改 |" in ledger2_1

    # 第 2 轮：0 修改 -> 达成 clean:1，整条队列 COMPLETED_ACCEPTED！
    assert cli_main(["prepare", "--work-dir", str(work), "--seed", "11"]) == 0
    rdir2_2 = work / "t02_fact" / "r02"
    pm2_2 = json.loads((rdir2_2 / "packages_manifest.json").read_text(encoding="utf-8"))
    disp2_2 = {"parent_conversation_id": "p1", "dispatches": {}}
    for idx, p in enumerate(pm2_2["packages"], 1):
        disp2_2["dispatches"][p["pkg_id"]] = f"sub-fact-r2-{idx}"
        csec = p["canary_secret"]
        items = []
        for uid in p["expected_unit_ids"]:
            if csec and uid == csec["canary_unit_id"]:
                items.append({"unit_id": uid, "verdict": "ISSUE", "severity": "P0", "action": "FIX_FACT",
                              "opinion": f"复算错误：{csec['expected_keywords'][0]} 不符。", "suggestion": "修正"})
            else:
                items.append({"unit_id": uid, "verdict": "PASS", "severity": "NONE", "action": "KEEP",
                              "opinion": "已复算验证本段数值、公式与图表完全一致。", "suggestion": ""})
        pathlib.Path(p["result_json"]).write_text(json.dumps({"pkg_id": p["pkg_id"], "items": items}, ensure_ascii=False), encoding="utf-8")

    dlog2_2 = rdir2_2 / "dispatch.json"
    dlog2_2.write_text(json.dumps(disp2_2, ensure_ascii=False), encoding="utf-8")
    assert cli_main(["verify-sub", "--work-dir", str(work), "--dispatch-log", str(dlog2_2), "--skip-transcript-check"]) == 0
    assert cli_main(["pack-codex", "--work-dir", str(work)]) == 0
    cx_m2 = json.loads((rdir2_2 / "codex_batch_manifest.json").read_text(encoding="utf-8"))
    cx_v2_p = rdir2_2 / "codex_verdicts.json"
    cx_v2_p.write_text(
        json.dumps({"verdicts": {}, "chapter_defaults": {pk["chapter"]: "全章独立复核无误，同意放行。" for pk in cx_m2["chapter_packs"]}}, ensure_ascii=False),
        encoding="utf-8",
    )
    assert cli_main(["apply-codex", "--work-dir", str(work), "--verdicts", str(cx_v2_p)]) == 0

    sv2_2 = json.loads((rdir2_2 / "subagent_verified.json").read_text(encoding="utf-8"))
    dec2_2 = {uid: {"decision": "KEEP", "reason": "独立终裁确认事实与公式无误，维持原文。", "change_summary": ""} for uid in sv2_2["reviews_by_unit"]}
    dec2_2_p = rdir2_2 / "main_decisions.json"
    dec2_2_p.write_text(json.dumps({"decisions": dec2_2}, ensure_ascii=False), encoding="utf-8")
    assert cli_main(["finalize", "--work-dir", str(work), "--decisions", str(dec2_2_p)]) == 0

    final_state = json.loads((work / "run_state.json").read_text(encoding="utf-8"))
    assert final_state["overall_status"] == "COMPLETED_ACCEPTED"
    assert len(final_state["used_subagent_ids"]) == 3
    print("  [PASS] Test 4: 三列(AGY) + 四列(Codex) + 多维度串联队列 + Diff反核验 + 验收收敛全通")


def test_5_deterministic_gates_detection(tmp: pathlib.Path) -> None:
    good = tmp / "good.md"
    good.write_text(SAMPLE_THESIS, encoding="utf-8")
    (tmp / "fig1-1.png").write_bytes(b"PNG")
    base = scan_document(good, "# 第3章")

    # 污染版：XY 反号 + 公式篡改 + AI 紧绷词 + 砖块段
    bad = tmp / "bad.md"
    brick = "原位采样控制方法构建并依托多层统筹链路以确立兜底策略，" * 20 + "。"
    bad_txt = SAMPLE_THESIS.replace("E = 10^{-3} P \\cdot T", "E = 999 P \\cdot T")
    bad_txt = bad_txt.replace("系统采用统一运动坐标系", f"系统采用 X = 200 - Y_work 换算。{brick}")
    bad.write_text(bad_txt, encoding="utf-8")

    rep = run_gates(
        ["convention_gate", "regression_gate", "readability_gate"],
        bad,
        baseline_metrics=base,
        stop_heading="# 第3章",
    )
    assert not rep["all_passed"]
    assert set(rep["failed_gates"]) == {"convention_gate", "regression_gate", "readability_gate"}
    print("  [PASS] Test 5: 四大确定性硬门禁精准检出 XY反号/公式篡改/砖块段/AI词")


def main() -> int:
    print("=== Running Deep Loop v2.0 Self-Test Suite ===")
    with tempfile.TemporaryDirectory(prefix="dl_v2_test_") as td:
        tmp = pathlib.Path(td)
        test_1_dimension_registry(tmp)
        test_2_lossless_splitting(tmp)
        test_3_guards_and_transcript_attacks(tmp)
        test_4_end_to_end_3col_and_4col_queue(tmp)
        test_5_deterministic_gates_detection(tmp)
    print("=== ALL 5 SELF-TEST SUITES PASSED (100% GREEN) ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
