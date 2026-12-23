"""Group delivery times and recorded inputs by route, including failed runs."""

import json
from collections import defaultdict
from pathlib import Path

from delivery_flow.core import load_env, read
from delivery_flow.store import query


def report():
    groups = defaultdict(list)
    rows = query("""SELECT r.change_id,r.route,r.state,r.created_at,MAX(c.qa_at) AS qa_at
 FROM runs r LEFT JOIN candidates c ON c.change_id=r.change_id
 GROUP BY r.change_id,r.route,r.state,r.created_at ORDER BY r.created_at""")
    for run in rows:
        k = run["change_id"]
        records = query("""SELECT stage,state,approved_at,created_at FROM stage_runs WHERE change_id=%s""", k)
        jobs = query("SELECT attempt,state FROM jobs WHERE change_id=%s", k)
        reviews = query("SELECT verdict FROM gate_reviews WHERE change_id=%s", k)
        path = Path("delivery") / k / "effort.json"
        manual = read(path) if path.exists() else {}

        def wait(release):
            return sum(
                (s["approved_at"] - s["created_at"]).total_seconds()
                for s in records
                if s["approved_at"] and (s["stage"] == "release") == release
            )

        groups[run["route"] or "UNROUTED"].append(
            dict(
                change_id=k,
                state=run["state"],
                end_to_end_seconds=(run["qa_at"] - run["created_at"]).total_seconds()
                if run["qa_at"]
                else None,
                approval_seconds=wait(False),
                release_wait_seconds=wait(True),
                worker_failures=sum(j["state"] == "FAILED" for j in jobs),
                gate_failures=sum(r["verdict"] in ["FAIL", "ERROR"] for r in reviews),
                retries=sum(j["attempt"] > 1 for j in jobs),
                reopened=sum(s["state"] == "REOPEN" for s in records),
                **{
                    key: manual.get(key)
                    for key in [
                        "human_minutes",
                        "takeovers",
                        "timeouts",
                        "model_cost",
                        "ci_cost",
                        "currency",
                        "rework",
                        "escaped_defects",
                    ]
                },
            )
        )
    return groups


if __name__ == "__main__":
    load_env()
    print(json.dumps(report(), ensure_ascii=False, indent=2))
