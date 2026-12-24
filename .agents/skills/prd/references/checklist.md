# PRD 产物字段与校验清单

> 本文件参考 `schemas/*.schema.json` 与 `src/delivery_flow/scope.py` 的 `impact()` 校验规则；具体以代码为准。  
> 路径：`delivery/<id>/...` 相对于仓库根目录；模板在 `templates/`。

## 1. `prd.md`

- 路径：`delivery/<id>/prd.md`（FULL / LITE_PROPOSE 路径必需）。
- 结构：必须严格按 `templates/prd.md` 的结构，且 `scope.impact` 会机械校验章节和表格：`## 文档信息`、`## 一、需求背景与目标`、`## 二、用户、角色与权限边界`、`## 三、业务规则与约束`、`## 四、需求清单（EARS）`、`## 五、场景与验收`、`## 六、与技术需求的差异`、`## 七、待确认事项`、`## 八、仓库影响表` 各出现一次。
- 结构化表格要求：
  - 需求清单表表头固定：`| 需求 ID | 需求名称 | actor | EARS 需求描述 | 优先级 | 验收用例 |`；每个 `R-xx` 一行且唯一，actor 只能是 `system`/`upstream`/`operator`/`frontend`，描述为中文 EARS 句式；
  - 场景表表头固定：`| 用例 ID | 需求 ID | 触发/前置 | 输入/操作 | 可观测预期 | 验证方式 |`；每个 `TC-xx` 一行且唯一，`req_id` 与 `cases.json` 保持一致；
  - 章节缺失、重复 R/TC、英文 EARS 模板、需求/用例映射不一致都会使 `flow check prd` 失败。
- `<!-- scope -->` 标记：
  - 控制器取标记前正文作为 `body`，再把 `body + "\n\n<!-- scope -->\n" + 仓库影响表` 写回（覆盖标记后的内容）；
  - 在 `## 仓库影响表` 下保留 `<!-- scope -->`，不要手写标记后的表格。
- 正文必须包含 `cases.json` 中每个 `case_id` 与 `req_id`；缺任何一个会报 `prd.md <id>`。
- PRD 内容为业务需求、规则、权限、场景、兼容、验收；不写实现方案/类名/方法名/内部字段。
- **中文 EARS 写法**：需求/验收使用 EARS 结构的中文表达——通用 `系统应 ...`、事件 `当 ... 时，系统应 ...`、状态 `在 ... 状态下，系统应 ...`、异常 `如果 ...，则系统应 ...`、可选 `在启用 ... 时，系统应 ...`，每条需求标注 `actor`（`system`/`upstream`/`operator`/`frontend`）；只有 `system`/`upstream` 写成系统行为需求，`operator`/`frontend` 分别写为配置/展示约定。英文关键词仅用于自查，不整句照抄英文。EARS 直接写入 `prd.md` 与 `cases.json`，不新增 `ears.md`。
- **ID 唯一与覆盖**：`R-xx` 连续递增且每个编号只定义一条需求，不得重复；每个 R 至少一个 `TC-xx`，每个 TC 的 `req_id` 必须存在；`cases.json` / `repo-scope.json` 覆盖全部 R 且一致。
- **可验收完整性**：写清触发/前置、行为主体、可观测结果、生成/查询入口、失败隔离、采纳记录与权限边界；不把核心行为整体推给后续规格。

## 2. `cases.json`

- Schema：`schemas/cases.schema.json`（数组、`additionalProperties: false`）。
- 字段：

| 字段 | 类型 | 要求 |
|---|---|---|
| `case_id` | string | 非空，全局唯一 |
| `req_id` | string | 非空，对应需求 ID |
| `repo_id` | string | 已注册仓库，且在 `repo-scope.json` 中存在并声明该 `case_id`/`req_id` |
| `input` | string | 非空，具体输入/前置条件 |
| `expected` | string | 非空，可验证预期 |
| `method` | string | `auto` 或 `manual` |
| `required` | boolean | 是否必测 |

- 校验规则：每个用例必须能在 `repo-scope.json` 对应 `repo_id` 的 `case_ids` 与 `req_ids` 中找到；每个 `req_id` 至少有一个 `modify` 责任仓承载对应用例。

## 3. `repo-scope.json`

- Schema：`schemas/repo-scope.schema.json`（数组、必填字段、`additionalProperties: false`）。
- 字段：

| 字段 | 类型 | 要求 |
|---|---|---|
| `repo_id` | string | 已注册仓库 id，不重复 |
| `access` | string | `modify` 或 `read_only`；配置只读的仓必须 `read_only`；至少一个 `modify` |
| `req_ids` | string[] | 非空，该仓负责/兼容验证的需求 ID |
| `case_ids` | string[] | 非空，该仓负责/兼容验证的用例 ID |
| `responsibility` | string | 非空，该仓职责 |
| `forbidden` | string[] | 禁止改动的相对路径/目录，可为空 |
| `contract_ids` | string[] | 参与的跨仓契约 ID，可为空 |
| `evidence` | string[] | 非空；基线中真实存在的相对路径（`git cat-file -e <base>:<path>` 可验证） |

- 额外规则（`scope.impact`）：
  - 仓根唯一，不得未注册；执行基线由 `delivery/<id>/baseline.json` 维护，不在 `repo-scope.json` 中；
  - `evidence` 在基线中必须存在；
  - 每个条目声明的 `case_ids` 必须在 `cases.json` 存在，且其 `req_id` 在该条目 `req_ids` 中；
  - `cases.json` 的每个用例必须被其 `repo_id` 条目声明 `case_id` 与 `req_id`；
  - 每个 `req_id` 至少有一个 `modify` 仓通过某个用例负责。

## 4. `contracts/<id>.yaml`

- 路径：`delivery/<id>/contracts/<id>.yaml`；`<id>` 必须匹配标识规则（字母数字开头，可含 `_`/`-`）。
- 必填字段（全部非空）：`provider`、`consumers`、`version`、`request`、`response`、`errors`、`null_behavior`、`compatibility`、`order`。
- 一致性规则：
  - `parties = {provider} ∪ consumers`；`len(parties) > 1`；
  - `set(order) == parties`；
  - 声明的 `contract_ids` 包含该契约的仓库集合 == `parties`；
  - 建议 `provider` 位于 `order` 首位（发布顺序）。
- 字段语义要具体（例如 `compatibility` 写可检查的兼容样例，不要空泛描述）。

## 5. 产物写入边界

- 只写 `delivery/<id>/` 下：`prd.md`、`cases.json`、`repo-scope.json`、`contracts/*.yaml`。
- 不改 `.flow/`、数据库、`workflow.toml`、业务仓或其他 `<id>`；不调用 `flow check/approve/run/reopen`。
- 控制器在 `flow check <id> prd` 时会校验以上全部内容并生成/更新仓库影响表，之后进入 `WAITING` 等用户审批。
