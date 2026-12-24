import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from . import native
from .core import REASONING_EFFORTS, atomic, child_env, dump, read, require, schema


def prompt_markdown(kind, prompt):
    lines = [f"# {kind} prompt", ""]
    meta = prompt.get("meta") if isinstance(prompt.get("meta"), dict) else {}
    if meta:
        lines.extend(["## Meta", "", "| 字段 | 值 |", "| --- | --- |"])
        lines.extend(f"| {k} | {v} |" for k, v in sorted(meta.items()))
        lines.append("")
    for key in ("change_id", "node", "repo", "outputs", "task_schema", "writing_plans"):
        if key in prompt and isinstance(prompt[key], (str, int)):
            lines.extend([f"## {key}", "", str(prompt[key]), ""])
    if prompt.get("skill"):
        lines.extend(["## Skill", "", str(prompt["skill"]).rstrip(), ""])
    if prompt.get("instructions"):
        lines.extend(["## Instructions", "", str(prompt["instructions"]).strip(), ""])
    if prompt.get("prior_recheck"):
        lines.extend(
            ["## Prior recheck", "", json.dumps(prompt["prior_recheck"], ensure_ascii=False, indent=2), ""]
        )
    if prompt.get("checks"):
        lines.extend(["## Checks", "", ", ".join(map(str, prompt["checks"])), ""])
    if isinstance(prompt.get("precheck"), dict):
        pre = prompt["precheck"]
        lines.extend(["## Precheck", "", f"- overall: {pre.get('overall')}"])
        for item in pre.get("checks", []):
            lines.append(f"- {item.get('id')}: {item.get('status')} — {item.get('summary', '')}")
        lines.append("")
    if isinstance(prompt.get("files"), dict):
        lines.extend(["## Files", ""])
        lines.extend(f"- `{name}`" for name in prompt["files"])
        lines.append("")
    if isinstance(prompt.get("inputs"), dict):
        lines.extend(["## Inputs", "", "、".join(f"`{name}`" for name in prompt["inputs"]), ""])
    lines.extend(["## Full input", "", "```json", json.dumps(prompt, ensure_ascii=False, indent=2), "```", ""])
    return "\n".join(lines)


def invoke(model, prompt, kind, logs, cwd, timeout=1200, *, effort=None):
    logs = logs.resolve()
    logs.mkdir(parents=True, exist_ok=True)
    result = logs / "result.json"
    require(not result.exists(), "回执已存在")
    if effort is not None:
        require(effort in REASONING_EFFORTS, f"不支持的推理强度 {effort}")
    atomic(logs / "model.json", dict(model=model, reasoning_effort=effort))
    atomic(logs / "input.json", json.dumps(prompt, ensure_ascii=False, indent=2).encode())
    atomic(logs / "prompt.md", prompt_markdown(kind, prompt).encode())
    if kind != "route-result":
        return native.dispatch(model, effort, kind, logs, cwd, timeout)

    cmd = [
        "codex",
        "--ask-for-approval",
        "never",
        "exec",
        "--sandbox",
        "read-only",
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
        cmd[-1:-1] = ["--effort", effort]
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
                print(
                    dump(
                        {
                            "event": "codex_started",
                            "kind": kind,
                            "model": model,
                            "reasoning_effort": effort,
                            "events_path": str(logs / "events.jsonl"),
                        }
                    ),
                    file=sys.stderr,
                    flush=True,
                )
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
