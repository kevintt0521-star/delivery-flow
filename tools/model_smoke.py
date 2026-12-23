"""Explicit, paid model connectivity check. No business inputs."""

import argparse
import json
import tempfile
from pathlib import Path

from delivery_flow.codex import invoke
from delivery_flow.core import REASONING_EFFORTS, atomic, run, uid
from delivery_flow.model_router import resolve


def main():
    p = argparse.ArgumentParser()
    p.add_argument("default")
    p.add_argument("special")
    p.add_argument("--default-effort", choices=REASONING_EFFORTS)
    p.add_argument("--special-effort", choices=REASONING_EFFORTS)
    args = p.parse_args()
    if (args.default, args.default_effort) == (args.special, args.special_effort):
        p.error("请指定两组不同的模型或推理强度")
    policy = dict(
        default="coding",
        nodes={},
        repos={"entry": {}},
        models={"coding": args.default, "special": args.special},
        model_efforts={"coding": args.default_effort, "special": args.special_effort},
        allowed=["special"],
    )
    root = Path(".flow/model-check") / uid()
    with tempfile.TemporaryDirectory() as tmp:
        run(["git", "init"], tmp)
        for task, alias in [("T-02", "special"), ("T-04", None)]:
            picked = resolve(policy, "entry", "dev.implement", alias)
            meta = dict(
                change_id="synthetic",
                review_id=uid(),
                revision=1,
                stage="route",
                scope="change",
                input_digest="synthetic",
            )
            prompt = dict(
                instruction='This is a synthetic JSON protocol smoke test only. Do not use tools or read files. Respond with the fields of meta plus route BLOCKED, reasons ["test"], unknowns ["scope"], risks [], affected_repos [], evidence_refs ["synthetic"].',
                meta=meta,
            )
            report, thread, reported = invoke(
                picked["requested_model"],
                prompt,
                "route-result",
                root / task,
                Path(tmp),
                timeout=120,
                effort=picked["reasoning_effort"],
            )
            if report["review_id"] != meta["review_id"]:
                raise ValueError("错误回执")
            record = dict(task=task, **picked, reported_model=reported, thread=thread)
            atomic(root / task / "profile.json", record)
            print(json.dumps(record), flush=True)


if __name__ == "__main__":
    main()
