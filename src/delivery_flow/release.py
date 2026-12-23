import json
import os
import subprocess

from . import openspec
from .core import Refused, atomic, child_env, dump, read, require, schema
from .store import query


def make_plan(w):
    cfg = w.cfg["release"]
    m = w.data["manifest"]
    art = m["artifacts"]
    demo = cfg["environment"] == "demo"
    from graphlib import TopologicalSorter

    graph = TopologicalSorter({k: [] for k in art})
    for contract in w.data["contracts"].values():
        sequence = [k for k in contract["order"] if k in art]
        for before, after in zip(sequence, sequence[1:]):
            graph.add(after, before)
    order = cfg.get("order", list(graph.static_order()))
    plan = dict(
        candidate_id=m["candidate_id"],
        artifacts=art,
        environment=cfg["environment"],
        order=order,
        previous=cfg.get("previous", {k: k + "@demo-old" for k in art} if demo else {}),
        smoke=cfg.get("smoke", [c["case_id"] for c in w.data["cases"] if c["required"]]),
        rollback=cfg.get("rollback", order),
        adapter=cfg["adapter"],
    )
    w.data["release"] = plan
    atomic(w.root / "release-plan.json", plan)


def check(w):
    file = w.root / "release-plan.json"
    p = read(file)
    schema("release-plan", p)
    require(p == w.data["release"] and p["artifacts"] == w.data["manifest"]["artifacts"], "发布计划变动")
    require(
        sorted(p["order"]) == sorted(p["artifacts"]) == sorted(p["previous"])
        and set(p["rollback"]) <= set(p["order"]),
        "发布范围或顺序错误",
    )
    for c in w.data["contracts"].values():
        expected = [k for k in c["order"] if k in p["order"]]
        require(expected == [k for k in p["order"] if k in expected], "契约发布顺序冲突")
    if p["environment"] != "demo":
        cfg = w.cfg["release"]
        require(
            p["environment"] == "production"
            and cfg.get("production_enabled") is True
            and cfg.get("supports_status") is True
            and "tools/release.py" not in p["adapter"],
            "生产未启用或缺对账能力",
        )
    return [file]


def call(plan, req):
    env = child_env()
    if plan["environment"] == "production" and os.getenv("FLOW_RELEASE_TOKEN"):
        env["FLOW_RELEASE_TOKEN"] = os.environ["FLOW_RELEASE_TOKEN"]
    return json.loads(
        subprocess.run(
            plan["adapter"], input=dump(req), env=env, text=True, capture_output=True, timeout=120, check=True
        ).stdout
    )


def deploy(w, rollback=False):
    check(w)
    d = w.data
    p = d["release"]
    env = p["environment"]
    rev = d["approvals"]["release"]
    action = "rollback" if rollback else "start"
    if d.get("rolling_back") and not rollback:
        raise Refused("正在回滚")
    if rollback:
        require(
            query(
                "SELECT operation_id FROM rollouts WHERE candidate_id=%s AND action='start'",
                p["candidate_id"],
            ),
            "无发布操作",
        )
        d["rolling_back"] = True
        w.save("READY")
    for repo in reversed(p["order"]) if rollback else p["order"]:
        prefix = f"{w.id}:{rev}:{env}:{repo}:"
        op = prefix + action
        expected = p["previous" if rollback else "artifacts"][repo]
        req = dict(
            action=action,
            operation_id=op,
            repo_id=repo,
            environment=env,
            artifact_id=expected,
            smoke=p["smoke"],
        )
        if rollback:
            original = query("SELECT state,actual FROM rollouts WHERE operation_id=%s", prefix + "start")
            if not original:
                continue
            require(original[0]["state"] in ["SUCCESS", "FAILED"], "原操作未知，先对账")
            if original[0]["actual"] == expected:
                continue
            require(repo in p["rollback"], "超出回滚授权")
            req["original_operation_id"] = prefix + "start"
        if query(
            "INSERT IGNORE INTO rollouts(operation_id,change_id,candidate_id,revision,repo_id,environment,action,expected,state) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'PENDING')",
            op,
            w.id,
            p["candidate_id"],
            rev,
            repo,
            env,
            action,
            expected,
        ):
            try:
                response = call(p, req)
                query(
                    "UPDATE rollouts SET provider_run_id=%s,receipt=%s WHERE operation_id=%s",
                    response.get("provider_run_id"),
                    dump(response),
                    op,
                )
            except (subprocess.SubprocessError, ValueError):
                pass
        status = call(p, dict(action="status", operation_id=op))
        query(
            "UPDATE rollouts SET actual=%s,state=%s,receipt=%s WHERE operation_id=%s",
            status.get("artifact_id"),
            status["state"],
            dump(status),
            op,
        )
        require(
            status["state"] == "SUCCESS"
            and status.get("artifact_id") == expected
            and status.get("smoke") == "PASS",
            f"{op} {status['state']} 请核对版本和冒烟",
        )
    if rollback:
        w.save("ROLLED_BACK")
    else:
        w.advance("DEMO_VERIFIED" if env == "demo" else "RELEASED")


def archive(w):
    if w.stage != "archive" or w.state not in ["RELEASED", "DEMO_VERIFIED"]:
        raise Refused("尚未发布或验证")
    if w.state == "RELEASED" and w.route != "LITE_DIRECT":
        openspec.cli("archive", w.id, "--yes")
    atomic(w.root / "archive.json", w.status())
    if w.state == "RELEASED":
        w.save("ARCHIVED")
    return w.status()
