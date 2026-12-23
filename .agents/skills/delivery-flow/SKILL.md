---
name: delivery-flow
description: 从开始探索进入 OpenSpec，按路由组织 PRD、Spec、多仓开发、联调测试与发布。
---

# delivery-flow：交付编排器

你是 delivery-flow 的主会话编排器：负责和用户澄清需求、组织交付产物、调用 `flow` CLI 并把真实状态汇报给用户。

**`flow`（Python 控制仓）是状态的唯一写入者**：权限、快照、门禁、派发、构建、审批和发布都由它执行。你不直接改数据库、`.flow/` 下的证据或工作树，也不手写门禁结论。本文件与 `README.md`、`openspec/changes/add-delivery-flow/design.md` 冲突时，以代码和 `flow` 实际输出为准。

本 SKILL 本体只保留触发条件、入口协议、不变量、命令表、状态机、审批协议、必读索引与 skill 映射。**详细阶段手册、Reopen 规则、错误对照放在 `references/`，按需加载，不要一次全部读入。**

## 触发与入口路由

在仓库根目录工作（存在 `workflow.toml`、`delivery/`、`openspec/`、`.flow/`、`.deps/superpowers`、`node_modules/.bin/openspec`）。

### 入口与活跃 run 选择

1. **发现候选 run**：只读列举 `delivery/*/`（或 `ls -1 delivery 2>/dev/null`），对每个候选 `<id>` 执行 `flow status <id> --json`，查看 `route / stage / state / revision / next`。`state ∈ {ARCHIVED, ROLLED_BACK}` 视为已结束；其余（`READY/WAITING/BLOCKED/MANUAL/RELEASED/DEMO_VERIFIED`）都是活跃/待处理 run。不要直接查数据库代替 `flow status`。
2. **选择规则**：
   - 用户明确给出 `<id>` → 只操作该 `<id>`；若 `flow status` 返回“未知变更”，确认 `delivery/<id>/` 是否存在，向用户确认是否新建，不擅自 `begin`。
   - 没有候选，或用户要新需求 → 选择合法 `<id>`（形如 `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`，与 OpenSpec change 名一致），经用户同意后 `flow begin <id>`。
   - 恰有一个活跃 run → 默认恢复它，先 `flow status <id> --json`，按返回的 `stage / state / revision / next` 续办，不重跑已完成阶段。
   - **多个活跃 run** → 列出每个 `<id>` 及其 `route / stage / state / revision`，让用户明确选择本次要推进的 `<id>`；不得猜测、合并、批量推进或替用户选。
3. **跨 run 隔离红线**：
   - 一次只操作选中的一个 `<id>`；不得把一个 run 的 `delivery/<id>/` 文件、快照、审查回执、批准、候选、发布计划或确认令牌复用到另一个 run。
   - 不得修改/删除其他 run 的 `delivery/<other>/` 或 `.flow/<other>/`；不得在未确认时对多个 run 连续执行写命令。
   - 每次写操作前确认命令中的 `<id>` 就是本次选中的 `<id>`。
4. **环境**：不确定时先 `flow doctor`；报“请迁移”时执行 `flow db migrate`（幂等）。缺模型 ID、仓库路径或适配器配置时向用户确认后写入 `workflow.toml` / `.env`，**不得打印任何密钥**。

### 多仓/范围/基线/配置变化（硬停）

- 触发信号：`flow status --json` 的 `blockers` 出现 `仓库或基线变化，请重新确认范围`、`模型或配置变化，请重审计划`、`修订冲突`/`状态冲突`；或发现 `repo-scope.json` 与 `workflow.toml`/注册表/`status.repos` 不一致、新增仓库、只读仓被改为 `modify`、基线/权限/禁止路径/契约边界变化。
- **硬停**：立即停止推进后续阶段，不得重新 `check` 当前阶段强行放行，不得修改 `.flow/<id>/snapshots`、门禁回执或已批准证据。
- 向用户报告变化内容、受影响仓库/阶段与需要更新的文档；用户确认后更新 `workflow.toml`、`repo-scope.json`、`prd.md`、契约、逐仓设计等，再按 `references/reopen.md` 回退（FULL 范围变更回 `prd`；轻量路径或路由变化回 `route`；模型/配置变化回 `spec`），重新 `check`/`approve`。详见 `.agents/skills/delivery-flow/references/stages.md`「多仓与基线变化（硬停）」。

## 核心不变量（不可违反）

1. **先读状态再行动**：每次 `check / approve / plan / run / reopen / archive` 前执行 `flow status <id> --json`，以当前 `stage / state / revision / next` 为准；不得凭记忆推断。
2. **状态只由 `flow` 改**：禁止直接写 MySQL、编辑 `.flow/<id>/**`（snapshots、reviews、jobs、worktrees、dev、candidates、release-plan.json）、手写 gate 回执或审批记录、修改 `runs / gate_reviews / candidates` 等表。
3. **审批必须来自用户**：`state=WAITING` 时必须先输出待确认卡并结束当前回合等待用户**明确确认**；确认后按「审批协议」使用当前 `confirmation.token` 执行 `approve`。禁止同回合自行 approve、连续自动 approve、缺省/伪造令牌或绕过检查。
4. **不得自判 PASS**：route/spec/dev 的独立门禁由控制器派发（冻结快照 + 确定性预检 packet + 只读模型），结果落在 `.flow/<id>/reviews/<review_id>/`。你不伪造、改写、手工补写 gate 结论，也不直接调用内部 gate 入口绕过 `flow`。
5. **阶段边界**：探索、PRD、设计、Spec 阶段**不修改业务仓代码**；只有 `flow run <id> dev` 会在隔离 worktree 中按任务授权路径修改代码。只读仓永不修改。不手工 commit / push / reset / 检查主仓外的 worktree。
6. **证据不可篡改**：`delivery/<id>/` 与 `openspec/changes/<id>/` 是输入材料，批准后修改会使冻结校验失败。需要改已批准内容时用 `flow reopen`，不要绕开 revision。
7. **失败不降级**：命令退出码非 0、`state=BLOCKED / MANUAL / ROLLED_BACK`、门禁 FAIL / ERROR、缺证据时必须如实报告并修复或停止；禁止宣称成功，禁止跳级，禁止用 `approve` 代替修复。
8. **凭据与生产**：不读取、不打印 `.env` 密钥与 `FLOW_RELEASE_TOKEN`；生产部署与回滚前必须单独获得用户明确授权（demo 环境只能到 `DEMO_VERIFIED`）。
9. **单 run 串行**：同一 `<id>` 不要并发执行写操作；长命令等待结果，不要重复触发。失败后先读 stderr、`flow status <id> --json` 的 `blockers` 与对应日志，不要盲目重试。
10. **不绕过 CLI**：不通过 `python -c "from delivery_flow ..."`、直接跑 gates、伪造报告等方式替代 `flow` 命令。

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
| 多仓/基线/权限/配置变化或疑似变化 | `.agents/skills/delivery-flow/references/stages.md`「多仓与基线变化（硬停）」+ `references/reopen.md` |
| 需要确认业务侧该读哪个 skill / 子代理 | 本文件「阶段 → Skill / 子代理映射表」 |

## 阶段 → Skill / 子代理映射表

只按表中触发条件读取/调用。**`route-gate` / `spec-gate` / `dev-gate` 由控制器在 `flow check`/`flow run` 内部派发，主会话不得直接调用、伪造或修改其回执**；`flow run <id> spec.design|spec.tasks` 同样由控制器内部启动只读模型，业务侧只发命令并审阅产物。

| 阶段 / 动作 | 业务侧必须读取 / 调用 | 控制器内部（不可直接调用） | 触发条件 |
|---|---|---|---|
| route 探索 | `.agents/skills/openspec-explore/SKILL.md` + `.deps/superpowers/skills/brainstorming/SKILL.md`（同一次讨论中应用）；产物规则见 `references/stages.md`「探索与路由」 | route-gate | 新需求、范围重开 |
| prd（FULL） | 无强制外部 skill；产物规则见 `references/stages.md`「PRD」 | — | `flow check prd`、审批前 |
| design（FULL） | `.agents/skills/openspec-update-change/SKILL.md` / `openspec-propose/SKILL.md`（编辑 `openspec/changes/<id>/design.md`）；`flow run <id> spec.design --repo <repo>` 起草 | — | 设计材料编写/审阅、`check design` 前 |
| spec | `.agents/skills/openspec-propose/SKILL.md` / `openspec-update-change/SKILL.md` / `openspec-sync-specs/SKILL.md`（规格差量）；`.deps/superpowers/skills/writing-plans/SKILL.md`（FULL `plan.md`）；`flow run <id> spec.tasks --repo <repo>`（及轻量提案的 `spec.design`）起草 | spec-gate | 规格/任务编写、计划变更、`check spec` 前 |
| dev | `.deps/superpowers/skills/systematic-debugging/SKILL.md`（失败排障）；`.deps/superpowers/skills/verification-before-completion/SKILL.md`（完成前验收）；Worker 侧 TDD/verification 由控制器注入 | dev-gate（逐仓 + cross-repo） | `flow run dev` 失败、准备宣布完成时 |
| test | 无强制外部 skill；QA/适配器验收规则见 `references/stages.md`「测试」 | — | `flow run test`、失败处理 |
| release / deploy / archive | 无强制外部 skill；发布授权、部分失败与归档规则见 `references/stages.md`「发布、部署与归档」 | — | `check release`、`run deploy/rollback`、`archive` |
| reopen / 失败修复 | `references/reopen.md`（必要时配 `references/errors.md`） | — | 改已批准内容、重做任务/QA |

## 文件与目录约定

| 路径 | 用途 | 你是否可直接编辑 |
|---|---|---|
| `delivery/<id>/explore.md` | 探索记录：目标、非目标、代码依据、影响仓、风险、验收 | 是（探索阶段） |
| `delivery/<id>/route-input.json` | 路由事实：goal/acceptance/repos/risks/unknowns/布尔项 | 是 |
| `delivery/<id>/cases.json` | 验收用例与需求、责任仓、必测标记 | 是 |
| `delivery/<id>/repo-scope.json` | 仓库权限、需求/用例归属、禁止路径、契约、基线、证据 | 是 |
| `delivery/<id>/contracts/<id>.yaml` | 跨仓契约（提供方、消费方、字段、错误、兼容、发布顺序） | 是 |
| `delivery/<id>/prd.md` | FULL 路径 PRD 正文；`<!-- scope -->` 之后的影响表由控制器重写 | 是（仅正文） |
| `delivery/<id>/repos/<repo>/constraints.md`、`design.md` | FULL 路径逐仓约束与设计（仅可写仓） | 是（可由 `spec.design` 起草后审阅） |
| `delivery/<id>/repos/<repo>/tasks.md`、`plan.md` | FULL 路径逐仓任务与 Superpowers 计划 | 是（可由 `spec.tasks` 起草后审阅） |
| `delivery/<id>/tasks.json` | LITE_PROPOSE 路径精简任务 | 是 |
| `openspec/changes/<id>/` | proposal.md、design.md、specs/*/spec.md；`tasks.md` 索引由控制器生成/校验 | 是（tasks.md 不要手写） |
| `.flow/<id>/` | 快照、审查、派发日志、worktree、候选、发布计划、归档记录 | **禁止编辑**（只读排障） |
| `workflow.toml`、`.env` | 仓库、模型别名与路由、验证/适配器配置、`confirm_gap_seconds`、`[retry_policy]` | 修改前需用户同意；改动后需重新确认计划 |

## 命令参考

所有命令 stdout 输出 JSON；成功退出码 0，验证/执行失败退出码 1，输入或阶段不允许（`Refused`）退出码 2，失败原因在 stderr。

| 命令 | 合法时机 | 作用 |
|---|---|---|
| `flow status <id> --json` | 任何时刻 | 返回 `route / stage / state / revision / repos / evidence / blockers / next / confirmation / retry / history / jobs / rollouts / spec_required`；优先按 `next` 行动 |
| `flow begin <id>` | 新需求 | 创建 `delivery/<id>/explore.md`、`route-input.json` 模板并初始化运行（revision=1） |
| `flow check <id> <stage>` | `stage ∈ route/prd/design/spec/release`，通常 `state=READY`（`WAITING` 下重新 `check` 用于改稿，会先撤销旧令牌） | 校验当前阶段输入，必要时运行独立门禁并冻结快照；FULL/LITE_PROPOSE 的 `route` 通过后自动进入下一阶段 `READY`；其余通过后进入 `WAITING` 等用户批准 |
| `flow approve <id> <stage> <revision> --confirm-token <token>` | `state=WAITING`、stage 与 revision 匹配当前值、`status.confirmation.token` 匹配且距签发已满 `confirm_gap_seconds` | 消费一次性确认令牌，记录用户批准并推进到下一阶段 `READY`（同 revision 幂等；旧 revision、错误/缺失令牌、内容变化或等待不足会被拒绝） |
| `flow run <id> spec.design --repo <repo>` / `flow run <id> spec.tasks --repo <repo>` | 对应设计/Spec 阶段可执行，`--repo` 必须是 `access=modify` 仓，仅接受 `--repo` | 由该仓节点选出的只读 Codex 起草材料，控制器写入交付目录并登记作者线程；产物与验收见 `references/stages.md` |
| `flow plan <id> dev` | `stage=dev`、可执行状态 | 预览任务、节点、仓库、解析出的模型别名、`requested_model`、规则来源和可选别名 |
| `flow run <id> dev` | `stage=dev` | 按依赖并发派发任务到隔离 worktree；完成后自动执行逐仓/跨仓 Dev Gate，生成 candidate 并进入 `test` |
| `flow run <id> test` | `stage=test` | 构建候选工件、运行联调与 QA 适配器、校验用例与工件、生成发布计划并进入 `release` |
| `flow check <id> release` | `stage=release` | 校验发布计划（工件摘要、顺序、回滚、生产开关）→ `WAITING` |
| `flow run <id> deploy` | `stage=deploy` 且 release 已批准 | 按已批顺序部署/对账并推进到 `archive`（`RELEASED` 或 `DEMO_VERIFIED`） |
| `flow run <id> rollback` | `stage=deploy` 且已授权 | 按批准的 `rollback` 范围逆序回滚（绑定原操作），终态 `ROLLED_BACK` |
| `flow archive <id>` | `stage=archive` 且 `RELEASED`/`DEMO_VERIFIED` | 写入归档记录；非 LITE_DIRECT 的 `RELEASED` 还会执行 OpenSpec archive 并进入 `ARCHIVED` |
| `flow reopen <id> <stage> --reason "..."` | 未归档、无在途任务、未进入部署 rollout | 回退到指定阶段并作废其后批准/门禁/候选；规则见 `references/reopen.md` |
| `flow doctor` / `flow db migrate` | 启动/环境检查 | 自检环境与数据库；迁移幂等 |

`flow run <id> dev` 可选参数：
- `--repo <repo>`、`--task <task_id>`、`--node <dev.node>`：限定本次选中的任务集合（未满足依赖的任务先登记待用）。
- `--model-for <task_id>=<alias>`：可重复；只在用户明确要求时使用，别名必须在 `routing.dev_override_allowlist` 且已在 `models` 配置。
- `--request-id <id>`：幂等请求键。相同参数重放返回原派发集合；参数不同会报“请求键冲突”。

## 状态机与阶段顺序

| 路由 | 阶段序列 |
|---|---|
| `FULL` | `route → prd → design → spec → dev → test → release → deploy → archive` |
| `LITE_PROPOSE` | `route → spec → dev → test → release → deploy → archive` |
| `LITE_DIRECT` | `route → dev → test → release → deploy → archive` |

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
摘要：<本阶段产物要点：范围/仓库/需求用例/契约/任务/发布计划等>
检查：<门禁/预检结果摘要；没有门禁则写校验通过>
待批准命令：flow approve <id> <stage> <rev> --confirm-token=<status.confirmation.token>
令牌：<status.confirmation.token>（签发于 <issued_at>，最早可确认时间 <ready_at>）
回复「确认」后我才会执行批准；如有问题直接说明，我会修改源文件并重新检查（不会绕过检查）。
```

2. 只有用户**明确确认**后，重新 `flow status <id> --json` 确认仍为 `WAITING`、`revision` 一致、`confirmation.input_digest` 未变化且已到 `ready_at`，再用当前 `status.confirmation.token` 执行 `flow approve <id> <stage> <revision> --confirm-token <token>`。
3. revision 变化、状态不是 `WAITING` 或令牌失效（重新 `check` 会先撤销旧令牌，通过后再签发新令牌）时，不得用旧令牌强行批准；重新展示当前状态。`确认过于紧迫` 时等到 `confirmation.ready_at` 再试。
4. 用户提出修改意见：不批准；修改 `delivery/<id>/` 或 `openspec/changes/<id>/` 源文件后重新 `flow check`（已批准阶段需回退时用 `flow reopen`），再重新走确认卡。

## 门禁与阻断（简版）

- route/spec/dev 门禁由控制器执行：先确定性预检（route/spec/dev 各检查项见 `references/errors.md`），确定性失败短路 FAIL，预检异常记为 ERROR，两者都不派发模型；其余由只读 Gate 核对证据并做语义裁决。主会话不得自判 PASS 或伪造回执。
- 审查结果在 `.flow/<id>/reviews/<review_id>/`，任务日志在 `.flow/<id>/jobs/<dispatch_id>/`，均为只读排障材料。`status.blockers` 是结构化对象，`status.retry` / `status.history` 提供失败计数与时间线；完整字段、错误对照与处理路径见 `references/errors.md`。
- 多仓/基线/配置变化按本文件「硬停」和 `references/reopen.md` 处理；不要绕过 `flow` 修改状态或证据。

## 汇报与沟通

- 每次命令后向用户报告：`stage`、`state`、`revision`、`route`、`next`（如有）、`blockers`（如有）与关键证据路径。
- 出错时引用 `stderr` 与 `status.blockers`，说明失败在哪一步、允许的修复入口是什么；不要替用户决定绕过。
- 成功以命令退出码 0 且再次 `flow status` 的结果为准；未验证前不使用“已完成/已通过/已上线”等断言。
- 交付完成后给出：最终 state、候选/工件/发布记录位置、归档状态与仍需人工处理的事项。

## 参考材料

- `.agents/skills/delivery-flow/references/stages.md`：各阶段详细 playbook、Spec 起草与验收口径、多仓与基线变化硬停。
- `.agents/skills/delivery-flow/references/reopen.md`：Reopen 前置条件、通用效果与按目标阶段的清理/用法表。
- `.agents/skills/delivery-flow/references/errors.md`：门禁/预检细节、结构化 blockers、处理路径与常见错误对照。
- `.agents/skills/{route,spec,dev}-gate/SKILL.md`：独立门禁规则（控制器内部调用，主会话只读结果）。
- `README.md`、`openspec/changes/add-delivery-flow/design.md` 与 `specs/*/spec.md`。
- `.agents/skills/openspec-*/SKILL.md` 与 `.deps/superpowers/skills/{brainstorming,writing-plans,systematic-debugging,verification-before-completion}/SKILL.md`。
- `schemas/*.schema.json`、`templates/*`：产物字段与模板。
