# Proposal

## Why

同一需求可能同时改动多个后端仓，还要兼容只读依赖。只在开发时才找仓库、按技术栈统一选模型，会让设计遗漏工程约束，也容易把单次模型选择误用于后续任务。团队需要在需求确认时锁定责任边界，派发时灵活选模型，并能核实每次交付的实际版本和证据。

## What Changes

- 新增单机控制仓与 `flow` 命令。复用已有技术文档，在 Explore 结束后选择轻量直接开发、轻量提案或完整流程。
- 在 PRD 确认可写仓、只读仓及其职责。针对每个可写仓的实际约束编写设计与任务，汇总到同一 OpenSpec change。
- 每次 Subagent 派发按“单次指定、仓库节点、全局节点、全局默认”选模型。支持同类多仓、同仓多节点和只改一次的任务覆盖。
- 由独立只读的 Spec、Dev 审查会话给出结论，Python 复核证据并在 MySQL 中消费当前版本。失败或结果过期时禁止越级。
- 按任务依赖并发执行。用不可变候选完成联调、用例级验收、批准、发布与回滚，支持中断恢复和局部重试。

## Capabilities

### New Capabilities

- `delivery-lifecycle`: 环境预检、流程路由、审批、持久化和恢复。
- `repository-planning`: PRD 仓库边界、分仓规格与全局追溯。
- `model-routing`: 节点默认值、派发时选择与单次消费。
- `task-execution`: 任务依赖、独立工作树、执行证据和失效传播。
- `independent-gates`: 独立裁决、证据校验及失败阻断。
- `candidate-release`: 候选隔离、联调、QA、发布对账及归档。

### Modified Capabilities

无。控制仓尚无已发布的行为基线。

## Impact

本次变更的实现归属仅为 `delivery-flow`。预计新增 Python 3.11+ CLI、MySQL 8.4 迁移、四个项目 Skill、JSON Schema、测试替身及发布适配器。上游采用 OpenSpec 1.14.1、Superpowers v7.1.0、Git 和 Codex CLI。示例中的订单服务用来验证跨仓协作，不进入本次业务变更范围。

首版不实现多机调度、专有发布平台或真实订单功能。生产默认关闭。以[工作流原稿](../../../docs/workflow.md)第 10 节 A01–A20 作为回归范围，实际提效须通过后续项目对照测量。
