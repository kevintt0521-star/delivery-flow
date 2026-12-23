"""Local demo only. No external deployment."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from delivery_flow.core import atomic

request = json.load(sys.stdin)
op = request["operation_id"]
if "/" in op or op.split(":")[2] != "demo":
    raise ValueError("demo only")
folder = Path(".flow/demo-env/operations")
path = folder / (op + ".json")
if request["action"] != "status" and not path.exists():
    atomic(
        path,
        dict(
            provider_run_id=op,
            state="SUCCESS",
            artifact_id=request["artifact_id"],
            url=path.resolve().as_uri(),
            completed_at=datetime.now(timezone.utc).isoformat(),
            smoke="PASS",
        ),
    )
print(path.read_text() if path.exists() else '{"state":"UNKNOWN"}')
