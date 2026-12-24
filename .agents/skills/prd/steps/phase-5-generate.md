# Phase 5：生成交付产物

**前提**：Phase 4 已获得用户明确确认。只写 `delivery/<id>/` 下的以下文件；不要改业务仓、`.flow/`、数据库或 `workflow.toml`。

## Step 5.1：生成 `delivery/<id>/prd.md`

**严格按 `templates/prd.md` 的结构写**（可以增加子标题，但不得删除、改名、合并以下一级章节和关键表头；不得退化成一大段文字或纯 bullet）：

```markdown
# 【PRD】<需求名称>

## 文档信息
## 一、需求背景与目标
### 1.1 现状与问题
### 1.2 目标与收益
### 1.3 本期范围与非目标
## 二、用户、角色与权限边界
## 三、业务规则与约束
## 四、需求清单（EARS）
| 需求 ID | 需求名称 | actor | EARS 需求描述 | 优先级 | 验收用例 |
## 五、场景与验收
| 用例 ID | 需求 ID | 触发/前置 | 输入/操作 | 可观测预期 | 验证方式 |
### 5.1 异常与失败处理
### 5.2 兼容性与边界
## 六、与技术需求的差异
## 七、待确认事项
## 八、仓库影响表
<!-- scope -->
```

要求：

1. **正文写在 `<!-- scope -->` 之前**；`<!-- scope -->` 之后不要手写影响表（控制器在 `flow check prd` 时会生成/覆盖为仓库影响表）。保留该标记一次且仅一次。
2. **每个 `req_id` 与 `case_id` 都必须出现在正文中**：需求必须写进「四、需求清单（EARS）」表，一行一个 `R-xx`；每个用例必须写进「五、场景与验收」表，一行一个 `TC-xx`；否则 `flow check prd` 会报 `prd.md R-01 TC-01` 或结构校验失败。`R-xx` 唯一且连续，不得重复编号；表的 `req_id` 列必须与 `cases.json` 一致。
3. 内容要求：
   - 二、用户、角色与权限边界：角色/权限范围、可执行操作、禁止行为；三、业务规则与约束：可验证规则及异常边界，必须用表格；
   - 五、场景与验收：覆盖 `cases.json` 的每个用例（输入/预期与 `expected` 一致）、正常/异常/边界/兼容性；5.1/5.2 分别写异常恢复与兼容边界；
   - 六、与技术需求的差异：用表格说明范围与业务规则差异，不写实现方案；
   - 用产品/业务语言描述行为、规则与验收，不堆类名、方法名、枚举字段、数据库字段、内部路径或具体实现步骤；不要只写抽象口号或把核心行为留成“由后续规格确定”。
   - **中文 EARS 句式**：需求表中的 EARS 描述使用中文结构（`系统应 ...` / `当 <触发> 时，系统应 ...` / `在 <状态> 下，系统应 ...` / `如果 <异常>，则系统应 ...` / `在启用 <条件> 时，系统应 ...`），不要整句写 `The system shall ...` 英文模板；每条需求标注 `actor`（`system`/`upstream`/`operator`/`frontend`），只有 `system` / `upstream` 写成系统行为需求，`operator` / `frontend` 分别写为配置约定 / 展示约定；不新增独立的 `ears.md`。
   - **可验收的业务规则**：写清触发/前置、可观测结果、生成/保存/查询入口、失败隔离与重试、人工采纳记录与权限边界，避免空泛；每个需求至少有一个用例覆盖。
4. 需求与用例预期必须与 `cases.json` 一致，不得出现 PRD 写 A、用例写 B 的矛盾；`cases.json` 的 `input` 写清触发/前置，`expected` 写清可观测结果，并与 PRD 的 EARS 句式对应。
5. 未确认项写在「七、待确认事项」表，并在 Phase 6 交接摘要列出。

## Step 5.2：生成 `delivery/<id>/cases.json`

- JSON 数组，每项严格按字段（多余字段会导致 schema 校验失败）：

```json
{
  "case_id": "TC-01",
  "req_id": "R-01",
  "repo_id": "order-query",
  "input": "completed",
  "expected": "仅返回已完成订单",
  "method": "auto",
  "required": true
}
```

- `case_id` 全局唯一、`req_id` 非空、`repo_id` 必须是 `repo-scope.json` 中声明的已注册仓；`method` 只能 `auto|manual`；`required` 为布尔值。
- 每个用例的 `repo_id` + `case_id` + `req_id` 必须在对应仓库条目中同时存在（`case_ids` 与 `req_ids`）。
- `required=true` 的用例必须能被后续 Spec 的同仓任务覆盖；拆分时确保每条的 `input/expected` 具体、可验证。
- 与 `prd.md` 正文中的用例列表一致；不要遗漏 Phase 3 确认过的 `R-xx` / `TC-xx`。

## Step 5.3：生成 `delivery/<id>/repo-scope.json`

- JSON 数组，条目字段严格如下（顺序建议与模板一致）：

```json
{
  "repo_id": "order-query",
  "access": "modify",
  "req_ids": ["R-01"],
  "case_ids": ["TC-01"],
  "responsibility": "按状态筛选订单",
  "forbidden": ["billing"],
  "contract_ids": [],
  "evidence": ["src/query.py"]
}
```

- `repo_id` 必须已注册且不重复；`access` 只能 `modify|read_only`；配置 `read_only=true` 的仓必须用 `read_only`；至少一个 `modify`。
- `req_ids`、`case_ids` 非空；每个用例所属仓的条目必须声明其 `case_id` 和 `req_id`；每个需求至少有一个 `modify` 仓负责对应用例。
- `evidence` 至少一项，且每个路径都是基线中真实存在的相对路径（不要写绝对路径或 `..`）；修改仓列关键文件，只读仓列兼容验证需要的文件。
- `forbidden` 写相对路径/目录；没有填 `[]`。
- 有跨仓契约的仓在 `contract_ids` 中声明；无跨仓填 `[]`。

## Step 5.4：生成 `delivery/<id>/contracts/<id>.yaml`

仅当 `repo-scope.json` 中某些仓声明了 `contract_ids` 时创建：路径 `delivery/<id>/contracts/<id>.yaml`，文件名字符必须符合 `[A-Za-z0-9][A-Za-z0-9_-]*`。字段要求（全部非空）：

```yaml
provider: order-query
consumers: [order-entry]
version: v1
request: {status: string}
response: {orders: array}
errors: {invalid_status: 400}
null_behavior: all
compatibility: [empty returns all]
order: [order-query, order-entry]
```

- `{provider} ∪ consumers` 必须等于 `order` 集合，也等于 `repo-scope.json` 中声明该 `contract_id` 的仓库集合；至少两方；建议提供方在 `order` 中排在消费方前。
- 若删除某契约，保证 `repo-scope.json` 不再引用，并清理 `delivery/<id>/contracts/` 下对应的旧文件。
- 没有跨仓交互则不需要 `contracts/` 文件（空目录可省略）。

## Step 5.5：写完后

不要调用 `flow check` / `flow approve`。继续加载 `phase-6-handoff.md` 做自查与交接。
