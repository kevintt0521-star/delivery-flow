"""One private reply channel per live Codex subagent request."""

import os
import sys
import tempfile
import time
from pathlib import Path

from .core import atomic, dump, need, read, require, schema


def announce(request):
    sys.stderr.write(dump(request) + "\n")
    sys.stderr.flush()


def reply(directory, result):
    # Publish once, only after the complete JSON is visible to the waiting controller.
    folder = Path(directory)
    require(folder.name.startswith("df-agent-") and folder.is_dir(), "派发已结束或不存在")
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        tmp.write(dump(dict(thread_id=need("CODEX_THREAD_ID"), result=result)).encode())
    os.link(tmp.name, folder / "reply.json")


def dispatch(model, effort, kind, logs, cwd, timeout):
    parent = need("CODEX_THREAD_ID")
    task_name = f"df_{kind.replace('-', '_')}_{logs.name}"
    with tempfile.TemporaryDirectory(prefix="df-agent-") as channel:
        request = dict(
            event="spawn_agent", kind=kind, id=logs.name, task_name=task_name,
            model=model, reasoning_effort=effort, cwd=str(cwd.resolve()), logs=str(logs),
            input=str(logs / "input.json"), prompt=str(logs / "prompt.md"),
            schema=str(Path(f"schemas/{kind}.schema.json").resolve()), reply=channel,
        )
        announce(request)
        receipt = Path(channel) / "reply.json"
        deadline = time.monotonic() + timeout
        while not receipt.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待原生子代理超时 {logs}")
            time.sleep(0.2)
        envelope = read(receipt)

    thread, result = envelope["thread_id"], envelope["result"]
    if isinstance(result, dict) and result.get("error"):
        raise ValueError(f"原生派发失败 {result['error']}")
    require(thread and thread != parent, "主会话不得代交子代理回执")
    schema(kind, result)
    event = dict(
        type="native.reply", thread_id=thread, requested_model=model, effort=effort,
        task_name=task_name, prompt=str(logs / "prompt.md"),
    )
    atomic(logs / "events.jsonl", (dump(event) + "\n").encode())
    atomic(logs / "result.json", result)
    return result, thread, None
