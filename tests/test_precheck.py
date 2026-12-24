import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from delivery_flow import gates, precheck
from delivery_flow.gates import CHECKS, _deterministic_failure, validate_gate


def workspace(tmp, route="LITE_PROPOSE", data=None):
    root = Path(tmp) / ".flow" / "chg"
    folder = Path(tmp) / "delivery" / "chg"
    change = Path(tmp) / "delivery" / "chg" / "openspec"
    return SimpleNamespace(
        id="chg",
        root=root,
        folder=folder,
        change=change,
        rev=1,
        route=route,
        data=data or {},
        cfg={},
    )


def spec_data(**overrides):
    cases = [
        dict(
            case_id="TC-01",
            req_id="R-01",
            repo_id="order-query",
            input="completed",
            expected="1",
            method="auto",
            required=True,
        )
    ]
    repos = {
        "order-query": dict(
            repo_id="order-query",
            access="modify",
            req_ids=["R-01"],
            case_ids=["TC-01"],
            responsibility="筛选",
            forbidden=["private"],
            contract_ids=[],
            base_commit="HEAD",
            evidence=["src/query.py"],
        )
    }
    roots = {"order-query": dict(root="/tmp/order-query", base_commit="a" * 40, read_only=False)}
    tasks = {
        "T-01": dict(
            task_id="T-01",
            repo_id="order-query",
            node_id="dev.implement",
            paths=["src/query.py", "tests/test_task1.py"],
            depends=[],
            req_ids=["R-01"],
            case_ids=["TC-01"],
            contract_ids=[],
            verify=[["python3", "-m", "unittest", "discover", "-s", "tests"]],
            expected="TC-01 通过",
            rollback="revert",
            plan_number=1,
        )
    }
    policy = dict(
        default="general",
        nodes={"dev.implement": "coding"},
        repos={"order-query": {}},
        models={"general": "m1", "coding": "m2"},
        allowed=["coding"],
    )
    data = dict(repos=repos, roots=roots, cases=cases, tasks=tasks, contracts={}, policy=policy, refs={})
    data.update(overrides)
    return data


class Precheck(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())

    def test_precheck_error_does_not_dispatch_or_consume_model(self):
        w = workspace(self.tmp)
        checker = precheck._CHECKERS[("spec", "change")]

        def unreadable(ctx):
            raise OSError("receipt unreadable")

        with (
            patch.dict(checker, strict=unreadable),
            patch.object(gates, "query", return_value=1) as db,
            patch.object(gates, "review_model") as model,
            patch.object(gates, "invoke") as invoke,
        ):
            with self.assertRaisesRegex(gates.GateFailure, "^ERROR.*strict"):
                gates.review(w, "spec", "change", [])
        model.assert_not_called()
        invoke.assert_not_called()
        packet = json.loads(next(w.root.glob("reviews/*/precheck.json")).read_text())
        self.assertEqual(packet["overall"], "error")
        self.assertEqual(db.call_args.args[1], "ERROR")

    def test_route_gate_can_block_a_proposed_route(self):
        packet = {
            "stage": "route",
            "checks": [{"id": "route", "status": "pass", "actual": {"route": "LITE_DIRECT"}}],
        }
        precheck.enforce({"route": "BLOCKED"}, packet)
        with self.assertRaisesRegex(ValueError, "不一致"):
            precheck.enforce({"route": "LITE_PROPOSE"}, packet)

    def test_failed_checks_need_linked_findings_with_recheck(self):
        checks = [dict(id=key, status="FAIL", evidence_refs=["x"]) for key in ("plan", "strict")]
        report = dict(verdict="FAIL", checks=checks, findings=[])
        finding = dict(
            check_id="plan", severity="Critical", target="tasks.md", reason="缺用例", recheck="补齐"
        )
        with self.assertRaisesRegex(ValueError, "缺少.*finding"):
            validate_gate(report, ["plan", "strict"], {"x": {}})
        report["findings"] = [finding, finding | {"check_id": "strict", "recheck": " "}]
        with self.assertRaisesRegex(ValueError, "复验"):
            validate_gate(report, ["plan", "strict"], {"x": {}})
        report["findings"][1]["recheck"] = "重跑严格校验"
        validate_gate(report, ["plan", "strict"], {"x": {}})

    def test_readonly_repo_write_task_fails_constraints(self):
        data = spec_data()
        data["repos"]["order-audit"] = dict(
            repo_id="order-audit",
            access="read_only",
            req_ids=["R-01"],
            case_ids=["TC-01"],
            responsibility="审计",
            forbidden=[],
            contract_ids=[],
            base_commit="b" * 40,
            evidence=["src/audit.py"],
        )
        data["roots"]["order-audit"] = dict(root="/tmp/order-audit", base_commit="b" * 40, read_only=True)
        data["tasks"]["T-02"] = dict(data["tasks"]["T-01"], task_id="T-02", repo_id="order-audit")
        w = workspace(self.tmp, data=data)
        packet = precheck.build(w, "spec", "change", CHECKS["spec"], [])
        by_id = {c["id"]: c for c in packet["checks"]}
        self.assertEqual(by_id["constraints"]["status"], "fail")
        self.assertIn("只读仓", by_id["constraints"]["summary"])
        self.assertEqual(packet["overall"], "fail")

    def test_lite_propose_requires_prd_snapshot(self):
        data = spec_data()
        w = workspace(self.tmp, route="LITE_PROPOSE", data=data)
        packet = precheck.build(w, "spec", "change", ["traceability"], [])
        item = packet["checks"][0]
        self.assertEqual(item["status"], "fail")
        self.assertIn("PRD", item["summary"])

    def test_required_case_without_covering_task_fails(self):
        data = spec_data()
        data["cases"].append(
            dict(
                case_id="TC-02",
                req_id="R-02",
                repo_id="order-query",
                input="empty",
                expected="1,2",
                method="auto",
                required=True,
            )
        )
        w = workspace(self.tmp, data=data)
        packet = precheck.build(w, "spec", "change", ["traceability", "case_coverage"], [])
        by_id = {c["id"]: c for c in packet["checks"]}
        self.assertEqual(by_id["traceability"]["status"], "fail")
        self.assertEqual(by_id["case_coverage"]["status"], "fail")
        self.assertEqual(packet["overall"], "fail")

    def test_unresolved_model_fails(self):
        data = spec_data()
        data["policy"]["models"] = {"general": "m1"}
        w = workspace(self.tmp, data=data)
        packet = precheck.build(w, "spec", "change", ["models"], [])
        self.assertEqual(packet["checks"][0]["status"], "fail")
        self.assertIn("模型不可解析", packet["checks"][0]["summary"])

    def test_invalid_strict_receipt_fails(self):
        w = workspace(self.tmp, route="LITE_PROPOSE")
        strict = w.root / str(w.rev) / "strict.json"
        strict.parent.mkdir(parents=True)
        strict.write_text(json.dumps({"items": [{"id": "chg", "valid": False}]}), encoding="utf-8")
        packet = precheck.build(w, "spec", "change", ["strict"], [])
        self.assertEqual(packet["checks"][0]["status"], "fail")
        self.assertEqual(packet["overall"], "fail")

    def test_route_inputs_missing_fields_fail(self):
        w = workspace(self.tmp, route=None)
        w.folder.mkdir(parents=True)
        (w.folder / "route-input.json").write_text(
            json.dumps({"goal": "", "acceptance": "", "repos": [], "risks": [], "unknowns": []}),
            encoding="utf-8",
        )
        packet = precheck.build(w, "route", "change", CHECKS["route"], [w.folder / "route-input.json"])
        by_id = {c["id"]: c for c in packet["checks"]}
        self.assertEqual(by_id["inputs"]["status"], "fail")
        self.assertEqual(packet["overall"], "fail")

    def test_release_order_provider_after_consumer_fails(self):
        data = spec_data(
            repos={
                "order-query": dict(
                    repo_id="order-query",
                    access="modify",
                    req_ids=["R-01"],
                    case_ids=["TC-01"],
                    responsibility="x",
                    forbidden=[],
                    contract_ids=["C-01"],
                    base_commit="a" * 40,
                    evidence=["src/query.py"],
                ),
                "order-entry": dict(
                    repo_id="order-entry",
                    access="modify",
                    req_ids=["R-01"],
                    case_ids=["TC-01"],
                    responsibility="y",
                    forbidden=[],
                    contract_ids=["C-01"],
                    base_commit="b" * 40,
                    evidence=["src/entry.py"],
                ),
            },
            contracts={
                "C-01": dict(
                    provider="order-query",
                    consumers=["order-entry"],
                    version="v1",
                    request={"a": "string"},
                    response={"b": "array"},
                    errors={"bad": 400},
                    null_behavior="all",
                    compatibility=["ok"],
                    order=["order-entry", "order-query"],
                )
            },
            done={},
        )
        data["roots"]["order-entry"] = dict(root="/tmp/order-entry", base_commit="b" * 40, read_only=False)
        data["tasks"] = {}
        w = workspace(self.tmp, data=data)
        packet = precheck.build(w, "dev", "cross-repo", ["release_order"], [])
        self.assertEqual(packet["checks"][0]["status"], "fail")
        self.assertIn("提供方", packet["checks"][0]["summary"])

    def test_enforce_rejects_overturning_failure(self):
        packet = dict(
            packet_version="1",
            stage="spec",
            scope="change",
            checks=[{"id": "constraints", "status": "fail", "summary": "只读仓出现写任务"}],
            overall="fail",
        )
        failing = dict(verdict="FAIL", checks=[{"id": "constraints", "status": "FAIL"}])
        precheck.enforce(failing, packet)
        with self.assertRaisesRegex(ValueError, "推翻确定性失败"):
            precheck.enforce(dict(verdict="PASS", checks=[]), packet)

    def test_deterministic_failure_report_matches_gate_schema(self):
        meta = dict(
            review_id="r1",
            change_id="chg",
            stage="spec",
            scope="change",
            revision=2,
            input_digest="digest",
        )
        packet = dict(
            stage="spec",
            checks=[
                {
                    "id": "constraints",
                    "status": "fail",
                    "summary": "只读仓出现写任务",
                    "recheck": "移除写任务",
                },
                {"id": "plan", "status": "pass", "summary": "ok"},
                {"id": "models", "status": "pending", "summary": "待判断"},
            ],
        )
        ref = dict(files={"delivery/chg/cases.json": {"copy": "x", "sha": "y"}})
        report = _deterministic_failure(meta, packet, ref, "spec", "precheck.json")
        self.assertEqual(report["verdict"], "FAIL")
        self.assertEqual(report["checks"][0]["id"], "constraints")
        self.assertEqual(report["checks"][0]["evidence_refs"], ["precheck.json"])
        self.assertEqual(report["findings"][0]["severity"], "Critical")
        self.assertEqual(report["findings"][0]["recheck"], "移除写任务")

    def test_review_short_circuits_without_calling_model(self):
        from unittest.mock import patch

        from delivery_flow import gates

        data = spec_data()
        data["repos"]["order-audit"] = dict(
            repo_id="order-audit",
            access="read_only",
            req_ids=["R-01"],
            case_ids=["TC-01"],
            responsibility="审计",
            forbidden=[],
            contract_ids=[],
            base_commit="b" * 40,
            evidence=["src/audit.py"],
        )
        data["roots"]["order-audit"] = dict(root="/tmp/order-audit", base_commit="b" * 40, read_only=True)
        data["tasks"]["T-02"] = dict(data["tasks"]["T-01"], task_id="T-02", repo_id="order-audit")
        w = workspace(self.tmp, data=data)
        w.version = 1
        w.folder.mkdir(parents=True)
        explore = w.folder / "explore.md"
        explore.write_text("explore", encoding="utf-8")
        with (
            patch.object(gates, "query", return_value=1),
            patch.object(gates, "review_model", side_effect=AssertionError("确定性失败无需配置模型")),
            patch.object(gates, "invoke", side_effect=AssertionError("LLM 不应被调用")),
        ):
            with self.assertRaisesRegex(ValueError, r"^FAIL"):
                gates.review(w, "spec", "change", [explore])
        reviews = list((w.root / "reviews").glob("*/result.json"))
        self.assertEqual(len(reviews), 1)
        report = json.loads(reviews[0].read_text())
        self.assertEqual(report["verdict"], "FAIL")
        self.assertTrue(any(f["target"] == "constraints" for f in report["findings"]))
        input_data = json.loads((reviews[0].parent / "input.json").read_text())
        self.assertEqual(input_data["mode"], "deterministic")
        self.assertEqual(input_data["precheck"]["overall"], "fail")


if __name__ == "__main__":
    unittest.main()
