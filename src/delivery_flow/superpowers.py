"""Superpowers v7.1.0 owns plan extraction, completion records and branch review packages."""

import shlex
import subprocess
import tempfile
from pathlib import Path

from . import git
from .core import atomic, require, run

SKILLS = Path(".deps/superpowers/skills")
SDD = "subagent-driven-development"
EXEC = "executing-plans"
SCRIPTS = {name: SDD for name in ("sdd-repo", "sdd-workspace", "task-brief", "review-package")}
SCRIPTS.update({"task-start": EXEC, "task-done": EXEC})


def script(name):
    return (SKILLS / SCRIPTS[name] / "scripts" / name).resolve()


def check_install():
    for name in SCRIPTS:
        require(script(name).is_file(), f"缺少 Superpowers 脚本 {script(name)}")
    tag = git.git(SKILLS.parent, "describe", "--tags", "--exact-match")
    require(tag == "v7.1.0", f"Superpowers 版本不符 {tag}")
    require(
        not git.git(SKILLS.parent, "status", "--porcelain", "--", "skills"), "Superpowers skills 有本地改动"
    )
    return tag


def call(name, tree, *args):
    try:
        return run(["bash", str(script(name)), *map(str, args)], tree)
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Superpowers {name}: {exc.stderr.strip()}") from exc


def validate_plan(plan, tasks):
    """Verify local numbering against global IDs with the same extractor task-start uses."""
    check_install()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "brief.md"
        for n, task in enumerate(tasks, 1):
            call("task-brief", Path.cwd(), plan.resolve(), n, out)
            heading = f"### Task {n}: {task['task_id']}"
            lines = out.read_text().splitlines()
            require(
                lines.count(heading) == 1 and any(x.strip() for x in lines[lines.index(heading) + 1 :]),
                f"{plan} 需要唯一的 {heading} 和执行步骤",
            )
            task["plan_number"] = n


def frozen_plan(w, repo):
    source = w.folder / "repos" / repo / "plan.md" if w.route == "FULL" else w.change / "tasks.md"
    return Path(w.data["refs"]["spec"]["files"][str(source)]["copy"]).resolve()


def workspace(tree, plan):
    require(plan.is_file(), f"冻结计划缺失 {plan}")
    ws = Path(call("sdd-workspace", tree, plan)).resolve()
    require(
        ws.parent == tree / ".superpowers/sdd" and (ws / "plan-path").read_text().strip() == str(plan),
        f"Superpowers 工作区不匹配 {ws}",
    )
    return ws


def ledger(ws):
    path = ws / "progress.md"
    return path.read_bytes() if path.exists() else b""


def start(tree, plan, n, base, logs):
    check_install()
    ws = workspace(tree, plan)
    result = call("task-start", tree, plan, n)
    brief = ws / f"task-{n}-brief.md"
    require(
        result.splitlines() == [f"brief: {brief}", f"base: {base}"], "task-start 返回的简报或 BASE 不匹配"
    )
    atomic(logs / "task-start.txt", result.encode())
    atomic(logs / "ledger-before", ledger(ws))
    return atomic(logs / brief.name, brief.read_bytes()).read_text()


def check_ledger(tree, plan, logs):
    require(
        ledger(workspace(tree, plan)) == (logs / "ledger-before").read_bytes(),
        "Worker 改写了 Superpowers 台账",
    )


def complete(tree, plan, n, base, commands, logs):
    ws = workspace(tree, plan)
    before = (logs / "ledger-before").read_bytes()
    require(commands, "缺少任务验证命令")
    if ledger(ws) == before:
        cmd = commands[0] if len(commands) == 1 else ["bash", "-ec", " && ".join(map(shlex.join, commands))]
        call("task-done", tree, plan, n, base, "--", *cmd)
    # PREPARED may be replayed after task-done appended but before MySQL committed.
    current = ledger(ws)
    prefix = before or f"# SDD ledger — plan: {plan}\n".encode()
    entry = current.removeprefix(prefix).decode().splitlines()
    interval = (
        git.git(tree, "rev-parse", "--short=7", base) + ".." + git.git(tree, "rev-parse", "--short=7", "HEAD")
    )
    log = f"task-{n}-tests.log"
    require(
        current.startswith(prefix)
        and len(entry) == 1
        and entry[0].startswith(f"Task {n}: complete (commits {interval}, tests: ")
        and "→ exit 0" in entry[0]
        and log in entry[0],
        "Superpowers 台账与本次提交不一致",
    )
    atomic(logs / log, (ws / log).read_bytes())
    atomic(logs / "progress.md", current)


def review(tree, plan, base, head, logs):
    ws = workspace(tree, plan)
    package = ws / f"review-{head}.diff"
    call("review-package", tree, plan, base, head, package)
    atomic(logs / "review.diff", package.read_bytes())
    atomic(logs / "progress.md", (ws / "progress.md").read_bytes())
