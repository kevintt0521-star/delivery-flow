import unittest

from delivery_flow.dispatcher import ready
from delivery_flow.gates import validate_gate
from delivery_flow.model_router import resolve, review_effort
from delivery_flow.quality import validate_qa
from delivery_flow.scope import order
from delivery_flow.workflow import paths, predecessors, route


class Rules(unittest.TestCase):
    def test_routing(self):
        f = dict(
            goal="g",
            acceptance="a",
            repos=["a"],
            local=True,
            reversible=True,
            risks=[],
            unknowns=[],
            proposal=False,
            baseline_change=False,
        )
        for delta, want in [
            ({}, "LITE_DIRECT"),
            ({"proposal": True}, "LITE_PROPOSE"),
            ({"risks": ["contract"]}, "FULL"),
            ({"repos": ["a", "b"]}, "FULL"),
            ({"unknowns": ["?"]}, "BLOCKED"),
        ]:
            self.assertEqual(route(f | delta), want)
        self.assertNotIn("spec", paths["LITE_DIRECT"])

    def test_stage_gate_paths_never_skip_prd_to_spec(self):
        self.assertEqual(
            paths["LITE_PROPOSE"], ["route", "prd", "spec", "dev", "test", "release", "deploy", "archive"]
        )
        self.assertEqual(predecessors("FULL", "spec"), ["route", "prd", "design"])
        self.assertEqual(predecessors("LITE_PROPOSE", "spec"), ["route", "prd"])
        self.assertEqual(predecessors("LITE_DIRECT", "dev"), ["route"])
        with self.assertRaises(ValueError):
            predecessors("LITE_PROPOSE", "design")

    def test_graph(self):
        tasks = {"a": {"depends": ["b"]}, "b": {"depends": ["a"]}}
        with self.assertRaises(ValueError):
            order(tasks)
        tasks["b"]["depends"] = ["c"]
        with self.assertRaises(ValueError):
            order(tasks)

    def test_models(self):
        p = dict(
            default="g",
            repos={"a": {"dev.test": "t"}},
            nodes={"dev.implement": "i"},
            models={"t": "1", "i": "2", "g": "3", "s": "4"},
            allowed=["s"],
            model_efforts={"t": "medium", "s": "high"},
        )
        for node, override, want in [
            ("dev.test", None, "repo_node"),
            ("dev.implement", None, "node"),
            ("dev.other", None, "default"),
            ("dev.test", "s", "override"),
        ]:
            self.assertEqual(resolve(p, "a", node, override)["source"], want)
        with self.assertRaises(ValueError):
            resolve(p, "a", "dev.test", "g")
        self.assertEqual(resolve(p, "a", "dev.test")["reasoning_effort"], "medium")
        self.assertEqual(resolve(p, "a", "dev.test", "s")["reasoning_effort"], "high")
        self.assertIsNone(resolve(p, "a", "dev.other")["reasoning_effort"])

    def test_review_effort(self):
        cfg = dict(
            route_effort="low",
            spec_gate_effort="medium",
            dev_gate_effort="high",
            repos={"a": {"nodes": {"gate.dev": "auditor"}}},
            model_efforts={"auditor": "xhigh"},
        )
        self.assertEqual(review_effort(cfg, "route"), "low")
        self.assertEqual(review_effort(cfg, "spec"), "medium")
        self.assertEqual(review_effort(cfg, "dev"), "high")
        self.assertEqual(review_effort(cfg, "dev", "a"), "xhigh")

    def test_checks(self):
        c = dict(id="a", status="PASS", evidence_refs=["x"])
        r = dict(checks=[c], findings=[], verdict="PASS")
        validate_gate(r, ["a"], ["x"])
        for d in [dict(checks=[]), dict(checks=[c, c]), dict(findings=[dict(severity="Critical")])]:
            with self.assertRaises(ValueError):
                validate_gate(r | d, ["a"], ["x"])

    def test_ready(self):
        tasks = {str(i): dict(repo_id=str(i % 2), depends=[str(i - 2)] if i > 2 else []) for i in range(1, 5)}
        self.assertEqual(ready(tasks, {"1"}, {"2"}, 4), ["3"])

    def test_missing(self):
        with self.assertRaisesRegex(ValueError, "TC-03"):
            validate_qa([dict(case_id="TC-03", required=True)], [], {}, "id")
