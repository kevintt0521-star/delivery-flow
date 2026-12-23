from pathlib import Path

from . import precheck
from .codex import invoke
from .core import atomic, fingerprint, freeze, require, safe_error, schema, uid, verify
from .model_router import review_model
from .store import query

CHECKS = {
    "spec": ["traceability", "case_coverage", "constraints", "contracts", "plan", "models", "strict"],
    "repo": ["head", "tasks", "diff", "tests", "regression"],
    "cross-repo": ["contracts", "dependencies", "release_order", "compatibility"],
    "route": ["inputs", "registry", "route"],
}


class GateFailure(ValueError):
    """Gate rejection or execution failure with audit metadata."""

    def __init__(self, kind, logs, detail="", *, findings=None):
        self.kind = kind
        self.logs = str(logs) if logs else None
        self.findings = findings or []
        super().__init__(f"{kind} {logs} {detail}".rstrip())


def references(refs, files):
    for ref in refs:
        require(ref.split("#")[0] in files, f"未知证据 {ref}")


def validate_gate(report, checks, files):
    require(sorted(c["id"] for c in report["checks"]) == sorted(checks), "必查项不完整或重复")
    for c in report["checks"]:
        references(c["evidence_refs"], files)
    if report["verdict"] == "PASS":
        require(
            all(c["status"] == "PASS" for c in report["checks"])
            and not any(f["severity"] in ["Critical", "Important"] for f in report["findings"]),
            "PASS 与检查冲突",
        )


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


def review(w, stage, scope, files):
    rid = uid()
    logs = w.root / "reviews" / rid
    skill = Path(".agents/skills", stage + "-gate", "SKILL.md")
    checks = CHECKS[stage if scope == "change" else scope.split(":")[0]]
    model = review_model(w.cfg, stage, scope[5:] if scope.startswith("repo:") else None)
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
    failure_report = (
        _deterministic_failure(meta, packet, ref, stage, str(packet_path))
        if packet.get("overall") == "fail"
        else None
    )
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
    if failure_report is not None:
        atomic(logs / "result.json", failure_report)
        atomic(logs / "input.json", dict(meta=meta, precheck=packet, mode="deterministic"))
        atomic(logs / "events.jsonl", b"")
        query(
            "UPDATE gate_reviews SET verdict='FAIL',finished_at=UTC_TIMESTAMP(6) WHERE review_id=%s",
            rid,
        )
        reasons = "; ".join(f"{c['id']}: {c['summary']}" for c in packet["checks"] if c["status"] == "fail")
        findings = failure_report.get("findings") if isinstance(failure_report, dict) else None
        raise GateFailure("FAIL", logs, reasons, findings=findings)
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
            model, prompt, "route-result" if stage == "route" else "gate-result", logs, Path.cwd()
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
            verdict = report["route"]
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
        raise GateFailure(
            "FAIL",
            logs,
            report.get("findings"),
            findings=report.get("findings") or [],
        )
    return report, [logs / n for n in ["result.json", "events.jsonl", "input.json"]]
