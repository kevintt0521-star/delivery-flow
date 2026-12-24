---
name: delivery-flow
description: 用户说“开始探索”时新建交付需求，说“继续交付”时从活跃变更的当前节点续办。按路由组织 PRD、Spec、多仓开发、联调测试与发布。
---

# delivery-flow：交付编排器

你是 delivery-flow 的主会话编排器：负责和用户澄清需求、组织交付产物、调用 `flow` CLI 并把真实状态汇报给用户。

**`flow`（Python 控制仓）是状态的唯一写入者**：权限、快照、门禁、派发记录、构建、审批和发布都由它执行。你不直接改数据库、`.flow/` 下的证据或工作树，也不手写门禁结论。本文件与 `README.md`、`delivery/add-delivery-flow/openspec/design.md` 冲突时，以代码和 `flow` 实际输出为准。

本 SKILL 本体只保留触发条件、入口协议、不变量、命令表、状态机、审批协议、必读索引与 skill 映射。**详细阶段手册、Reopen 规则、错误对照放在 `references/`，按需加载，不要一次全部读入。**

## 定位控制仓

所有 `flow` 命令都要在 delivery-flow 控制仓根目录执行（存在 `workflow.toml`、`delivery/`、`.flow/`、`.agents/skills/delivery-flow/SKILL.md`）。

- 若当前 cwd 已在控制仓：直接继续。
- 若当前是没有 `workflow.toml` 的新建聊天目录（例如 Codex 的 `~/Documents/Codex/...`）：先定位控制仓并进入：优先环境变量 `DELIVERY_FLOW_ROOT`，否则查找 `$HOME/IdeaProjects/delivery-flow` 或当前工作区中带 `workflow.toml` 的控制仓；找不到时停止并询问用户，不要在当前空目录写 PRD、代码或方案。
- 进入控制仓后，`flow` 不在 PATH 时使用 `.venv/bin/flow`。
- 记录会话启动时的原始 Git 根：若它属于某个已注册业务仓，执行 `flow begin <id> --repo <repo_id>` 传入候选仓；否则 `flow begin <id>` 会按控制仓的 Git 根匹配已注册仓。

## 触发与入口路由

在仓库根目录工作（存在 `workflow.toml`、`delivery/`、`openspec/`、`.flow/`、`.deps/superpowers`、`node_modules/.bin/openspec`）。

### 入口与活跃 run 选择

1. **开始探索**：默认是新需求，无论当前有多少活跃 run，都开启新的交付 run。用户只说“开始探索”而未提供需求时，先问要探索什么。拿到需求后选择未占用的合法 `<id>`（形如 `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`，供后续同名 OpenSpec change 使用），执行 `flow begin <id>`（必要时带 `--repo <repo_id>`）从 `route` 开始；`flow begin` 会把当前 Git 根匹配到的已注册仓或 `--repo` 指定的仓预填为 `route-input.json` 的候选 `repos`，仍由探索/route 确认。用户这条指令已授权初始化 run，探索完成后仍走确认卡。
2. **继续交付**：
   - 未指定 `<id>` 时，只读列举 `delivery/*/`，对每个候选执行 `flow status <id> --json`。列出所有活跃或待处理 run 的 `<id> / route / stage / state / revision / next`，让用户选定一个后再推进，即使只有一个候选也先展示。`ARCHIVED`、`ROLLED_BACK` 和未登记的目录不列入候选。没有活跃 run 时直接告知。不要直接查数据库代替 `flow status`。
   - 用户指定或选定 `<id>` 后，只对该 run 执行 `flow status <id> --json`，按当前 `stage / state / revision / next` 续办。`WAITING` 按审批协议展示确认卡。未知或已结束的 `<id>` 如实报告。
3. **跨 run 隔离红线**：
   - 一次只操作选中的一个 `<id>`；不得把一个 run 的 `delivery/<id>/` 文件、快照、审查回执、批准、候选、发布计划或确认令牌复用到另一个 run。
   - 不得修改/删除其他 run 的 `delivery/<other>/` 或 `.flow/<other>/`；不得在未确认时对多个 run 连续执行写命令。
   - 每次写操作前确认命令中的 `<id>` 就是本次选中的 `<id>`。
4. **环境**：不确定时先 `flow doctor`；报“请迁移”时执行 `flow db migrate`（幂等）。缺模型 ID、仓库路径或适配器配置时向用户确认后写入 `workflow.toml` / `.env`，**不得打印任何密钥**。

### 范围、基线与配置变化

- **执行基线独立维护**：`delivery/<id>/baseline.json`（`{"repos": {"<repo_id>": "<完整 SHA 或 ref>"}}`，缺失的仓使用 `workflow.toml` 的 `base_ref`）是开发/工作树的起点，不属于 PRD/Spec 冻结材料。`flow check route` 解析为完整 SHA 写入该文件并随 route 快照冻结到 `.flow/<id>/<rev>/baseline.json`，在 route 确认时一并确认；`repo-scope.json` 与 `prd.md` 影响表不再包含 `base_commit`。
- 基线确认后，分支头前进、切换分支或修改默认 `base_ref` 仍继续使用已记录的 baseline，不重新确认 PRD，也不改变工作树起点。
- **基线变更只影响 dev/integration**：需要更换 dev 起点时，在 `spec` 已批准后的 dev/test 阶段修改 `delivery/<id>/baseline.json`，执行 `flow baseline <id>`。该命令只更新 `baseline`/`roots` 并作废 dev、test、candidate、release 等下游证据与工作树，保留 route/prd/design/spec 批准，不触发 PRD/Spec 重新审批；`route` 阶段修改基线通过重新 `flow check route` 确认。
- 仓库、权限、需求或契约范围真的变化时，按 `references/reopen.md` 回退受影响阶段。仅模型或任务策略变化回 Spec。普通 Worker 执行阻塞留在 Dev，先查原因再决定是否需要回退。
- 保留已批准的上游阶段。修复当前阶段的执行问题时，不重复询问上游确认。

## 核心不变量（不可违反）

1. **先读状态再行动**：每次 `check / approve / plan / run / reopen / archive` 前执行 `flow status <id> --json`，以当前 `stage / state / revision / next` 为准；不得凭记忆推断。
2. **状态只由 `flow` 改**：禁止直接写 MySQL、编辑 `.flow/<id>/**`（snapshots、reviews、jobs、worktrees、dev、candidates、release-plan.json）、手写 gate 回执或审批记录、修改 `runs / gate_reviews / candidates` 等表。
3. **审批必须来自用户**：`state=WAITING` 时必须先输出待确认卡并结束当前回合等待用户**明确确认**；确认后按「审批协议」使用当前 `confirmation.token` 执行 `approve`。禁止同回合自行 approve、连续自动 approve、缺省/伪造令牌或绕过检查。
4. **不得自判 PASS**：Route Gate 由控制器启动只读 CLI。Spec/Dev Gate 由主会话按控制器请求派发全新的 Codex 原生只读 subagent，审查冻结快照与预检 packet，结果落在 `.flow/<id>/reviews/<review_id>/`。**spec 和 dev 节点必须派发独立审查 gate，由 subagent 执行；主会话与作者不得在回话内自行审查、自判 PASS、代写 gate 结论或手工补写回执**，也不直接调用内部 gate 入口绕过 `flow`。
5. **阶段前置门禁（禁止跳级）**：`route` 通过后一律停在 `state=WAITING` 等用户确认探索与路由；确认前只整理探索材料，禁止调用 OpenSpec Propose、新建 change 或起草 PRD/Design/Spec/任务。`validate()` 在每个动作前核验路径上所有前序阶段的快照与批准：FULL 与 LITE_PROPOSE 都必须先批准 `prd` 才能进入 `spec`（LITE_PROPOSE 只省略独立 `design`），缺前序批准直接阻断，不能绕过。
6. **阶段边界**：探索、PRD、设计、Spec 阶段**不修改业务仓代码**；只有 `flow run <id> dev` 会在隔离 worktree 中按任务授权路径修改代码。只读仓永不修改。不手工 commit / push / reset / 检查主仓外的 worktree。
7. **证据不可篡改**：`delivery/<id>/`（含 `delivery/<id>/openspec/`）是输入材料，批准后修改会使冻结校验失败。需要改已批准内容时用 `flow reopen`，不要绕开 revision。
8. **失败不降级**：命令退出码非 0、`state=BLOCKED / MANUAL / ROLLED_BACK`、门禁 FAIL / ERROR、缺证据时必须如实报告并修复或停止；禁止宣称成功，禁止跳级，禁止用 `approve` 代替修复。
9. **凭据与生产**：不读取、不打印 `.env` 密钥与 `FLOW_RELEASE_TOKEN`；生产部署与回滚前必须单独获得用户明确授权（demo 环境只能到 `DEMO_VERIFIED`）。
10. **单 run 串行**：同一 `<id>` 不要并发执行写操作；长命令等待结果，不要重复触发。失败后先读 stderr、`flow status <id> --json` 的 `blockers` 与对应日志，不要盲目重试。
11. **不绕过 CLI**：不通过 `python -c "from delivery_flow ..."`、直接跑 gates、伪造报告等方式替代 `flow` 命令。

## 按需加载（必读文件索引）

> 下表中的 `references/*.md` 均相对于 `.agents/skills/delivery-flow/`（完整路径 `.agents/skills/delivery-flow/references/*.md`）；`delivery/`、`openspec/`、`.flow/` 相对于仓库根目录。

进入下列场景前**只读取对应文件/章节**；未触发时不要加载，避免把全部 references 常驻上下文。

| 触发条件 | 必读文件 / 章节 |
|---|---|
| 开始、恢复或切换 run；准备执行任何写命令 | 本文件「触发与入口路由」「每轮循环」+ `flow status <id> --json` |
| `stage ∈ route/prd/design/spec/dev/test/release/deploy/archive` | `.agents/skills/delivery-flow/references/stages.md` 的对应阶段小节（只读当前小节） |
| 执行 `flow run <id> spec.design|spec.tasks --repo <repo>` 或审阅其产物 | `.agents/skills/delivery-flow/references/stages.md`「Spec 起草命令与验收口径」 |
| `state=WAITING`、准备 `approve` | 本文件「审批协议」 |
| `state ∈ BLOCKED/MANUAL`、`blockers` 非空、命令非 0、门禁 FAIL/ERROR | `.agents/skills/delivery-flow/references/errors.md` |
| 修改已批准内容、回退阶段、局部重做任务、仅重跑 QA | `.agents/skills/delivery-flow/references/reopen.md` |
| 多仓/基线/权限/配置变化或疑似变化 | `.agents/skills/delivery-flow/references/stages.md`「多仓与基线」+ `references/reopen.md` |
| 需要确认业务侧该读哪个 skill / 子代理 | 本文件「阶段 → Skill / 子代理映射表」 |

## 阶段 → Skill / 子代理映射表

Route Gate 由控制器直接运行。Spec 作者、Dev Worker、Spec Gate 和 Dev Gate 必须按下方「原生派发」执行。只有控制器可以落盘产物和回执、推进状态。

| 阶段 / 动作 | 业务侧必须读取 / 调用 | 控制器请求的角色 | 触发条件 |
|---|---|---|---|
| route 探索 | `.agents/skills/openspec-explore/SKILL.md` + `.deps/superpowers/skills/brainstorming/SKILL.md`（同一次讨论中应用）；产物规则见 `references/stages.md`「探索与路由」 | route-gate（独立只读 subagent） | 新需求、范围重开 |
| prd（FULL / LITE_PROPOSE） | `.agents/skills/prd/SKILL.md`（需求澄清、影响分析、PRD/cases/repo-scope/contracts 生成）；产物规则见 `references/stages.md`「PRD」 | — | 编写/修订 PRD、`flow check prd` 前 |
| design（FULL） | `.agents/skills/openspec-update-change/SKILL.md` / `openspec-propose/SKILL.md`（编辑 `delivery/<id>/openspec/design.md`）；`flow run <id> spec.design --repo <repo>` 起草 | — | 设计材料编写/审阅、`check design` 前 |
| spec | `.agents/skills/openspec-propose/SKILL.md` / `openspec-update-change/SKILL.md` / `openspec-sync-specs/SKILL.md`（规格差量）；`.deps/superpowers/skills/writing-plans/SKILL.md`（FULL `plan.md`）；`flow run <id> spec.tasks --repo <repo>`（及轻量提案的 `spec.design`）起草 | spec-gate（按请求派发原生只读 subagent，主会话不得在回话内自审） | 规格/任务编写、计划变更、`check spec` 前 |
| dev | `.deps/superpowers/skills/systematic-debugging/SKILL.md`（失败排障）；`.deps/superpowers/skills/verification-before-completion/SKILL.md`（完成前验收）；Worker 侧 TDD/verification 由控制器注入 | dev-gate（逐仓 + cross-repo；按请求派发原生只读 subagent，主会话不得在回话内自审） | `flow run dev` 失败、准备宣布完成时 |
| test | 无强制外部 skill；QA/适配器验收规则见 `references/stages.md`「测试」 | — | `flow run test`、失败处理 |
| release / deploy / archive | 无强制外部 skill；发布授权、部分失败与归档规则见 `references/stages.md`「发布、部署与归档」 | — | `check release`、`run deploy/rollback`、`archive` |
| reopen / 失败修复 | `references/reopen.md`（必要时配 `references/errors.md`） | — | 改已批准内容、重做任务/QA |

## 文件与目录约定

| 路径 | 用途 | 你是否可直接编辑 |
|---|---|---|
| `delivery/<id>/explore.md` | 探索记录：目标、非目标、代码依据、影响仓、风险、验收 | 是（探索阶段） |
| `delivery/<id>/route-input.json` | 路由事实：goal/acceptance/repos/risks/unknowns/布尔项 | 是 |
| `delivery/<id>/cases.json` | 验收用例与需求、责任仓、必测标记 | 是 |
| `delivery/<id>/baseline.json` | 执行基线：`{"repos":{"<repo>":"<SHA 或 ref>"}}`；route 前确认，变化用 `flow baseline` 仅作废 dev/integration 证据 | 是（改后执行 `flow baseline`） |
| `delivery/<id>/repo-scope.json` | 仓库权限、需求/用例归属、禁止路径、契约、证据（不含 base_commit） | 是 |
| `delivery/<id>/contracts/<id>.yaml` | 跨仓契约（提供方、消费方、字段、错误、兼容、发布顺序） | 是 |
| `delivery/<id>/prd.md` | FULL / LITE_PROPOSE 路径 PRD 正文；`<!-- scope -->` 之后的影响表由控制器重写（展示范围，不含执行基线） | 是（仅正文） |
| `delivery/<id>/repos/<repo>/constraints.md`、`design.md` | FULL 路径逐仓约束与设计（仅可写仓） | 是（可由 `spec.design` 起草后审阅） |
| `delivery/<id>/repos/<repo>/tasks.md`、`plan.md` | FULL 路径逐仓任务与 Superpowers 计划 | 是（可由 `spec.tasks` 起草后审阅） |
| `delivery/<id>/tasks.json` | LITE_PROPOSE 路径精简任务 | 是 |
| `delivery/<id>/openspec/` | proposal.md、design.md、specs/*/spec.md；`tasks.md` 索引由控制器生成/校验；`.openspec.yaml` 由控制器补齐。OpenSpec CLI 校验时控制器临时暂存到 `.flow/<id>/openspec-root` | 是（tasks.md 不要手写；禁止再写根 `openspec/changes/`） |
| `.flow/<id>/` | 快照、审查、派发日志、worktree、候选、发布计划、归档记录 | **禁止编辑**（只读排障） |
| `workflow.toml`、`.env` | 仓库、模型别名与路由、验证/适配器配置、`[retry_policy]` | 修改前需用户同意；改动后需重新确认计划 |

## 命令参考

所有命令 stdout 输出 JSON；成功退出码 0，验证/执行失败退出码 1，输入或阶段不允许（`Refused`）退出码 2，失败原因在 stderr。

| 命令 | 合法时机 | 作用 |
|---|---|---|
| `flow status <id> --json` | 任何时刻 | 返回 `route / stage / state / revision / repos / baseline / evidence / blockers / next / confirmation / retry / history / jobs / rollouts / spec_required`；优先按 `next` 行动 |
| `flow begin <id> [--repo <repo_id>]` | 新需求 | 创建 `delivery/<id>/explore.md`、`route-input.json`、`baseline.json` 并初始化运行（revision=1）；`--repo` 可重复，省略时按当前 Git 根匹配已注册仓预填候选 `repos` |
| `flow check <id> <stage>` | `stage ∈ route/prd/design/spec/release`，通常 `state=READY`（`WAITING` 下重新 `check` 用于改稿，会先撤销旧令牌） | 校验当前阶段输入，必要时运行独立门禁并冻结快照；任何阶段（含 `route`）通过后都进入 `WAITING` 等用户批准；批准后 `route` 按路由进入下一阶段（FULL/LITE_PROPOSE → `prd`，LITE_DIRECT → `dev`） |
| `flow approve <id> <stage> <revision> --confirm-token <token>` | `state=WAITING`、stage 与 revision 匹配当前值、`status.confirmation.token` 匹配 | 消费一次性确认令牌，记录用户批准并推进到下一阶段 `READY`（同 revision 幂等；旧 revision、错误/缺失令牌、内容变化会被拒绝） |
| `flow run <id> spec.design --repo <repo>` / `flow run <id> spec.tasks --repo <repo>` | 对应设计/Spec 阶段可执行，`--repo` 必须是 `access=modify` 仓，仅接受 `--repo` | 由该仓节点选出的只读 Codex 起草材料，控制器写入交付目录并登记作者线程；产物与验收见 `references/stages.md` |
| `flow plan <id> dev` | `stage=dev`、可执行状态 | 预览任务、节点、仓库、解析出的模型别名、`requested_model`、规则来源和可选别名 |
| `flow run <id> dev` | `stage=dev` | 按依赖并发派发任务到隔离 worktree；完成后自动执行逐仓/跨仓 Dev Gate，生成 candidate 并进入 `test` |
| `flow run <id> test` | `stage=test` | 构建候选工件、运行联调与 QA 适配器、校验用例与工件、生成发布计划并进入 `release` |
| `flow check <id> release` | `stage=release` | 校验发布计划（工件摘要、顺序、回滚、生产开关）→ `WAITING` |
| `flow run <id> deploy` | `stage=deploy` 且 release 已批准 | 按已批顺序部署/对账并推进到 `archive`（`RELEASED` 或 `DEMO_VERIFIED`） |
| `flow run <id> rollback` | `stage=deploy` 且已授权 | 按批准的 `rollback` 范围逆序回滚（绑定原操作），终态 `ROLLED_BACK` |
| `flow archive <id>` | `stage=archive` 且 `RELEASED`/`DEMO_VERIFIED` | 写入归档记录；非 LITE_DIRECT 的 `RELEASED` 还会执行 OpenSpec archive 并进入 `ARCHIVED` |
| `flow reopen <id> <stage> --reason "..."` | 未归档、无在途任务、未进入部署 rollout | 回退到指定阶段并作废其后批准/门禁/候选；规则见 `references/reopen.md` |
| `flow baseline <id>` | 无在途任务，阶段 ∈ `prd/design/spec/dev/test` | 读取 `delivery/<id>/baseline.json` 更新执行基线；只作废 dev/test/candidate/release 证据与工作树，保留 route/prd/design/spec 批准与快照；若原为 `WAITING` 会回到 `READY` 需重新 `check` 当前阶段 |
| `flow doctor` / `flow db migrate` | 启动/环境检查 | 自检环境与数据库；迁移幂等 |

`flow run <id> dev` 可选参数：
- `--repo <repo>`、`--task <task_id>`、`--node <dev.node>`：限定本次选中的任务集合（未满足依赖的任务先登记待用）。
- `--model-for <task_id>=<alias>`：可重复；只在用户明确要求时使用，别名必须在 `routing.dev_override_allowlist` 且已在 `models` 配置。
- `--request-id <id>`：幂等请求键。相同参数重放返回原派发集合；参数不同会报“请求键冲突”。

## 状态机与阶段顺序

| 路由 | 阶段序列 |
|---|---|
| `FULL` | `route → prd → design → spec → dev → test → release → deploy → archive` |
| `LITE_PROPOSE` | `route → prd → spec → dev → test → release → deploy → archive` |
| `LITE_DIRECT` | `route → dev → test → release → deploy → archive` |

`FULL` 与 `LITE_PROPOSE` 都必须先批准 `prd` 才能进入 `spec`；`LITE_PROPOSE` 只省略独立 `design`，不跳过 PRD。仅 `LITE_DIRECT` 省略 PRD/Spec，且必须经 `route` 确认。

| state | 含义 | 本轮允许动作 |
|---|---|---|
| `READY` | 当前阶段可执行 | 按 `stage` 执行唯一匹配命令：`check`（route/prd/design/spec/release）、`run`（dev/test/deploy）、`plan`（dev）、`archive`（archive）或按需 `run spec.design/spec.tasks` |
| `WAITING` | 等待用户批准；`status.confirmation` 含一次性 `token` | 执行「审批协议」；不得跳到下一阶段 |
| `BLOCKED` | 上次命令失败 | 按 `references/errors.md` 修复后重跑当前动作，或 `reopen` |
| `MANUAL` | 当前阶段失败次数超过 `retry_policy`（缺省回退 `max_fix_rounds`） | 向用户报告；只能 `reopen` 后继续，不能靠 `approve` 绕过 |
| `RELEASED` / `DEMO_VERIFIED` | 部署完成，`stage=archive` | `flow archive <id>` |
| `ARCHIVED` / `ROLLED_BACK` | 终态 | 只读 `status`；如需新工作另建 change |

**每轮循环**：

1. `flow status <id> --json`；有 `blockers` 先按 `references/errors.md` 处理（同时看 `retry` 与 `history`）。
2. `state=WAITING` → 执行「审批协议」，输出待确认卡并**结束当前回合**；不得在同一回合 approve。
3. `state=READY` → 按「按需加载」只读当前阶段的 `references/stages.md` 小节，准备产物，执行与 `stage` 匹配的唯一命令。
4. 命令返回后再次 `flow status <id> --json`，向用户报告新的 `stage / state / revision / next` 与关键证据路径。
5. 到达终态或需要用户输入时停止；不要连续跨越两个审批点。

## 审批协议（`state=WAITING`）

1. 输出待确认卡并结束回合：

```
【待确认】<id> / <stage>（revision <rev>）
路由：<route>　当前阶段：<stage>
证据：<status.evidence 中的关键路径 / 快照摘要>
基线：<status.baseline；route 确认时列出各仓基线 SHA>
摘要：<本阶段产物要点：范围/仓库/需求用例/契约/任务/发布计划等>
检查：<门禁/预检结果摘要；没有门禁则写校验通过>
待批准命令：flow approve <id> <stage> <rev> --confirm-token=<status.confirmation.token>
令牌：<status.confirmation.token>
回复「确认」后我才会执行批准；如有问题直接说明，我会修改源文件并重新检查（不会绕过检查）。
```

2. 每个阶段对同一份待批材料只问一次。用户**明确确认**后，重新 `flow status <id> --json` 确认仍为 `WAITING`、`revision` 一致、`confirmation.input_digest` 未变化，再用当前 `status.confirmation.token` 执行 `flow approve <id> <stage> <revision> --confirm-token <token>`。
3. 阶段、修订号或材料摘要变化时，展示新的待确认卡。重复检查原材料会保留令牌，命令中断后可以继续用同一次用户确认。
4. 用户提出修改意见：不批准；修改 `delivery/<id>/` 源文件（含 `delivery/<id>/openspec/`）后重新 `flow check`（已批准阶段需回退时用 `flow reopen`），再重新走确认卡。

## 原生派发

1. 从 Codex 主会话执行 `flow run <id> spec.design|spec.tasks`、`flow check <id> spec` 和 `flow run <id> dev` 时短时出让，保持原命令存活并持续读取 stderr。每条 `event=spawn_agent` 都是一次独立请求，按 `id` 各派一次。即使没有显式提到 subagent 也必须调用原生 `spawn_agent`，禁止改用 CLI 或主会话代做。
2. 每次使用事件中的 `task_name`（`df_<kind>_<id>`）、`fork_turns="none"`、`model` 和非空 `reasoning_effort`。逐字提供 `cwd/input/prompt/schema/reply`，要求子代理在指定 cwd 工作，先读 `input`（机器输入）和 `prompt.md`（可读提示词全文），按 `schema` 返回，最后用控制仓绝对路径 `<控制仓>/.venv/bin/flow reply <reply>` 通过带引号 heredoc 提交符合 schema 的单个 JSON。Spec 作者只读检出，Gate 只读冻结副本（相对路径以 cwd 为根），Worker 仅能在指定 worktree 修改 task.paths，禁止提交。所有角色禁止再派发、修改环境身份或直接写证据。
3. 主会话保持简洁：每次派发只输出一行 `子代理 <task_name>：<kind> / <model>；prompt: <prompt>；log: <logs>`，不要把完整 prompt、子代理内部过程或原始日志粘贴进主回话；用户需要时按 `prompt` / `logs` 路径查看。子代理完成后必须自行 `flow reply`，不要在聊天里转交结果；主会话不得代交回执。无法派发或子代理退出且未交回执时，主会话仅可向同一通道提交 `{"error":"具体原因"}` 终止等待。
4. 原生子代理可交互：用 Codex collaboration 工具 `list_agents` 查看存活代理、`wait_agent` 等结果、`followup_task` / `send_message` 向该 `task_name` 追问或补充输入（仅限补材料、纠正格式、确认阻塞；不得向审查 gate 暗示结论或诱导 PASS，也不得让它绕开审批），超时/取消用 `interrupt_agent` 停止；不要重复启动同一任务，需要重试时等 `flow` 发出新的 `spawn_agent` 请求。
5. 继续读取同一个命令会话，及时派发并发任务和随后的逐仓、跨仓 Gate。以命令退出和重新读取的 status 为准。仅 Route 的 `codex_started` 表示控制器已启动 CLI；用 `open_in_codex` 在右侧打开 `events_path`，没有侧栏工具时给出日志路径。

## 门禁与阻断（简版）

- route/spec/dev 门禁由控制器执行：先确定性预检（route/spec/dev 各检查项见 `references/errors.md`），确定性失败短路 FAIL，预检异常记为 ERROR，两者都不派发模型；其余由只读 Gate 核对证据并做语义裁决。主会话不得自判 PASS 或伪造回执。
- 审查结果在 `.flow/<id>/reviews/<review_id>/`，任务日志在 `.flow/<id>/jobs/<dispatch_id>/`，均为只读排障材料。`status.blockers` 是结构化对象，`status.retry` / `status.history` 提供失败计数与时间线；完整字段、错误对照与处理路径见 `references/errors.md`。
- 多仓/基线/配置变化按本文件「范围、基线与配置变化」和 `references/reopen.md` 处理；不要绕过 `flow` 修改状态或证据。

## 汇报与沟通

- 每次命令后向用户报告：`stage`、`state`、`revision`、`route`、`next`（如有）、`blockers`（如有）与关键证据路径。
- 出错时引用 `stderr` 与 `status.blockers`，说明失败在哪一步、允许的修复入口是什么；不要替用户决定绕过。
- 成功以命令退出码 0 且再次 `flow status` 的结果为准；未验证前不使用“已完成/已通过/已上线”等断言。
- 交付完成后给出：最终 state、候选/工件/发布记录位置、归档状态与仍需人工处理的事项。

## 参考材料

- `.agents/skills/delivery-flow/references/stages.md`：各阶段详细 playbook、Spec 起草与验收口径、多仓与基线变化规则。
- `.agents/skills/delivery-flow/references/reopen.md`：Reopen 前置条件、通用效果与按目标阶段的清理/用法表。
- `.agents/skills/delivery-flow/references/errors.md`：门禁/预检细节、结构化 blockers、处理路径与常见错误对照。
- `.agents/skills/{route,spec,dev}-gate/SKILL.md`：独立门禁规则（控制器内部调用，主会话只读结果）。
- `README.md`、`delivery/add-delivery-flow/openspec/design.md` 与 `specs/*/spec.md`。
- `.agents/skills/openspec-*/SKILL.md` 与 `.deps/superpowers/skills/{brainstorming,writing-plans,systematic-debugging,verification-before-completion}/SKILL.md`。
- `schemas/*.schema.json`、`templates/*`：产物字段与模板。
