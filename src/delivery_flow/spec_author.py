"""Run a read-only Codex author and materialize its Spec artifacts in the control repository."""

from pathlib import Path

from . import git, openspec
from .codex import invoke
from .core import Refused, atomic, dump, require, schema, uid
from .model_router import policy, resolve


def author(w, node, repo):
    data = w.data
    if data["repos"].get(repo, {}).get("access") != "modify":
        raise Refused(f"{repo} 不在可写仓范围")
    picked = resolve(policy(w.cfg, data["repos"]), repo, node)
    openspec.inspect(w.id)
    full = w.route == "FULL"
    local = w.folder / "repos" / repo
    outputs = {}
    if node == "spec.design":
        if full:
            outputs.update(constraints=local / "constraints.md", repo_design=local / "design.md")
        if len(data["repos"]) == 1:
            outputs.update(
                proposal=w.change / "proposal.md",
                design=w.change / "design.md",
                delta=w.change / "specs" / "delivery" / "spec.md",
            )
    elif full:
        outputs.update(tasks=local / "tasks.md", plan=local / "plan.md")
    else:
        outputs["tasks"] = w.folder / "tasks.json"

    rules = Path(".deps/superpowers/skills/writing-plans/SKILL.md")
    prompt = {
        "change_id": w.id,
        "node": node,
        "repo": data["repos"][repo],
        "cases": [case for case in data["cases"] if case["case_id"] in data["repos"][repo]["case_ids"]],
        "contracts": {cid: data["contracts"][cid] for cid in data["repos"][repo]["contract_ids"]},
        "inputs": {
            path: Path(item["copy"]).read_text()
            for stage, snapshot in data["refs"].items()
            if stage in ("route", "prd", "design")
            for path, item in snapshot["files"].items()
            if Path(path).suffix in (".md", ".yaml")
            and ("repos" not in Path(path).parts or repo in Path(path).parts)
        },
        "current": {key: path.read_text() for key, path in outputs.items() if path.is_file()},
        "outputs": list(outputs),
        "task_schema": Path("schemas/tasks.schema.json").read_text(),
        "writing_plans": rules.read_text() if node == "spec.tasks" else "",
        "instructions": (
            "阅读只读 Git 检出和输入材料。只返回 outputs 中要求的草稿，禁止写文件、提交或审批。"
            "artifacts 的 id 必须与 outputs 一一对应。tasks 的 content 是符合 task_schema 的 JSON 数组字符串。"
            "plan 逐仓编号，按 tasks 顺序使用 ### Task 1: T-01 格式，写出 RED/GREEN 和预期。"
            "repo_design 载明需求 ID、约束文件路径及契约的规范化 JSON（按键排序、保留 Unicode）。"
            "delta 写 OpenSpec ADDED Requirements 和 WHEN/THEN 场景，覆盖每个需求和用例 ID。"
        ),
    }
    if node == "spec.tasks" and not full:
        for name in ("proposal.md", "design.md"):
            prompt["inputs"][name] = (w.change / name).read_text()
    info = data["roots"][repo]
    logs = w.root / "spec-authors" / uid()
    with git.checkout(Path(info["root"]), info["base_commit"]) as tree:
        result, thread, _ = invoke(
            picked["requested_model"], prompt, "spec-draft", logs, tree, effort=picked["reasoning_effort"]
        )
        require(git.head(tree) == info["base_commit"], "Spec 作者改变了检出版本")
        git.clean(tree)
    data.setdefault("authors", []).append(thread)
    w.save(w.state)
    artifacts = {a["id"]: a["content"] for a in result["artifacts"]}
    require(
        len(artifacts) == len(result["artifacts"]) and artifacts.keys() == outputs.keys(),
        "Spec 草稿文件不匹配",
    )
    for key, content in artifacts.items():
        require(content.strip(), f"Spec 草稿为空 {key}")
    if "tasks" in artifacts:
        import json

        tasks = json.loads(artifacts["tasks"])
        schema("tasks", tasks)
        require(all(task["repo_id"] == repo for task in tasks), "Spec 任务归属错误")
        artifacts["tasks"] = dump(tasks)
    for key, path in outputs.items():
        atomic(path, (artifacts[key].rstrip() + "\n").encode())
    return dict(repo=repo, node=node, **picked, files=[str(p) for p in outputs.values()], logs=str(logs))
