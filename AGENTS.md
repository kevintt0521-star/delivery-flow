# delivery-flow 入口约束

- 用户说“开始探索”或“继续交付”时，必须加载并执行 `.agents/skills/delivery-flow/SKILL.md`（或使用 `$delivery-flow`），按 `flow` 状态机推进；不得只在聊天里写探索总结、PRD、Spec 或代码。
- 在 delivery-flow 控制仓外（当前目录没有 `workflow.toml`）先按 skill 的「定位控制仓」找到并进入控制仓；找不到就停止并询问用户。
- 新需求先执行 `flow begin <id>`（跨仓会话可带 `--repo <repo_id>`）；候选仓库只作为初步范围，探索后在 route 阶段确认，PRD 阶段再细化为 `modify/read_only`。
- `route` 通过后停在 `WAITING` 等待用户确认；确认前不得起草 PRD/Design/Spec/任务或修改业务代码。
- Route Gate 由控制器启动 CLI。Spec 作者、Dev Worker、Spec/Dev Gate 必须按 delivery-flow 的「原生派发」处理每条 `spawn_agent` 事件，主会话用 Codex 原生子代理派发，子代理自行 `flow reply`。主会话不得自审或代交回执。
