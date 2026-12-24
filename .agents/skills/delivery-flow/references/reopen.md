# Reopen 规则

> 路径约定：本文件中的 `SKILL.md` 与 `references/*.md` 均相对于 `.agents/skills/delivery-flow/`；`delivery/`、`openspec/`、`.flow/` 相对于仓库根目录。

`flow reopen <id> <stage> --reason "..."` 用于改动已确认内容后重走流程。**改已批准内容只能走 reopen，不要手工改 `.flow/` 快照或绕过 revision。**

## 前置条件（不满足会拒绝）

- 必须提供非空 `--reason`。
- 目标阶段必须是当前路由路径中**不晚于当前阶段**的 `route/prd/design/spec/dev/test` 之一；`archive` 阶段或当前处于 `deploy` 已完成时不可回退（见下一条）。
- 存在在途任务（`jobs.state ∈ RUNNING/STARTING/PREPARED`）时拒绝：先重新 `flow run <id> dev` 对账或等待完成。
- 当前处于 `deploy` 且该候选已有 rollout 记录时拒绝：改用已授权的 `flow run <id> rollback`，不要 reopen 部署阶段。
- 超出当前路由路径的目标（例如 LITE_PROPOSE 有 `prd`/`spec`、没有 `design` 阶段；LITE_DIRECT 没有 `spec` 阶段）拒绝。
- **仅修改执行基线**不走 `flow reopen`：`spec` 批准后在 dev/test 修改 `delivery/<id>/baseline.json` 并执行 `flow baseline <id>`，只作废 dev/integration 证据与工作树，保留 route/prd/design/spec 批准。

## 通用效果（所有目标）

- 作废目标阶段及其之后的 `refs / approvals / gates`，清空 `release`、`blockers` 与目标阶段及之后的 `stage_failures` 计数；待用模型选择作废。
- 最近一次门禁 findings 的 `recheck` 保留，作为下一轮审查/worker 简报的 `prior_recheck`，成功推进后清除。
- 清除当前确认令牌（`reopen` 后 `state=READY`，需重新 `check` 获取新 `confirmation.token`）。
- `revision` 递增、`state=READY`、`stage` 切到目标阶段；目标阶段及之后的旧批准失效，上游批准保留，必须按状态机重新 `check`/`approve`/`run`。
- 回退前如果 `progress_file` 被控制器勾选且仍是预期勾选文本，且目标不是 `test`，会还原为未勾选的冻结原文。

## 按目标阶段

| 目标阶段 | 适用场景 | 额外清理 / 效果 | 回退后要做什么 |
|---|---|---|---|
| `route` | 探索范围、受影响仓、风险变化；轻量路径范围扩大需重新路由；FULL 想重新走路由 | 清空目标之后的阶段；清空 `policy / tasks / plan_revision / config_digest / done / reviews`；清空 `roots / repos / contracts / cases`；清空 `manifest / candidate`；`route` 置空，需重新确认路由 | 更新 `explore.md` / `route-input.json`（轻量路径同时准备 cases/repo-scope/contracts），`flow check <id> route` 重新裁决并走后续确认 |
| `prd` | FULL / LITE_PROPOSE 路径需求范围、仓库权限、用例、契约、PRD 变化 | 清空 `prd` 及之后的 refs/approvals/gates；清空 `policy / tasks / plan_revision / config_digest / done / reviews`；清空 `roots / repos / contracts / cases`；清空 `manifest / candidate`；保留 route 记录 | 更新 `prd.md`、`cases.json`、`repo-scope.json`、`contracts/*.yaml`，`flow check <id> prd` 后重新审批；FULL 再走 design/spec，LITE_PROPOSE 直接回 spec |
| `design` | FULL 路径设计、逐仓 constraints/design、接口边界调整 | 清空 `design` 及之后的 refs/approvals/gates；清空 `policy / tasks / plan_revision / config_digest / done / reviews`；清空 `manifest / candidate`；保留 route/prd | 更新全局/逐仓 `design.md`、`constraints.md`（必要时用 `flow run <id> spec.design --repo` 重拟），`flow check <id> design` 并审批 |
| `spec` | 任务拆分、任务范围、模型/配置变化后的计划重审（如 `validate()` 报“模型或配置变化，请重审计划”） | 清空 `spec` 及之后的 refs/approvals/gates；清空 `policy / tasks / plan_revision / config_digest / done / reviews`；清空 `manifest / candidate`；保留 route/prd/design | 修正 `tasks.json` 或各仓 `tasks.md`/`plan.md`、OpenSpec 差量与模型配置，`flow check <id> spec`（独立 spec-gate）并重新审批 |
| `dev` | 开发实现/任务修复、Dev Gate 失败、部分任务重做 | 设置 `retry_requested`；核对各可写仓工作树：若相对记录提交 `sha` 有新提交，必须全部在授权 `paths` 内，否则拒绝；更新 `heads`，作废该仓 `reviews`，把受影响 `done[].artifact` 更新为新 HEAD 并作废跨仓下游；清空 `dev` 及之后的 refs/approvals/gates；清空 `manifest / candidate`；保留 `tasks/done/reviews` 基础（受影响项已按上述失效） | `flow run <id> dev` 全量重跑，或用 `--task T-xx` 指定重做任务，完成后重新跑逐仓/跨仓 Dev Gate |
| `test` | 代码/候选不变，仅重跑联调或 QA（环境、测试数据、测试脚本问题） | 清空 `test` 及之后的 refs/approvals/gates；保留 `manifest / candidate` 与已构建工件；候选退回 `BUILT`、清空 `qa` 与 `integration` 结果 | 重新 `flow run <id> test`（复用候选与工件，重跑适配器与 QA 校验） |

## 典型用法

- 范围/权限/新增仓变化 → `flow reopen <id> prd --reason '新增仓库/权限调整'`（轻量路径回 `route`）。
- 设计或约束调整 → `flow reopen <id> design --reason '...'`（仅 FULL）。
- 任务、模型策略、配置调整 → `flow reopen <id> spec --reason '...'`。
- 局部实现修复 → `flow reopen <id> dev --reason '...'`，再用 `flow run <id> dev --task T-xx` 或全量 `flow run <id> dev`。
- 仅重跑联调/QA → `flow reopen <id> test --reason '...'` 后 `flow run <id> test`。
- 涉及仓库范围或只读边界变化时，先按 `references/errors.md` 与本节确认用户同意，再更新配置/文档并 reopen；禁止直接修改快照、审查回执、候选或数据库记录。

同仓分支更新后保留当前 run 的提交与批准。若该提交暂时不可读，先恢复 Git 对象再继续。
