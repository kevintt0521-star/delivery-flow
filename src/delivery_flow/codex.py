import json
import os
import signal
import subprocess
from pathlib import Path

from .core import REASONING_EFFORTS, atomic, child_env, dump, read, require, schema


def invoke(model, prompt, kind, logs, cwd, started=None, timeout=1200, *, effort=None):
    logs = logs.resolve()
    logs.mkdir(parents=True, exist_ok=True)
    result = logs / "result.json"
    require(not result.exists(), "回执已存在")
    mode = "workspace-write" if kind == "worker" else "read-only"
    cmd = [
        "codex",
        "--ask-for-approval",
        "never",
        "exec",
        "--sandbox",
        mode,
        "--model",
        model,
        "--json",
        "--output-schema",
        str(Path(f"schemas/{kind}.schema.json").resolve()),
        "--output-last-message",
        str(result),
        "-",
    ]
    if effort is not None:
        require(effort in REASONING_EFFORTS, f"不支持的推理强度 {effort}")
        cmd[-1:-1] = ["--effort", effort]
    atomic(logs / "model.json", dict(model=model, reasoning_effort=effort))
    atomic(logs / "input.json", prompt)
    with (logs / "events.jsonl").open("w") as out, (logs / "stderr").open("w") as err:
        with subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=err,
            cwd=cwd,
            start_new_session=True,
            env=child_env(True),
            text=True,
        ) as proc:
            try:
                if started:
                    started(proc.pid)
                proc.communicate(dump(prompt), timeout=timeout)
            except BaseException:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                raise
            require(proc.returncode == 0, f"Codex 退出 {proc.returncode} {logs}")
    events = [json.loads(line) for line in (logs / "events.jsonl").read_text().splitlines()]
    threads = [e["thread_id"] for e in events if e["type"] == "thread.started"]
    require(
        len(threads) == 1
        and threads[0]
        and events[-1]["type"] == "turn.completed"
        and not any(e["type"] in ["turn.failed", "error"] for e in events),
        f"事件不完整 {logs}",
    )
    reported = {e["model"] for e in events if e.get("model")}
    require(not reported or reported == {model}, f"请求 {model} 实际 {reported}")
    reply = read(result)
    schema(kind, reply)
    messages = [
        e["item"]["text"]
        for e in events
        if e["type"] == "item.completed" and e["item"]["type"] == "agent_message"
    ]
    if messages:
        require(json.loads(messages[-1]) == reply, "终态与回执不一致")
    return reply, threads[0], next(iter(reported), None)
