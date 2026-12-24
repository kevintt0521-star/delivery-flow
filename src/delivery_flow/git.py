import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .core import atomic, child_env, relative, require, run


def git(path, *args):
    return run(["git", *args], path)


def head(path):
    return git(path, "rev-parse", "HEAD")


def clean(path):
    require(not git(path, "status", "--porcelain", "--untracked-files=all"), f"未登记变动 {path}")


def reset_worktree(w, k):
    info = w.data["roots"][k]
    path = (w.root / "worktrees" / k).resolve()
    root = info["root"]
    if path.exists():
        git(root, "worktree", "remove", "--force", str(path))
    git(root, "worktree", "prune")
    branch = "flow/" + w.id
    listed = subprocess.run(
        ["git", "branch", "--list", branch], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    if listed:
        git(root, "branch", "-D", branch)


def worktree(w, k):
    info = w.data["roots"][k]
    require(w.data["repos"][k]["access"] == "modify" and not info["read_only"], f"{k} 只读")
    path = (w.root / "worktrees" / k).resolve()
    root = info["root"]
    base = info["base_commit"]
    branch = "flow/" + w.id
    require(
        path.parent == (w.root / "worktrees").resolve() and not (w.root / "worktrees").is_symlink(),
        "工作树越界",
    )
    if not path.exists():
        git(root, "worktree", "add", "-b", branch, str(path), base)
    require(
        git(path, "rev-parse", "--show-toplevel") == str(path)
        and git(path, "branch", "--show-current") == branch
        and git(root, "rev-parse", branch) == head(path),
        "工作树或分支错误",
    )
    git(path, "merge-base", "--is-ancestor", base, "HEAD")
    return path


def changed(path, base, allowed):
    require(head(path) == base, "Worker 改动 HEAD")
    files = set()
    for args in [
        ("diff", "--no-renames", "--name-only", "-z", base),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    ]:
        raw = subprocess.check_output(["git", *args], cwd=path, env=child_env()).decode()
        files.update(raw.split("\0")[:-1])
    for f in files:
        p = relative(f)
        require(
            any(p.is_relative_to(a) for a in allowed) and (path / p).resolve().is_relative_to(path.resolve()),
            f"越界 {f}",
        )
    return sorted(files)


def verify(path, commands, logs):
    require(commands, "无验证命令")
    for i, cmd in enumerate(commands):
        proc = subprocess.run(cmd, cwd=path, env=child_env(), capture_output=True, timeout=600)
        log = atomic(logs / f"{i}.log", proc.stdout + proc.stderr)
        require(proc.returncode == 0, f"{cmd} 失败 {log}")


@contextmanager
def checkout(path, sha):
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "checkout"
        git(path, "clone", "-q", "--no-local", "--no-checkout", str(path.resolve()), str(dest))
        git(dest, "checkout", "--detach", sha)
        require(head(dest) == sha, "检出版本不一致")
        yield dest
