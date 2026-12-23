# Delivery Flow

在一台 macOS 或 Linux 主机上，用 `flow` 管理多仓需求、独立审查、任务派发、联调、QA 和发布。运行记录在 MySQL，证据和工作树在当前机器的 .flow。生产默认关闭。

## macOS 从零启动

使用 Homebrew 安装 Docker CLI、Compose 和 Colima。以下命令使用独立的 Docker 上下文，重开终端后重新执行 export。已有 Docker Engine 的机器可以跳过 Colima，使用自己的上下文。Homebrew 单独安装的 Compose 可直接运行 `docker-compose`，Docker Desktop 用户可替换为 `docker compose`。

```bash
brew install docker docker-compose colima python@3.12 node@22 git
export PATH="$(brew --prefix node@22)/bin:$PATH"
colima start --profile delivery-flow --cpu 2 --memory 2 --disk 12 --activate=false
export DOCKER_CONTEXT=colima-delivery-flow
docker version
docker-compose version
```

在仓库根目录执行。首次复制配置，已有配置保留。模型 ID 填入 .env，仓库路径与命令在 workflow.toml 中填写。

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

### 本机 MySQL

本机已完成初始化时，保留 .env 中已有的随机口令，直接运行下方命令。新机器首次启动前填写 .env 的 FLOW_DB_PASSWORD、MYSQL_ROOT_PASSWORD，使用两个不同的随机口令。已有数据卷的账户口令不会随 .env 自动更新。默认只绑定 127.0.0.1:3307。

```bash
docker-compose config --quiet
docker-compose up -d --wait mysql
docker-compose ps
flow db migrate
flow db migrate
flow doctor
```

第二次迁移应返回空 applied。排查启动可用 `docker-compose logs --tail 50 mysql`。停机保留卷。

```bash
docker-compose down
colima stop --profile delivery-flow
```

### 外部 MySQL

跳过容器步骤。在 MySQL 8.4 预建 utf8mb4 库，设置 .env 中的 FLOW_DB_HOST、FLOW_DB_PORT、FLOW_DB_NAME、FLOW_DB_USER、FLOW_DB_PASSWORD，远程连接另设 FLOW_DB_CA 指向 CA 文件。先用有 DDL 权限的账号执行 `flow db migrate`，再以运行账号执行 `flow doctor`。环境变量优先于 .env。备份数据库时同时备份 .flow 和业务 Git 引用。

## 阅读顺序

1. [Proposal](openspec/changes/add-delivery-flow/proposal.md) 确认目标、能力与范围。
2. [Design](openspec/changes/add-delivery-flow/design.md) 查看执行架构、模型路由和恢复策略。
3. [Tasks](openspec/changes/add-delivery-flow/tasks.md) 查看 8 组共 39 项任务及其验收方式。
4. [输入文档](docs/workflow.md) 保留工作流原稿，示例服务仅用于验收。

## 行为规格与追踪

| 规格 | 对应原稿用例 |
| --- | --- |
| [交付生命周期](openspec/changes/add-delivery-flow/specs/delivery-lifecycle/spec.md) | A01、A02、A03、A04、A09 |
| [范围与分仓计划](openspec/changes/add-delivery-flow/specs/repository-planning/spec.md) | A14、A15、A20 |
| [模型路由](openspec/changes/add-delivery-flow/specs/model-routing/spec.md) | A16、A17、A18、A19 |
| [任务执行](openspec/changes/add-delivery-flow/specs/task-execution/spec.md) | A07、A08 |
| [独立裁决](openspec/changes/add-delivery-flow/specs/independent-gates/spec.md) | A05、A06 |
| [验收与发布](openspec/changes/add-delivery-flow/specs/candidate-release/spec.md) | A10、A11、A12、A13 |

本次实跑数据和 A01–A20 用例映射见[验收记录](docs/acceptance.md)。

## 先跑一次演示

使用一次性数据库。demo 在 .flow/demo-* 下创建独立控制仓、两个可写 Git 仓和只读审计仓，使用固定的 Gate 回执和确定性 Worker 替身。Worker 在业务仓先写断言并观察失败，再修改查询和接入代码并运行测试。验证、打包、工件调用、用例比对和数据库流转均实际执行。演示适配器只写本机记录。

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

真实模型单次覆盖冒烟会消耗额度。先登录 Codex，从可用模型中选两个不同 ID，运行 `python tools/model_smoke.py 默认模型ID 临时模型ID`。它在临时空仓中请求两次只读结构化结果，记录在 .flow/model-check。reported_model 为空只说明 CLI 未回传实际 ID。

## Superpowers 执行与验收

执行依赖为仓根 `.deps/superpowers` 下的原版 v7.1.0，安装命令见上方。脚本统一由控制器以 Bash 调用。只检查上游接口可执行 `python -m unittest discover -s tests -p test_superpowers.py -v`，这组测试无需 MySQL 或模型额度。

- **FULL** 在 design 批准后使用 writing-plans 编写分仓计划。把所有任务共享的约束放在首个 Task 标题前。**LITE_PROPOSE** 从精简任务生成带 Task 标题的 OpenSpec tasks.md。**LITE_DIRECT** 依原设计直接执行精简任务，无需 SDD 脚本。
- **Spec** 调用上游 task-brief 检查任务编号和全局 ID。审批冻结整份计划。改动原计划后先 reopen 对应阶段并重新确认。
- **Dev** 在每仓独立的 Git worktree 里调用 sdd-workspace 和 task-start。Worker 只收到上游提取的简报与任务材料。控制器核对路径、测试和提交，再以任务开始时的 BASE 调用 task-done。上游测试成功并且台账的提交区间相符后，MySQL 才登记 DONE。中断后先核对同一派发和提交，已经写入的完成行不会重复追加。
- **审查** 以确认的仓库基线和当前 HEAD 调用 review-package。独立 Dev Gate 读取这个包、台账、实际测试和干净检出日志。跨仓依赖、只读权限、模型选择、审批及发布由 flow 管理。

运行 demo 时，第一行打印临时控制仓目录，其余行打印运行 ID 和路径。进入该目录后，用对应 ID 查看原始证据。不要直接手工调用 task-done，它会写台账。

```bash
# 进入 demo 打印的目录，设置 id 为 FULL 对应的运行 ID
cat .flow/"$id"/worktrees/*/.superpowers/sdd/*/progress.md
cat .flow/"$id"/jobs/*/task-start.txt
find .flow/"$id"/dev -name review.diff
```

## 启动实际需求

在 `workflow.toml` 的 `[models]` 注册别名，按仓库和节点选择别名，再在 `[model_efforts]` 为对应别名填写推理强度，例如 `coding = "medium"`。同一个模型可注册成不同别名，分别指定推理强度。单次 `--model-for` 同时使用所选别名的推理强度。计划预览和每次调用的 `model.json` 都会显示请求值。

逐仓 Dev Gate 可通过 `gate.dev` 选模型别名和它的推理强度。Route、Spec 和默认 Dev Gate 用根级 `route_effort`、`spec_gate_effort`、`dev_gate_effort` 配置。省略时使用 Codex 默认强度。模型冒烟支持 `--default-effort` 和 `--special-effort`。选用模型支持的强度组合。

`dev.*`、`spec.*` 和 `gate.*` 可为一个仓指定同类节点的别名。该仓的精确节点配置优先。单仓 Route 和 Spec Gate 也使用该仓的 Gate 配置。多仓共同的 Route、Spec 和跨仓 Dev Gate 使用全局配置。

`flow run <id> spec.design --repo <repo>` 和 `flow run <id> spec.tasks --repo <repo>` 会在已登记基线的只读检出中启动对应模型。控制器写入该阶段的草稿并记录作者线程，随后仍用 `flow check <id> design` 或 `flow check <id> spec` 检查材料。完整路径在设计阶段运行 `spec.design`，设计确认后在 Spec 阶段运行 `spec.tasks`。轻量提案可在 Spec 阶段运行两者。

若将本仓注册为 `delivery-flow`，可在已有配置里添加下面的别名与节点映射。在 `.env` 中把 `FLOW_DELIVERY_ASTRA_MODEL` 设为 `gpt-6.3-astra`，把 `FLOW_DELIVERY_LUNA_MODEL` 设为 `gpt-6-luna`。

```toml
[models]
delivery_astra = "FLOW_DELIVERY_ASTRA_MODEL"
delivery_luna = "FLOW_DELIVERY_LUNA_MODEL"

[model_efforts]
delivery_astra = "medium"
delivery_luna = "medium"

[repos.delivery-flow.nodes]
"dev.*" = "delivery_astra"
"spec.*" = "delivery_luna"
"gate.*" = "delivery_luna"
```

在 Codex 中输入 `$delivery-flow 开始探索 <需求>`。也可直接按下面的命令走。每次 check 后查看 status 的 stage、state、revision 和 evidence。WAITING 表示需要人核对批准内容，以下示例中的修订号按首次无回退的情况填写。修订后要换成当前值。

WAITING 时 `flow status <id> --json` 的 `confirmation.token` 是一次性确认令牌。`flow approve` 必须携带 `--confirm-token <token>`，且距签发已满 `confirm_gap_seconds`（默认 15 秒，可用环境变量 `FLOW_CONFIRM_GAP_SECONDS` 覆盖）。改稿后重新检查当前阶段，旧令牌立即失效，通过后签发新令牌。下方示例用 `<token>` 表示从当前 status 读取的令牌。

1. `flow begin` 生成 delivery/变更名 下的 explore.md 和 route-input.json。补齐目标、受影响仓、验收和风险。把迁移、权限、资金、隐私、契约变化等风险逐项填到 risks。未确认的问题填 unknowns。可在 author_threads 填入作者线程 ID。
2. 参照 templates 填写 cases.json、repo-scope.json。轻量路径还可直接把范围数组放在 route-input.json 的 scope。base_commit 填 HEAD 时首次检查会替换成注册基线。完整路径补充 prd.md，正文包含需求与用例 ID，影响表自动生成。跨仓契约放 contracts/契约ID.yaml。
3. 轻量任务使用 tasks.json。正式提案用 OpenSpec Propose 创建或续写同名变更，填写 proposal.md、design.md 和 specs 下的行为差量，标明需求与用例 ID。首次 check spec 会在 tasks.md 缺失时生成索引。源任务变化时，控制器会更新自己生成的索引。索引被手工修改且与源任务不符时，检查会提示冲突。
4. 完整路径为每个可写仓准备 repos/仓名 下的 constraints.md、design.md、tasks.md、plan.md。前两者注明适用 AGENTS.md、依赖清单路径。设计写明需求、契约 ID 和契约规范化 JSON（可用 `python -c 'import sys,yaml,json; print(json.dumps(yaml.safe_load(sys.stdin),sort_keys=True,ensure_ascii=False))' < 文件.yaml`）。tasks.md 放一个 JSON 数组，可包在 json 代码块中，格式见 templates/tasks.json。plan.md 使用 [Superpowers 计划模板](templates/plan.md)，每个仓按 tasks.md 数组顺序从 1 编号，标题如 `### Task 1: T-02`。完整示例见 [demo.py](tools/demo.py)。

### 轻量直接开发

```bash
flow begin fix-filter-reset
# 填写探索、范围、用例和精简任务
flow check fix-filter-reset route
flow status fix-filter-reset --json
flow approve fix-filter-reset route 1 --confirm-token <token>
flow run fix-filter-reset dev
flow run fix-filter-reset test
```

### 轻量提案

```bash
flow begin filter-empty-state
# 填写探索、范围和用例，proposal 设为 true
flow check filter-empty-state route
# 完成同名 OpenSpec 提案和精简任务
flow check filter-empty-state spec
flow approve filter-empty-state spec 2 --confirm-token <token>
flow run filter-empty-state dev
flow run filter-empty-state test
```

### 完整多仓路径

```bash
id=order-status-filter
flow begin "$id"
# 完成探索
flow check "$id" route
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

两种轻量路径在 test 后同样执行 release 检查、批准、deploy 和 archive。只跑一项可用 `flow run "$id" dev --repo order-entry --task T-02 --node dev.implement --model-for T-02=special`。不加 --task 则调度整个就绪集合。明确 request-id 可在断线后原样重放查询派发集合，新尝试换新 ID。已登记但未满足依赖的选择会等到对应尝试。

### 失败与恢复

- 先执行 `flow status "$id" --json`。按 jobs 中的日志核对工作树、线程及进程组。原请求查回结果后用 `flow run "$id" dev` 继续。保留越界文件供检查，人工确认并处理后才继续。独立审查 FAIL 看 findings，ERROR 看 reviews 下的 stderr 和 events.jsonl。连续失败超过 max_fix_rounds 后需人工处理并 reopen，审批不能替代复审。
- 增加仓库或改变权限用 `flow reopen "$id" prd --reason '新增索引服务'`。轻量需求扩大用 `flow reopen "$id" route --reason '新增对外接口'`。设计调整回 design，修改任务或模型策略回 spec，重建索引并重新审查。局部修复用 `flow reopen "$id" dev --reason '修复客户端'`，再用 --task 指定需要重做的任务，最后跑全量 dev。
- 联调、QA 和发布适配器的输入见 [工作流第 8 节](docs/workflow.md#8-联调测试与-deploy)。共享 staging 设置 staging.shared 为共享目录，执行器必须核验 token 和实际工件。发布工具按 operation_id 查询，结果不明时再次执行 deploy 对账。部分失败后使用 `flow run "$id" rollback` 按已批范围逆序回滚。归档冲突修复后单独重跑 archive。
- demo 只会到 DEMO_VERIFIED。生产需自备支持按操作 ID 查询的适配器，设置 release.environment、production_enabled、supports_status、previous、order、smoke 和 rollback。status 必须返回实际 artifact_id、state 和 smoke。发布凭据只通过 FLOW_RELEASE_TOKEN 注入生产适配器。演示脚本不可用于生产。

## 效果记录

在 delivery/变更名/effort.json 记录人工投入、接管、超时、同币种模型和 CI 账单、返工和漏测。用 `python tools/report.py` 按路径查看从 begin 到 QA 的秒数、审批等待、发布等待、失败与重跑。缺失费用保持 null。示例字段如下。

```json
{"human_minutes":30,"takeovers":1,"timeouts":0,"model_cost":2.5,"ci_cost":0.5,"currency":"USD","rework":1,"escaped_defects":0}
```

按仓数、需求规模和风险匹配历史对照组，分别比较各路径的人工分钟、端到端耗时、费用和漏测。单列发布等待，保留失败和中途接管记录。demo 只验证流程。
