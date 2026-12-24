import graphlib
import json
import re
import shlex
from pathlib import Path

import yaml

from . import superpowers
from .core import atomic, digest, dump, ident, read, relative, require, run, schema


def read_baseline(folder, cfg, repos, fallback=None):
    """Resolve the execution baseline from delivery/<id>/baseline.json."""
    path = Path(folder) / "baseline.json"
    entries = {}
    if path.is_file():
        data = read(path)
        entries = data.get("repos", data) if isinstance(data, dict) else None
        require(isinstance(entries, dict), "baseline.json 格式错误")
    merged = dict(fallback or {})
    merged.update({k: v for k, v in entries.items() if v})
    result = {}
    for rid in repos:
        require(ident(rid) in cfg["repos"], f"未注册仓 {rid}")
        repo = cfg["repos"][rid]
        ref = str(merged.get(rid) or repo["base_ref"])
        root = Path(repo["path"]).resolve()
        result[rid] = run(
            ["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], root
        )
    return result


def write_baseline(folder, values):
    return atomic(Path(folder) / "baseline.json", {"repos": dict(values)})


def registry(cfg, ids=None, *, pinned=None, baseline=None):
    result = {}
    for rid in cfg["repos"] if ids is None else ids:
        require(ident(rid) in cfg["repos"], f"未注册仓 {rid}")
        repo = cfg["repos"][rid]
        root = Path(repo["path"]).resolve()
        require(str(root) == run(["git", "rev-parse", "--show-toplevel"], root), f"非 Git 根 {rid}")
        require(str(root) not in [v["root"] for v in result.values()], f"重复根 {rid}")
        if baseline and rid in baseline:
            ref = baseline[rid]
        elif pinned is not None:
            ref = pinned[rid]["base_commit"]
        else:
            ref = repo["base_ref"]
        sha = run(["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], root)
        result[rid] = dict(root=str(root), base_commit=sha, read_only=repo.get("read_only", False))
    return result


def unique(rows, key):
    result = {}
    for r in rows:
        k = ident(r[key])
        require(k not in result, f"重复 {key} {k}")
        result[k] = r
    return result


PRD_HEADINGS = (
    "## 文档信息",
    "## 一、需求背景与目标",
    "## 二、用户、角色与权限边界",
    "## 三、业务规则与约束",
    "## 四、需求清单（EARS）",
    "## 五、场景与验收",
    "## 六、与技术需求的差异",
    "## 七、待确认事项",
    "## 八、仓库影响表",
)
PRD_ACTORS = {"system", "upstream", "operator", "frontend"}


def _prd_cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def validate_prd_structure(body, cases, repos):
    lines = body.splitlines()
    for heading in PRD_HEADINGS:
        require(
            sum(1 for line in lines if line.strip() == heading) == 1,
            f"prd.md 缺少或重复章节 {heading}，请按 templates/prd.md 结构化模板填写",
        )
    requirements = {}
    scenarios = {}
    for line in lines:
        if not line.strip().startswith("|"):
            continue
        cells = _prd_cells(line)
        if not cells:
            continue
        if re.fullmatch(r"R-\d+", cells[0]):
            rid = cells[0]
            require(len(cells) >= 6, f"prd.md {rid} 需求表列不完整")
            require(rid not in requirements, f"prd.md 重复需求 ID {rid}")
            require(cells[1].strip(), f"prd.md {rid} 缺需求名称")
            require(cells[2] in PRD_ACTORS, f"prd.md {rid} actor 非法：{cells[2]}")
            desc = cells[3]
            require(
                "shall" not in desc.lower() and any("\u4e00" <= ch <= "\u9fff" for ch in desc),
                f"prd.md {rid} 需使用中文 EARS 描述，不得照抄英文模板",
            )
            require(cells[4].strip(), f"prd.md {rid} 缺优先级")
            require(cells[5].strip(), f"prd.md {rid} 缺关联验收用例")
            requirements[rid] = cells
        elif re.fullmatch(r"TC-\d+", cells[0]):
            tid = cells[0]
            require(len(cells) >= 6, f"prd.md {tid} 场景表列不完整")
            require(tid not in scenarios, f"prd.md 重复用例 ID {tid}")
            scenarios[tid] = cells
    want_reqs = {r for entry in repos.values() for r in entry["req_ids"]}
    want_cases = {c["case_id"] for c in cases}
    require(
        set(requirements) == want_reqs,
        f"prd.md 需求清单与范围不一致：缺 {sorted(want_reqs - set(requirements))}，多 {sorted(set(requirements) - want_reqs)}",
    )
    require(
        set(scenarios) == want_cases,
        f"prd.md 场景与 cases.json 不一致：缺 {sorted(want_cases - set(scenarios))}，多 {sorted(set(scenarios) - want_cases)}",
    )
    by_case = {c["case_id"]: c for c in cases}
    for tid, cells in scenarios.items():
        require(
            cells[1] == by_case[tid]["req_id"],
            f"prd.md {tid} 的需求映射 {cells[1]} 与 cases.json {by_case[tid]['req_id']} 不一致",
        )


def impact(folder, cfg, full, baseline=None):
    path = folder / "repo-scope.json"
    entries = read(path)
    schema("repo-scope", entries)
    repos = unique(entries, "repo_id")
    if baseline is None:
        legacy = {k: r.get("base_commit") for k, r in repos.items() if r.get("base_commit")}
        baseline = read_baseline(folder, cfg, list(repos), legacy)
    roots = registry(cfg, repos, baseline=baseline)
    cases = read(folder / "cases.json")
    schema("cases", cases)
    tests = unique(cases, "case_id")
    files = [path, folder / "cases.json"]
    require(any(r["access"] == "modify" for r in entries), "无可写仓")
    for k, r in repos.items():
        info = roots[k]
        require(not info["read_only"] or r["access"] == "read_only", f"{k} 只读")
        sha = info["base_commit"]
        for name in r["evidence"]:
            run(["git", "cat-file", "-e", sha + ":" + str(relative(name))], info["root"])
        for tc in r["case_ids"]:
            require(tc in tests and tests[tc]["req_id"] in r["req_ids"], f"{k} {tc} 需求关联")
        for req in r["req_ids"]:
            require(
                any(
                    t["req_id"] == req and repos.get(t["repo_id"], {}).get("access") == "modify"
                    for t in cases
                ),
                f"{k} {req} 缺责任方",
            )
    for tc, t in tests.items():
        r = repos.get(t["repo_id"], {})
        require(
            tc in r.get("case_ids", []) and t["req_id"] in r["req_ids"],
            f"{t['repo_id']} {t['req_id']} {tc} 无责任方",
        )
    contracts = {}
    for cid in sorted({c for r in entries for c in r["contract_ids"]}):
        f = folder / "contracts" / (ident(cid) + ".yaml")
        files.append(f)
        c = yaml.safe_load(f.read_text())
        contracts[cid] = c
        for (
            key
        ) in "provider consumers version request response errors null_behavior compatibility order".split():
            require(c.get(key), f"{cid} 缺 {key}")
        parties = {c["provider"], *c["consumers"]}
        require(
            len(parties) > 1
            and set(c["order"]) == parties == {k for k, r in repos.items() if cid in r["contract_ids"]},
            f"{cid} 契约双方不一致",
        )
    atomic(path, entries)
    if full:
        prd = folder / "prd.md"
        files.append(prd)
        body = prd.read_text().split("<!-- scope -->")[0].rstrip()
        for t in cases:
            require(t["req_id"] in body and t["case_id"] in body, f"prd.md {t['req_id']} {t['case_id']}")
        validate_prd_structure(body, cases, repos)
        cols = [k for k in entries[0] if k != "base_commit"]
        rows = [
            "|".join(cols),
            "|".join(["---"] * len(cols)),
            *["|".join(str(r.get(k, "")) for k in cols) for r in entries],
        ]
        atomic(prd, (body + "\n\n<!-- scope -->\n" + "\n".join(rows) + "\n").encode())
    return dict(repos=repos, roots=roots, cases=cases, contracts=contracts, baseline=baseline), files


def designs(folder, data):
    files = []
    for k, r in data["repos"].items():
        if r["access"] != "modify":
            continue
        d = folder / "repos" / k
        constraints = d / "constraints.md"
        design = d / "design.md"
        files.extend([constraints, design])
        rules = constraints.read_text()
        body = design.read_text()
        sources = run(
            ["git", "ls-tree", "-r", "--name-only", data["roots"][k]["base_commit"]], data["roots"][k]["root"]
        ).splitlines()
        for name in sources:
            if Path(name).name in (
                "AGENTS.md",
                "pom.xml",
                "package.json",
                "pyproject.toml",
                "go.mod",
                "Cargo.toml",
            ):
                require(name in rules and name in body, f"{k} {design} 缺 {name}")
        for req in r["req_ids"]:
            require(req in body, f"{k} {design} 缺 {req}")
        for cid in r["contract_ids"]:
            require(
                cid in body and dump(data["contracts"][cid]) in body, f"{k} {r['req_ids']} {cid} 契约不一致"
            )
    return files


def order(tasks):
    for k, t in tasks.items():
        require(set(t["depends"]) <= tasks.keys(), f"{k} 未声明依赖 {t['depends']}")
    try:
        return list(graphlib.TopologicalSorter({k: t["depends"] for k, t in tasks.items()}).static_order())
    except graphlib.CycleError as e:
        raise ValueError(f"任务环路 {e.args[1]}") from e


def _render_task(i, t, full):
    lines = [
        f"### Task {i}: {t['task_id']}",
        "",
        f"- [ ] 1.{i} {t['task_id']} 完成实现并通过验证",
        f"- **仓库**：`{t['repo_id']}`",
        f"- **节点**：`{t['node_id']}`",
        f"- **需求**：{'、'.join(t['req_ids'])}",
        f"- **验收用例**：{'、'.join(t['case_ids'])}",
        f"- **契约**：{'、'.join(t['contract_ids']) or '无'}",
        f"- **依赖**：{'、'.join(t['depends']) or '无'}",
        "- **允许修改路径**：" + "、".join(f"`{path}`" for path in t["paths"]),
        f"- **完成标准**：{t['expected']}",
        f"- **回滚方式**：{t['rollback']}",
    ]
    if full:
        lines.extend(
            [
                f"- **任务定义**：`repos/{t['repo_id']}/tasks.md`",
                f"- **实施计划**：`repos/{t['repo_id']}/plan.md`",
            ]
        )
    else:
        lines.append("- **任务定义**：`tasks.json`")
    lines.append("- **验证命令**：")
    lines.extend(f"  - `{shlex.join(cmd)}`" for cmd in t["verify"])
    lines.extend(
        [
            "- **执行要求**：先写失败测试并确认失败，再最小实现使同一测试通过，最后运行验证命令。",
            "",
        ]
    )
    return lines


def plan(folder, data, route, change):
    full = route == "FULL"
    files = []
    items = []
    for k, r in data["repos"].items():
        d = folder / "repos" / k
        if r["access"] != "modify":
            require(not (d / "tasks.md").exists(), f"{k} 只读")
            continue
        path = d / "tasks.md" if full else folder / "tasks.json"
        files.append(path)
        rows = json.loads(path.read_text().strip().removeprefix("```json").removesuffix("```"))
        schema("tasks", rows)
        if full:
            pf = d / "plan.md"
            files.append(pf)
            superpowers.validate_plan(pf, rows)
        for t in rows:
            tid = t["task_id"]
            require(t["repo_id"] == k and t["node_id"].startswith("dev."), f"{k} {tid} 节点或归属非法")
            for field in ["case_ids", "req_ids", "contract_ids"]:
                require(set(t[field]) <= set(r[field]), f"{k} {tid} {field}")
            for name in t["paths"]:
                p = relative(name)
                for f in r["forbidden"]:
                    require(not p.is_relative_to(f) and not Path(f).is_relative_to(p), f"{k} 禁止路径 {name}")
            items.append(t)
    tasks = unique(items, "task_id")
    order(tasks)
    for c in data["cases"]:
        if c["required"]:
            require(
                any(
                    t["repo_id"] == c["repo_id"]
                    and c["case_id"] in t["case_ids"]
                    and c["req_id"] in t["req_ids"]
                    for t in items
                ),
                f"未覆盖 {c['case_id']}",
            )
    if route != "LITE_DIRECT":
        index = change / "tasks.md"
        lines = ["## 1. Delivery", ""]
        for i, t in enumerate(items, 1):
            lines.extend(_render_task(i, t, full))
        expected = ("\n".join(lines) + "\n").encode()
        if index.exists():
            current = index.read_bytes()
            frozen = data.get("refs", {}).get("spec", {}).get("files", {}).get(str(index), {})
            generated = data.get("generated_tasks_digest", frozen.get("sha"))
            require(
                current == expected or digest(current) == generated, f"{index} 与分仓任务不一致 {list(tasks)}"
            )
            if current != expected:
                atomic(index, expected)
        else:
            atomic(index, expected)
        data["generated_tasks_digest"] = digest(expected)
        if not full:
            superpowers.validate_plan(index, items)
        specs = list(change.glob("specs/*/spec.md"))
        require(specs, f"{change} 缺差量")
        text = "\n".join(p.read_text() for p in specs)
        for c in data["cases"]:
            require(c["case_id"] in text and c["req_id"] in text, f"规格缺 {c['case_id']}")
        files.extend([index, change / "design.md", change / "proposal.md", *specs])
    return tasks, files
