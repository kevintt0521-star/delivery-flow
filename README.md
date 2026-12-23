# Delivery Flow

面向 Codex 多仓交付的 OpenSpec 规划仓。首个变更为 `add-delivery-flow`。当前只交付规划材料及其校验环境，`flow` CLI、业务 Skill、MySQL 表、真实模型派发及发布能力均待实现。

## 阅读顺序

1. [Proposal](openspec/changes/add-delivery-flow/proposal.md) 确认目标、能力与范围。
2. [Design](openspec/changes/add-delivery-flow/design.md) 查看执行架构、模型路由和恢复策略。
3. [Tasks](openspec/changes/add-delivery-flow/tasks.md) 查看 8 组共 39 项待办及其验收方式。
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

## 本地复核

解压后在 IDEA 中打开 `delivery-flow` 根目录。安装 Node.js 22 或兼容版本及 npm。只检查规划产物不需要 MySQL、模型凭据或部署环境。

```bash
npm ci --ignore-scripts
npm run check
./node_modules/.bin/openspec status --change add-delivery-flow
```

预期严格校验通过，规划产物为 4/4。该状态不表示已运行工作流、通过独立业务 Gate 或获得上线批准。开发前先审阅设计和任务。若决定启动实施，在 Codex 中显式调用 `$openspec-apply-change add-delivery-flow`。

OpenSpec CLI 锁定为 1.14.1。`.agents/skills/openspec-*` 为该版生成的 Codex 集成文件，许可见 [OpenSpec MIT](docs/LICENSE-OpenSpec)。本地仓没有配置远端。
