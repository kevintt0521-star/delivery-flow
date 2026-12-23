import graphlib
import json
from pathlib import Path

import yaml

from . import superpowers
from .core import atomic, digest, dump, ident, read, relative, require, run, schema


def registry(cfg, ids=None):
    result = {}
    for rid in cfg["repos"] if ids is None else ids:
        require(ident(rid) in cfg["repos"], f"未注册仓 {rid}")
        repo = cfg["repos"][rid]
        root = Path(repo["path"]).resolve()
        require(str(root) == run(["git", "rev-parse", "--show-toplevel"], root), f"非 Git 根 {rid}")
        require(str(root) not in [v["root"] for v in result.values()], f"重复根 {rid}")
        sha = run(["git", "rev-parse", "--verify", repo["base_ref"] + "^{commit}"], root)
        result[rid] = dict(root=str(root), base_commit=sha, read_only=repo.get("read_only", False))
    return result


def unique(rows, key):
    result = {}
    for r in rows:
        k = ident(r[key])
        require(k not in result, f"重复 {key} {k}")
        result[k] = r
    return result


def impact(folder, cfg, full):
    path = folder / "repo-scope.json"
    entries = read(path)
    schema("repo-scope", entries)
    repos = unique(entries, "repo_id")
    roots = registry(cfg, repos)
    cases = read(folder / "cases.json")
    schema("cases", cases)
    tests = unique(cases, "case_id")
    files = [path, folder / "cases.json"]
    require(any(r["access"] == "modify" for r in entries), "无可写仓")
    for k, r in repos.items():
        info = roots[k]
        require(not info["read_only"] or r["access"] == "read_only", f"{k} 只读")
        if r["base_commit"] == "HEAD":
            r["base_commit"] = info["base_commit"]
        require(r["base_commit"] == info["base_commit"], f"{k} 基线不符")
        for name in r["evidence"]:
            run(["git", "cat-file", "-e", r["base_commit"] + ":" + str(relative(name))], info["root"])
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
        cols = list(entries[0])
        rows = [
            "|".join(cols),
            "|".join(["---"] * len(cols)),
            *["|".join(str(r[k]) for k in cols) for r in entries],
        ]
        atomic(prd, (body + "\n\n<!-- scope -->\n" + "\n".join(rows) + "\n").encode())
    return dict(repos=repos, roots=roots, cases=cases, contracts=contracts), files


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
            ["git", "ls-tree", "-r", "--name-only", r["base_commit"]], data["roots"][k]["root"]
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
            origin = f"repos/{t['repo_id']}/tasks.md" if full else "tasks.json"
            if not full:
                lines.append(f"### Task {i}: {t['task_id']}")
            lines.append(
                f"- [ ] 1.{i} {t['task_id']} {origin} "
                + dump({key: t[key] for key in ("repo_id", "req_ids", "case_ids", "contract_ids", "depends")})
            )
            if not full:
                lines.extend(
                    [
                        "先写失败测试再实现，执行以下验证。",
                        dump(t["verify"]),
                        "Expected: " + t["expected"],
                        "",
                    ]
                )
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
