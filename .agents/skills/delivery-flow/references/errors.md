# 阻断、门禁与错误处理

> 触发条件：`flow status --json` 有 `blockers`，或 `state ∈ BLOCKED/MANUAL`，或任意命令退出码非 0，或门禁 FAIL/ERROR。没有阻断时不要加载本文件。

> 路径约定：本文件中的 `SKILL.md` 与 `references/*.md` 均相对于 `.agents/skills/delivery-flow/`；`delivery/`、`openspec/`、`.flow/` 相对于仓库根目录。

## 先做的三件事

1. 再执行一次 `flow status <id> --json`，以最新 `stage / state / revision / blockers / retry / history` 为准。
2. 读 `blockers[0]` 的结构化字段：
   - `code`：`gate_fail / gate_error / validation / execution / infra`
   - `decision`：`REPAIR`（可修复后重试）或 `NEEDS_HUMAN`（超过重试上限，需 `flow reopen`）
   - `stage / action / severity / message`
   - `attempt / retry_limit`（当前阶段第几次失败 / 上限；`status.retry` 同值）
   - `review_id / review_logs`（门禁失败日志目录）、`findings`（`check_id / severity / target / reason / recheck`）、`recheck`（复验条件）
   - `transient: true` 表示识别为基础设施类错误（OS/超时/子进程/MySQL）
3. 若是门禁失败，只读查看 `.flow/<id>/reviews/<review_id>/` 下 `precheck.json`、`result.json`、`input.json`、`events.jsonl`、`stderr`；若是任务失败，只读查看 `.flow/<id>/jobs/<dispatch_id>/`；禁止修改这些目录或伪造回执。

## 门禁与预检

- Route 审查由控制器启动 CLI，Spec/Dev 审查由主会话按控制器请求派发原生只读 subagent；spec/dev 节点必须派发独立审查 gate，主会话与作者不得在回话内自审或代写结论：
  - 预检项：route：`inputs/registry/route`；spec：`traceability/case_coverage/constraints/contracts/plan/models/strict`；dev 单仓：`head/tasks/diff/tests/regression`；cross-repo：`contracts/dependencies/release_order/compatibility`。
  - 预检 packet `overall` 决定后续：`error`（预检执行异常）→ 直接 ERROR 并停止派发，不调用模型；`fail`（确定性失败）→ 短路 FAIL，不调用模型；`pending`/全 pass → 只读 Gate 模型核对证据并做语义裁决。
  - 确定性 `fail` 与预检 `error` 都不能被模型或人工翻案；只有修复上游材料/实现后重新执行对应 `check`/`run`。
- 回执类型：
  - Route Gate 阻塞：`result.json` 的 `reasons` 与 `unknowns`（`route=BLOCKED` 在控制器侧按 FAIL 处理，`reasons/unknowns` 进入 blocker 的 message/recheck）。
  - Spec / Dev Gate FAIL：`findings`（每条必须有 `check_id`、`severity`、`target`、`reason`、`recheck`；每个 FAIL 检查必须有至少一条 `Critical/Important` finding）；
  - ERROR：看 `stderr` 与 `events.jsonl`（如审查模型失败、超时、输出损坏、预检异常）。
  - FAIL 与 ERROR 都会使 `state=BLOCKED`；当前阶段失败次数超过 `retry_policy`（缺省 `max_fix_rounds`）变 `MANUAL`。
- `status.history`：`attempts` 记录 `WAITING / APPROVED / BLOCKED / MANUAL / REOPEN` 等阶段尝试，`events` 记录 `begin / check / approve / run / reopen / archive / rollback / REFUSED / 失败结果` 时间线。
- 失败 findings 的 `recheck` 会保留在 `status.blockers[].recheck`，并作为 `prior_recheck` 带入下一轮门禁审查与 worker 简报；修复时逐项确认，直到成功推进后才清除。

## 处理路径

- `state=BLOCKED`、`decision=REPAIR`：按 `blockers[0]` 的 `code`/`findings`/`recheck` 修复上游材料或实现，再重跑当前动作（`flow check` / `flow run dev|test|deploy`）；不要重复执行不会改变输入的同一命令。
- `state=MANUAL`、`decision=NEEDS_HUMAN`：向用户报告失败次数、`retry_limit` 与证据位置；先与用户确定修复方案，再 `flow reopen <id> <目标阶段> --reason '...'`（见 `references/reopen.md`），不能直接用 `approve` 跳过。
- 失败属于改动已批准内容（需求/范围/设计/任务/实现）：按 `references/reopen.md` 回退；不要手工改 `.flow/` 证据、审批记录或数据库。
- `transient`/`infra` 错误可先确认依赖（数据库/Codex/Docker/磁盘）是否恢复，再重跑同一动作；仍失败按普通阻断处理并如实报告。
- `validate()` 类阻断（如“缺 ... 快照/批准，禁止进入 ... 阶段”“缺 Spec PASS”“缺 Dev 审查或候选”“缺当前候选的 QA”“未授权”“仓库路径或只读权限变化”“基线已变化”“模型或配置变化”“修订冲突”）：说明当前状态与快照/批准不一致；不要绕过，按提示补齐前序阶段或 `reopen` 重新确认。范围或配置变化时执行 `references/stages.md` 的「多仓与基线」。

## 常见错误对照

| 现象 / 错误 | 处理 |
|---|---|
| `未知变更` | `<id>` 写错或未 `flow begin`；确认后新建或纠正 ID |
| `动作不允许` / `当前阶段不允许` | 命令与 `stage`/`state` 不匹配；读 `status.next`，不要猜 |
| `未通过检查或修订过期`（approve） | 状态不是 `WAITING` 或 revision 过期；重新 `flow status` 取当前 revision |
| `缺少当前修订的待确认信息` / `确认令牌无效` / `确认内容已变化` | 没有 `status.confirmation`、令牌不匹配或重新检查后旧令牌失效；重新 `flow status` 取当前 `confirmation.token`，不要复用过旧令牌 |
| `BLOCKED ...`（route 输入/未知项） | 补全 `goal/acceptance/repos`、清空 `unknowns` 或修正风险后再 `check route` |
| `缺 ... 快照/批准，禁止进入 ... 阶段` / `缺 Spec PASS` / `缺 Dev 审查或候选` / `缺当前候选的 QA` / `未授权` | 严格前置门禁拦住了跳级；前序阶段未批准/未过门禁/未发布授权，不能跳过，按阶段顺序补齐或 `reopen` |
| `仓库路径或只读权限变化，请重新确认范围` | 仓库路径或只读权限已变；硬停并按「多仓与基线」确认后用 `reopen` 回 `route`/`prd` 重新确认 |
| `基线已变化，请重新检查 route 或执行 flow baseline 更新` | 先确认 `delivery/<id>/baseline.json`：route 阶段重新 `flow check route` 确认；`prd/design/spec/dev/test` 执行 `flow baseline <id>`（无在途任务；等待确认时需重新 check 当前阶段），仅作废 dev/integration 证据，保留 PRD/Spec 批准 |
| `模型或配置变化，请重审计划` | `workflow.toml`/`.env` 改动；恢复配置或 `reopen <id> spec` 重新确认计划 |
| `修订冲突` / `状态冲突` | 有并发修改或版本过期；重新 `flow status` 后基于最新 revision 处理，不强行覆盖 |
| `越界 ...` / `任务未完成` / `缺 RED/GREEN` / 验证失败 | 开发或门禁失败；看 `jobs/<dispatch_id>/` 日志，修复后 `reopen dev` + 重跑 |
| `原始进程组仍存活` / `暂停对账 ...` | 中断进程未清理；把 job/pid/log 信息报告用户并按 blockers 人工对账，不删除 worktree、不杀进程组以外的进程 |
| `flow doctor` 有错误 | 缺依赖/配置/模型环境变量或迁移；按项修复（不打印密钥），必要时 `flow db migrate` |
| `缺少 ... 环境` / 适配器失败 | 检查 `workflow.toml` 配置与日志；不要伪造 QA/发布结果 |
