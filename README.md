# Delivery Flow

## 1. 项目用途

Delivery Flow（简称 DF）是在一台 macOS 或 Linux 主机上运行的多仓交付编排系统。它把一次需求从探索、PRD、设计与 Spec、隔离开发、联调/QA 到发布归档的完整过程交给 `flow` 控制器管理：

- **状态可恢复**：每次阶段流转、审批、快照、门禁和派发都记录在 MySQL 与 `.flow/<id>/`，重启后按状态续办。
- **产物可追溯**：探索、PRD、范围、契约、设计、任务和发布证据统一放在 `delivery/<id>/`，通过 revision 与一次性确认令牌审批。
- **审查相互独立**：Route/Spec/Dev Gate 由控制器派发独立只读审查会话，作者线程不能自审；审查结果写入只读日志。
- **开发隔离**：每个可写仓使用独立 Git worktree，Worker 只能修改任务授权路径；控制器核对路径、测试、提交和跨仓依赖。
- **多仓与模型路由**：支持多仓范围、跨仓契约、按仓库/节点选择模型别名，并能中断恢复和按发布顺序回滚。

### 三条交付路径

| 路由 | 适用情况 | 阶段序列 |
| --- | --- | --- |
| `FULL` | 多仓、跨仓契约、高风险或需要完整设计 | `route → prd → design → spec → dev → test → release → deploy → archive` |
| `LITE_PROPOSE` | 单仓、低风险且需要正式规格提案 | `route → prd → spec → dev → test → release → deploy → archive` |
| `LITE_DIRECT` | 单仓、低风险且可省略提案 | `route → dev → test → release → deploy → archive` |

`FULL` 与 `LITE_PROPOSE` 都必须先批准 PRD 才能进入 Spec；`LITE_PROPOSE` 只省略独立 `design`，不跳过 PRD。只有 `LITE_DIRECT` 省略 PRD/Spec，并且必须经过 `route` 确认。

### 边界

- 生产默认关闭，demo/发布适配器只用于验证流程；demo 只能到 `DEMO_VERIFIED`。
- 不自动修改代码、Skill、门禁规则或审批记录；流程改进通过新的 change 落地。
- 不通过手工编辑数据库、`.flow/` 证据或工作树绕过 `flow`。

## 2. 架构

### 2.1 总体结构

```text
Codex 主会话（delivery-flow skill）
        │  读状态、编排、发 flow 命令
        ▼
flow CLI / Python 控制器（src/delivery_flow）
  ├─ 状态机与审批：workflow.py
  ├─ 预检与独立门禁：precheck.py / gates.py
  ├─ 任务派发与恢复：dispatcher.py / spec_author.py
  ├─ Spec 作者与 Gate：以原生 subagent 派发（native.py / codex.py）
  ├─ 仓库与范围：scope.py / git.py
  ├─ OpenSpec 校验与归档：openspec.py / release.py
  └─ 持久化：store.py（MySQL）、core.py（快照/摘要/配置）
        │
        ├─ MySQL：runs / stage_runs / gate_reviews / jobs / candidates / rollouts ...
        ├─ delivery/<id>/：需求与交付输入产物
        └─ .flow/<id>/：冻结快照、审查日志、任务日志、worktree、候选与发布计划
```

### 2.2 状态机与审批

- `route`、`prd`、`design`、`spec`、`release` 通过 `flow check` 后进入 `WAITING`，必须由用户明确确认后执行 `flow approve --confirm-token` 才能推进。
- `flow check` / `flow approve` / `flow run` 前都会校验前序阶段快照、批准、执行基线和配置；缺前序批准不能跳级。
- 每次 `WAITING` 签发一次性 `confirmation.token`；改稿后重新检查会撤销旧令牌并签发新令牌。
- 纠正已批准内容使用 `flow reopen <id> <stage> --reason ...`，不能直接改快照或伪造审批。

### 2.3 独立审查与 subagent

- **Route Gate**：控制器通过只读 `codex exec` 启动独立审查会话。
- **Spec 作者、Spec Gate、Dev Gate、Dev Worker**：控制器通过 `codex.invoke()` 进入 `native.dispatch()`，向 stderr 输出 `event=spawn_agent` 请求，由 Codex 主会话派发原生只读/子代理执行；子代理通过 `flow reply <reply>` 回执。
- 主会话需要按控制器事件的 `task_name`、`model`、`reasoning_effort`、`cwd`、`input`、`prompt`、`schema`、`reply` 派发，禁止用主会话代做或用 CLI 替代原生 subagent。
- 每个日志目录都会保存可审计的 `prompt.md`（可读提示词）、`input.json`（机器输入）、`result.json`、`events.jsonl`。Spec/Dev Gate 的具体提示词、预检 packet 和证据文件列表都可查看。
- 原生子代理支持 `send_message` / `followup_task` / `list_agents` / `wait_agent` / `interrupt_agent`；主会话只在补材料、纠正格式或确认阻塞时交互，不能向审查子代理暗示 PASS 或绕过审批。

### 2.4 执行基线（`baseline.json`）

- 每个 change 在 `delivery/<id>/baseline.json` 维护执行基线：`{"repos": {"<repo_id>": "<完整 SHA 或 ref>"}}`，未列出的仓使用 `workflow.toml` 的 `base_ref`。
- `flow check route` 会解析基线为完整 SHA，随 route 快照冻结并在确认卡展示；它不属于 PRD/Spec 冻结材料。
- 分支前进、切换分支或修改 `base_ref` 不改变已确认基线。
- `spec` 批准后的 `dev`/`test` 阶段修改 `baseline.json` 后执行 `flow baseline <id>`：只更新 `baseline`/`roots`，作废 dev/test/candidate/release 证据和工作树，保留 route/prd/design/spec 批准，不触发 PRD/Spec 重新审批。

### 2.5 交付产物与证据目录

```text
delivery/<id>/
├── explore.md                  # 探索记录
├── route-input.json            # 路由事实（goal/acceptance/repos/risks/...）
├── baseline.json               # 执行基线（route 前确认）
├── prd.md                      # 结构化 PRD（固定章节与表格）
├── cases.json                  # 验收用例（R-xx / TC-xx 映射）
├── repo-scope.json             # 仓库权限、需求/用例归属、禁止路径、契约、证据
├── contracts/<id>.yaml         # 跨仓契约（如有）
├── tasks.json                  # LITE_PROPOSE 精简任务
├── repos/<repo>/               # FULL 逐仓 constraints/design/tasks/plan
└── openspec/                   # proposal.md / design.md / specs/*/spec.md / tasks.md / .openspec.yaml

.flow/<id>/
├── <revision>/                 # route/prd/spec 等冻结快照、scan/strict/baseline
├── reviews/<review_id>/        # Gate precheck/result/prompt.md/events.jsonl
├── spec-authors/<uid>/         # Spec 作者提示词与回执
├── jobs/<dispatch_id>/         # Worker 日志、任务台账、验证证据
├── worktrees/<repo>/           # 隔离 Git worktree（flow/<id> 分支）
├── candidates/<candidate_id>/  # 候选提交与工件
└── release-plan.json / archive.json
```

PRD 使用固定结构化模板：文档信息、需求背景与目标、用户/角色/权限边界、业务规则与约束、需求清单（EARS，固定表头）、场景与验收、与技术需求的差异、待确认事项、仓库影响表。`flow check prd` 会机械校验章节、表头、`R-xx` 唯一性、中文 EARS 表达式和 `R/TC` 映射。

### 2.6 配置与模型路由

- `workflow.toml` 配置仓库、模型别名、节点路由、并发、重试、发布适配器、`base_ref` 等。
- `.env` 保存模型 ID 和数据库/发布凭据；密钥不会被写入日志或输出。
- 模型解析优先级：`override > repo_node > node > default`；`dev.*`、`spec.*`、`gate.*` 可按仓库覆盖。
- `flow plan <id> dev` 预览任务、节点、仓库、模型别名和来源；`flow run <id> dev --model-for T-02=special` 可做任务级覆盖（须在 `dev_override_allowlist`）。

## 3. 使用教程

### 3.1 环境安装

#### macOS 从零启动

使用 Homebrew 安装 Docker CLI、Compose、Colima、Python、Node 和 Git：

```bash
brew install docker docker-compose colima python@3.12 node@22 git
export PATH="$(brew --prefix node@22)/bin:$PATH"
colima start --profile delivery-flow --cpu 2 --memory 2 --disk 12 --activate=false
export DOCKER_CONTEXT=colima-delivery-flow
docker version
docker-compose version
```

#### 安装仓库依赖

在仓库根目录执行：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
npm ci
mkdir -p .deps
git clone --depth 1 --branch v7.1.0 https://github.com/obra/superpowers.git .deps/superpowers
git -C .deps/superpowers describe --tags --exact-match
npm install -g @openai/codex
codex login
cp -n .env.example .env
cp -n workflow.example.toml workflow.toml
chmod 600 .env
```

#### 启动 MySQL 并迁移

本机已有数据卷时保留 `.env` 中的随机口令。新机器首次启动前填写 `.env` 的 `FLOW_DB_PASSWORD`、`MYSQL_ROOT_PASSWORD`（使用两个不同的随机口令）。默认只绑定 `127.0.0.1:3307`。

```bash
docker-compose config --quiet
docker-compose up -d --wait mysql
docker-compose ps
flow db migrate
flow db migrate        # 第二次迁移应返回空 applied
flow doctor
```

外部 MySQL 跳过容器步骤，设置 `.env` 中的 `FLOW_DB_HOST`、`FLOW_DB_PORT`、`FLOW_DB_NAME`、`FLOW_DB_USER`、`FLOW_DB_PASSWORD`（远程连接另设 `FLOW_DB_CA`），先用有 DDL 权限账号执行 `flow db migrate`，再用运行账号 `flow doctor`。

停机保留卷：

```bash
docker-compose down
colima stop --profile delivery-flow
```

### 3.2 配置模型、仓库与运行环境

在 `workflow.toml` 注册模型别名并按仓库/节点选择。示例（delivery-flow 自身）：

```toml
[models]
delivery_astra = "FLOW_DELIVERY_ASTRA_MODEL"
delivery_luna = "FLOW_DELIVERY_LUNA_MODEL"

[model_efforts]
delivery_astra = "medium"
delivery_luna = "medium"

[repos.delivery-flow]
path = "."
base_ref = "4a510ec594c970884b046062cb324a072d5c4c88"
verify = [["python3", "-m", "compileall", "-q", "src"]]
build = ["python3", "-m", "zipapp", "src", "-m", "delivery_flow.cli:main", "-o", "delivery-flow.pyz"]
artifact = "delivery-flow.pyz"

[repos.delivery-flow.nodes]
"dev.*" = "delivery_luna"
"spec.*" = "delivery_luna"
"gate.*" = "delivery_luna"
```

需要在 Codex 中使用 `spawn_agent` 的原生派发能力；在终端单独运行 `flow check spec` / `flow run dev` 无法创建原生子代理。Codex 主会话需要能读取 `flow` 的 stderr 并派发子代理。

### 3.3 在 Codex 中开始/继续交付

1. 确认当前会话位于 delivery-flow 控制仓，或让全局 `delivery-flow` skill 按「定位控制仓」进入：
   - 优先 `DELIVERY_FLOW_ROOT`；
   - 否则查找 `~/IdeaProjects/delivery-flow` 等含 `workflow.toml` 的目录。
2. 新需求：

   ```text
   $delivery-flow 开始探索 <需求描述>
   ```

   或直接说「开始探索」，控制器会先问需求，再执行 `flow begin <id>`，从 `route` 阶段开始。
3. 继续已有交付：

   ```text
   $delivery-flow 继续交付
   $delivery-flow 继续交付 <id>
   ```

   主会话会列出活跃 change，选定后按当前状态续办。
4. 每个确认节点会展示待确认卡；用户明确确认后再执行 `flow approve`。不要替用户自动确认，也不要把材料变化后的旧令牌复用。
5. `flow begin <id>` 会根据当前 Git 根匹配已注册仓预填候选 `repos`；跨仓会话使用 `flow begin <id> --repo <repo_id>`。探索和 route 阶段仍需要用户确认范围和风险。

### 3.4 命令行流程

`flow status <id> --json` 的 `confirmation.token` 是一次性确认令牌；`flow approve` 必须携带 `--confirm-token <token>`。材料未变化时重复检查保留原令牌；改稿后重新检查撤销旧令牌并签发新令牌。

常用命令：

| 命令 | 用途 |
| --- | --- |
| `flow doctor` | 检查 Python/Node/MySQL/Skill/配置/模型环境 |
| `flow begin <id> [--repo <repo_id>]` | 新建 change，创建 `delivery/<id>/` 模板并预填候选仓库 |
| `flow status <id> --json` | 查看 stage/state/revision/baseline/blockers/evidence/next/history |
| `flow check <id> <stage>` | 校验当前阶段输入、冻结快照、运行预检/独立门禁 |
| `flow approve <id> <stage> <rev> --confirm-token <token>` | 用户确认后推进阶段 |
| `flow run <id> spec.design\|spec.tasks --repo <repo>` | 派发 Spec 作者子代理起草 |
| `flow run <id> dev [--repo/--task/--node/--model-for/--request-id]` | 派发 Dev Worker 并运行 Dev Gate |
| `flow run <id> test` / `flow run <id> deploy` | 执行联调/QA 与发布 |
| `flow baseline <id>` | 更新执行基线，仅作废 dev/integration 证据 |
| `flow reopen <id> <stage> --reason '...'` | 回退已确认内容重走流程 |
| `flow archive <id>` | 归档交付与 OpenSpec 行为基线 |

### 3.5 测试与 demo

```bash
source .venv/bin/activate
flow --help
npm run check
python -m unittest discover -s tests -v
python tools/demo.py
# 只跑完整路径
python tools/demo.py FULL
# 确认连接的是一次性测试库后，再执行数据库故障注入测试
FLOW_TEST_DATABASE=1 python -m unittest discover -s tests -v
```

demo 在 `.flow/demo-*` 下创建一次性控制仓、两个可写 Git 仓和只读审计仓，使用确定性替身完成流程；验证、打包、工件调用、用例比对和数据库流转均实际执行，演示适配器只写本机记录。

真实模型单次覆盖冒烟会消耗额度。先登录 Codex，选两个不同模型 ID 运行：

```bash
python tools/model_smoke.py <默认模型ID> <临时模型ID>
```

它在临时空仓中请求两次只读结构化结果，记录在 `.flow/model-check`。

### 3.6 失败与恢复速查

- 先执行 `flow status <id> --json`，读取 `blockers`、`history`、`jobs`；再按需查看 `.flow/<id>/reviews/<review_id>/`（`prompt.md`、`precheck.json`、`result.json`、`events.jsonl`、`stderr`）或 `.flow/<id>/jobs/<dispatch_id>/`。
- 修改范围或权限：`flow reopen <id> prd --reason '...'`（轻量路径扩大范围回 `route`）；设计修改回 `design`；任务/模型策略修改回 `spec`；局部实现修复回 `dev` 后重跑 `flow run <id> dev`。
- 保留已批准的上游阶段；修复当前阶段执行问题不重复询问上游确认。
- Spec 因配置或验证命令变化重开后，如果任务定义未变，`flow run dev` 会复用仍可达且任务定义/依赖/日志证据匹配的历史 DONE 提交并重新运行 Dev Gate，不重复执行 Worker，也不会误报 `缺任务差异`。
- 发布部分失败时先按 `operation_id` 用 `flow run <id> deploy` 对账；需要回滚时使用 `flow run <id> rollback`（仅限已批准范围）。
- 归档冲突修复后单独重跑 `flow archive <id>`；demo 只报告 `DEMO_VERIFIED`，不要谎报 `ARCHIVED`。
- 联调、QA 和发布适配器输入见 [工作流第 8 节](docs/workflow.md#8-联调测试与-deploy)。生产需自备支持按操作 ID 查询的适配器，配置 `release.environment=production`、`production_enabled`、`supports_status`、`previous`、`order`、`smoke` 和 `rollback`；发布凭据只通过 `FLOW_RELEASE_TOKEN` 注入，status 必须返回实际 `artifact_id`、`state` 和 `smoke`。演示脚本不可用于生产。

## 4. 例子

### 4.1 轻量直接开发（`LITE_DIRECT`）

```bash
flow begin fix-filter-reset
# 填写探索、范围、用例和精简任务
flow check fix-filter-reset route
flow status fix-filter-reset --json
flow approve fix-filter-reset route 1 --confirm-token <token>
flow run fix-filter-reset dev
flow run fix-filter-reset test
```

### 4.2 轻量提案（`LITE_PROPOSE`）

```bash
flow begin filter-empty-state
# 填写探索、范围、用例和精简 PRD，proposal 设为 true
flow check filter-empty-state route
flow approve filter-empty-state route 1 --confirm-token <token>
# 精简 PRD 批准后再完成同名 OpenSpec 提案和精简任务
flow check filter-empty-state prd
flow approve filter-empty-state prd 2 --confirm-token <token>
flow check filter-empty-state spec
flow approve filter-empty-state spec 3 --confirm-token <token>
flow run filter-empty-state dev
flow run filter-empty-state test
```

### 4.3 完整多仓路径（`FULL`）

```bash
id=order-status-filter
flow begin "$id"
flow check "$id" route
flow approve "$id" route 1 --confirm-token <token>

# 填写 PRD、仓库范围、用例和契约
flow check "$id" prd
flow approve "$id" prd 2 --confirm-token <token>

# 完成全局和分仓设计
flow check "$id" design
flow approve "$id" design 3 --confirm-token <token>

# 补齐分仓计划、任务和规格差量
flow check "$id" spec
flow approve "$id" spec 4 --confirm-token <token>

flow plan "$id" dev
flow run "$id" dev --model-for T-02=special --request-id batch-01
flow run "$id" test
flow check "$id" release
flow status "$id" --json
# 核对 .flow/$id/release-plan.json 和批准版本
flow approve "$id" release 7 --confirm-token <token>
flow run "$id" deploy
flow archive "$id"
```

只跑一项可用 `flow run "$id" dev --repo order-entry --task T-02 --node dev.implement --model-for T-02=special`；不加 `--task` 则调度整个就绪集合。明确 `--request-id` 可在断线后原样重放查询派发集合。

### 4.4 阶段产物示例

- PRD：`delivery/<id>/prd.md` 按结构化模板书写；需求表逐行列出 `R-xx`、actor、中文 EARS，场景表逐行列出 `TC-xx` 与对应需求，`flow check prd` 会校验结构和 `cases.json`/`repo-scope.json` 一致性。
- 任务索引：`delivery/<id>/openspec/tasks.md` 由控制器按 `### Task n: T-xx` 生成可读任务块，展示仓库、节点、需求/用例/契约、依赖、允许路径、完成标准、回滚方式和验证命令，不输出原始 JSON。
- Spec/Dev Gate 提示词：查看对应 `.flow/<id>/reviews/<review_id>/prompt.md`；Worker 提示词在 `.flow/<id>/jobs/<dispatch_id>/prompt.md`。
- 原生派发日志：`spawn_agent` 事件在 stderr，子代理完成后由 `flow reply` 回执；不要手工修改工作树或伪造回执。

## 5. 文档索引与行为规格

阅读顺序：

1. [Proposal](delivery/add-delivery-flow/openspec/proposal.md) 确认目标、能力与范围。
2. [Design](delivery/add-delivery-flow/openspec/design.md) 查看执行架构、模型路由和恢复策略。
3. [Tasks](delivery/add-delivery-flow/openspec/tasks.md) 查看任务与验收方式。
4. [输入文档](docs/workflow.md) 工作流原稿。

| 规格 | 对应原稿用例 |
| --- | --- |
| [交付生命周期](delivery/add-delivery-flow/openspec/specs/delivery-lifecycle/spec.md) | A01、A02、A03、A04、A09 |
| [范围与分仓计划](delivery/add-delivery-flow/openspec/specs/repository-planning/spec.md) | A14、A15、A20 |
| [模型路由](delivery/add-delivery-flow/openspec/specs/model-routing/spec.md) | A16、A17、A18、A19 |
| [任务执行](delivery/add-delivery-flow/openspec/specs/task-execution/spec.md) | A07、A08 |
| [独立裁决](delivery/add-delivery-flow/openspec/specs/independent-gates/spec.md) | A05、A06 |
| [验收与发布](delivery/add-delivery-flow/openspec/specs/candidate-release/spec.md) | A10、A11、A12、A13 |

本次实跑数据和 A01–A20 用例映射见[验收记录](docs/acceptance.md)。

### 效果记录

在 `delivery/<id>/effort.json` 记录人工投入、接管、超时、同币种模型和 CI 账单、返工和漏测。用 `python tools/report.py` 按路径查看从 begin 到 QA 的秒数、审批等待、发布等待、失败与重跑；缺失费用保持 `null`。示例：

```json
{"human_minutes":30,"takeovers":1,"timeouts":0,"model_cost":2.5,"ci_cost":0.5,"currency":"USD","rework":1,"escaped_defects":0}
```

按仓数、需求规模和风险匹配历史对照组，分别比较各路径的人工分钟、端到端耗时、费用和漏测。单列发布等待，保留失败和中途接管记录；demo 只验证流程。

### Superpowers 执行与验收

执行依赖为仓根 `.deps/superpowers` 下的原版 v7.1.0。脚本统一由控制器以 Bash 调用；只检查上游接口可运行 `python -m unittest discover -s tests -p test_superpowers.py -v`（无需 MySQL 或模型额度）。

- **FULL** 在 design 批准后使用 writing-plans 编写分仓计划；所有任务共享的约束放在首个 Task 标题前。**LITE_PROPOSE** 从精简任务生成带 Task 标题的 OpenSpec `tasks.md`。**LITE_DIRECT** 直接执行精简任务。
- **Spec** 调用上游 `task-brief` 检查任务编号和全局 ID；审批冻结整份计划，改动后先 reopen 对应阶段重新确认。
- **Dev** 在每仓独立 worktree 调用 `sdd-workspace` 和 `task-start`；控制器核对路径、测试和提交，再用任务开始时的 BASE 调用 `task-done`。中断后先核对同一派发和提交，已登记完成行不重复追加。
- **审查** 以确认的仓库基线和当前 HEAD 调用 `review-package`；Spec/Dev Gate 由主会话按控制器请求派发原生只读子代理，独立审查读取 review 包、台账、实际测试和干净检出日志。跨仓依赖、只读权限、模型选择、审批和发布由 `flow` 管理。

运行 demo 时，第一行打印临时控制仓目录，其余行打印运行 ID 和路径。进入该目录后可用对应 ID 查看原始证据：

```bash
# 进入 demo 打印的目录，设置 id 为 FULL 对应的运行 ID
cat .flow/"$id"/worktrees/*/.superpowers/sdd/*/progress.md
cat .flow/"$id"/jobs/*/task-start.txt
find .flow/"$id"/dev -name review.diff
```
