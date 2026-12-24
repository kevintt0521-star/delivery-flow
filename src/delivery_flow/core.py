import hashlib
import json
import os
import re
import subprocess
import tempfile
import tomllib
import uuid
from pathlib import Path

from dotenv import load_dotenv
from jsonschema import validate

REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")


class Refused(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise ValueError(message)


def ident(s):
    if not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,63}", s):
        raise Refused(f"非法 ID {s}")
    return s


def uid():
    return uuid.uuid4().hex


def dump(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, default=str)


def read(p):
    return json.loads(Path(p).read_text())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(obj):
    return digest(dump(obj).encode())


def schema(name, obj):
    validate(obj, read(f"schemas/{name}.schema.json"))


def load_env():
    load_dotenv(".env", override=False)


def config():
    cfg = tomllib.loads(Path("workflow.toml").read_text())
    for name in [
        *cfg["models"].values(),
        cfg["route_model_env"],
        cfg["spec_gate_model_env"],
        cfg["dev_gate_model_env"],
    ]:
        require(
            not any(k in name.upper() for k in ("PASSWORD", "TOKEN", "SECRET", "API_KEY")),
            f"非法模型配置 {name}",
        )
    efforts = cfg.get("model_efforts", {})
    require(
        isinstance(efforts, dict) and efforts.keys() <= cfg["models"].keys(), "推理强度引用了未注册的模型别名"
    )
    for name, effort in [
        *efforts.items(),
        *((key, cfg[key]) for key in ("route_effort", "spec_gate_effort", "dev_gate_effort") if key in cfg),
    ]:
        require(effort in REASONING_EFFORTS, f"{name} 的推理强度无效 {effort}")
    return cfg


def need(k):
    require(os.getenv(k, "").strip(), f"缺少 {k}")
    return os.environ[k]


def safe_error(e):
    import mysql.connector

    if isinstance(e, mysql.connector.Error):
        return f"MySQL {e.errno}: {e.sqlstate}"
    s = str(e)
    for key, value in os.environ.items():
        if value and any(t in key for t in ("PASSWORD", "TOKEN", "SECRET", "API_KEY")):
            s = s.replace(value, "***")
    return s


def child_env(model=False):
    keys = ["PATH", "LANG", "TMPDIR", "HOME", "LC_ALL"]
    if model:
        keys += ["CODEX_HOME", "OPENAI_API_KEY"]
    return {k: os.environ[k] for k in keys if k in os.environ} | {"PYTHONDONTWRITEBYTECODE": "1"}


def run(cmd, cwd=None, **kw):
    return subprocess.run(
        cmd, cwd=cwd, env=child_env(), capture_output=True, text=True, check=True, timeout=600, **kw
    ).stdout.strip()


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data if isinstance(data, bytes) else dump(data).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    return path


def freeze(root, revision, paths):
    base = root / str(revision) / uid()
    files = {}
    for i, path in enumerate(paths):
        data = Path(path).read_bytes()
        copy = atomic(base / str(i) / Path(path).name, data)
        files[str(path)] = {"copy": str(copy), "sha": digest(data)}
    require(files, "空快照")
    ref = dict(revision=revision, files=files, input_digest=fingerprint(files))
    verify(ref, revision)
    return ref


def verify(ref, revision, progress_file=None, resolve=None):
    require(
        ref.get("revision") == revision
        and ref.get("files")
        and fingerprint(ref["files"]) == ref.get("input_digest"),
        "无效快照或修订",
    )
    for name, item in ref["files"].items():
        for path in [name, item["copy"]]:
            source = resolve(path) if resolve and path != item["copy"] else path
            raw = Path(source).read_bytes()
            if path == progress_file:
                require(
                    raw == Path(item["copy"]).read_bytes().replace(b"- [ ] ", b"- [x] "), f"进度变动 {path}"
                )
            else:
                require(digest(raw) == item["sha"], f"证据已变化 {path}")


def relative(name):
    p = Path(name)
    require(
        not p.is_absolute() and p.parts and ".." not in p.parts and ".git" not in p.parts and str(p) == name,
        f"路径越界 {name}",
    )
    return p
