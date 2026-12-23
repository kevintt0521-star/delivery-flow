import json
from pathlib import Path

from .core import require, run


def cli(*args):
    return run(["node_modules/.bin/openspec", *args])


def inspect(change):
    require(cli("--version") == "1.14.1", "OpenSpec 版本不匹配")
    root = Path.cwd() / "openspec"
    listing = json.loads(cli("list", "--json"))
    require(Path(listing["root"]["path"]).resolve() == root.parent, "OpenSpec 根不符")
    if not any(x["name"] == change for x in listing["changes"]):
        cli("new", "change", change)
    status = json.loads(cli("status", "--change", change, "--json"))
    require(
        status["changeName"] == change
        and Path(status["changeRoot"]) == root / "changes" / change
        and status["schemaName"] == "spec-driven",
        "目标错误",
    )
    return status


def strict(change):
    status = inspect(change)
    info = json.loads(cli("instructions", "apply", "--change", change, "--json"))
    require(
        status["isPlanningComplete"] and info["changeName"] == change and info["state"] == "ready",
        "产物不完整",
    )
    report = json.loads(cli("validate", change, "--type", "change", "--strict", "--no-interactive", "--json"))
    require(
        len(report["items"]) == 1
        and report["items"][0]["id"] == change
        and report["items"][0]["valid"] is True,
        "严格校验未通过",
    )
    return report
