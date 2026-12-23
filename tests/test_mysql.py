"""Run only against a disposable MySQL database after flow db migrate."""

import json
import os
import subprocess
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from delivery_flow import dispatcher, gates, quality, release, store
from delivery_flow.core import Refused, atomic, read, uid
from delivery_flow.workflow import Workflow, begin
from tools.demo import flow, prepare, setup


def approve(k, stage, revision=None, *, fail=False):
    state = flow("status", k, "--json")
    token = (state.get("confirmation") or {}).get("token")
    rev = state["revision"] if revision is None else revision
    args = ["approve", k, stage, rev]
    if token:
        args += ["--confirm-token", token]
    return flow(*args, fail=fail)


@unittest.skipUnless(os.getenv("FLOW_TEST_DATABASE") == "1", "需要一次性 MySQL")
class DB(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        from delivery_flow.core import load_env

        load_env()
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.tmp))
        self.k = "test-" + uid()[:12]

    def test_lease(self):
        with quality.lease(self.k, "A") as (_, renew):
            with self.assertRaises(ValueError):
                quality.acquire(self.k, "B")
            store.query(
                "UPDATE resource_leases SET lease_until=UTC_TIMESTAMP(6) WHERE resource_key=%s", self.k
            )
            self.assertEqual(quality.acquire(self.k, "B"), 2)
            with self.assertRaises(ValueError):
                renew()

    def test_release(self):
        Path("schemas").symlink_to(Path(__file__).resolve().parents[1] / "schemas")
        w = SimpleNamespace(
            id=self.k,
            root=self.tmp,
            data=dict(approvals={"release": 4}, manifest=dict(artifacts={"a": "1", "b": "2"}), contracts={}),
            save=lambda s: None,
            cfg={"release": {"environment": "demo", "adapter": ["mock"], "smoke": ["smoke"]}},
            advance=lambda s: None,
        )
        w.data["manifest"]["candidate_id"] = uid()
        w.data["cases"] = []
        release.make_plan(w)
        operations = {}
        calls = []

        def call(plan, req):
            op = req["operation_id"]
            calls.append((req["action"], op))
            if req["action"] == "status":
                self.assertEqual(set(req), {"action", "operation_id"})
                return operations[op]
            self.assertNotIn(op, operations)
            operations[op] = dict(state="SUCCESS", artifact_id=req["artifact_id"], smoke="PASS")
            if op.endswith("a:start"):
                raise subprocess.TimeoutExpired("mock", 1)
            if op.endswith("b:start"):
                operations[op].update(state="FAILED", artifact_id="partial")
            return {}

        with patch.object(release, "call", side_effect=call):
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "FAILED"):
                    release.deploy(w)
            self.assertEqual(sum(a == "start" for a, _ in calls), 2)
            release.deploy(w, True)
            self.assertEqual(sum(a == "rollback" for a, _ in calls), 2)
            p = w.data["release"]
            p["environment"] = "production"
            atomic(w.root / "release-plan.json", p)
            n = len(calls)
            with self.assertRaises(ValueError):
                release.deploy(w)
            self.assertEqual(n, len(calls))

    def test_review(self):
        setup(self.tmp)
        begin(self.k)
        w = Workflow(store.query("SELECT * FROM runs WHERE change_id=%s", self.k)[0])
        w.data["authors"] = ["author"]
        for flag, code in [("self", "ERROR"), ("stale", "ERROR"), ("fail-gate", "FAIL")]:
            Path(flag).touch()
            with self.assertRaisesRegex(ValueError, code):
                gates.review(w, "spec", "change", [w.folder / "explore.md"])
            Path(flag).unlink()
        self.assertEqual(
            sorted(
                r["verdict"]
                for r in store.query("SELECT verdict FROM gate_reviews WHERE change_id=%s", self.k)
            ),
            ["ERROR", "ERROR", "FAIL"],
        )

    def test_direct(self):
        setup(self.tmp)
        k = self.k
        self.assertFalse(store.doctor()["errors"], store.doctor()["errors"])
        flow("begin", k)
        prepare(k, "LITE_DIRECT")
        f = Path("delivery") / k
        info = read(f / "route-input.json")
        atomic(f / "route-input.json", info | dict(unknowns=["risk"]))
        flow("check", k, "route", fail=True)
        atomic(f / "route-input.json", info)
        w = flow("check", k, "route")
        self.assertFalse(w["spec_required"])
        approve(k, "route", w["revision"])
        self.assertFalse(store.query("SELECT * FROM gate_reviews WHERE change_id=%s AND stage='spec'", k))
        (f / "tasks.json").write_text("[]")
        self.assertIn("tasks.json", flow("run", k, "dev", fail=True))
        flow("reopen", k, "route", "--reason", "new contract")
        atomic(f / "route-input.json", info | dict(risks=["contract"]))
        self.assertEqual(flow("check", k, "route")["stage"], "prd")
        approve(k, "route", 1, fail=True)
        flow("run", k, "dev", fail=True)

    def test_batch(self):
        setup(self.tmp)
        k = self.k
        flow("begin", k)
        prepare(k, "FULL")
        flow("check", k, "route")
        for stage in ["prd", "design", "spec"]:
            state = flow("check", k, stage)
            approve(k, stage, state["revision"])
        r = flow("run", k, "dev", "--task", "T-04", "--model-for", "T-04=special", "--request-id", "pending")
        self.assertEqual(r["dispatches"], [])
        self.assertEqual(
            store.query("SELECT state FROM dispatch_choices WHERE change_id=%s", k)[0]["state"], "PENDING"
        )
        flow("run", k, "dev", "--request-id", "pending", fail=True)
        f = Path(".flow") / k / "worktrees/order-entry"
        from delivery_flow.git import worktree

        w = Workflow(store.query("SELECT * FROM runs WHERE change_id=%s", k)[0])
        worktree(w, "order-entry")
        with patch.object(dispatcher, "worker", wraps=dispatcher.worker) as worker:
            real = worker._mock_wraps

            def fail(w, k, *args):
                if k == "T-02":
                    raise ValueError("fixture")
                return real(w, k, *args)

            worker.side_effect = fail
            with self.assertRaisesRegex(ValueError, "fixture"):
                dispatcher.dispatch(
                    w,
                    SimpleNamespace(
                        request_id="retry", model_for=["T-02=special"], task=None, repo=None, node=None
                    ),
                )
        self.assertEqual(set(w.data["done"]), {"T-01", "T-03"})
        Path("cross-fail").touch()
        self.assertIn("FAIL", flow("run", k, "dev", fail=True))
        self.assertFalse(store.query("SELECT * FROM candidates WHERE change_id=%s", k))
        Path("cross-fail").unlink()
        flow("run", k, "dev")
        jobs = store.query("SELECT work_item_id,source FROM jobs WHERE change_id=%s ORDER BY created_at", k)
        self.assertEqual([j["source"] for j in jobs if j["work_item_id"] == "T-02"], ["override", "node"])
        self.assertEqual(jobs[-1]["source"], "override")
        self.assertEqual(
            [
                r["state"]
                for r in store.query(
                    "SELECT state FROM jobs WHERE change_id=%s AND work_item_id='T-02' ORDER BY attempt", k
                )
            ],
            ["FAILED", "DONE"],
        )
        self.assertIn(
            "Global Constraints", read(next((Path(".flow") / k / "jobs").glob("*/input.json")))["task_brief"]
        )
        previous = flow("status", k)["revision"]
        flow("reopen", k, "dev", "--reason", "local retry")
        flow("run", k, "dev", "--task", "T-04")
        self.assertEqual(
            len(store.query("SELECT * FROM jobs WHERE change_id=%s AND repo_id='order-query'", k)), 2
        )
        self.assertGreater(flow("status", k)["revision"], previous)
        (f / "bad").write_text("bad")
        flow("run", k, "test", fail=True)
        flow("reopen", k, "prd", "--reason", "third repository")
        self.assertEqual(flow("status", k)["stage"], "prd")
        flow("run", k, "dev", fail=True)
        self.assertEqual(
            {r["state"] for r in store.query("SELECT state FROM candidates WHERE change_id=%s", k)},
            {"INVALID"},
        )

    def test_recovery(self):
        from delivery_flow import git

        setup(self.tmp)
        k = self.k
        flow("begin", k)
        prepare(k, "LITE_PROPOSE")
        flow("check", k, "route")
        flow("check", k, "spec")
        approve(k, "spec", 2)
        w = Workflow(store.query("SELECT * FROM runs WHERE change_id=%s", k)[0])
        d = w.data
        d["done"] = {}
        a = SimpleNamespace(request_id="crash", model_for=["T-01=special"], repo=None, task=None, node=None)
        jobs = dispatcher.register(w, a, d["tasks"], {"T-01": "special"}, ["T-01"], True)
        tid, jid, logs, model, inputs, effort = jobs[0]
        self.assertEqual(dispatcher.replay(w, a)["dispatches"][0]["dispatch_id"], jid)
        store.query(
            "UPDATE jobs SET state='RUNNING',pgid=%s,start_marker='unknown' WHERE dispatch_id=%s",
            os.getpid(),
            jid,
        )
        with self.assertRaises(Refused):
            dispatcher.recover(w)
        store.query("UPDATE jobs SET state='STARTING',pgid=NULL WHERE dispatch_id=%s", jid)
        with patch.object(dispatcher, "finish", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                dispatcher.recover(w)
        path = git.worktree(w, "order-query")
        sha = git.head(path)

        def interrupt_commit(sql, *args):
            if "SET state='DONE'" in sql:
                raise InterruptedError
            return store.query(sql, *args)

        with patch.object(dispatcher, "query", side_effect=interrupt_commit):
            with self.assertRaises(InterruptedError):
                dispatcher.recover(w)
        dispatcher.recover(w)
        self.assertEqual((logs / "progress.md").read_text().count("Task 1: complete"), 1)
        self.assertEqual(git.head(path), sha)
        self.assertEqual(d["done"][tid]["commit"], sha)
        self.assertEqual(len(store.query("SELECT * FROM jobs WHERE change_id=%s", k)), 1)
        self.assertEqual(model, "flow_special_model")
        self.assertEqual(effort, "high")
        self.assertEqual(read(logs / "model.json")["reasoning_effort"], effort)
        event = json.loads((logs / "events.jsonl").read_text().splitlines()[0])
        self.assertEqual(event["effort"], effort)
        self.assertEqual(read(logs / "input.json")["task"]["task_id"], tid)
        store.query("UPDATE jobs SET reported_model='wrong' WHERE dispatch_id=%s", jid)
        with self.assertRaises(ValueError):
            dispatcher.audit(w)
        store.query("UPDATE jobs SET reported_model=requested_model WHERE dispatch_id=%s", jid)
        git.git(path, "commit", "--allow-empty", "-m", "unexpected")
        with self.assertRaisesRegex(ValueError, "HEAD"):
            dispatcher.audit(w)
        self.assertFalse(store.query("SELECT * FROM candidates WHERE change_id=%s", k))

    def test_manual(self):
        setup(self.tmp)
        k = self.k
        flow("begin", k)
        prepare(k, "LITE_PROPOSE")
        flow("check", k, "route")
        from delivery_flow import workflow

        a = SimpleNamespace(action="check", stage="spec", id=k)
        with patch.object(workflow.Workflow, "check", side_effect=ValueError("FAIL")):
            for _ in range(3):
                with self.assertRaises(ValueError):
                    workflow.execute(a)
        manual = flow("status", k, "--json")
        self.assertEqual(manual["state"], "MANUAL")
        self.assertEqual(manual["blockers"][0]["code"], "validation")
        self.assertEqual(manual["blockers"][0]["decision"], "NEEDS_HUMAN")
        self.assertEqual(manual["blockers"][0]["attempt"], 3)
        self.assertEqual(manual["retry"]["failures"], 3)
        approve(k, "spec", 2, fail=True)
        flow("run", k, "dev", fail=True)
        flow("reopen", k, "spec", "--reason", "fix")
        self.assertEqual(flow("status", k)["revision"], 3)

    def test_confirm_token(self):
        setup(self.tmp)
        k = self.k
        flow("begin", k)
        prepare(k, "LITE_DIRECT")
        state = flow("check", k, "route")
        self.assertEqual(state["state"], "WAITING")
        confirmation = state["confirmation"]
        self.assertEqual(confirmation["stage"], "route")
        self.assertEqual(confirmation["revision"], state["revision"])
        token = confirmation["token"]
        self.assertRegex(token, r"^[0-9a-f]{36}$")
        self.assertIn("--confirm-token", state["next"])
        flow("approve", k, "route", state["revision"], fail=True)
        flow("approve", k, "route", state["revision"], "--confirm-token", "wrong", fail=True)
        with patch.dict(os.environ, {"FLOW_CONFIRM_GAP_SECONDS": "60"}):
            flow("approve", k, "route", state["revision"], "--confirm-token", token, fail=True)
        result = flow("approve", k, "route", state["revision"], "--confirm-token", token)
        self.assertTrue(result["approved"])
        self.assertEqual(result["stage"], "dev")
        after = flow("status", k, "--json")
        self.assertIsNone(after["confirmation"])

    def test_recheck_replaces_confirmation_and_regenerates_task_index(self):
        setup(self.tmp)
        k = self.k
        flow("begin", k)
        prepare(k, "LITE_PROPOSE")
        flow("check", k, "route")
        first = flow("check", k, "spec")
        tasks_path = Path("delivery") / k / "tasks.json"
        original = read(tasks_path)
        updated = [original[0] | {"expected": "completed 仅返回订单 1"}]
        atomic(tasks_path, updated)
        second = flow("check", k, "spec")
        self.assertEqual(first["revision"], second["revision"])
        self.assertNotEqual(first["confirmation"]["token"], second["confirmation"]["token"])
        self.assertNotEqual(first["confirmation"]["input_digest"], second["confirmation"]["input_digest"])
        flow(
            "approve",
            k,
            "spec",
            first["revision"],
            "--confirm-token",
            first["confirmation"]["token"],
            fail=True,
        )
        atomic(tasks_path, [])
        flow("check", k, "spec", fail=True)
        self.assertIsNone(flow("status", k)["confirmation"])
        atomic(tasks_path, updated)
        third = flow("check", k, "spec")
        flow(
            "approve",
            k,
            "spec",
            second["revision"],
            "--confirm-token",
            second["confirmation"]["token"],
            fail=True,
        )
        self.assertEqual(approve(k, "spec", third["revision"])["stage"], "dev")

    def test_route_blocked_keeps_gate_reason_and_recheck(self):
        setup(self.tmp)
        k = self.k
        flow("begin", k)
        prepare(k, "LITE_DIRECT")
        Path("route-blocked").touch()
        self.assertIn("FAIL", flow("check", k, "route", fail=True))
        state = flow("status", k)
        self.assertEqual((state["stage"], state["state"]), ("route", "BLOCKED"))
        blocker = state["blockers"][0]
        self.assertEqual(blocker["code"], "gate_fail")
        self.assertIn("验收证据缺失", blocker["message"])
        self.assertIn("补齐验收证据", blocker["recheck"][0])
        receipt = read(Path(blocker["review_logs"]) / "result.json")
        self.assertEqual(receipt["route"], "BLOCKED")
        self.assertEqual(
            store.query("SELECT verdict FROM gate_reviews WHERE change_id=%s", k)[0]["verdict"], "FAIL"
        )

    def test_blockers_history_and_retry(self):
        setup(self.tmp)
        k = self.k
        flow("begin", k)
        prepare(k, "LITE_PROPOSE")
        flow("check", k, "route")
        from delivery_flow import workflow
        from delivery_flow.gates import GateFailure

        finding = {
            "severity": "Critical",
            "target": "traceability",
            "reason": "缺少需求映射",
            "recheck": "补齐 R-01 映射",
        }
        a = SimpleNamespace(action="check", stage="spec", id=k)
        with patch.object(
            workflow.Workflow,
            "check",
            side_effect=GateFailure("FAIL", ".flow/reviews/r1", "boom", findings=[finding]),
        ):
            with self.assertRaises(ValueError):
                workflow.execute(a)
        status = flow("status", k, "--json")
        self.assertEqual(status["state"], "BLOCKED")
        blocker = status["blockers"][0]
        self.assertEqual(blocker["code"], "gate_fail")
        self.assertEqual(blocker["decision"], "REPAIR")
        self.assertEqual(blocker["recheck"], ["补齐 R-01 映射"])
        self.assertEqual(blocker["attempt"], 1)
        self.assertEqual(blocker["retry_limit"], 2)
        self.assertEqual(blocker["review_id"], "r1")
        self.assertEqual(status["retry"], {"stage": "spec", "failures": 1, "limit": 2})
        self.assertTrue(any(e["action"] == "begin" for e in status["history"]["events"]))
        self.assertEqual(status["history"]["events"][-1]["result"], "gate_fail")
        attempts = [x for x in status["history"]["attempts"] if x["stage"] == "spec"]
        self.assertTrue(attempts and attempts[-1]["record"] == "BLOCKED")
        events = store.query("SELECT action,result FROM events WHERE change_id=%s ORDER BY event_id", k)
        self.assertTrue(any(e["action"] == "check" and e["result"] == "gate_fail" for e in events))

    def test_report(self):
        from tools.report import report

        Path("templates").symlink_to(Path(__file__).resolve().parents[1] / "templates")
        k = self.k
        begin(k)
        atomic(
            Path("delivery") / k / "effort.json", dict(human_minutes=25, model_cost=1, ci_cost=2, takeovers=1)
        )
        row = next(x for x in report()["UNROUTED"] if x["change_id"] == k)
        self.assertEqual(row["human_minutes"], 25)
        self.assertEqual(row["takeovers"], 1)
        self.assertEqual(row["ci_cost"] + row["model_cost"], 3)
        self.assertIsNone(row["end_to_end_seconds"])

    def test_new_scope(self):
        from delivery_flow.core import run

        setup(self.tmp)
        k = self.k
        flow("begin", k)
        prepare(k, "FULL")
        flow("check", k, "route")
        flow("check", k, "prd")
        approve(k, "prd", 2)
        run(["git", "clone", "--local", "repos/order-query", "repos/index"])
        with Path("workflow.toml").open("a") as config:
            config.write('\n[repos.index]\npath="repos/index"\nbase_ref="main"\n')
        path = Path("delivery") / k / "repo-scope.json"
        entries = read(path)
        atomic(path, [*entries, entries[0] | dict(repo_id="index", contract_ids=[])])
        self.assertIn("repo-scope.json", flow("check", k, "design", fail=True))
        flow("reopen", k, "prd", "--reason", "third backend")
        state = flow("check", k, "prd")
        self.assertIn("index", state["repos"])
        self.assertEqual(state["state"], "WAITING")
        approve(k, "prd", 2, fail=True)
        flow("run", k, "dev", fail=True)
        self.assertFalse((Path(".flow") / k / "worktrees/index").exists())

    def test_repo_models_cover_spec_authors_and_single_repo_gates(self):
        setup(self.tmp)
        k = self.k
        cfg = Path("workflow.toml")
        cfg.write_text(
            cfg.read_text().replace(
                '"dev.implement" = "query"\n"dev.test" = "regression"',
                '"dev.*" = "coding"\n"spec.*" = "query"\n"gate.*" = "query"',
            )
        )
        flow("begin", k)
        prepare(k, "LITE_PROPOSE")
        flow("check", k, "route")
        for node in ("spec.design", "spec.tasks"):
            draft = flow("run", k, node, "--repo", "order-query")
            self.assertTrue(draft["files"])
            self.assertEqual(
                read(Path(draft["logs"]) / "model.json"),
                {"model": "flow_query_model", "reasoning_effort": "medium"},
            )
        flow("check", k, "spec")
        approve(k, "spec")
        flow("run", k, "dev")
        root = Path(".flow") / k
        reviews = list((root / "reviews").glob("*/model.json"))
        self.assertEqual(len(reviews), 3)
        for params in reviews:
            self.assertEqual(read(params), {"model": "flow_query_model", "reasoning_effort": "medium"})
        worker_model = next((root / "jobs").glob("*/model.json"))
        self.assertEqual(read(worker_model), {"model": "flow_implement_model", "reasoning_effort": "medium"})
        row = store.query("SELECT payload FROM runs WHERE change_id=%s", k)[0]
        author_threads = {
            json.loads(events.read_text().splitlines()[0])["thread_id"]
            for events in (root / "spec-authors").glob("*/events.jsonl")
        }
        self.assertEqual(len(author_threads), 2)
        self.assertEqual(set(json.loads(row["payload"])["authors"]), author_threads | {"author"})
