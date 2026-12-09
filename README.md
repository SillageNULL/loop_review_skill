# Deep Loop (`loop_review_skill`)

[![Self-Test Suite](https://github.com/SillageNULL/loop_review_skill/actions/workflows/test.yml/badge.svg)](https://github.com/SillageNULL/loop_review_skill/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(Stdlib%20Only)-brightgreen.svg)](#)

**Deep Loop v2.0** 是一套面向学位论文与学术长文（Markdown）的**模块化、可审计、防 AI 偷懒的多轮审查与联席裁决 Agent Skill**。  
A modular, auditable, anti-laziness Agent Skill for multi-round thesis & academic paper review, optional Codex co-review, deterministic quality gates, and programmatic process ledgers — powered by zero-dependency Python 3 standard library.

---

## 为什么做 Deep Loop？（痛点与核心差异）

直接让大模型“通读并优化我的论文”，通常会遇到五类顽疾：

| 常见 AI 审稿顽疾 | Deep Loop v2.0 的工程化解法 |
| :--- | :--- |
| **漏审 / 跳过段落** | 字节级 100% 无损拆分（段落 / 小节 / 整章）与全量 `unit_id` 强制覆盖断言 |
| **越审越松、向验收靠拢** | **真双盲打包 + 跨轮严禁复用子 Agent**：每轮脱敏去除轮次/进度词，校验历史 `conversationId` 零重复 |
| **内容/润色检查习惯当“老好人”** | **主控质询 + 强制答辩（`interrogative` 姿态）**：剥夺空洞 `PASS` 权，未改单元必须举证反驳质询 |
| **降模敷衍、假看图、假改文** | **5 重防偷懒守卫**：原生会话日志同模/读图/复算核验 + 隐蔽金丝雀探针抓包 + 真实 Diff 字节反核验 |
| **越改越乱、改坏公式与引文** | **4 重本地确定性硬门禁**：秒级锁死大纲、图/表/编号公式主体哈希、引文首次出现顺序、字数厚度与 AI 紧绷词 |

---

## 整体架构

采用 **“一套唯一流水线 + 六大解耦子系统”** 架构，所有审查维度共享完全一致的底层引擎：

```mermaid
flowchart LR
    A["1. 维度注册表<br/>dimensions/*.json"] --> B["2. 无损拆分与盲化<br/>splitter.py"]
    B --> C["全新并发盲审子Agent<br/>(真双盲 / 主控质询 / 金丝雀)"]
    C --> D["3. 5重防偷懒守卫<br/>guards.py"]
    D --> E{"开启 Codex 联席?"}
    E -- 是 --> F["4. Codex 零拷贝批审<br/>codex_bridge.py"]
    F --> G["主Agent独立终裁并改文<br/>(不甩锅、全权担责)"]
    E -- 否 --> G
    G --> H["真实Diff反核验 +<br/>4重本地确定性门禁"]
    H --> I["5. 程序化3/4列过程表<br/>ledger.py"]
    I --> J["6. 验收状态机<br/>acceptance.py<br/>fixed:N / clean:K"]
    J -- 未达标/下一维度 --> B
    J -- 验收通过 --> K["封卷交付"]
```

---

## 内置五大正交审查维度（MECE，零改代码可扩展）

所有维度均通过 `skills/deep-loop/dimensions/*.json` 与 `prompts/*.md` 声明式注册，支持 `cli.py dim list|show|validate|add|remove` 随时增删改：

| 维度 ID | 中文名称 | 默认粒度 | 审查姿态 | 金丝雀探针 | 核心关注点 | 挂载本地门禁 |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `fact` | 正确性与全局一致性 | `paragraph` | `neutral` | ON | 数值/公式 Python 复算、穿透一手工程真源、跨章零冲突、删无依据估算 | `convention`, `regression` |
| `content` | 结构、逻辑主线与去冗纯净 | `section` | `interrogative` | ON | 紧扣主线大刀删冗、严守各章防剧透边界、清除过程/AI/历史痕迹、去说明书腔 | `convention`, `regression`, `compression` |
| `readability` | 可读性与去 AI 腔润色 | `paragraph` | `interrogative` | OFF | 拆超长憋气句与砖块段、成批参数归表、去机械跨章报幕与模板雷同、清 AI 紧绷词 | `convention`, `regression`, `compression`, `readability` |
| `figure` | 图表质量、真实性与价值审查 | `chapter` | `interrogative` | OFF | 强制逐图 `read_file` 看图、拷问数据溯源与删废图、核查错指箭头与视觉统一 | `convention` |
| `citation` | 参考文献真实性与精准适配 | `section` | `neutral` | OFF | 核验真实可检索、位置精准支撑、排查 7 类漏引缺口、校验编号单调无断号 | `convention`, `regression` |

---

## 程序化过程记录表（严禁手写）

每轮结束由 `cli.py finalize` 自动渲染 Markdown 全量逐单元过程表，严格追踪每一处修改与保留依据：

- **纯主/子 Agent 模式（默认 3 列）**：
  `| 1. 论文原内容（单元ID与原文） | 2. 子Agent评审意见 | 3. 主Agent最终裁决与真实修改 |`
- **Codex 联席模式（自动扩展 4 列）**：
  `| 1. 论文原内容（单元ID与原文） | 2. 子Agent评审意见 | 3. Codex独立判断 | 4. 主Agent最终裁决与真实修改 |`

---

## 快速安装

本仓库同时兼容 **标准 Agent Skill** 与 **Antigravity Plugin** 两种形态，仅需 **Python 3.10+**，无需 `pip install` 任何第三方依赖。

### 方式 1：作为 Skill 安装（推荐，兼容 Antigravity / Claude Code / Codex / Cursor）

```bash
git clone https://github.com/SillageNULL/loop_review_skill.git
```

将 `skills/deep-loop` 复制到你的 Agent Skills 目录：

- **Antigravity（全局）**：`~/.gemini/config/skills/deep-loop`（Windows: `%USERPROFILE%\.gemini\config\skills\deep-loop`）
- **项目级通用目录**：`<你的项目>/.agents/skills/deep-loop`
- **Claude Code**：`~/.claude/skills/deep-loop`

### 方式 2：作为 Antigravity Plugin 整包使用

仓库根目录自带 [`plugin.json`](plugin.json)，可直接将整个克隆目录放入 `~/.gemini/config/plugins/deep-loop/`。

### 方式 3：运行内置自测验证环境

```bash
python skills/deep-loop/tests/self_test.py
```

你将看到全部 5 套攻防与端到端测试输出 `ALL 5 SELF-TEST SUITES PASSED (100% GREEN)`。

---

## 使用方式

### 1. 对话自然语言点单（推荐）

安装后直接在对话中用自然语言下达指令，主 Agent 会自动读取 `SKILL.md` 并驱动整条流水线：

- **定次验收（`fixed:N`）**：  
  > “使用 `deep-loop` 对 `thesis.md` 执行 1 次可读性检查。”
- **达标验收（`clean:K`）**：  
  > “使用 `deep-loop` 检查论文正确性，要求连续 1 轮零修改验收通过。”
- **多维度串联队列**：  
  > “使用 `deep-loop` 先跑 1 轮内容逻辑去冗，再跑 1 轮可读性润色，最后把正确性跑到连续 1 轮零检出。”
- **开启 Codex 联席（按需激活，未提及默认关闭）**：  
  > “使用 `deep-loop` 带上 Codex 联席检查第 1～6 章正确性，输出 4 列过程表。”

### 2. CLI 核心命令速查

唯一入口：`python skills/deep-loop/engine/cli.py`

```bash
# 1) 查看与管理审查维度
python skills/deep-loop/engine/cli.py dim list
python skills/deep-loop/engine/cli.py dim show readability

# 2) 秒级本地确定性体检（不消耗任何 Token）
python skills/deep-loop/engine/cli.py gate \
  --target path/to/thesis.md \
  --gates all \
  --stop-heading "# 第7章"

# 3) 初始化任务队列（支持定次 fixed:N、达标 clean:K 与 --codex）
python skills/deep-loop/engine/cli.py init \
  --target path/to/thesis.md \
  --work-dir path/to/review_logs \
  --dimensions content:fixed:1 readability:fixed:1 fact:clean:1 \
  --stop-heading "# 第7章"

# 4) 拆分脱敏打包 -> 校验子Agent -> （可选Codex打包/入库）-> 终态Diff核验、门禁与渲染过程表
python skills/deep-loop/engine/cli.py prepare --work-dir path/to/review_logs [--questions questions.json]
python skills/deep-loop/engine/cli.py verify-sub --work-dir path/to/review_logs --dispatch-log dispatch_log.json [--skip-transcript-check]
python skills/deep-loop/engine/cli.py finalize --work-dir path/to/review_logs --decisions main_decisions.json
```

> **跨平台兼容性说明**：
> - 核心流水线、维度管理、盲化拆分、质询答辩拦截、金丝雀探针、真实 Diff 反核验、4 重确定性门禁与 3/4 列过程表**完全跨 Agent 平台通用**；
> - `verify-sub` 的原生 `transcript.jsonl` 血缘/同模/读图验真默认对接 Antigravity 会话日志目录；在无同类日志格式的其他 Agent 平台使用时可附加 `--skip-transcript-check`；
> - Codex 联席模式（4 列）需用户本机配置支持批量只读评审的 Codex MCP 服务。

---

## 自定义扩展新维度

新增任意审查方向（例如 `terminology` 术语一致性或 `english_polish` 英文润色）**无需修改任何 Python 引擎代码**：

1. 在 `skills/deep-loop/dimensions/prompts/` 下新增 `<id>.md` 编写审查准则；
2. 编写一份符合 `dimensions/_schema.json` 的配置 JSON，执行注册并校验：
   ```bash
   python skills/deep-loop/engine/cli.py dim add --config my_dim.json
   python skills/deep-loop/engine/cli.py dim validate
   ```

---

## 目录结构

```text
loop_review_skill/
├── README.md                              # 项目说明文档
├── LICENSE                                # MIT 开源协议
├── plugin.json                            # Antigravity Plugin 元数据（可选整包导入）
├── .github/workflows/test.yml             # 跨平台（Ubuntu/Windows）自动自测 CI
└── skills/
    └── deep-loop/
        ├── SKILL.md                       # Skill 总控指令
        ├── dimensions/                    # 声明式审查维度注册表（5大MECE维度 + Schema）
        │   ├── _schema.json
        │   ├── fact.json / content.json / readability.json / figure.json / citation.json
        │   └── prompts/*.md
        ├── engine/                        # 零依赖核心引擎
        │   ├── cli.py                     # 唯一命令行入口
        │   ├── registry.py                # 维度注册与别名解析
        │   ├── splitter.py                # 字节无损多粒度拆分与盲化脱敏
        │   ├── guards.py                  # 5重防偷懒守卫与真实Diff反核验
        │   ├── codex_bridge.py            # 可选Codex零拷贝整章批审桥接
        │   ├── ledger.py                  # 3列/4列过程记录表渲染器
        │   ├── acceptance.py              # 定次/连续达标验收状态机
        │   └── gates/                     # 4重本地确定性硬门禁
        │       ├── convention_gate.py     # 约定/图表公式单调/公式哈希/防占位词
        │       ├── regression_gate.py     # 终态防回退回归守卫
        │       ├── compression_gate.py    # 学术厚度防过删护栏
        │       └── readability_gate.py    # 句长/砖块段/AI紧绷词定量门禁
        └── tests/
            └── self_test.py               # 5大攻防与端到端全自动自测套件
```

## License

[MIT](LICENSE) © 2026 SillageNULL
