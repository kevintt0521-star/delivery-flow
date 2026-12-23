# add-delivery-flow 验收记录

2026-12-23，macOS arm64，Python 3.12.15，Node 22.23.4，OpenSpec 1.14.1，Superpowers v7.1.0，Codex CLI 0.180.0-alpha.5。Docker 29.9.3、Compose 5.7.0、Colima 0.10.3。

## 实跑结果

| 路径 | 运行 ID | 审查 | 用例 | 最终状态 |
| --- | --- | --- | --- | --- |
| LITE_DIRECT | demo-c82c168543 | 路由、查询仓 Dev | TC-01、02、03 通过 | DEMO_VERIFIED |
| LITE_PROPOSE | demo-46ac77e855 | 路由、Spec、查询仓 Dev | TC-01、02、03 通过 | DEMO_VERIFIED |
| FULL | demo-757316a536 | 路由、Spec、两个单仓 Dev、跨仓 Dev | TC-01、02、03 通过 | DEMO_VERIFIED |

原始记录在本机 `.flow/demo-5ab80s_2/.flow/<运行 ID>/`，包含 archive.json、jobs、reviews、candidates 和 release-plan.json。完整路径的候选为 `43228a7f72074b408ed90f1fed25ff37`。查询仓与接入仓分别从提交 a37e30b 和 b9a705e 打包。联调执行两个 Python zipapp，分别观察到已完成订单 [1]、清空筛选 [1, 2]、非法状态返回值 400。这里使用进程调用模拟接口，未启动真实 HTTP 服务。审计仓无工作树和发布工件。

三条路径使用确定性 Worker 和固定 Gate 回执。Worker 在临时仓实际新增失败断言、修改实现、运行测试。正式路径调用未修改的 Superpowers 脚本。真实模型另在空 Git 仓做只读 JSON 冒烟，记录在 `.flow/model-check/0a4c4e24b723470babec0d939c1d8d3d/`。T-02 用 override 请求 gpt-6.2-sol，T-04 恢复默认 gpt-6.2-astra，均返回有效结构化结果。CLI 未报告实际模型 ID。未做真实模型端到端编程或生产发布。

## Superpowers 原生执行证据

在上述 FULL 目录里查看 `worktrees/<仓名>/.superpowers/sdd/plan/progress.md`。以下区间来自 task-done 生成的完成行。每次测试均为 `python3 -m unittest discover -s tests`，退出码 0。

| 仓库 | 上游 Task 1 | 上游 Task 2 |
| --- | --- | --- |
| order-query | T-01 · 98d941f..b8d3b6f | T-03 · b8d3b6f..a37e30b |
| order-entry | T-02 · 85243ad..9c23060 | T-04 · 9c23060..b9a705e |

- 每次派发的 jobs 目录保留 task-start 的原始输出、上游简报、Worker 的 RED/GREEN 结果、上游测试日志和当时的台账。T-01 初次断言实际得到 [1, 2]，修复后得到 [1]。
- `dev/603b6e813b1e4b949293288ac9c96dea/<仓名>/review.diff` 由 review-package 生成。演示逐仓检查提交区间和独立审查输入的证据索引。
- LITE_PROPOSE 使用冻结的 OpenSpec tasks.md，查询仓上游台账登记 98d941f..e2e6d69。LITE_DIRECT 无上游计划台账。
- test_native_scripts 实测多个验证命令、失败不登记、重放去重和审查包。test_recovery 在正式任务提交后以及台账写入后分别注入中断，验证只有一条完成记录、一个派发和一次提交。test_worker_cannot_sign_ledger 检查越权写台账。

## 干净环境复跑

使用 requirements.lock 在独立 Python 3.12 虚拟环境安装，另起一个空 MySQL 8.4 容器。三条路径分别在新控制仓复跑，三次均为 DEMO_VERIFIED，逐次核对 TC-01 至 TC-03 全部通过。

| 路径 | 本机运行目录 | 上游整仓审查包数 |
| --- | --- | --- |
| FULL | `.flow/demo-b1wsoy6s/.flow/demo-af4a5241f8` | 2 |
| LITE_PROPOSE | `.flow/demo-wjggi17m/.flow/demo-e1f607f649` | 1 |
| LITE_DIRECT | `.flow/demo-xakhp1xu/.flow/demo-20a71f8def` | 0 |

两轮 MySQL 回归均通过 29/29，未跳过用例。临时库关闭前导出派发、Gate、候选、QA 和回滚记录，连同测试及模型日志保存在本机 `.flow/sp-acceptance/`。

## 回归入口

| 编号 | 证据与覆盖方式 |
| --- | --- |
| A01 | 已有 Compose 实例 3307 两次迁移均为空。另起仅本机可用的空库 32768，按外部 MySQL 配置连接，首次迁移 001.sql，第二次为空。test_direct 使用示例仓和替身检查 doctor。未接入异地数据库。 |
| A02–A04 | tools/demo.py 三条路径，test_routing、test_direct 检查未知事实、风险升级、过期批准。 |
| A05–A06 | test_review、test_codex、test_checks、test_manual、test_recovery、test_batch 注入失败、自审、回执错误、超时、HEAD 改写和组合冲突。 |
| A07–A09 | test_batch、test_retired、test_recovery 检查失败隔离、递归失效和提交对账。demo 并发批准同一修订。依赖变更采用任务产物引用测试。 |
| A10–A11 | test_missing、test_qa、test_lease 覆盖漏用例、见证、串批、租约抢占。 |
| A12–A13 | test_release 使用模拟平台丢响应、重入、部分失败和逆序回滚，旧版本 a@demo-old、b@demo-old 的查询及模拟冒烟通过，结果见本机 .flow/sp-acceptance/rollouts.json。test_archive 模拟归档冲突与独立重试。 |
| A14–A15 | test_scope、test_graph、test_worker 检查仓根、只读、契约、规则、路径与任务图。 |
| A16–A19 | test_models、test_select、test_batch、test_recovery 和完整路径检查默认模型、授权、单次覆盖、预选与重放。 |
| A20 | test_batch 检查回退后旧候选无效。test_new_scope 增加第三个可写后端仓，验证 PRD 重审前不可派发。 |

在一次性库复跑的方法见 [README](../README.md#先跑一次演示)。报表在本机 .flow/sp-acceptance/timing.json，按路径区分测试与演示 ID。人工投入和费用未录入时为空，不从演示时长推算生产提效。
