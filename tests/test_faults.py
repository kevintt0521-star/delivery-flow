import os
import tempfile
import unittest
from contextlib import chdir
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from delivery_flow import git, openspec, release, scope
from delivery_flow.codex import invoke
from delivery_flow.core import atomic, dump, freeze, read, verify
from delivery_flow.dispatcher import invalidate, ready
from delivery_flow.model_router import review_model, select
from delivery_flow.quality import validate_qa
from tools.demo import init, prepare, setup

ROOT = Path.cwd()


class Faults(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ))
        self.enterContext(chdir(tmp))
        self.folder = Path(tmp)

    def test_worker(self):
        init(Path("."))
        Path("a").write_text("a")
        git.git(".", "add", "a")
        git.git(".", "commit", "-m", "init")
        base = git.head(".")
        Path("b").write_text("b")
        with self.assertRaisesRegex(ValueError, "越界"):
            git.changed(self.folder, base, ["a"])
        self.assertEqual(git.head("."), base)
        with self.assertRaises(ValueError):
            git.changed(self.folder, "wrong", ["b"])
        with self.assertRaises(ValueError):
            git.verify(self.folder, [["false"]], Path("logs"))

    def test_interrupted(self):
        p = Path("data")
        p.write_text("1")
        with patch("delivery_flow.core.verify", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                freeze(Path("logs"), 1, [p])
        with self.assertRaises(ValueError):
            verify({}, 1)

    def test_codex(self):
        Path("schemas").symlink_to(ROOT / "schemas")
        os.environ["PATH"] = str(ROOT / "tests/fixtures") + ":" + os.environ["PATH"]
        for flag, exc in [("timeout", TimeoutError), ("bad", ValueError)]:
            Path(flag).touch()
            import subprocess

            with self.assertRaises(subprocess.TimeoutExpired if flag == "timeout" else exc):
                invoke(
                    "model",
                    dict(meta=dict(stage="dev"), files={"x": {}}, checks=["x"]),
                    "gate-result",
                    Path("logs") / flag,
                    self.folder,
                    timeout=0.25 if flag == "timeout" else 5,
                )
            Path(flag).unlink()

    def test_malformed(self):
        with patch.object(openspec, "cli", side_effect=["1.14.1", "not json"]):
            with self.assertRaises(ValueError):
                openspec.inspect("demo")
        with patch.object(
            openspec, "cli", side_effect=["1.14.1", dump(dict(root=dict(path="/wrong"), changes=[]))]
        ):
            with self.assertRaisesRegex(ValueError, "根不符"):
                openspec.inspect("demo")

    def test_scope(self):
        import tomllib

        setup(self.folder)
        cfg = tomllib.loads(Path("workflow.toml").read_text())
        k = "case-test"
        d = Path("delivery") / k
        d.mkdir(parents=True)
        prepare(k, "FULL")
        data, _ = scope.impact(d, cfg, True)
        scope.designs(d, data)
        change = Path("openspec/changes") / k
        tasks, _ = scope.plan(d, data, "FULL", change)
        self.assertEqual(len(tasks), 4)
        (change / "tasks.md").write_text("missing")
        with self.assertRaisesRegex(ValueError, "不一致"):
            scope.plan(d, data, "FULL", change)
        file = d / "repos/order-query/design.md"
        body = file.read_text()
        for old, why in [("AGENTS.md", "AGENTS"), ("400", "契约")]:
            file.write_text(body.replace(old, "x"))
            with self.assertRaisesRegex(ValueError, why):
                scope.designs(d, data)
        f = d / "repos/order-query/tasks.md"
        items = read(f)
        for v in [
            [items[0]] * 2,
            [items[0] | dict(repo_id="order-audit")],
            [items[0] | dict(paths=["../bad"])],
        ]:
            atomic(f, v)
            with self.assertRaises(ValueError):
                scope.plan(d, data, "FULL", change)
        cases = read(d / "cases.json")
        cases[0]["repo_id"] = "unknown"
        atomic(d / "cases.json", cases)
        with self.assertRaisesRegex(ValueError, "R-01"):
            scope.impact(d, cfg, True)
        cases[0]["repo_id"] = "order-query"
        atomic(d / "cases.json", cases)
        entries = read(d / "repo-scope.json")
        entries[-1]["access"] = "modify"
        atomic(d / "repo-scope.json", entries)
        with self.assertRaisesRegex(ValueError, "只读"):
            scope.impact(d, cfg, True)
        with self.assertRaises(ValueError):
            scope.registry(cfg, ["unknown"])
        cfg["repos"]["same"] = cfg["repos"]["order-entry"]
        with self.assertRaisesRegex(ValueError, "重复根"):
            scope.registry(cfg)

    def test_select(self):
        tasks = {"a": dict(repo_id="a", node_id="dev.test")}
        p = dict(allowed=["x"], models={"x": None})
        for arg in [["a=x"], ["a=y"], ["b=x"], ["a"], ["a=x", "a=x"]]:
            with self.assertRaises(ValueError):
                select(SimpleNamespace(task=None, node=None, repo=None, model_for=arg), tasks, p, set())
        os.environ["GATE"] = "gate"
        self.assertEqual(review_model(dict(dev_gate_model_env="GATE"), "dev"), "gate")

    def test_retired(self):
        d = dict(done={}, tasks={})
        for k, deps in [("a", {}), ("b", {"a": "1"}), ("c", {"b": "2"}), ("independent", {})]:
            d["done"][k] = dict(dispatch_id=k, inputs=deps)
            d["tasks"][k] = dict(repo_id=k)
        invalidate(d, {"a"})
        self.assertEqual(list(d["done"]), ["independent"])
        self.assertEqual(
            len(
                ready(
                    {"a": dict(repo_id="r", depends=[]), "b": dict(repo_id="r", depends=[])}, set(), set(), 3
                )
            ),
            1,
        )

    def test_qa(self):
        Path("log").write_text("ok")
        c = dict(req_id="R-01", case_id="TC-01", required=True, method="auto")
        r = dict(
            req_id="R-01",
            case_id="TC-01",
            status="PASS",
            artifacts={"a": "1"},
            candidate_id="id",
            time=datetime.now(timezone.utc).isoformat(),
            evidence="log",
            witness="",
            record="",
        )

        def check(cases, rows):
            validate_qa(cases, rows, r["artifacts"], "id")

        check([c], [r])
        for cases, rows in [
            ([c, c | dict(case_id="TC-02")], [r]),
            ([c | dict(method="manual")], [r]),
            ([c], [r, r]),
            ([c], [r | dict(candidate_id="old")]),
            ([c], [r | dict(artifacts={})]),
            ([c], [r | dict(status="SKIP")]),
        ]:
            with self.assertRaises(ValueError):
                check(cases, rows)

    def test_archive(self):
        w = SimpleNamespace(
            root=self.folder,
            stage="archive",
            state="RELEASED",
            id="demo",
            route="FULL",
            status=lambda: {},
            save=lambda s: setattr(w, "state", s),
        )
        with patch.object(openspec, "cli", side_effect=[ValueError(), None]) as cli:
            with self.assertRaises(ValueError):
                release.archive(w)
            self.assertEqual(w.state, "RELEASED")
            release.archive(w)
            self.assertEqual(w.state, "ARCHIVED")
            w.route = "LITE_DIRECT"
            w.state = "RELEASED"
            release.archive(w)
            self.assertEqual(cli.call_count, 2)
