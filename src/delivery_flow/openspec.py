import json
import shutil
from datetime import date
from pathlib import Path

from .core import atomic, require, run


def cli(*args, cwd=None):
    exe = Path.cwd() / "node_modules/.bin/openspec"
    return run([str(exe), *args], cwd=cwd)


def change_dir(change):
    return Path("delivery") / change / "openspec"


def _stage(change):
    """Assemble a temporary OpenSpec root that points at delivery/<id>/openspec."""
    source = change_dir(change)
    source.mkdir(parents=True, exist_ok=True)
    meta = source / ".openspec.yaml"
    if not meta.exists():
        atomic(meta, f"schema: spec-driven\ncreated: {date.today().isoformat()}\n".encode())
    root = Path(".flow") / change / "openspec-root"
    if root.exists():
        shutil.rmtree(root)
    target = root / "openspec"
    (target / "changes").mkdir(parents=True)
    cfg = Path("openspec/config.yaml")
    if cfg.is_file():
        shutil.copyfile(cfg, target / "config.yaml")
    else:
        atomic(target / "config.yaml", "schema: spec-driven\n")
    specs = Path("openspec/specs")
    if specs.is_dir():
        shutil.copytree(specs, target / "specs")
    else:
        (target / "specs").mkdir()
    shutil.copytree(source, target / "changes" / change)
    return root


def _inspect(stage, change):
    listing = json.loads(cli("list", "--json", cwd=stage))
    require(Path(listing["root"]["path"]).resolve() == stage.resolve(), "OpenSpec 根不符")
    if not any(x["name"] == change for x in listing["changes"]):
        cli("new", "change", change, cwd=stage)
    status = json.loads(cli("status", "--change", change, "--json", cwd=stage))
    require(
        status["changeName"] == change
        and Path(status["changeRoot"]).resolve() == (stage / "openspec" / "changes" / change).resolve()
        and status["schemaName"] == "spec-driven",
        "目标错误",
    )
    return status


def inspect(change):
    require(cli("--version") == "1.14.1", "OpenSpec 版本不匹配")
    return _inspect(_stage(change), change)


def strict(change):
    require(cli("--version") == "1.14.1", "OpenSpec 版本不匹配")
    stage = _stage(change)
    status = _inspect(stage, change)
    info = json.loads(cli("instructions", "apply", "--change", change, "--json", cwd=stage))
    require(
        status["isPlanningComplete"] and info["changeName"] == change and info["state"] == "ready",
        "产物不完整",
    )
    report = json.loads(
        cli("validate", change, "--type", "change", "--strict", "--no-interactive", "--json", cwd=stage)
    )
    require(
        len(report["items"]) == 1
        and report["items"][0]["id"] == change
        and report["items"][0]["valid"] is True,
        "严格校验未通过",
    )
    return report


def archive(change):
    stage = _stage(change)
    result = cli("archive", change, "--yes", cwd=stage)
    specs = Path("openspec/specs")
    staged = stage / "openspec" / "specs"
    if staged.is_dir():
        specs.mkdir(parents=True, exist_ok=True)
        shutil.copytree(staged, specs, dirs_exist_ok=True)
    return result
