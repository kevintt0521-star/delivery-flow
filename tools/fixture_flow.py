"""Drive the native handoff with the disposable demo's deterministic agent."""

import json
import os
import subprocess
import sys
from pathlib import Path

from delivery_flow import native
from delivery_flow.cli import main
from delivery_flow.core import child_env

AGENT = Path(__file__).resolve().parents[1] / "tests/fixtures/codex"


def spawn(request):
    result = Path(request["reply"]) / "fixture.json"
    cmd = [str(AGENT), "--sandbox", "workspace-write" if request["kind"] == "worker" else "read-only",
           "--model", request["model"], "--output-last-message", str(result)]
    if request["reasoning_effort"]:
        cmd.extend(["--effort", request["reasoning_effort"]])
    proc = subprocess.run(cmd, cwd=request["cwd"], input=Path(request["input"]).read_bytes(),
                          env=child_env(), stdout=subprocess.PIPE, check=True)
    thread = json.loads(proc.stdout.splitlines()[0])["thread_id"]
    subprocess.run(["flow", "reply", request["reply"]], input=result.read_bytes(),
                   env={**os.environ, "CODEX_THREAD_ID": thread}, check=True)


if __name__ == "__main__":
    native.announce = spawn
    sys.exit(main())
