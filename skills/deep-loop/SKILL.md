---
name: deep-loop
description: >-
  Modular, unified thesis and academic paper optimization engine (v2.0) built around
  a single clean pipeline and six orthogonal subsystems: (1) pluggable Dimension Registry
  with five MECE dimensions distilled from real thesis standards (fact / content /
  readability / figure / citation, easy to add/edit/remove),
  (2) lossless multi-granularity splitter with blind round-leakage sanitization,
  (3) Integrity Guard (fresh subagent per round, native transcript model/thinking/tool
  verification, 100% unit coverage, interrogative defense anti-laziness, optional
  canary probes, real diff cross-check, and deterministic local gates),
  (4) optional Codex co-review bridge (Subagent Review -> Codex Independent Verdict ->
  Main Agent Final Decision via zero-copy chapter batching),
  (5) programmatic Process Ledger (strict 3-column in pure Antigravity mode,
  auto-expanded 4-column in Codex mode), and (6) flexible Acceptance Engine
  (fixed N rounds or K consecutive clean rounds, supporting multi-dimension queues).
  Activate when explicitly invoked ("deep-loop") or when the user asks to optimize
  specific aspects of a thesis/paper (factuality/consistency, content/logic/structure,
  readability/style, figures/tables, or citations) for a specified number of rounds
  or clean-streak acceptance, optionally with Codex co-review. Do NOT activate for
  non-paper code/CSV audits (use auditable-batch-loop) or tiny single-sentence edits.
---

# Deep Loop v2.0 — 模块化论文深度优化与联席裁决引擎

本 Skill 采用**“一套唯一流水线 + 六大解耦子系统”**设计，所有优化方向完全同构，彻底消除多套割裂流程。所有脚本操作统一经由唯一入口 `<CLI> = <SKILL_DIR>/engine/cli.py` 执行（其中 `<SKILL_DIR>` 为本 `SKILL.md` 所在目录，支持 Windows / macOS / Linux 跨平台运行）。

---

## 一、核心铁律（不可违背）

1. **主 Agent 独立担责（严禁甩锅）**：主 Agent 全权扮演作者本人，综合子 Agent 意见与（可选）Codex 判断，自行查证一手源码/图纸/数据后**独立做出最终裁决并直接改文落盘**；严禁中途把分歧踢回给用户拍板，所有裁决依据如实写入过程表末列。
2. **绝对真双盲 + 严禁复用子 Agent**：每一轮必须全新 `invoke_subagent`（`Model="inherit"`），绝不复用历史轮次的任何子 Agent；发给子 Agent 与 Codex 的任务包、Prompt、Role 与匿名 `task_id` **严禁泄露轮次、回归、验收进度**，杜绝向验收靠拢的锚定偷懒。
3. **主控质询防老好人**：处于 `interrogative` 姿态的维度（`content / readability / figure`），派发前由主 Agent 扮演苛刻作者/盲审评委生成针对性质询清单；子 Agent 禁止空洞 `PASS`，必须逐问正面举证答辩。
4. **Codex 按需激活，平时零消耗**：仅当用户明确要求带上 Codex 时开启；流向严格锁定为 **`子 Agent 评审 → Codex 独立判断 → 主 Agent 最终裁决`**，遵循 `codex-collab` 零拷贝整章并发批审铁律，每轮全新匿名 `task_id`，P2/P3 永不回传。
5. **程序化逐行过程文件（严禁手写）**：每轮必须由 `cli.py finalize` 自动渲染逐单元过程表——纯 Antigravity 模式严格 **3 列**，Codex 模式自动扩展 **4 列**。

---

## 二、子系统速览与用户点单语法

### 1. 审查维度管理系统（`dimensions/`，随时可增/删/改）
内置 **5 个正交 MECE 标准维度**（通过 `python <CLI> dim list|show|validate|add|remove` 管理）：

| 维度 ID | 中文名（口头点单） | 默认粒度 | 审查姿态 | 金丝雀 | 核心职责与挂载门禁 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `fact` | 正确性与全局一致性 | `paragraph` | `neutral` | ON | 事实/公式 Python 复算、穿透模型/电路/源码/实验真源、跨章零冲突（XY/单位/口径统一）、删无依据拍脑袋估算（`convention, regression` + 读图/复算验真） |
| `content` | 结构、逻辑主线与去冗纯净 | `section` | `interrogative` | ON | 紧扣主线大刀删减、严守各章防剧透边界、清过程/防御/AI痕迹/历史幽灵、去说明书与数字复读机；传 `--allow-outline-edit` 同步重审大纲与直观标题（`convention, regression, compression`） |
| `readability` | 可读性与去 AI 腔润色 | `paragraph` | `interrogative` | OFF | 拆超长句与砖块段、成批参数归表、去生硬跨章报幕、破引言/小结同模八股、清非术语 AI 词，零事实回退（`convention, regression, compression, readability`） |
| `figure` | 图表质量、真实性与价值审查 | `chapter` | `interrogative` | OFF | 强制逐图 `read_file` 看图：拷问数据溯源与删废图、单图单重点少字直观、箭头零错指、极素低调统一与真图保护（`convention` + 视觉验真） |
| `citation` | 参考文献真实性与精准适配 | `section` | `neutral` | OFF | 核验真实可检索（DOI/学术库/Zotero）、位置精准支撑（绝不乱插）、查 7 类应引未引缺口与编号单调（`convention, regression`） |

> 新增/修改任意优化方向只需增删改 `dimensions/<id>.json` 与 `dimensions/prompts/<id>.md`，核心引擎零改动。

### 2. 验收轮次管理系统（单维度或多维度队列）
- **定次验收**（`fixed:N`）：固定执行 `N` 轮且末轮本地门禁全绿即验收通过（例：“优化可读性，跑 2 次”）；
- **达标验收**（`clean:K`，配默认熔断 `max_rounds=6`）：连续 `K` 轮满足 `主控有效修改 == 0` 且守卫与门禁全绿即验收通过（例：“优化正确性，0 检出 1 次结束，带上 Codex”）。

---

## 三、统一执行流水线（所有维度完全一致）

### Step 0：初始化任务队列与基线（仅开局执行 1 次）
```bash
python <CLI> init \
  --target <thesis.md> \
  --work-dir <work_dir> \
  --dimensions content:fixed:1 fact:clean:1 \
  [--codex] [--allow-outline-edit] [--stop-heading "# 第7章"] \
  [--exempt-empty "## 6.1 引言" ...] [--ref-paths <源码/数据目录> ...]
```
*(若仅需秒级本地确定性体检，可直接运行 `python <CLI> gate --target <thesis.md> --gates all [--stop-heading "# 第7章"]`。)*

### Step 1：无损拆分与盲化打包（每轮开始）
- 若当前维度为 `interrogative` 姿态，主 Agent 先快速通览目标章节骨架，针对痛点编写按章质询问题 JSON（`{"第4章 ...": ["问题1", "问题2"], "*": ["通用问题"]}`）；
- 运行拆分与盲包生成（自动脱敏 + 按维度抽插金丝雀探针）：
```bash
python <CLI> prepare --work-dir <work_dir> [--questions <questions.json>]
```

### Step 2：并发派发全新盲子 Agent 并过防偷懒守卫
- 读取本轮 `packages_manifest.json`，为每个匿名包 `pkg_xxxx` 全新调用 `invoke_subagent`（`Model="inherit"`，Prompt/Role 严禁含轮次或验收字眼），子 Agent 读 `slice.md` 与完整论文后写出同目录 `result.json`；
- 将 `parent_conversation_id` 与 `{pkg_id: subagent_conversation_id}` 写入 `dispatch_log.json`，执行 5 重防偷懒硬核验：
```bash
python <CLI> verify-sub \
  --work-dir <work_dir> \
  --dispatch-log <dispatch_log.json> \
  --brain-dir "<APP_DATA_DIR>/brain"
```
*(说明：`--brain-dir` 指向 Antigravity 宿主会话日志目录，例如 `~/.gemini/antigravity/brain`；若在其他不支持原生 `transcript.jsonl` 的 Agent 平台运行，可附加 `--skip-transcript-check`，其余覆盖率、质询答辩、金丝雀与真实 Diff 反核验守卫依然生效。)*
- 核验内容：历史 `conversationId` 零复用 + 原生 `transcript.jsonl` 主从血缘/同模同思/真读图/真 Python 复算 + 100% 单元覆盖 + `interrogative` 禁空洞 PASS + 金丝雀捕获。若某分片被拦，废除并全新重派该分片直至全绿。

### Step 3：[仅 Codex 联席模式] Codex 独立判断
```bash
python <CLI> pack-codex --work-dir <work_dir> [--questions <questions.json>]
```
- 读取生成的 `codex_batch_manifest.json`，**一次调用 `codex_review_batch`**（`codex-bridge` MCP，最多 8 路并发、全路径零拷贝直读整章原文与子 Agent 清单、每轮全新匿名 `task_id`）；
- 将 Codex 逐条判断整理为 `codex_verdicts.json`（含 `verdicts` 与 `chapter_defaults`）并入库校验：
```bash
python <CLI> apply-codex --work-dir <work_dir> --verdicts <codex_verdicts.json>
```

### Step 4：主 Agent 独立终裁并直接改文落盘
- 主 Agent 全权扮演作者，综合 `subagent_verified.json` 与（若有）`codex_ingested.json`，对有争议或疑点项自行查核一手源码/图纸/实验数据后独立拍板，直接编辑目标论文落盘，并写出全量 `main_decisions.json`（覆盖全部可审 `unit_id`，含 `decision: ACCEPT|REJECT|KEEP|EXEMPT_EMPTY`、`reason`、`change_summary`）。

### Step 5：真实 Diff 反核验 + 本地门禁 + 渲染三/四列过程表 + 验收判定
```bash
python <CLI> finalize --work-dir <work_dir> --decisions <main_decisions.json>
```
- 自动执行：真实 Diff 反核验 → 本维度全部本地确定性硬门禁 → 程序化渲染 `tXX_<dim>_rYY_过程记录.md`（纯 AGY 3 列 / Codex 4 列）→ 验收状态机推进。
- 根据输出状态继续循环：
  - `CONTINUE` / `GATE_FAILED_RETRY` → 回到 **Step 1** 执行下一轮；
  - `ACCEPTED` / `MAX_ROUNDS_STOPPED` 且队列还有下一维度 → 自动切至下一维度并回到 **Step 1**；
  - `overall_status` 为 `COMPLETED_*` → 封卷汇报（附全量过程表链接、修改摘要与门禁绿灯状态），**严禁擅自生成 PDF/DOCX 或执行 `git push`**。

---

## 四、本地自测（修改本 Skill 后必跑）
```bash
python <SKILL_DIR>/tests/self_test.py
```
