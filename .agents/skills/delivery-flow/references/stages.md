# 各阶段执行手册

> 按需加载：只在进入对应阶段时读取当前小节，不要一次性加载全部阶段。  
> 每阶段开始前先 `flow status <id> --json`；命令和 `state` 规则以 `SKILL.md` 为准。

> 路径约定：本文件中的 `SKILL.md` 与 `references/*.md` 均相对于 `.agents/skills/delivery-flow/`；`delivery/`、`openspec/`、`.flow/` 相对于仓库根目录。

## 0. 启动与恢复

- “开始探索”用 `flow begin <id>`（跨仓会话带 `--repo <repo_id>`）新建 run；`begin` 会把当前 Git 根匹配的已注册仓或 `--repo` 指定的仓预填为 `route-input.json` 的候选 `repos`，仍由探索/route 确认。“继续交付”先按入口规则确定 run，再用 `flow status <id> --json` 从当前节点续办。
- 首次或环境不确定时执行 `flow doctor` 核对 Python、node 22、openspec 1.14.1、Superpowers v7.1.0、MySQL 8.4、skill 文件、仓库配置与模型环境变量；报错项按提示修复，不打印密钥。报“请迁移”时执行 `flow db migrate`（幂等）。
- `status.blockers` 若来自 `validate()`（如缺批准、缺 Spec PASS、仓库/配置变化、修订冲突），不要重跑下游命令，按 `references/errors.md` 或 `references/reopen.md` 处理。
- 活跃 run 必须唯一操作：选择规则、列举 `delivery/*/` 与多活跃/跨 run 限制见 `SKILL.md` 的「入口与活跃 run 选择」。

## 1. 探索与路由（`stage=route`）

必读业务 skill：`.agents/skills/openspec-explore/SKILL.md` + `.deps/superpowers/skills/brainstorming/SKILL.md`（同一次讨论中应用）。
`route-gate` 由控制器在 `flow check <id> route` 内派发独立只读 subagent 执行，主会话不得直接调用、在回话内代审或伪造。

1. **只读调查**：读取仓库代码与已有文档，只追问影响范围、实现与验收的缺口；探索期间不修改业务代码。复用已有文档，记录代码依据（文件/路径/行为）。
2. **写探索记录** `delivery/<id>/explore.md`：目标、非目标、代码依据、涉及仓、风险、验收用例、是否需要提案。
3. **写路由输入** `delivery/<id>/route-input.json`：

```json
{
  "goal": "…",
  "acceptance": "…",
  "repos": ["order-query"],
  "risks": [],
  "unknowns": [],
  "local": true,
  "reversible": true,
  "proposal": false,
  "baseline_change": false
}
```

- `goal / acceptance` 非空；`repos` 非空且都已注册；`risks`、`unknowns` 是数组；四个布尔字段必须真实填写。
- `unknowns` 非空会被判 `BLOCKED`；先把问题问清再清空。
- 可选：`full: true` 强制 FULL；`author_threads: ["..."]` 登记作者线程 ID（防自审）；`scope: [...]` 可在轻量路径内联 `repo-scope.json`。
- **执行基线** `delivery/<id>/baseline.json`：`{"repos": {"<repo_id>": "<完整 SHA 或 ref>"}}`，未列出的仓使用 `workflow.toml` 的 `base_ref`。route 检查会解析成完整 SHA 并随 route 确认；它不属于 PRD/Spec 冻结材料，后续用 `flow baseline` 独立更新。
- 风险包含迁移、权限、资金、隐私、契约变化等时逐项写入 `risks`（会触发 FULL）；禁止用少量改动掩盖风险。

4. **轻量路径的额外前置**：`LITE_PROPOSE` 与 `LITE_DIRECT` 在 `flow check <id> route` 时就会执行范围校验（`scope.impact`），因此以下材料必须齐备：

   - `delivery/<id>/cases.json`：用例数组，字段 `case_id`、`req_id`、`repo_id`、`input`、`expected`、`method`（`auto|manual`）、`required`（布尔）；`case_id` 唯一。
   - `delivery/<id>/repo-scope.json`：条目字段 `repo_id`、`access`（`modify|read_only`）、`req_ids`、`case_ids`、`responsibility`、`forbidden`、`contract_ids`、`evidence`（执行基线中存在的相对路径，用于只读参考）；**不再包含 `base_commit`**（旧文件中的该字段被忽略）。至少一个 `modify`；注册表标记为只读的仓必须是 `read_only`；每个用例/需求归属一致；每个需求至少有一个 `modify` 责任方。
   - 契约文件 `delivery/<id>/contracts/<id>.yaml`：包含 `provider`、`consumers`、`version`、`request`、`response`、`errors`、`null_behavior`、`compatibility`、`order`；契约方集合须与 `order` 集合、以及所有声明该 `contract_ids` 的仓完全一致，至少两方。

5. 执行 `flow check <id> route`。检查会解析 `baseline.json`（未指定则用登记 `base_ref`）并把各仓完整基线 SHA 冻结为 `.flow/<id>/<rev>/baseline.json`，在确认卡中一并展示。通过后停在 `stage=route, state=WAITING`（`status.confirmation` 含令牌），**任何路由都必须先走审批协议**（用户确认探索结论、执行基线与路由）。确认前只整理探索材料，不得调用 `openspec-propose`、`openspec new change` 或起草 PRD/Design/Spec/任务。用户确认后执行 `flow approve <id> route <revision> --confirm-token <token>` 进入下一阶段：
   - `FULL`：`stage=prd, state=READY`（PRD → design → spec）。
   - `LITE_PROPOSE`：`stage=prd, state=READY`（只省略独立设计阶段，**不跳过 PRD**；PRD 批准后进入 spec）。
   - `LITE_DIRECT`：`stage=dev, state=READY`（仅此路径跳过 PRD/Spec）。
   - 缺前序批准会被严格前置门禁拒绝（`缺 <stage> 批准，禁止进入 <stage> 阶段`）；按阶段顺序补齐，不能绕过。
   - 失败：阅读 `blockers`（`code`/`decision`/`recheck`/`review_logs`）与 `.flow/<id>/reviews/<review_id>/result.json` 的 `reasons`/`unknowns`；补齐输入或清空 `unknowns` 后重跑 `flow check <id> route`，不得强改路由结论。

## 2. PRD（`FULL` / `LITE_PROPOSE`，`stage=prd`）

进入前置条件：`route` 已获批准；未确认 Explore 前不得开始本阶段。

- 按 `.agents/skills/prd/SKILL.md` 完成需求澄清、影响分析并生成 `prd.md`、`cases.json`、`repo-scope.json`、`contracts/*.yaml`；生成后回到本流程执行 `flow check <id> prd`。`LITE_PROPOSE` 生成精简 PRD（同样需要 `prd.md` 正文含每个 `req_id`/`case_id`，以及 `cases.json`、`repo-scope.json` 和必要契约），只是后续跳过独立 `design` 阶段。
- 补齐 `delivery/<id>/prd.md`：严格按 `templates/prd.md` 的结构化章节和固定表头填写（必须含文档信息、需求背景与目标、用户/角色/权限边界、业务规则与约束、需求清单（EARS）、场景与验收、与技术需求的差异、待确认事项、仓库影响表）；正文写在 `<!-- scope -->` 之前，必须包含每个用例的 `req_id` 与 `case_id`；需求表逐行列出唯一的 `R-xx`、`actor` 和中文 EARS 描述（`系统应` / `当…时，系统应` / `在…状态下，系统应` / `如果…则系统应` / `在启用…时，系统应`），场景表逐行列出 `TC-xx` 和对应需求；`system`/`upstream` 作为系统行为需求，`operator`/`frontend` 作为配置/展示约定；EARS 直接写入 `prd.md` 与 `cases.json`，不单独生成 `ears.md`。控制器会机械校验章节、表头、ID 唯一性和映射关系。影响表由控制器在 `<!-- scope -->` 之后自动生成/覆盖，不需要手写；影响表只展示仓库/权限/需求用例/契约/证据，不包含执行基线 `base_commit`。
- 补齐 `cases.json`、`repo-scope.json` 与用到的 `contracts/<id>.yaml`（规则同「探索与路由」第 4 步）。
- 执行 `flow check <id> prd`：校验 PRD 锚点、范围、契约并冻结快照；成功进入 `state=WAITING`。
- 展示待确认卡（revision、影响仓库/改动/只读边界、需求归属、契约与用例），等待用户明确确认后执行 `flow approve <id> prd <revision> --confirm-token <token>`：`FULL` → `stage=design, state=READY`；`LITE_PROPOSE` → `stage=spec, state=READY`。

## 3. 设计（`FULL`，`stage=design`）

- `flow check <id> design` 会校验：`openspec.inspect`、逐仓 `constraints.md` 与 `design.md`、每个可写仓的 `spec.design` / `spec.tasks` 模型可解析。
- 可对每个可写仓执行草稿命令（也可以手工编写后审阅；见下方「Spec 起草命令与验收」）：
  - `flow run <id> spec.design --repo <repo>`：生成该仓 `repos/<repo>/constraints.md` 与 `repos/<repo>/design.md`；单仓时还会生成 `delivery/<id>/openspec/proposal.md`、`design.md`、`specs/delivery/spec.md`。
- 人工核对 / 补齐每个 `access=modify` 仓的 `delivery/<id>/repos/<repo>/constraints.md` 与 `design.md`：
  - 两个文件都必须提到该仓基线树中实际存在的约束文件：`AGENTS.md`、`pom.xml`、`package.json`、`pyproject.toml`、`go.mod`、`Cargo.toml`（存在才需要）。
  - `design.md` 必须包含该仓的每个 `req_id`，以及每个相关契约的规范化 JSON（键排序、非 ASCII 保留）：

```bash
python -c 'import sys,yaml,json; print(json.dumps(yaml.safe_load(sys.stdin),sort_keys=True,ensure_ascii=False))' < delivery/<id>/contracts/C-01.yaml
```

  - 写明接口、错误与兼容处理、依赖与实现边界；约束与设计只读仓代码完成。
- 完成全局 `delivery/<id>/openspec/design.md`（按需读取 `.agents/skills/openspec-update-change/SKILL.md` / `openspec-propose/SKILL.md`）；变更产物统一放在 `delivery/<id>/openspec/`，不要再写根 `openspec/changes/`。
- 执行 `flow check <id> design` → `WAITING` → 审批协议 → `flow approve <id> design <revision> --confirm-token <token>` → `stage=spec, state=READY`。

## 4. Spec（`FULL` / `LITE_PROPOSE`，`stage=spec`）

进入前置条件：路径上所有前序阶段均已批准（`FULL`：`route`、`prd`、`design`；`LITE_PROPOSE`：`route`、`prd`）。控制器在 `check`/`approve`/`run` 前执行严格前置门禁；缺 PRD/Design 批准会直接阻断，不能跳过 PRD 进入 Spec。

1. **OpenSpec 变更**：按 `.agents/skills/openspec-propose/SKILL.md` / `openspec-update-change/SKILL.md` / `openspec-sync-specs/SKILL.md` 完成 `delivery/<id>/openspec/` 下的 `proposal.md`、`design.md`、`specs/*/spec.md`（行为差量）；每个用例的 `case_id` 与 `req_id` 必须出现在规格文本中。OpenSpec CLI 版本由控制器固定校验；控制器把 `delivery/<id>/openspec/` 暂存到 `.flow/<id>/openspec-root` 后运行 CLI，不要自行创建根 `openspec/changes/<id>/`。
2. **任务定义**：
   - 可用草稿命令按仓起草后审阅（见下方「Spec 起草命令与验收」）。完整路径在 Spec 阶段运行 `flow run <id> spec.tasks --repo <repo>`；轻量提案可先用 `spec.design` 起草 OpenSpec 提案/设计/规格，再用 `spec.tasks` 起草任务。核对材料后再执行独立 Gate。
   - `LITE_PROPOSE`：写 `delivery/<id>/tasks.json`（JSON 数组）；控制器把任务渲染为可读的 `delivery/<id>/openspec/tasks.md`（按 `### Task n: T-xx` 分块，展示仓库、节点、需求/用例/契约、依赖、允许路径、完成标准、回滚方式与验证命令），**不要手改该索引**。`FULL` 的 `tasks.md` 索引同样按此格式生成并链接逐仓 `tasks.md`/`plan.md`。
   - `FULL`：每个可写仓写 `delivery/<id>/repos/<repo>/tasks.md`（JSON 数组，可包在 `json` 代码块中）；并按 `.deps/superpowers/skills/writing-plans/SKILL.md` 写每个可写仓的 `delivery/<id>/repos/<repo>/plan.md`：
     - 首个 Task 标题前写所有任务共享的 Global Constraints；
     - 每个仓从 1 编号，严格按 `tasks.md` 顺序使用 `### Task 1: T-02` 格式，保留全局任务 ID；
     - 每个 Task 写清文件、接口、失败测试（RED）、最小实现（GREEN）、验证命令和期望值。
   - 任务对象字段（schema 见 `schemas/tasks.schema.json`）：`task_id`（全局唯一）、`repo_id`（必须是 `modify` 仓）、`node_id`（`dev.*`）、`paths`（非空、相对路径、不得触碰 `forbidden`）、`depends`（任务 ID 列表，无环）、`req_ids`、`case_ids`、`contract_ids`（均为所属仓范围的子集）、`verify`（非空 argv 数组列表）、`expected`（具体可断言）、`rollback`。
   - 约束：每个 `required=true` 的用例必须被“同一责任仓 + 同时包含该 `case_id` 与 `req_id`”的任务覆盖；每个可写仓至少一个任务；只读仓不得出现任务或 `delivery/<id>/repos/<只读仓>/tasks.md`；任务路径不得越出授权范围；契约的可写双方都要有任务引用。
3. 执行 `flow check <id> spec`：控制器运行 `openspec` 严格校验（`strict.json`），主会话按控制器请求**派发原生只读 subagent** 执行 `spec-gate`（确定性预检 + 语义裁决，快照冻结）。该独立审查 gate 必须由派发的 subagent 执行，主会话与作者不得在回话内自行审查、自判 PASS、代写结论或补写回执。
   - 失败：`state=BLOCKED`，`blockers` 会列出失败检查/发现（`findings[].check_id/severity/target/reason/recheck`）；只读查看 `.flow/<id>/reviews/<review_id>/precheck.json`、`result.json`、`input.json`（证据目录禁止修改），修复源文档后重新 `flow check <id> spec`。`ERROR` 类型失败看同目录 `stderr` / `events.jsonl` / `input.json`。
   - 通过：`state=WAITING` → 审批协议 → `flow approve <id> spec <revision> --confirm-token <token>` → `stage=dev, state=READY`。

### Spec 起草命令与验收口径

- 命令：`flow run <id> spec.design --repo <repo>` / `flow run <id> spec.tasks --repo <repo>`。
- 约束：`--repo` 必填且必须是 `access=modify` 的仓；该命令只接受 `--repo`（不能带 `--task/--node/--model-for/--request-id`）；`spec.design` 在 FULL 的 `design` 阶段或轻量路径的 `spec` 阶段执行，`spec.tasks` 在 `spec` 阶段执行；主会话按请求派发原生作者读取基线检出，控制器接收回执，记录作者线程，由控制器写入交付目录（草稿命令本身不写业务仓、不提交、不审批）。
- 产物清单（控制器按 id 一一比对，缺项/多项/空内容/任务 schema 不符会直接拒绝）：

| 命令 | 条件 | 写入文件 |
|---|---|---|
| `spec.design` | FULL 任一可写仓 | `delivery/<id>/repos/<repo>/constraints.md`、`delivery/<id>/repos/<repo>/design.md` |
| `spec.design` | 单仓（`len(repos)==1`） | 额外写 `delivery/<id>/openspec/proposal.md`、`design.md`、`specs/delivery/spec.md` |
| `spec.tasks` | FULL 任一可写仓 | `delivery/<id>/repos/<repo>/tasks.md`、`plan.md` |
| `spec.tasks` | 非 FULL（LITE_PROPOSE） | `delivery/<id>/tasks.json` |

- 生成后必须**人工审阅**再进入 `flow check`，验收要点：
  1. 文件确实存在且内容非空，返回的 `files` 与上表一致；作者线程已由控制器登记；命令输出的别名/模型/来源与 `flow plan` 预览的节点策略一致。
  2. `constraints.md` / `design.md`：包含基线实际存在的约束文件、仓内 `req_ids`、相关契约的规范化 JSON、接口/错误/兼容/依赖边界（规则同「设计」一节）。
  3. `proposal.md` / `design.md` / `specs/*/spec.md`：符合 OpenSpec 变更结构，覆盖所有 `case_id` / `req_id`，需求与场景（WHEN/THEN）清晰可验证。
  4. `tasks.md` / `tasks.json`：符合 `schemas/tasks.schema.json`；全局 `task_id` 唯一；`repo_id` 属于本仓且可写；`depends` 无环且存在；`req_ids/case_ids/contract_ids` 在仓范围；`paths` 在授权范围且不碰 `forbidden`；`verify` 可执行、`expected` 可断言、`rollback` 明确；必测用例被同仓任务覆盖。
  5. `plan.md`：首个 Task 前有 Global Constraints；严格按 `tasks.md` 顺序从 1 编号 `### Task n: T-xx`，保留全局任务 ID；每项有 RED/GREEN、验证命令与预期。
- 处理策略：
  - **重新起草**（再次执行同一条 `flow run <id> spec.design|spec.tasks --repo <repo>`）：需求/契约/设计/范围发生变化；产物缺少约束文件、需求/契约映射、规格差量、任务字段，或 `### Task n: T-xx` 编号/顺序/全局 ID 错乱，或任务覆盖/依赖/schema 不满足时。重跑会覆盖该命令对应产物；重跑前把上游输入改正确（改过已批准阶段先 `flow reopen`）。
  - **手工微调**：评审后只做措辞、补充说明、纠正小错误等局部编辑；不得手工修改控制器管理的 `delivery/<id>/openspec/tasks.md` 索引；手工改动后必须重新 `flow check <id> design` 或 `<id> spec`（会使当前 WAITING 令牌失效）。
  - 无论起草还是手工修改，最后必须以 `flow check` 的独立预检/门禁结果为准；门禁失败按「阻断与失败处理」修复后重查或 `reopen`。

## 5. 开发（`stage=dev`, `state=READY`）

1. 执行 `flow plan <id> dev`，向用户展示：任务、节点、仓库、解析出的模型别名、`requested_model`、规则来源（`override > repo_node > node > default`）和允许的别名。特殊要求只在用户明确指定时使用 `--model-for`：
   - `flow run <id> dev --model-for T-02=special`；别名必须在 `routing.dev_override_allowlist`，节点必须是 `dev.*`；不能给已启动/已完成任务或非 `dev.*` 节点覆盖。
   - 不要为了绕过限制修改 `workflow.toml` 或策略；模型/配置变更会导致后续 `validate()` 报“模型或配置变化，请重审计划”，需要 `flow reopen <id> spec --reason ...`。
2. 执行 `flow run <id> dev`（可加 `--repo/--task/--node/--request-id` 过滤与幂等键；对同一 `<id>` 串行执行）：
   - 控制器校验策略与基线，在 `.flow/<id>/worktrees/<repo>`（`flow/<id>` 分支）创建隔离工作树，按依赖并发调度 Worker（模型按策略解析）；
   - 正式路径由控制器调用 Superpowers `task-start` / `task-done` / `review-package` 生成任务简报、BASE、测试台账与整仓审查包；Worker 只执行单个简报，仅能修改授权路径，禁止自行提交、写台账、审批或派发；
   - 控制器核对路径、RED/GREEN 证据、干净检出下的验证命令，代为提交并登记 jobs / 证据；
   - 所有任务完成后由主会话按控制器请求**派发原生只读 subagent** 运行逐仓 `dev-gate`（`scope=repo:<repo>`），多仓再派发 `cross-repo` 门禁；该独立审查 gate 必须由 subagent 执行，主会话不得在回话内自审或代写结论。全部 PASS 后登记 candidate 并推进到 `stage=test, state=READY`。
   - **Spec 重审后的任务复用**：如果只是配置/验证命令变化导致 Spec 重开，重新批准后 `flow run dev` 会检查历史 DONE 任务：任务定义、依赖、任务提交、日志证据和当前 heads 均匹配且仍可达时自动复用这些提交，跳过重复 Worker 并重新运行 Dev Gate；不匹配则按当前状态重新派发，不会误报 `缺任务差异`。
3. 失败/阻断处理：
   - 先 `flow status <id> --json`，读取 `blockers` 与 `jobs`（`dispatch_id`、`state`、`log_ref`）；日志在 `.flow/<id>/jobs/<dispatch_id>/`，用 `.deps/superpowers/skills/systematic-debugging/SKILL.md` 核对日志。
   - 任务/实现修复：`flow reopen <id> dev --reason '...'`（可再用 `flow run <id> dev --task T-xx` 指定重做任务），然后重新 `flow run <id> dev` 全量收尾与门禁；不要手工改 worktree、提交、台账或审查包。
   - 任务/设计/规格问题：按 `references/reopen.md` 回退到 `spec`/`design`/`prd`/`route`，重新检查与批准。
   - 若 `state=MANUAL`（当前阶段失败次数超过 `retry_policy`/`max_fix_rounds`），必须向用户报告并先 `flow reopen`，不得绕过。失败后 `status.blockers[0].recheck`（来自门禁 findings）会作为 `prior_recheck` 带入下一轮门禁审查与 worker 简报，修复时逐项核对。
   - Worker 报告阻塞时先在 Dev 核对原因。只有确认仓库、需求或风险范围确实变化后，才回到对应阶段。
   - 中断/恢复：重新 `flow run <id> dev` 会先对账 jobs 与 process/commit，不要删除 worktree 或重复手工提交。
4. 完成与验收（进入 test 前）：通过 `verification-before-completion` 核对，只有命令退出码 0 且再次 status 显示 stage=test 才向用户报告完成。

## 6. 测试（`stage=test`, `state=READY`）

1. 执行 `flow run <id> test`：控制器从 candidate 提交干净检出并构建工件（记录 sha256）、在带租约的 staging 目标运行 `integration` 与 `qa` 适配器（配置见 `workflow.toml`）、校验报告 schema 与 QA 结果（所有 `required` 用例必须 PASS 且有非空证据，`manual` 用例需见证人与记录，工件须与候选一致），成功后生成发布计划并推进到 `stage=release, state=READY`。
2. 失败：`flow status <id> --json` 查看 `blockers`，只读查看 `.flow/<id>/candidates/<candidate_id>/` 与适配器日志；不得篡改 QA 报告或证据。
   - 仅需重跑联调/QA（候选与工件不变）：`flow reopen <id> test --reason '...'` 后重新 `flow run <id> test`。
   - 需要改代码/候选：`flow reopen <id> dev --reason '...'`，必要时 `flow run <id> dev` 后重新 `flow run <id> test`。

## 7. 发布、部署与归档（`release` → `deploy` → `archive`）

1. 测试通过后处于 `stage=release, state=READY`。执行 `flow check <id> release` 校验 `release-plan.json`（工件摘要、`order` 与契约顺序、`previous`、`rollback`、`smoke`、生产开关）→ `state=WAITING`。
2. 输出待确认卡展示：candidate_id、各仓工件 sha256、environment、发布顺序、冒烟用例、回滚范围与旧工件；**用户明确确认**后 `flow approve <id> release <revision> --confirm-token <token>` → `stage=deploy, state=READY`。
3. 执行 `flow run <id> deploy`：按批准顺序调用发布适配器（stdin/stdout JSON；`operation_id` 含 change/revision/env/repo/action），用 `status` 对账实际 artifact 与冒烟；全部成功且冒烟通过后进入 `stage=archive`，生产为 `RELEASED`，demo 为 `DEMO_VERIFIED`。
4. 生产约束：`release.environment=production` 需 `production_enabled=true`、`supports_status=true`、真实适配器（禁止 `tools/release.py` demo 适配器），并使用 `FLOW_RELEASE_TOKEN`；**生产部署/回滚前必须单独获得用户明确授权**，不得用 demo 环境冒充验收通过。
5. 部分失败/状态未知：`flow status <id> --json` 查看 `rollouts`；重新执行 `flow run <id> deploy` 按 operation_id 对账恢复，不得盲目重试其他仓或修改 rollout 记录。需要回滚时经用户明确授权执行 `flow run <id> rollback`（仅限已批准的 `rollback` 范围，绑定原 start 操作，终态 `ROLLED_BACK`）。
6. 归档：`stage=archive` 且 `RELEASED`/`DEMO_VERIFIED` 时执行 `flow archive <id>`；非 LITE_DIRECT 的 `RELEASED` 会调用 OpenSpec archive 并进入 `ARCHIVED`；demo 的 `DEMO_VERIFIED` 只写 `.flow/<id>/archive.json`，**不要谎报为 `ARCHIVED`**。以 `flow status` 的实际 state 汇报。

## 8. 多仓与基线

- **基线在 route 前确认**：在 `delivery/<id>/baseline.json` 指定各仓执行基线（完整 SHA 或 ref；未填按登记 `base_ref`）。`flow check route` 解析为完整 SHA、写入 `baseline.json` 并随 route 快照确认。基线不进入 `repo-scope.json` 或 PRD/Spec 冻结材料。
- **默认起点/分支前进不改变已确认基线**：同仓并行开发可以各自使用不同提交；分支头前进、切换分支或修改 `workflow.toml` 的 `base_ref` 仍使用已记录的 baseline，不重新确认 PRD。原提交不可读时先恢复该提交再继续。
- **运营期基线变更**：`spec` 已批准后的 `dev`/`test` 阶段，修改 `delivery/<id>/baseline.json` 后执行 `flow baseline <id>`（无在途任务；若当前为 `WAITING` 会撤销待确认并回到 `READY`，需重新 `check` 当前阶段）。该命令只更新 `baseline`/`roots`，作废 dev/test/candidate/release 证据及工作树并回到 dev，**保留 route/prd/design/spec 批准与快照，不触发 PRD/Spec 重新审批**；`route` 阶段修改基线则重新 `flow check route` 确认。
- 仓库权限、业务范围、契约边界变化才回到 PRD 或路由。仅任务或模型策略变化回 Spec。
