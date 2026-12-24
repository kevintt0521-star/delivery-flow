# Phase 1：上下文准备（Context Collection）

**目标**：在需求对话前，收集 delivery-flow 中与本需求相关的既有材料、仓库范围与代码事实。**完成本阶段后直接进入 Phase 2，不等待用户输入。**

## Step 1.1：定位变更与输入

1. 确认用户提供了 `<id>`（合法格式 `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`）或能从 `delivery/` 定位当前 FULL 变更。
2. 读取（只读）：
   - `delivery/<id>/explore.md`：目标、非目标、代码依据、影响仓、风险、验收
   - `delivery/<id>/route-input.json`：`goal / acceptance / repos / risks / unknowns / local / reversible / proposal / baseline_change`
   - 可选只读 `flow status <id> --json`：确认 `route ∈ {FULL, LITE_PROPOSE}`、`stage=prd`（若 `stage` 不是 `prd` 或 `route` 不在其中，先向用户说明当前阶段，不进入 PRD 生成）
3. 若 `route-input.unknowns` 非空，说明路由尚未澄清：列出未知项，建议先回 `route` 阶段补齐后再进入 PRD；不要自行假设答案。

## Step 1.2：读取模板、策略与已有产物

- 读取模板：`templates/prd.md`、`templates/cases.json`、`templates/repo-scope.json`、`templates/contract.yaml`。
- 读取 `workflow.toml` 的 `[repos.*]`（只读）：记录已注册仓库 id、`path`、`read_only`、`base_ref`；**不要修改配置**。
- 若为修订场景，读取已有 `delivery/<id>/prd.md`、`cases.json`、`repo-scope.json`、`contracts/*.yaml`，保留可用的需求/用例 ID，并标记需要变化的范围。

## Step 1.3：提取需求关键词与仓库线索

- 从用户输入与 `explore.md` 提取关键词（业务术语、页面/功能名、动作）。
- 读取执行基线 `delivery/<id>/baseline.json`（缺省按 `workflow.toml` 的 `base_ref`）。对 `route-input.repos` 中的每个仓，只读查看基线代码/目录与已有文档，确认：
  - 该仓是 `modify` 还是 `read_only`（配置标记只读的仓必须只读；可写仓也可作为只读参考）
  - 可作为 `repo-scope.json` `evidence` 的真实基线路径（`git ls-tree -r --name-only <base_ref>`、`git show <base_ref>:<path>` 或读取工作区文件）
  - 相关业务规则/权限/异常线索
- **只读**：不改业务代码、不执行构建/测试、不新建分支或 worktree。

## Step 1.4：输出内部上下文摘要

生成简洁的上下文摘要（供 Phase 2/3 使用，可不必单独展示）：

```
上下文摘要（<id>）
- 变更名称：<id>
- 需求目标：<来自 explore/route-input/user>
- 验收要点：<来自 route-input.acceptance>
- 受影响仓：<repo_id(access) ...>
- 已知风险/约束：<risks / 只读仓 / 禁止路径 / 兼容性>
- 代码依据：<路径/行为摘要>
- 待补信息：<尚不清楚、需要 Phase 4 提问的项>
```

完成后立即加载 `phase-2-dialogue.md`。
