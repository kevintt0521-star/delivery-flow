# Phase 3：影响与范围分析（仓库 / 用例 / 契约）

**目标**：把 Phase 2 的需求草案映射为 delivery-flow PRD 阶段要求的可校验结构：仓库权限、责任范围、验收用例与跨仓契约。**本阶段不写文件、不单独停顿**，结果进入 Phase 4 超级访谈卡确认后，再由 Phase 5 落盘。

## Step 3.1：仓库影响与 `repo-scope.json` 草案

复用 `route-input.repos` 中的已注册仓库，对每个仓确定：

- `repo_id`：已注册仓库 id（来自 `workflow.toml`），不得新增未注册仓。
- `access`：
  - 配置 `read_only = true` 的仓必须是 `read_only`；
  - 需要修改代码/测试的仓是 `modify`；
  - 至少一个 `modify`。
- `req_ids`：该仓负责或需要兼容验证的需求 ID（来自 Phase 2，非空）。
- `case_ids`：该仓负责或需要兼容验证的用例 ID（非空）。
- `responsibility`：一句话说明该仓职责（业务语言，如“按状态筛选订单”“接入层参数校验”）。
- `forbidden`：禁止改动的相对路径/目录列表（如 `billing`、`private`）；没有则空数组。
- `contract_ids`：该仓参与的跨仓契约 ID（没有则空数组）。
- `evidence`：基线中真实存在的相对路径数组（至少 1 个），用于代码依据与只读仓快照。**不要写不存在的路径**；可只读用 `git -C <root> ls-tree -r --name-only <base_ref>` 确认。

规则：

- 每个需求至少有一个 `modify` 责任仓（该仓的 `req_ids` 包含该需求，且存在对应 `cases.json` 用例）。
- 只读仓也必须填写需要兼容验证的 `req_ids` / `case_ids`（schema 要求非空）以及说明基线的 `evidence`，但不会分配写任务。
- 同一仓库 id 只能出现一次；未注册仓、越权把只读仓标成 `modify` 都会导致 `flow check prd` 失败。执行基线由 `delivery/<id>/baseline.json` 单独维护，不在 `repo-scope.json` 中。

## Step 3.2：验收用例 `cases.json` 草案

为每条需求拆分可验证场景，每个用例字段：

| 字段 | 说明 |
|---|---|
| `case_id` | 唯一 ID，如 `TC-01`、`TC-02`… |
| `req_id` | 对应需求 ID（必须在 `repo-scope` 与 `prd.md` 出现） |
| `repo_id` | 该用例责任仓；必须是已注册仓且在 `repo-scope` 中声明该用例与需求 |
| `input` | 输入/前置条件（非空、具体） |
| `expected` | 预期结果（非空、可验证，避免“正常返回”这类含糊描述） |
| `method` | `auto` 或 `manual`；`manual` 用例在后续测试阶段需要见证人与记录 |
| `required` | 是否必测；`true` 的用例后续必须被同仓任务覆盖 |

规则：

- 每个用例必须能归属到一个 `repo_id` 和 `req_id`；该仓库必须在 `repo-scope.json` 的 `case_ids` / `req_ids` 中同时声明。
- 覆盖正常路径、异常/边界条件、兼容性/权限边界；`route-input.acceptance` 中的验收要点都要有对应用例。
- 尽量把用例拆到单个可判定行为，避免一个用例覆盖多个无关结果。
- ID 保持稳定；修订时被删掉的用例不要复用旧 ID 表示不同语义（可保留旧 ID 指向新预期并在摘要说明）。

## Step 3.3：跨仓契约草案（如有跨仓交互）

当需求涉及两个及以上仓的接口、数据或发布依赖时，为每份契约准备 `contracts/<id>.yaml` 草案：

- 文件名/ID 使用合法标识（如 `C-01`，满足 `[A-Za-z0-9][A-Za-z0-9_-]*`）。
- 必填字段（均不能为空）：
  - `provider`：提供方仓 id
  - `consumers`：消费方仓 id 数组
  - `version`：契约版本
  - `request`、`response`：请求/响应字段或结构（业务可读即可）
  - `errors`：错误码/异常语义
  - `null_behavior`：空值/缺省行为
  - `compatibility`：兼容样例或兼容策略（如“空列表返回全部”）
  - `order`：发布/升级顺序的仓 id 列表
- 一致性规则：`{provider} ∪ consumers == set(order) == 所有在 repo-scope.json 中声明该 contract_id 的 repos`；至少包含两方；建议 `provider` 排在 `order` 前面。任一环节缺失/不一致都会使 `flow check prd` 失败。
- `repo-scope.json` 中只有参与该契约的仓才在 `contract_ids` 中声明；没有跨仓交互时所有仓 `contract_ids` 为空，不必生成契约文件。

## Step 3.4：影响范围摘要（给访谈卡）

整理为产品/交付视角：

```
影响范围（<id>）
- 仓库：<repo_id(access, responsibility, 关键 evidence) ...>
- 需求 → 用例映射：
  - R-01 → TC-01(repo, auto, required), TC-02(...)
  - R-02 → ...
- 跨仓契约：<C-01(provider → consumers, order) 或 无>
- 影响说明：<业务流程/规则/权限/兼容性变化摘要（产品语言）>
```

完成后加载 `phase-4-interview.md`。
