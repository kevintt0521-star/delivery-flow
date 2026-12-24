---
name: prd
description: Use when the user wants to write, revise or complete a PRD for a delivery-flow FULL change — clarify product requirements, analyze repo impact and generate delivery/<id>/prd.md, cases.json, repo-scope.json and contracts. Triggers on phrases like "写PRD"、"生成PRD"、"补PRD"、"需求整理"、"PRD修订".
---

# prd：交付 PRD 生成

## 定位

本 skill 用于 delivery-flow **FULL / LITE_PROPOSE 路径**的 `stage=prd`：在需求对话中澄清目标与边界，分析受影响仓库、用例与跨仓契约，最终产出可直接通过 `flow check <id> prd` 校验的交付材料：

- `delivery/<id>/prd.md`
- `delivery/<id>/cases.json`
- `delivery/<id>/repo-scope.json`
- `delivery/<id>/contracts/<id>.yaml`（如存在跨仓交互）

**边界（不可违反）**：

- 只写 `delivery/<id>/` 下的上述输入材料；不修改业务仓代码、配置或测试。
- 不调用 `flow check / approve / run / reopen / archive`，不写 `.flow/`、不写数据库、不调用 gate 或伪造回执。
- `prd.md` 中 `<!-- scope -->` 之后的仓库影响表由控制器在 `flow check` 时生成/覆盖，不要手写。
- 完成后交回 delivery-flow 编排器执行 `flow check <id> prd` 与用户审批。
- `LITE_PROPOSE` 仍是 PRD 阶段（精简 PRD：仍需 `prd.md` 含每个 `req_id`/`case_id`、`cases.json`、`repo-scope.json` 及必要契约），只是后续跳过独立 `design`；只有 `LITE_DIRECT` 没有 PRD 阶段，按其路径在 route/dev 阶段准备范围清单，不强行生成 PRD。

## 输入

开始前读取以下只读输入（不复述、不修改）：

- `delivery/<id>/explore.md`、`delivery/<id>/route-input.json`（`goal / acceptance / repos / risks / unknowns`）
- `workflow.toml` 中的 `[repos.*]`（已注册仓库、`path`、`read_only`、`base_ref`；只读）
- `templates/prd.md`、`templates/cases.json`、`templates/repo-scope.json`、`templates/contract.yaml`
- 既有产物（修订场景）：`delivery/<id>/prd.md`、`cases.json`、`repo-scope.json`、`contracts/*.yaml`
- 用户对话中的需求描述，以及用户提供的文档/链接（只作为输入材料，不上传/同步）
- 需要时可只读 `flow status <id> --json` 确认 `route ∈ {FULL, LITE_PROPOSE}` 且 `stage=prd`；不得修改状态
- 可只读查看执行基线（`delivery/<id>/baseline.json`；缺省用 `workflow.toml` 的 `base_ref`）下已注册仓库的代码与目录（`git ls-tree` / `git show` / 读文件），用于确认 `evidence` 路径与影响范围

若缺少 `<id>` 或 `delivery/<id>/` 不存在：先向用户确认 change id 或是否应先走 route 阶段；不要擅自 `flow begin`。

## 分步加载（按需）

**不要一次性加载所有步骤文件**。按顺序读取 `steps/phase-{N}-*.md`，完成当前阶段后再加载下一阶段；需要字段级校验时再读取 `references/checklist.md`。

| Phase | 名称 | 产出 | 停顿 |
|---|---|---|---|
| 1 | 上下文准备 | 内部上下文摘要（目标/仓库/约束/代码依据） | 无 |
| 2 | 需求对齐 | 需求草案摘要（背景/目标/范围/需求点/Non-goals/解法假设） | 无 |
| 3 | 影响与范围分析 | 仓库影响、 `repo-scope`、用例拆分、契约草案 | 无 |
| 4 | 超级访谈卡 | 唯一待确认卡（草案 + 影响 + 待确认事项） | **唯一停顿：等用户确认** |
| 5 | 生成交付产物 | `prd.md`、`cases.json`、`repo-scope.json`、`contracts/*.yaml` | 无 |
| 6 | 自查与交接 | 自查结论 + 给编排器的交接摘要 | 无 |

步骤文件：

1. `steps/phase-1-context.md` — 上下文准备
2. `steps/phase-2-dialogue.md` — 需求对齐（草案与解法假设识别）
3. `steps/phase-3-impact.md` — 影响范围、仓库边界、用例与契约
4. `steps/phase-4-interview.md` — 超级访谈卡（唯一停顿点）
5. `steps/phase-5-generate.md` — 生成 PRD 与范围产物
6. `steps/phase-6-handoff.md` — 自查与交接

路径均相对于 `.agents/skills/prd/`；仓库文件路径相对于仓库根目录。

## 核心约束

1. **需求与ID可追溯且唯一**：每个需求使用稳定且唯一的 ID（`R-01` 递增，不得复用已有编号；新增需求取下一个可用编号），每个用例使用稳定且唯一的 ID（`TC-01` 递增）；每个 `R-xx` 只能定义一条需求，每个需求至少有一个 `TC-xx`，每个 `TC-xx` 的 `req_id` 必须指向存在的需求。`prd.md` 正文（`<!-- scope -->` 之前）必须出现每个 `req_id` 和 `case_id`，否则 `flow check prd` 会失败。
2. **范围三件套一致**：`cases.json` 每个用例的 `req_id` / `repo_id` 必须在 `repo-scope.json` 对应条目中声明；每个需求至少有一个 `modify` 责任仓；每个 `required=true` 用例必须能分配给后续任务（同仓 + case_id + req_id）。
3. **仓库边界真实**：`repo_id` 必须来自已注册仓库；配置标记为只读的仓只能 `access=read_only`；**`repo-scope.json` 不再填写 `base_commit`**（执行基线独立维护在 `delivery/<id>/baseline.json`，由 route 阶段确认）；`evidence` 必须是执行基线中真实存在的相对路径；`forbidden` 写相对路径/目录。
4. **契约字段完整**：跨仓契约包含 `provider`、`consumers`、`version`、`request`、`response`、`errors`、`null_behavior`、`compatibility`、`order`；契约方集合、`order` 集合、以及声明该 `contract_ids` 的仓三者一致，至少两方；契约文件名使用合法标识（`[A-Za-z0-9][A-Za-z0-9_-]*`）。
5. **PRD 写业务与验收，不写实现方案**：严格按 `templates/prd.md` 的章节和固定表头输出结构化 PRD（文档信息、需求背景与目标、用户/角色/权限边界、业务规则与约束、需求清单（EARS）、场景与验收、与技术需求的差异、待确认事项、仓库影响表）；需求逐行写入 EARS 表，场景逐行写入验收表，不得退化为散段落或纯 bullet。正文不堆类名、方法名、枚举字段、内部路径或实现步骤，技术差异写在对应表格，用产品语言说明。
6. **唯一停顿点**：Phase 4 输出超级访谈卡后必须结束当前回合等待用户明确确认；未确认前不得写入/覆盖 `delivery/<id>/` 产物。用户确认后进入 Phase 5；有修改意见时更新 Phase 2/3 内容并重新确认。
7. **不越权**：不调用 controller 的 `flow check` / `approve` / gate；不写 `.flow/`、数据库、业务仓；不删除/回退其他 `<id>` 的目录；不改 `workflow.toml`。配置或范围需要变化时告知用户并由编排器走 route/prd/reopen 流程。
8. **不虚构**：未知信息写「待确认」并在超级访谈卡集中列出；不得编造仓库、文件路径、契约、需求或验收证据。
9. **中文 EARS 精确需求写法（不单独生成 ears.md）**：EARS 是句式结构，不要求写英文；中文 PRD 用中文表达，英文关键词只用于自查，不要整句照抄英文模板。写法：通用 `系统应 <行为>`、事件 `当 <触发> 时，系统应 <行为>`、状态 `在 <状态> 下，系统应 <行为>`、异常 `如果 <异常条件>，则系统应 <恢复行为>`、可选 `在启用 <功能> 时，系统应 <行为>`。标注主体 `actor`（`system` / `upstream` / `operator` / `frontend`）：只有 `system` / `upstream` 写成系统行为需求，`operator` 写配置约定、`frontend` 写展示约定，不拆成后端功能点。EARS 直接写入 `prd.md`，对应验收写入 `cases.json`，不新增独立的 `ears.md` 或其他需求文件。
10. **PRD 行为可验收、不把核心规则推给后续阶段**：每个需求写清触发/前置、行为主体、系统可观测结果与业务边界；生成时机、保存/查询入口、失败隔离、人工采纳的记录方式与权限边界等业务规则要在 PRD 说清，不能只用“由后续规格确定”代替。

## 输出与交接

- 写入文件：`delivery/<id>/prd.md`、`delivery/<id>/cases.json`、`delivery/<id>/repo-scope.json`，按需 `delivery/<id>/contracts/<id>.yaml`。
- 自查通过后向编排器/用户返回交接摘要（模板见 `steps/phase-6-handoff.md`），说明需求/用例/仓库/契约统计、未决项，以及由编排器执行的下一步 `flow check <id> prd`（之后进入 `WAITING` 审批，不在本 skill 内完成）。
- 详细字段与校验规则见 `references/checklist.md`。
