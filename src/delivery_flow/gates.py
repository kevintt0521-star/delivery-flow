from pathlib import Path

from . import precheck
from .codex import invoke
from .core import atomic, fingerprint, freeze, require, safe_error, schema, uid, verify
from .model_router import review_effort, review_model
from .store import query

CHECKS = {
    "spec": ["traceability", "case_coverage", "constraints", "contracts", "plan", "models", "strict"],
    "repo": ["head", "tasks", "diff", "tests", "regression"],
    "cross-repo": ["contracts", "dependencies", "release_order", "compatibility"],
    "route": ["inputs", "registry", "route"],
}


class GateFailure(ValueError):
    """Gate rejection or execution failure with audit metadata."""

    def __init__(self, kind, logs, detail="", *, findings=None, recheck=None):
        self.kind = kind
        self.logs = str(logs) if logs else None
        self.findings = findings or []
        self.recheck = recheck or []
        super().__init__(f"{kind} {logs} {detail}".rstrip())


def references(refs, files):
    for ref in refs:
        require(ref.split("#")[0] in files, f"未知证据 {ref}")


def validate_gate(report, checks, files):
    require(sorted(c["id"] for c in report["checks"]) == sorted(checks), "必查项不完整或重复")
    for c in report["checks"]:
        references(c["evidence_refs"], files)
    blocking = set()
    for finding in report["findings"]:
        check_id = finding.get("check_id")
        require(check_id in checks, f"finding 引用了未知检查项 {check_id}")
        require(finding["reason"].strip() and finding["recheck"].strip(), f"{check_id} 缺少原因或复验条件")
        if finding["severity"] in ("Critical", "Important"):
            blocking.add(check_id)
    failed = {c["id"] for c in report["checks"] if c["status"] == "FAIL"}
    require(failed <= blocking, f"失败检查缺少阻断 finding {sorted(failed - blocking)}")
    require((report["verdict"] == "PASS") == (not blocking), "裁决与检查或 findings 冲突")


def _deterministic_failure(meta, packet, ref, stage, packet_key):
    failed = [c for c in packet["checks"] if c["status"] == "fail"]
    reasons = [f"{c['id']}: {c['summary']}" for c in failed]
    if stage == "route":
        report = meta | dict(
            route="BLOCKED",
            reasons=reasons,
            affected_repos=[],
            risks=[],
            unknowns=[c["summary"] for c in failed],
            evidence_refs=[packet_key],
        )
        schema("route-result", report)
        return report
    checks = []
    findings = []
    for c in packet["checks"]:
        evidence = [e for e in c.get("evidence_refs", []) if e in ref["files"]] or [packet_key]
        if c["status"] == "fail":
            checks.append(dict(id=c["id"], status="FAIL", evidence_refs=evidence))
            findings.append(
                dict(
                    severity="Critical",
                    check_id=c["id"],
                    target=c["id"],
                    reason=c["summary"],
                    recheck=c.get("recheck") or "修复预检失败项后重新提交独立审查",
                )
            )
        elif c["status"] == "pass":
            checks.append(dict(id=c["id"], status="PASS", evidence_refs=evidence))
    report = meta | dict(verdict="FAIL", checks=checks, findings=findings)
    schema("gate-result", report)
    return report


def review(w, stage, scope, files, *, repo=None):
    rid = uid()
    logs = w.root / "reviews" / rid
    skill = Path(".agents/skills", stage + "-gate", "SKILL.md")
    checks = CHECKS[stage if scope == "change" else scope.split(":")[0]]
    packet = precheck.build(w, stage, scope, checks, files)
    packet_path = atomic(logs / "precheck.json", packet)
    ref = freeze(
        logs,
        w.rev,
        [
            *files,
            packet_path,
            skill,
            Path("schemas", ("route" if stage == "route" else "gate") + "-result.schema.json"),
        ],
    )
    meta = dict(
        review_id=rid,
        change_id=w.id,
        stage=stage,
        scope=scope,
        revision=w.rev,
        input_digest=ref["input_digest"],
    )
    outcome = packet["overall"]
    failure_report = (
        _deterministic_failure(meta, packet, ref, stage, str(packet_path)) if outcome == "fail" else None
    )
    if scope.startswith("repo:"):
        repo = scope[5:]
    model = None if outcome in ("fail", "error") else review_model(w.cfg, stage, repo)
    query(
        "INSERT INTO gate_reviews(review_id,change_id,stage,scope,revision,input_digest,rules_version,model,verdict,receipt_ref) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'RUNNING',%s)",
        rid,
        w.id,
        stage,
        scope,
        w.rev,
        meta["input_digest"],
        fingerprint([skill.read_text(), checks, precheck.VERSION]),
        model,
        str(logs),
    )
    if outcome in ("fail", "error"):
        if failure_report is not None:
            atomic(logs / "result.json", failure_report)
        atomic(
            logs / "input.json", dict(meta=meta, precheck=packet, files=ref["files"], mode="deterministic")
        )
        atomic(logs / "events.jsonl", b"")
        stopped = [c for c in packet["checks"] if c["status"] in ("fail", "error")]
        reasons = "; ".join(f"{c['id']}: {c['summary']}" for c in stopped)
        kind = outcome.upper()
        if kind == "ERROR":
            atomic(logs / "stderr", reasons.encode())
        query(
            "UPDATE gate_reviews SET verdict=%s,finished_at=UTC_TIMESTAMP(6) WHERE review_id=%s",
            kind,
            rid,
        )
        raise GateFailure(
            kind,
            logs,
            reasons,
            findings=(failure_report or {}).get("findings"),
            recheck=[c["recheck"] for c in stopped if c.get("recheck")],
        )
    verdict = "ERROR"
    thread = None
    try:
        prompt = dict(
            meta=meta,
            skill=skill.read_text(),
            checks=checks,
            precheck=packet,
            files=ref["files"],
            instructions=precheck.INSTRUCTIONS,
        )
        prior = w.data.get("recheck") if isinstance(w.data, dict) else None
        if prior:
            prompt["prior_recheck"] = prior
        report, received_thread, _ = invoke(
            model,
            prompt,
            "route-result" if stage == "route" else "gate-result",
            logs,
            Path.cwd(),
            effort=review_effort(w.cfg, stage, repo),
        )
        require(
            not query("SELECT dispatch_id FROM jobs WHERE thread_id=%s", received_thread)
            and received_thread not in w.data.get("authors", []),
            "作者线程自审",
        )
        require(
            not query("SELECT review_id FROM gate_reviews WHERE thread_id=%s", received_thread),
            "审查线程已使用",
        )
        thread = received_thread
        require(all(report[k] == v for k, v in meta.items()), "回执身份或摘要错误")
        verify(ref, w.rev)
        require(
            query("SELECT run_version FROM runs WHERE change_id=%s", w.id)[0]["run_version"] == w.version,
            "过期审查",
        )
        precheck.enforce(report, packet)
        if stage == "route":
            references(report["evidence_refs"], ref["files"])
            verdict = "FAIL" if report["route"] == "BLOCKED" else report["route"]
        else:
            validate_gate(report, checks, ref["files"])
            verdict = report["verdict"]
    except Exception as e:
        if isinstance(e, GateFailure):
            raise
        raise GateFailure("ERROR", logs, safe_error(e)) from e
    finally:
        query(
            "UPDATE gate_reviews SET verdict=%s,thread_id=%s,finished_at=UTC_TIMESTAMP(6) WHERE review_id=%s",
            verdict,
            thread,
            rid,
        )
    if verdict == "FAIL":
        if stage == "route":
            raise GateFailure(
                "FAIL",
                logs,
                "；".join(report["reasons"]),
                recheck=report["unknowns"] or report["reasons"],
            )
        raise GateFailure(
            "FAIL",
            logs,
            report.get("findings"),
            findings=report.get("findings") or [],
        )
    return report, [logs / n for n in ["result.json", "events.jsonl", "input.json"]]
