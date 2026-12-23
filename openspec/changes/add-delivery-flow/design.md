# Design

## Context

当前仓只有 OpenSpec 脚手架和[输入文档](../../../docs/workflow.md)，没有既有 Python 服务、数据库或业务仓。此 change 规划控制仓本身。文档中的订单服务、仓库 ID、模型别名和环境路径均为可替换的验收样例。本文将使用者交给控制仓的一次交付称为“运行”，与当前这份 OpenSpec 变更分开标识。

## Goals / Non-Goals

- 支持一台 Linux 或 macOS 执行机、任意数量的注册仓、单个变更内按依赖并发。重新开终端后可继续，并能解释某次派发为什么使用某个模型。
- 模型只在授权范围内创作和审查。Python 统一执行权限检查、外部命令、证据核验与状态更新。每一项开发任务均能追溯到负责仓、输入、提交和用例。
- 本期提供本机 demo 及平台适配器协议。暂不实现跨机器接管、管理 UI、替用户创建实际生产账户或自动合并业务 PR。

## Decisions

### D1 · 两种路由分开，所有入口共用状态机

需求路由决定需要哪些材料与审批。模型路由只决定一次工作的执行模型。将两者分开，避免更改模型引起 PRD 重审，或把模型选择误当作写入授权。

```mermaid
flowchart TD
  A[Explore] --> B{路由裁决}
  B -->|BLOCKED| A
  B -->|FULL| C[PRD 范围确认]
  C --> D[分仓设计确认与任务汇总]
  D --> E{Spec Gate}
  B -->|LITE_PROPOSE| F[单仓 Propose]
  F --> E
  E -->|通过| G[确认计划]
  B -->|LITE_DIRECT| H[确认精简任务]
  G --> I[Dev 按任务派发]
  H --> I
  I --> J{Dev Gate}
  J -->|通过| K[联调与 QA]
  K --> L[独立发布批准]
  L --> M[部署与冒烟]
```

`cli.py` 解析命令，`workflow.py` 从当前路由计算允许的动作。`flow check`、`approve`、`run`、`reopen` 和 `archive` 共同检查版本与权限，防止直接调用下游 CLI 绕过主会话。未知事实优先阻断。跨仓或高风险按 FULL，轻量条件全部成立才允许跳过 PRD。直接开发记录 `spec_required=false` 和依据，不写虚假 PASS。

| 路径 | 允许进入开发的材料 | 仍需单独批准 |
| --- | --- | --- |
| FULL | 已批 PRD、设计、正式 Spec PASS、已批执行计划 | 发布计划 |
| LITE_PROPOSE | 探索快照、正式 Spec PASS、一次设计与计划确认 | 发布计划 |
| LITE_DIRECT | 已确认的仓库、路径、任务、用例、命令、回滚和模型策略 | 发布计划 |

`flow status <id> --json` 返回 route、stage、state、revision、受影响仓、证据引用、阻断项和下一条允许命令。命令返回 0 只表示请求已处理，1 表示验证或执行失败，2 表示输入或阶段不允许。等待审批时必须读取 state。

### D2 · 一份全局变更，按仓维护执行细节

`scope.py` 将注册表中的 `repo_id` 解析到规范化的 Git 根目录和具体基线 SHA。多仓同类是正常情况。PRD 直接从 `delivery/<id>/repo-scope.json` 渲染影响表。注册表定义权限上限，需求只能收窄。对同一根目录的别名、路径越界、未注册仓、无归属用例一律报错。

| 数据 | 内容和约束 |
| --- | --- |
| `repo-scope.json` | 仓、access、req_ids、case_ids、职责、禁止项、contract_ids、基线与证据路径。只读仓仅供参考和兼容验证 |
| `cases.json` | 以 case_id 唯一标识用例，绑定 req_id、责任仓、输入、预期、自动或人工、是否必测 |
| `contracts/<id>.yaml` | 提供方、消费方、版本、请求响应、错误、兼容样例及升级顺序 |
| `repos/<repo-id>/` | constraints.md、design.md、tasks.md、plan.md。仅完整路径的可写仓必需 |
| `openspec/changes/<id>/` | proposal、design、tasks 和 specs 差量。全局设计裁决冲突，任务索引由分仓正文生成 |

主会话使用 Explore 与 brainstorming 同次梳理已有资料。`spec.design` 按仓读取当前提交下适用的 AGENTS.md、依赖版本和工程约束。对照契约核对双方语义后确认设计。`spec.tasks` 通过 writing-plans 把每条任务映射到一个仓、一个节点、允许路径、前置任务、验证命令和预期。按任务图判环，避免把跨仓交替依赖误判为仓级死锁。PRD 变更回 PRD，轻量范围扩大回 Explore，细节变更只修订相关 Spec 与后续证据。

`openspec.py` 只用本地固定版本的 CLI。先定位根和同名 change，读取 status 和 instructions，再校验严格模式退出码与目标结果。OpenSpec 原生产物检查与自有的计划一致性检查分别保留回执。仅编排器可回写进度复选框，任务正文重新计算摘要时仅忽略已登记进度变化。

### D3 · 策略快照与实际派发分开持久化

在确认计划时冻结仓库、任务、节点、允许模型集合、长期规则及解析出的非敏感模型 ID。可选模型在选中时核验是否已配置、获授权且可用。发现别名被改指向时停止该次派发，要求更新策略并重新确认计划。每次启动前只允许在批准集合内选模型。把模型写死到业务角色会使两个后端仓无法独立配置。

```toml
[routing]
default = "general"
dev_override_allowlist = ["coding", "query", "regression", "special"]

[routing.nodes]
"dev.implement" = "coding"
"spec.design" = "design"

[repos.order-query.nodes]
"dev.implement" = "query"
"dev.test" = "regression"
```

以上仅为路由片段，完整别名和环境变量见[工作流 §6.2](../../../docs/workflow.md)。模型别名先按下表解析，再由 `models` 映射到 ID。命中的规则无效则失败，只有规则缺省才查下一层。路由 Gate 和独立审查用专用模型，逐仓审查可配 `gate.dev`，开发覆盖参数不得修改它们。

| 优先顺序 | 输入 | 记录来源 |
| --- | --- | --- |
| 1 | 本次任务、节点与尝试的授权覆盖 | override |
| 2 | 仓库规则中的完整节点 ID | repo_node |
| 3 | 全局节点规则 | node |
| 4 | 全局默认 | default |

`flow plan order-status-filter dev` 只预览。`flow run order-status-filter dev --model-for T-02=special` 仍调度整个就绪集合。增加 `--task T-02` 才限定本次只跑该任务。多个可选节点用 `--node` 消歧。批量参数先整批检查，再登记未就绪任务的选择，防止部分生效。

| 任务 | 仓和节点 | 前置 | 预期值及来源 |
| --- | --- | --- | --- |
| T-01 | order-query · dev.implement | 无 | query · repo_node |
| T-02 | order-entry · dev.implement | 无 | special · override |
| T-03 | order-query · dev.test | T-01 | regression · repo_node |
| T-04 | order-entry · dev.implement | T-02 | coding · node |

同一请求可派发多项任务。请求幂等键由 `change_id + request_id` 关联请求参数摘要和多条派发，重放同请求优先返回原集合，参数不同则冲突。单项另以 `change_id + plan_revision + repo_id + work_item_id + node_id + attempt` 唯一定位。若节点为 Spec，工作项用仓库及阶段版本标识。选择消费与创建 jobs 在同一事务提交。重启查回原 dispatch_id 和实际模型，新尝试清除旧选择影响。切换模型只能新建线程并交接已验证的上下文。

### D4 · Python 独占状态写入和证据登记

沿用[原稿 §7](../../../docs/workflow.md)的十张表，使用 MySQL 8.4、InnoDB、utf8mb4、区分大小写的标识和 UTC。单机用本地 change 锁协调进程；共享数据库不代表工作树可在多机恢复。

| 记录 | 不变量 |
| --- | --- |
| runs、stage_runs、transitions | 同一阶段修订最多消费一次。批准和回执引用同一输入摘要；回退分配新修订 |
| repo_scopes、dispatch_choices、jobs | 只读边界不可扩大。选择消费与派发同事务。记录 requested_model、reported_model、来源和进程启动标识 |
| gate_reviews、candidates | 审查 ID 唯一，旧结果不可覆盖新版本。候选指向确切提交和工件集合 |
| resource_leases、rollouts | 共享目标有独占租约和递增令牌，操作 ID 唯一，真实版本可查询 |

在 runs 行上短暂执行 `SELECT … FOR UPDATE`，核验阶段、修订和 run_version，写历史与条件更新，影响行数不为 1 时回滚。模型、Git、构建、测试和平台请求均在事务外执行。死锁只重试短事务。快照和日志在 `.flow/<id>/` 按修订与派发隔离，先落临时文件、原子更名、计算摘要并登记，再核验可读性。凭据按角色单独注入，数据库与发布密钥不可进入工作线程、日志或仓库。

### D5 · 任务级调度与独立审查

`dispatcher.py` 先校验就绪条件，再占用全局并发槽和工作树写锁。每个可写仓一个隔离 worktree，在已确认的 base_commit 上建立 `flow/<id>` 分支。Worker 仅获任务切片，按 RED/GREEN 和验证步骤执行。由 Python 核对路径、未跟踪文件和实际测试，再提交允许变动并记录产物引用。下游依赖任务验收与实际产物版本，整仓审查发生在本仓必需任务完成后。

启动前登记 job，再记录进程组及启动标识，然后发送输入。进程退出码、JSONL 终态和最终输出须相符。超时终止本次进程组，重启先检查存活状态、工作树、Git 和日志，状态不明时等待处置。若进程在提交后、登记前退出，按任务与提交范围对账，禁止无依据重做。

每次正式审查用全新的只读 Codex 线程。父进程提供审查包、对应 Skill、输出 Schema 和独立日志目录，绑定 `review_id/change_id/stage/scope/revision/input_digest`。不采信作者的 PASS。校验每个必查项恰好出现一次、证据可读且版本正确。审查失败记 FAIL，超时或损坏输出记 ERROR，均停留当前阶段。默认最多两轮自动修复，之后人工处理仍需重审。

| 审查范围 | 必需证据 | 放行后的动作 |
| --- | --- | --- |
| Spec | 需求及用例映射、仓内约束、契约、计划、策略、严格校验 | 等待本版计划确认 |
| Dev 单仓 | 准确 HEAD、授权差异、派发记录、干净检出验证、审查发现 | 保留本仓记录 |
| Dev 汇总 | 全部可写仓通过、只读兼容性，多仓另有独立组合报告 | 生成 candidate.json |

### D6 · 候选只构建一次，发布失败先对账

从候选提交独立构建并登记 `release-candidate.json`。测试执行器只接收 `--candidate` 与 `--output`，先运行联调，再比对 QA 中每条冻结用例、候选、实际工件、结论、原始证据与必要见证。使用候选独立的 staging 地址。共享环境从部署至 QA 持有租约，写入校验令牌，失租或版本变化废弃整批报告。任何候选组合改变都废止旧 QA 和发布批准。

发布适配器通过 stdin/stdout 交换 JSON，日志走 stderr。批准对象固定工件、目标、顺序、旧版、冒烟与回滚范围。将变更、发布修订、环境、仓和动作共同组成 operation_id，在调用 start 前写入 rollouts。status 必须只凭 operation_id 可查。响应丢失时暂停后续仓并查询；状态未知不盲目重试。rollback 使用独立 ID 并绑定原操作与获批旧工件。

仅生产全部目标一致且冒烟通过可置 RELEASED。demo 只置 DEMO_VERIFIED。正式 change 归档失败单独重试；轻量直开发只归档交付记录。

## Risks / Trade-offs

- **策略漂移** → 策略和输入版本绑定。变更职责或计划时撤销待用覆盖，模型无权自行改选。
- **复用过期证据** → 根据实际依赖产物递归失效。保持未受影响仓的有效结果，重新审查改变的组合。
- **共享资源冲突** → 无法提供租约隔离或可靠对账的平台只允许在独立环境验证，禁止生产接入。
- **单机故障** → 同时备份状态库、证据目录和 Git 引用。暂不支持自动跨主机接管。
- **流程成本** → 按路径记录受理至 QA 时长、人工投入、等待、重跑、模型与 CI 成本和缺陷；比较同类项目时保留失败样本。

## Migration Plan

1. 新仓无历史数据迁移。先用空库与外部测试库重复执行版本化迁移，验证 doctor、隔离和恢复。
2. 用固定回执完成三条路径及故障注入。再在一次性订单示例仓实跑多模型与 demo 工件，按 A01–A20 保存证据。
3. 真实平台接入前独立演练查询、丢响应、回滚与审批。默认保持 `production_enabled=false`。
4. 控制仓升级失败时停止新派发，核对在途操作，回退至兼容版本并恢复一致快照。已部署业务按批准的旧工件单独回滚，不能只倒退数据库状态。
