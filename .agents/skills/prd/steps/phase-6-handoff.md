# Phase 6：自查与交接

**目标**：在交给编排器 `flow check <id> prd` 前完成自检，避免把可机械发现的问题带到控制器/gate。**不要调用 `flow check` / `flow approve`。**

## Step 6.1：加载字段校验清单

读取 `.agents/skills/prd/references/checklist.md`，逐项核对（也可用只读 `python` + `jsonschema` 校验 `cases.json` / `repo-scope.json`，不要修改文件或调用 flow）。

## Step 6.2：交付前检查项

**PRD (`prd.md`)**

- [ ] 文件存在于 `delivery/<id>/prd.md`，正文在 `<!-- scope -->` 之前，标记只出现一次；
- [ ] 正文包含 `cases.json` 中每个 `case_id` 与 `req_id`；
- [ ] 章节覆盖：用户/业务规则/权限边界、正常与异常场景/兼容性/验收、与技术需求的差异、仓库影响表；
- [ ] 不写实现方案/类名/方法名/内部字段与路径；无与 `cases.json` 矛盾的预期；
- [ ] 需求/验收使用中文 EARS 句式（系统应/当…时/在…状态下/如果…则/在启用…时）且可观测，不整句照抄英文模板；标注 actor，仅 `system`/`upstream` 作为系统行为需求，未单独生成 `ears.md`；
- [ ] `R-xx` 与 `TC-xx` 各自唯一、R 编号连续不复用，每个 R 至少有一个 TC，每个 TC 指向存在的 R；`repo-scope.json` 覆盖全部 R；
- [ ] 每个需求说明触发/主体/可观测结果/边界，生成/查询/失败隔离/采纳记录等核心业务规则已写清，没有用“由后续规格确定”推掉核心行为；
- [ ] 未决事项在正文标明，并在交接摘要列出。

**用例 (`cases.json`)**

- [ ] 是 JSON 数组，每项仅有 `case_id/req_id/repo_id/input/expected/method/required` 字段；
- [ ] `case_id` 唯一；`repo_id` 已注册且在 `repo-scope.json` 存在；
- [ ] 每个用例的 `req_id/case_id` 在对应仓库条目的 `req_ids/case_ids` 中；
- [ ] 每个需求至少有一个 `modify` 责任仓；`required` 用例可在后续 Spec 被同仓任务覆盖；
- [ ] `input`/`expected` 具体可验证，`method` 为 `auto|manual`。

**范围 (`repo-scope.json`)**

- [ ] `repo_id` 全部已注册、无重复；至少一个 `modify`；注册表只读仓都是 `read_only`；
- [ ] `evidence` 每项为执行基线（`delivery/<id>/baseline.json`，缺省按 `base_ref`）中真实存在的相对路径；
- [ ] `forbidden` 为相对路径；`contract_ids` 与契约文件一致；
- [ ] 每个需求/用例归属一致，只读仓也填写其兼容验证所需的 `req_ids/case_ids/evidence`。

**契约 (`contracts/*.yaml`)**

- [ ] 仅当 `repo-scope.json` 引用了 `contract_ids` 时需要文件；
- [ ] 每份包含 9 个必填字段且非空；`{provider} ∪ consumers == set(order) == 声明该 contract_id 的仓`；至少两方；ID 合法。

**边界**

- [ ] 没有修改业务仓代码/配置/test、没有改 `.flow/`、数据库、`workflow.toml` 或其他 `<id>` 目录；
- [ ] 没有调用 `flow check/approve/run`、没有伪造 gate 回执；
- [ ] 如为修订场景，保留的既有 ID 未被误改；废弃文件已清理。

## Step 6.3：交接摘要（给编排器/用户）

输出以下摘要，然后结束（由编排器继续 `flow check <id> prd`）：

```
PRD 材料已生成：<id>
写入文件：
- delivery/<id>/prd.md
- delivery/<id>/cases.json
- delivery/<id>/repo-scope.json
- delivery/<id>/contracts/<C-xx>.yaml（如有）
统计：需求 <N> 条（R-01..），用例 <M> 条（必测 <K>），仓库 <A> 个（modify <X> / read_only <Y>），契约 <B> 份
待确认事项：<列出；无则写无>
自查：通过（按 references/checklist.md）
下一步（编排器执行）：flow status <id> --json → flow check <id> prd → WAITING 后按审批协议确认
```

## 常见被控制器打回的检查（修改对应源文件后重交编排器检查）

| `flow check prd` 报错 | 修复 |
|---|---|
| `prd.md R-xx TC-xx` / `prd.md <id>` | 把每个 `req_id` 与 `case_id` 写入 `prd.md` 的 `<!-- scope -->` 之前正文 |
| `prd.md 缺少或重复章节 ...` | 严格按 `templates/prd.md` 的一级章节和表头重写，不得删改章节 |
| `prd.md 重复需求 ID R-xx` / `需求清单与范围不一致` / `场景与 cases.json 不一致` | 修正 R/TC 编号唯一性，并同步需求表、场景表、`cases.json`、`repo-scope.json` |
| `prd.md R-xx 需使用中文 EARS 描述` | 把英文 EARS 句子改成中文 EARS 句式（当…时，系统应…等） |
| `重复 case_id` / `重复 repo_id` | 去重并保持 ID 唯一 |
| `<repo> <case> 需求关联` / `无责任方` | 修正 `repo-scope.json` 的 `req_ids/case_ids` 与 `cases.json` 的 `req_id/repo_id` |
| `只读` / `未注册仓` / 证据不存在 | 修正 `access`、`repo_id`、`evidence`；执行基线在 `delivery/<id>/baseline.json` 维护 |
| `<契约> 缺 xxx` / `契约双方不一致` | 补齐契约字段，统一 `provider/consumers/order/contract_ids` |
| `<case_id> 未覆盖` | 该错误通常出在 Spec 阶段；PRD 阶段确保每个必测用例已拆出并归属责任仓 |

修完后把交接摘要更新给编排器；不得自行调用 `flow check`。
