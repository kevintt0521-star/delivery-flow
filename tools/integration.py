import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def exercise(qa=False):
    p = argparse.ArgumentParser()
    p.add_argument("--candidate", type=Path)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    m = json.loads(args.candidate.read_text())
    cid = m["candidate_id"]
    stage = Path(m["staging"])
    actual = {}
    files = {}
    for k in m["artifacts"]:
        marker = json.loads((stage / (k + ".json")).read_text())
        if marker["candidate_id"] != cid or marker["token"] != m["token"]:
            raise ValueError("批次不匹配")
        file = Path(marker["file"])
        files[k] = file
        actual[k] = k + "@sha256:" + hashlib.sha256(file.read_bytes()).hexdigest()
    results = []
    responses = []
    for i, (status, expected) in enumerate([("completed", [1]), ("", [1, 2]), ("invalid", 400)], 1):
        cmd = [sys.executable]
        if "order-entry" in files:
            cmd.extend([str(files["order-entry"]), str(files["order-query"])])
        else:
            cmd.append(str(files["order-query"]))
        result = json.loads(subprocess.check_output(cmd + [status]))
        evidence = args.output.with_suffix(f".{i}.txt")
        evidence.write_text(json.dumps(dict(status=status, result=result)))
        responses.append(result)
        results.append(
            dict(
                candidate_id=cid,
                artifacts=actual,
                req_id=f"R-0{i}",
                case_id=f"TC-0{i}",
                status="PASS" if result == expected else "FAIL",
                time=datetime.now(timezone.utc).isoformat(),
                evidence=str(evidence),
                witness="",
                record="",
            )
        )
    report = (
        results
        if qa
        else dict(
            candidate_id=cid,
            artifacts=actual,
            request="completed, empty, invalid",
            response=json.dumps(responses),
            contract="PASS" if all(r["status"] == "PASS" for r in results) else "FAIL",
            evidence=str(args.output.with_suffix(".1.txt")),
        )
    )
    args.output.write_text(json.dumps(report))


if __name__ == "__main__":
    exercise()
