import getpass
import hmac
import json
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path

from . import gates, openspec, scope
from .core import (
    Refused,
    atomic,
    config,
    dump,
    fingerprint,
    freeze,
    ident,
    read,
    require,
    run,
    safe_error,
    verify,
)
from .model_router import policy, preview
from .store import lock, query, tx

tail = ["dev", "test", "release", "deploy", "archive"]
paths = {
    "FULL": ["route", "prd", "design", "spec"] + tail,
    # LITE_PROPOSE 只省略独立设计阶段；进入 Spec 前仍必须完成 PRD 确认。
    "LITE_PROPOSE": ["route", "prd", "spec"] + tail,
    "LITE_DIRECT": ["route"] + tail,
}


def predecessors(route, stage):
    """Stages that must be approved before ``stage`` can execute."""
    if stage == "route" or not route:
        return []
    path = paths.get(route)
    if not path or stage not in path:
        raise ValueError(f"阶段 {stage} 不在路由 {route} 的路径内")
    return path[: path.index(stage)]


def execution_config_digest(cfg):
    repos = {
        rid: {key: value for key, value in repo.items() if key != "base_ref"}
        for rid, repo in cfg["repos"].items()
    }
    return fingerprint(cfg | {"repos": repos})


def retry_limit(w, stage):
    cfg = getattr(w, "cfg", {}) or {}
    policy_cfg = cfg.get("retry_policy") if isinstance(cfg.get("retry_policy"), dict) else {}
    raw = policy_cfg.get(stage, policy_cfg.get("default", cfg.get("max_fix_rounds", 2)))
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 2


def log_event(change_id, action, *, stage=None, revision=None, state=None, result=None, detail=None):
    query(
        "INSERT INTO events(change_id,action,stage,revision,state,result,actor,detail) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
        change_id,
        action,
        stage,
        revision,
        state,
        result,
        getpass.getuser(),
        dump(detail) if detail is not None else None,
    )


def _json_value(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _blocker_code(exc, action, stage):
    if isinstance(exc, gates.GateFailure):
        return "gate_error" if exc.kind == "ERROR" else "gate_fail"
    if isinstance(exc, (OSError, TimeoutError, subprocess.SubprocessError)) or type(
        exc
    ).__module__.startswith("mysql"):
        return "infra"
    if action == "run":
        return "execution"
    return "validation"


def _make_blocker(stage, action, exc):
    code = _blocker_code(exc, action, stage)
    blocker = {
        "code": code,
        "stage": stage,
        "action": action,
        "severity": "blocking",
        "message": safe_error(exc),
    }
    if code == "infra":
        blocker["transient"] = True
    if isinstance(exc, gates.GateFailure):
        findings = exc.findings or []
        if findings:
            blocker["findings"] = findings
        rechecks = exc.recheck or [item["recheck"] for item in findings if item.get("recheck")]
        if rechecks:
            blocker["recheck"] = rechecks
        if exc.logs:
            blocker["review_logs"] = exc.logs
            blocker["review_id"] = Path(exc.logs).name
    return blocker


def route(f):
    if (
        f.get("unknowns")
        or not all(f.get(k) for k in ("goal", "acceptance", "repos"))
        or not isinstance(f.get("risks"), list)
        or any(type(f.get(k)) != bool for k in ("local", "reversible", "proposal", "baseline_change"))
    ):
        return "BLOCKED"
    if len(f["repos"]) > 1 or f["risks"] or not f["local"] or not f["reversible"] or f.get("full"):
        return "FULL"
    return "LITE_PROPOSE" if f["proposal"] or f["baseline_change"] else "LITE_DIRECT"


def candidate_repos(repos=None):
    cfg = config()
    if repos:
        for rid in repos:
            require(rid in cfg["repos"], f"未注册仓 {rid}")
        return list(dict.fromkeys(repos))
    try:
        root = Path(run(["git", "rev-parse", "--show-toplevel"])).resolve()
    except Exception:
        return []
    return [
        rid
        for rid, repo in cfg["repos"].items()
        if Path(repo["path"]).resolve() == root
    ]


def begin(k, repos=None):
    d = Path("delivery") / k
    d.mkdir(parents=True, exist_ok=True)
    for file in ["explore.md", "route-input.json", "baseline.json"]:
        if not (d / file).exists():
            shutil.copyfile(Path("templates") / file, d / file)
    route_input = d / "route-input.json"
    facts = read(route_input)
    if not facts.get("repos"):
        candidates = candidate_repos(repos)
        if candidates:
            facts["repos"] = candidates
            atomic(route_input, facts)
    query(
        "INSERT INTO runs(change_id,current_stage,state,current_revision,run_version,owner_host,payload) VALUES(%s,'route','READY',1,1,%s,%s)",
        k,
        socket.gethostname(),
        dump(dict(refs={}, approvals={}, authors=[], gate_version=2)),
    )
    log_event(k, "begin", stage="route", revision=1, state="READY", result="OK")


class Workflow:
    def __init__(self, row):
        self.id = row["change_id"]
        self.root = Path(".flow") / self.id
        self.folder = Path("delivery") / self.id
        self.change = self.folder / "openspec"
        self.stage = row["current_stage"]
        self.state = row["state"]
        self.rev = row["current_revision"]
        self.version = row["run_version"]
        self.route = row["route"]
        self.data = json.loads(row["payload"])
        self.owner = row["owner_host"]
        self.cfg = config()

    def status(self):
        s = self.stage
        k = self.id
        confirmation = None
        if self.state == "WAITING":
            info = self.data.get("confirmation")
            if isinstance(info, dict):
                confirmation = dict(info)
            token = (confirmation or {}).get("token")
            cmd = f"approve {k} {s} {self.rev}" + (f" --confirm-token={token}" if token else "")
        elif s == "archive":
            cmd = f"archive {k}"
        elif s in ("dev", "test", "deploy"):
            cmd = f"run {k} {s}"
        else:
            cmd = f"check {k} {s}"
        if self.state in ("ARCHIVED", "MANUAL", "ROLLED_BACK"):
            cmd = None
        if self.data.get("rolling_back") and self.state != "ROLLED_BACK":
            cmd = f"run {k} rollback"
        jobs = query(
            "SELECT dispatch_id,request_id,work_item_id,node_id,attempt,state,requested_model,reported_model,source,log_ref FROM jobs WHERE change_id=%s",
            k,
        )
        blockers = self.data.get("blockers")
        if blockers is None:
            blockers = [
                dict(code="legacy", stage=s, severity="blocking", message=text, decision="REPAIR")
                for text in self.data.get("errors", [])
            ]
        events = query(
            "SELECT action,stage,revision,state,result,actor,detail,created_at FROM events WHERE change_id=%s ORDER BY event_id DESC LIMIT 50",
            k,
        )
        events.reverse()
        for item in events:
            item["detail"] = _json_value(item.get("detail"))
        attempts = query(
            "SELECT stage,revision,attempt,record,approved_by,approved_at,evidence_ref,created_at FROM stage_attempts WHERE change_id=%s ORDER BY attempt_id DESC LIMIT 50",
            k,
        )
        attempts.reverse()
        for item in attempts:
            item["evidence_ref"] = _json_value(item.get("evidence_ref"))
        failures = (
            self.data.get("stage_failures") if isinstance(self.data.get("stage_failures"), dict) else {}
        )
        return dict(
            change_id=k,
            route=self.route,
            stage=s,
            state=self.state,
            revision=self.rev,
            repos=list(self.data.get("repos", {})),
            evidence=self.data["refs"],
            blockers=blockers,
            next="flow " + cmd if cmd else None,
            confirmation=confirmation,
            retry={"stage": s, "failures": int(failures.get(s, 0)), "limit": retry_limit(self, s)},
            history={"attempts": attempts, "events": events},
            jobs=jobs,
            rollouts=query("SELECT operation_id,state,actual FROM rollouts WHERE change_id=%s", k),
            spec_required=self.route != "LITE_DIRECT" if self.route else None,
            baseline=self.baseline_map() or None,
        )

    def baseline_map(self):
        d = self.data
        baseline = d.get("baseline")
        if isinstance(baseline, dict) and baseline:
            return dict(baseline)
        return {
            rid: info["base_commit"]
            for rid, info in (d.get("roots") or {}).items()
            if isinstance(info, dict) and info.get("base_commit")
        }

    def save(self, state, target=None, approved=False, reopen=False):
        d = self.data
        s = self.stage
        v = self.rev
        k = self.id
        ref = d["refs"].get(s)
        gate = d.get("gates", {}).get(s)
        if approved:
            d["approvals"][s] = v
        newrev = v + int(bool(target))
        if state == "WAITING":
            d["confirmation"] = dict(
                stage=s,
                revision=newrev,
                token=secrets.token_hex(18),
                issued_at=time.time(),
                input_digest=ref.get("input_digest") if isinstance(ref, dict) else None,
            )
        else:
            d.pop("confirmation", None)
        with tx() as c:
            c.execute("SELECT run_version FROM runs WHERE change_id=%s FOR UPDATE", (k,))
            require(c.fetchone()["run_version"] == self.version, "修订冲突")
            if reopen:
                c.execute(
                    "UPDATE dispatch_choices SET state='INVALID' WHERE change_id=%s AND state='PENDING'", (k,)
                )
                if target == "test":
                    c.execute(
                        "UPDATE candidates SET state='BUILT',qa=NULL,integration=NULL,qa_at=NULL WHERE candidate_id=%s",
                        (d["candidate"]["candidate_id"],),
                    )
                else:
                    c.execute(
                        "UPDATE candidates SET state='INVALID' WHERE change_id=%s AND revision<=%s AND state!='INVALID'",
                        (k, v),
                    )
            if s in ("prd", "route") and ref and not reopen and (state == "WAITING" or target):
                c.execute("DELETE FROM repo_scopes WHERE change_id=%s AND scope_revision=%s", (k, v))
                for r in d.get("repos", {}).values():
                    rid = r["repo_id"]
                    base = (
                        (d.get("baseline") or {}).get(rid)
                        or (d.get("roots") or {}).get(rid, {}).get("base_commit")
                        or r.get("base_commit")
                    )
                    c.execute(
                        "INSERT INTO repo_scopes VALUES(%s,%s,%s,%s,%s,%s)",
                        (k, v, rid, r["access"], base, dump(r)),
                    )
            record = "REOPEN" if reopen else "APPROVED" if approved else state
            evidence = dump(d.get("reason") if reopen else d.get("blockers", d.get("errors", [])))
            c.execute(
                """INSERT INTO stage_runs(change_id,stage,revision,input_ref,input_digest,state,gate_ref,evidence_ref,approved_by,approved_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,IF(%s,UTC_TIMESTAMP(6),NULL))
        ON DUPLICATE KEY UPDATE state=VALUES(state),input_ref=VALUES(input_ref),input_digest=VALUES(input_digest),gate_ref=VALUES(gate_ref),evidence_ref=VALUES(evidence_ref),approved_by=VALUES(approved_by),approved_at=VALUES(approved_at)""",
                (
                    k,
                    s,
                    v,
                    dump(ref),
                    ref and ref["input_digest"],
                    record,
                    gate,
                    evidence,
                    getpass.getuser() if approved else None,
                    approved,
                ),
            )
            if target is not None or approved or reopen or state in ("WAITING", "BLOCKED", "MANUAL"):
                c.execute(
                    "SELECT COALESCE(MAX(attempt),0)+1 AS n FROM stage_attempts WHERE change_id=%s AND stage=%s AND revision=%s",
                    (k, s, v),
                )
                attempt = int(c.fetchone()["n"])
                c.execute(
                    """INSERT INTO stage_attempts(change_id,stage,revision,attempt,record,input_ref,input_digest,gate_ref,evidence_ref,approved_by,approved_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,IF(%s,UTC_TIMESTAMP(6),NULL))""",
                    (
                        k,
                        s,
                        v,
                        attempt,
                        record,
                        dump(ref),
                        ref["input_digest"] if ref else None,
                        gate,
                        evidence,
                        getpass.getuser() if approved else None,
                        approved,
                    ),
                )
            if target:
                c.execute(
                    "INSERT INTO transitions(change_id,from_stage,revision,to_stage,gate_ref,result) VALUES(%s,%s,%s,%s,%s,%s)",
                    (
                        k,
                        s,
                        v,
                        target,
                        gate,
                        dump(
                            dict(
                                stage=target,
                                revision=newrev,
                                state=state,
                                approved=approved,
                                reason=d.get("reason") if reopen else None,
                            )
                        ),
                    ),
                )
            c.execute(
                "UPDATE runs SET route=%s,spec_required=%s,current_stage=%s,state=%s,current_revision=%s,run_version=run_version+1,payload=%s WHERE change_id=%s AND run_version=%s",
                (
                    self.route,
                    self.route != "LITE_DIRECT" if self.route else None,
                    target or s,
                    state,
                    newrev,
                    dump(d),
                    k,
                    self.version,
                ),
            )
            require(c.rowcount == 1, "状态冲突")
        self.stage = target or s
        self.rev = newrev
        self.state = state
        self.version += 1

    def advance(self, state="READY", approved=False):
        path = paths[self.route]
        self.data.pop("errors", None)
        self.data.pop("failures", None)
        self.data.pop("blockers", None)
        self.data.pop("recheck", None)
        if isinstance(self.data.get("stage_failures"), dict):
            self.data["stage_failures"].pop(self.stage, None)
        self.save(state, path[path.index(self.stage) + 1], approved)

    def snapshot_path(self, name):
        """兼容历史快照键：openspec/changes/<id>/... → delivery/<id>/openspec/..."""
        prefix = f"openspec/changes/{self.id}/"
        if name.startswith(prefix) and not Path(name).exists():
            moved = self.folder / "openspec" / name[len(prefix) :]
            if moved.exists():
                return str(moved)
        return name

    def validate(self, *, checking=False):
        d = self.data
        for stage, ref in d["refs"].items():
            if checking and stage == self.stage and stage not in d["approvals"]:
                continue
            verify(
                ref,
                d["approvals"].get(stage, ref["revision"]),
                d.get("progress_file"),
                resolve=self.snapshot_path,
            )
        baseline = d.get("baseline")
        if isinstance(baseline, dict) and baseline and not (checking and self.stage == "route"):
            require(
                scope.read_baseline(self.folder, self.cfg, list(baseline)) == baseline,
                "基线已变化，请重新检查 route 或执行 flow baseline 更新",
            )
        if "roots" in d and not (checking and self.stage in ("route", "prd")):
            require(
                scope.registry(self.cfg, d["repos"], pinned=d["roots"]) == d["roots"],
                "仓库路径或只读权限变化，请重新确认范围",
            )
        if "policy" in d and not (checking and self.stage in ("route", "spec")):
            require(
                policy(self.cfg, d["repos"]) == d["policy"]
                and d["config_digest"] in (execution_config_digest(self.cfg), fingerprint(self.cfg)),
                "模型或配置变化，请重审计划",
            )
        if self.stage != "route":
            path = paths.get(self.route)
            require(path and self.stage in path, f"阶段 {self.stage} 不在路由 {self.route} 的路径内")
            # 严格前置门禁：非 route 阶段必须已取得路径上所有前序阶段的批准，
            # 禁止跳过 PRD/Design/Spec 直接进入后续阶段。
            # gate_version=1 的历史 run 未强制 route 批准，保留兼容。
            strict = int(d.get("gate_version", 1)) >= 2
            before = path[: path.index(self.stage)]
            for s in before:
                # tail 阶段由控制器推进，不走用户批准；只核验需人工批准的前序阶段。
                if s in tail or (s == "route" and not strict):
                    continue
                ref = (d.get("refs") or {}).get(s)
                require(isinstance(ref, dict), f"缺 {s} 快照，禁止跳过 {s}")
                require(
                    (d.get("approvals") or {}).get(s) == ref.get("revision"),
                    f"缺 {s} 批准，禁止进入 {self.stage} 阶段",
                )
            if "spec" in before:
                gate = (d.get("gates") or {}).get("spec")
                require(
                    gate
                    and query(
                        "SELECT review_id FROM gate_reviews WHERE review_id=%s AND change_id=%s AND revision=%s AND verdict='PASS'",
                        gate,
                        self.id,
                        d["approvals"]["spec"],
                    ),
                    "缺 Spec PASS",
                )
        if self.stage in ("test", "release", "deploy"):
            require("dev" in d["refs"] and "candidate" in d, "缺 Dev 审查或候选")
            if self.stage in ("release", "deploy"):
                require(
                    "test" in d["refs"]
                    and query(
                        "SELECT candidate_id FROM candidates WHERE candidate_id=%s AND state='VERIFIED'",
                        d["candidate"]["candidate_id"],
                    ),
                    "缺当前候选的 QA",
                )
            from .dispatcher import verify_heads

            verify_heads(self)
        if self.stage == "deploy":
            require(d["approvals"]["release"] == d["refs"]["release"]["revision"], "未授权")

    def register(self, files):
        self.data["refs"][self.stage] = freeze(self.root / "snapshots", self.rev, files)

    def check(self):
        d = self.data
        s = self.stage
        f = self.folder
        files = []
        if s == "route":
            facts = read(f / "route-input.json")
            want = route(facts)
            d["authors"] = facts.get("author_threads", [])
            require(want != "BLOCKED", f"BLOCKED 补充目标、仓库、验收和风险 {facts.get('unknowns')}")
            # 基线在 route 前确认；之后由 delivery/<id>/baseline.json 独立维护，
            # 不进入 PRD/Spec 冻结材料，变化时只需作废 dev/integration 证据。
            baseline = scope.read_baseline(f, self.cfg, facts["repos"])
            scope.write_baseline(f, baseline)
            d["baseline"] = baseline
            roots = scope.registry(self.cfg, facts["repos"], baseline=baseline)
            files = [
                f / "route-input.json",
                f / "explore.md",
                atomic(self.root / str(self.rev) / "scan.json", roots),
                atomic(self.root / str(self.rev) / "baseline.json", baseline),
            ]
            report, logs = gates.review(
                self, s, "change", files, repo=next(iter(roots)) if len(roots) == 1 else None
            )
            require(
                not report["unknowns"]
                and report["route"] == want
                and sorted(report["affected_repos"]) == sorted(roots)
                and (want == "FULL" or not report["risks"]),
                f"BLOCKED 路由冲突 {want} {report}",
            )
            self.route = want
            for key in ("tasks", "policy", "plan_revision", "config_digest"):
                d.pop(key, None)
            files += logs
            d.setdefault("gates", {})[s] = report["review_id"]
            if want == "FULL":
                for key in ("repos", "roots", "cases", "contracts"):
                    d.pop(key, None)
            else:
                if "scope" in facts:
                    atomic(f / "repo-scope.json", facts["scope"])
                info, extra = scope.impact(f, self.cfg, False, baseline=baseline)
                require(info["roots"].keys() == roots.keys(), "轻量范围变化")
                d.update(info)
                d["baseline"] = baseline
                files += extra
            if want != "LITE_DIRECT":
                # 路由门禁 PASS 后一律停在 WAITING：用户确认探索结论与路由之前，
                # 不进入 PRD/Spec，也不生成下游材料。
                self.validate(checking=True)
                self.register(files)
                d.pop("errors", None)
                d.pop("blockers", None)
                d.pop("recheck", None)
                if isinstance(d.get("stage_failures"), dict):
                    d["stage_failures"].pop(s, None)
                self.save("WAITING")
                return
        elif s == "prd":
            info, files = scope.impact(f, self.cfg, True, baseline=self.baseline_map())
            d.update(info)
        elif s == "design":
            openspec.inspect(self.id)
            files = scope.designs(f, d) + [self.change / "design.md"]
            for repo, info in d["repos"].items():
                if info["access"] == "modify":
                    for name in ("spec.design", "spec.tasks"):
                        from .model_router import resolve

                        resolve(policy(self.cfg, d["repos"]), repo, name)
        elif s == "release":
            from .release import check

            files = check(self)
        if s in ("spec", "route"):
            if s == "spec":
                openspec.inspect(self.id)
            tasks, extra = scope.plan(f, d, self.route, self.change)
            files += extra
            p = policy(self.cfg, d["repos"])
            d.update(
                tasks=tasks, policy=p, plan_revision=self.rev, config_digest=execution_config_digest(self.cfg)
            )
            files.append(atomic(self.root / str(self.rev) / "routing.json", preview(p, tasks)))
            if s == "spec":
                files.append(atomic(self.root / str(self.rev) / "strict.json", openspec.strict(self.id)))
                files.extend(
                    self.snapshot_path(name)
                    for stage, ref in d["refs"].items()
                    if stage != s
                    for name in ref["files"]
                )
                repos = d["repos"]
                report, logs = gates.review(
                    self, s, "change", files, repo=next(iter(repos)) if len(repos) == 1 else None
                )
                files += logs
                d["gates"][s] = report["review_id"]
        self.validate(checking=True)
        self.register(files)
        d.pop("errors", None)
        d.pop("blockers", None)
        d.pop("recheck", None)
        if isinstance(d.get("stage_failures"), dict):
            d["stage_failures"].pop(s, None)
        self.save("WAITING")

    def update_baseline(self):
        d = self.data
        if self.stage not in ("prd", "design", "spec", "dev", "test"):
            raise Refused("当前阶段不允许更新基线；route 阶段请重新检查 route")
        if query(
            "SELECT dispatch_id FROM jobs WHERE change_id=%s AND state IN ('RUNNING','STARTING','PREPARED')",
            self.id,
        ):
            raise Refused("先对账在途任务")
        previous = self.baseline_map()
        if not previous:
            raise Refused("缺少基线")
        repos = list(previous)
        current = scope.read_baseline(self.folder, self.cfg, repos, fallback=previous)
        scope.write_baseline(self.folder, current)
        if current == previous:
            return previous, current
        d["baseline"] = current
        roots = d.setdefault("roots", {})
        for rid, sha in current.items():
            info = roots.get(rid)
            if isinstance(info, dict):
                info["base_commit"] = sha
            else:
                roots[rid] = scope.registry(self.cfg, [rid], baseline={rid: sha})[rid]
        from .dispatcher import invalidate

        if isinstance(d.get("done"), dict) and d["done"]:
            invalidate(d, set(d["done"]))
        from . import git

        for rid in current:
            info = roots.get(rid) or {}
            if not info.get("read_only"):
                git.reset_worktree(self, rid)
        for key in (
            "heads",
            "reviews",
            "manifest",
            "candidate",
            "release",
            "retry_requested",
            "recheck",
            "progress_file",
            "errors",
            "failures",
            "blockers",
        ):
            d.pop(key, None)
        for stage in tail:
            for key in ("refs", "approvals", "gates"):
                d.get(key, {}).pop(stage, None)
        if isinstance(d.get("stage_failures"), dict):
            for stage in tail:
                d["stage_failures"].pop(stage, None)
        query("UPDATE dispatch_choices SET state='INVALID' WHERE change_id=%s AND state='PENDING'", self.id)
        target = "dev" if self.stage == "test" else None
        if target:
            self.save("READY", target)
        else:
            self.save("READY")
        return previous, current

    def reopen(self, target, reason):
        path = paths.get(self.route, ["route"])
        if (
            not reason.strip()
            or target not in path[: path.index(self.stage) + 1]
            or target not in ["route", "prd", "design", "spec", "dev", "test"]
            or self.stage == "archive"
        ):
            raise Refused("不可回退")
        d = self.data
        if query(
            "SELECT dispatch_id FROM jobs WHERE change_id=%s AND state IN ('RUNNING','STARTING','PREPARED')",
            self.id,
        ):
            raise Refused("先对账在途任务")
        if self.stage == "deploy" and query(
            "SELECT operation_id FROM rollouts WHERE change_id=%s AND candidate_id=%s",
            self.id,
            d["candidate"]["candidate_id"],
        ):
            raise Refused("先对账发布")
        if d.get("progress_file") and target != "test":
            name = d.pop("progress_file")
            original = Path(d["refs"]["spec"]["files"][name]["copy"]).read_bytes()
            if Path(name).read_bytes() == original.replace(b"- [ ] ", b"- [x] "):
                atomic(name, original)
        if target == "dev":
            d["retry_requested"] = True
            for repo, sha in d.get("heads", {}).items():
                from . import git

                tree = git.worktree(self, repo)
                if git.head(tree) != sha:
                    git.clean(tree)
                    changed = git.git(tree, "diff", "--no-renames", "--name-only", sha, "HEAD").splitlines()
                    allowed = [p for t in d["tasks"].values() if t["repo_id"] == repo for p in t["paths"]]
                    require(
                        all(any(Path(f).is_relative_to(p) for p in allowed) for f in changed),
                        f"{repo} 合并含未授权变动",
                    )
                    d["heads"][repo] = git.head(tree)
                    d.get("reviews", {}).pop(repo, None)
                    for k, t in d["tasks"].items():
                        if t["repo_id"] == repo and k in d["done"]:
                            d["done"][k]["artifact"] = git.head(tree)
                    from .dispatcher import invalidate

                    invalidate(
                        d,
                        {
                            k
                            for k, x in d["done"].items()
                            if any(
                                d["tasks"][dep]["repo_id"] == repo and d["tasks"][k]["repo_id"] != repo
                                for dep in x["inputs"]
                            )
                        },
                    )
        for s in path[path.index(target) :]:
            for key in ["refs", "approvals", "gates"]:
                d.get(key, {}).pop(s, None)
        for key in ["errors", "failures", "release"]:
            d.pop(key, None)
        d.pop("blockers", None)
        if isinstance(d.get("stage_failures"), dict):
            for stage in path[path.index(target) :]:
                d["stage_failures"].pop(stage, None)
        if target != "test":
            d.pop("manifest", None)
            d.pop("candidate", None)
        if target not in tail:
            for key in ["policy", "config_digest", "tasks", "plan_revision", "done", "reviews"]:
                d.pop(key, None)
        if target in ("route", "prd"):
            for key in ("roots", "repos", "contracts", "cases"):
                d.pop(key, None)
        if target == "route":
            d.pop("baseline", None)
            self.route = None
        d["reason"] = reason
        self.save("READY", target, reopen=True)


def execute(a):
    k = ident(a.id)
    if a.action in ["status", "plan"]:
        return handle(a, k)
    with lock(Path(".flow") / k / "lock"):
        try:
            return handle(a, k)
        except Refused as e:
            try:
                if query("SELECT change_id FROM runs WHERE change_id=%s", k):
                    log_event(
                        k,
                        a.action,
                        stage=getattr(a, "stage", None),
                        result="REFUSED",
                        detail={"error": safe_error(e)},
                    )
            except Exception:
                pass
            raise


def handle(a, k):
    rows = query("SELECT * FROM runs WHERE change_id=%s", k)
    if not rows:
        if a.action != "begin":
            raise Refused("未知变更")
        begin(k, getattr(a, "repo", None))
        rows = query("SELECT * FROM runs WHERE change_id=%s", k)
    w = Workflow(rows[0])
    d = w.data
    s = w.stage
    if a.action in ("begin", "status"):
        status = w.status()
        if s != "archive":
            try:
                w.validate()
            except Exception as e:
                status["blockers"].append(
                    dict(
                        code="validation",
                        stage=s,
                        severity="blocking",
                        message=safe_error(e),
                        decision="REPAIR",
                    )
                )
                status["next"] = None
        return status
    if w.owner != socket.gethostname():
        raise Refused("不可跨主机接管")
    if a.action == "baseline":
        before_rev = w.rev
        previous, current = w.update_baseline()
        log_event(
            k,
            "baseline",
            stage=w.stage,
            revision=before_rev,
            state=w.state,
            result="OK",
            detail={"before": previous, "after": current},
        )
        return w.status()
    if a.action == "reopen":
        before_stage, before_rev = s, w.rev
        w.reopen(a.stage, a.reason)
        log_event(
            k,
            "reopen",
            stage=a.stage,
            revision=w.rev,
            state=w.state,
            result="READY",
            detail={
                "from_stage": before_stage,
                "from_revision": before_rev,
                "reason": a.reason,
            },
        )
        return w.status()
    if a.action == "approve":
        if d["approvals"].get(a.stage) == a.revision:
            return json.loads(
                query(
                    "SELECT result FROM transitions WHERE change_id=%s AND from_stage=%s AND revision=%s",
                    k,
                    a.stage,
                    a.revision,
                )[0]["result"]
            )
        if a.stage != s or a.revision != w.rev or w.state != "WAITING":
            raise Refused("未通过检查或修订过期")
        confirmation = d.get("confirmation")
        if (
            not isinstance(confirmation, dict)
            or confirmation.get("stage") != a.stage
            or confirmation.get("revision") != a.revision
        ):
            raise Refused("缺少当前修订的待确认信息，请重新检查")
        token = getattr(a, "confirm_token", None) or ""
        if not token or not hmac.compare_digest(str(token), str(confirmation.get("token", ""))):
            raise Refused("确认令牌无效")
        current_digest = (d.get("refs", {}).get(a.stage) or {}).get("input_digest")
        if confirmation.get("input_digest") != current_digest:
            raise Refused("确认内容已变化，请重新检查")
        w.validate()
        w.advance(approved=True)
        log_event(
            k,
            "approve",
            stage=a.stage,
            revision=a.revision,
            state=w.state,
            result="APPROVED",
            detail={"stage_after": w.stage, "revision_after": w.rev, "approved": True},
        )
        return dict(stage=w.stage, state=w.state, revision=w.rev, approved=True, reason=None)
    if a.action == "run" and a.stage == "dev" and a.request_id:
        from .dispatcher import replay

        result = replay(w, a)
        if result is not None:
            return result
    if a.action == "run" and a.stage in ("spec.design", "spec.tasks"):
        from .spec_author import author

        expected = "design" if a.stage == "spec.design" and w.route == "FULL" else "spec"
        if s != expected or w.state not in ("READY", "BLOCKED") or not a.repo or not w.data.get("repos"):
            raise Refused("当前阶段不能起草 Spec，必须指定 --repo")
        if any((a.task, a.node, a.model_for, a.request_id)):
            raise Refused("起草 Spec 只接受 --repo")
        w.validate(checking=True)
        result = author(w, a.stage, a.repo)
        log_event(k, "run", stage=s, revision=w.rev, state=w.state, result="DRAFTED", detail=result)
        return result
    if a.action == "archive":
        from .release import archive

        before_rev = w.rev
        result = archive(w)
        log_event(k, "archive", stage="archive", revision=before_rev, state=result.get("state"), result="OK")
        return result
    if a.action == "run" and a.stage == "rollback" and s == "deploy" and w.state != "ROLLED_BACK":
        from .release import deploy

        before_rev = w.rev
        w.validate()
        deploy(w, True)
        log_event(k, "rollback", stage="deploy", revision=before_rev, state=w.state, result="OK")
        return w.status()
    if (
        a.stage != s
        or w.state in ("MANUAL", "ARCHIVED", "ROLLED_BACK")
        or (w.state == "WAITING" and a.action != "check")
    ):
        raise Refused("当前阶段不允许")
    if a.action == "plan" and s == "dev":
        w.validate()
        return preview(d["policy"], d["tasks"])
    if not (
        a.action == "check"
        and s in ["route", "prd", "design", "spec", "release"]
        or a.action == "run"
        and s in ["dev", "test", "deploy"]
    ):
        raise Refused("动作不允许")
    if a.action == "run" and s != "dev" and any([a.task, a.repo, a.node, a.model_for, a.request_id]):
        raise Refused("仅支持开发派发")
    started_rev = w.rev
    try:
        if a.action == "check":
            if w.state == "WAITING":
                try:
                    w.validate()
                except (ValueError, OSError, subprocess.CalledProcessError):
                    pass
                else:
                    return w.status()
                w.save("READY")
            w.validate(checking=True)
            w.check()
            log_event(
                k,
                "check",
                stage=s,
                revision=started_rev,
                state=w.state,
                result=w.state,
                detail={"stage_after": w.stage, "revision_after": w.rev, "route": w.route},
            )
            return w.status()
        w.validate()
        if s == "dev":
            from .dispatcher import dispatch

            result = dispatch(w, a)
            log_event(
                k,
                "run",
                stage=s,
                revision=started_rev,
                state=w.state,
                result="OK",
                detail={
                    "stage_after": w.stage,
                    "revision_after": w.rev,
                    "request_id": getattr(a, "request_id", None),
                    "dispatches": len(result.get("dispatches", [])) if isinstance(result, dict) else None,
                },
            )
            return result
        if s == "test":
            from .quality import test

            test(w)
        else:
            from .release import deploy

            deploy(w)
        log_event(
            k,
            "run",
            stage=s,
            revision=started_rev,
            state=w.state,
            result="OK",
            detail={"stage_after": w.stage, "revision_after": w.rev},
        )
    except Refused:
        raise
    except Exception as e:
        blocker = _make_blocker(s, a.action, e)
        count = int((d.get("stage_failures") or {}).get(s, 0)) + 1
        d.setdefault("stage_failures", {})[s] = count
        blocker["attempt"] = count
        limit = retry_limit(w, s)
        blocker["retry_limit"] = limit
        manual = count > limit
        blocker["decision"] = "NEEDS_HUMAN" if manual else "REPAIR"
        blocker["state"] = "MANUAL" if manual else "BLOCKED"
        d["blockers"] = [blocker]
        d["recheck"] = blocker.get("recheck") or d.get("recheck", [])
        d.pop("errors", None)
        d.pop("failures", None)
        w.save("MANUAL" if manual else "BLOCKED")
        log_event(
            k,
            a.action,
            stage=s,
            revision=started_rev,
            state=w.state,
            result=blocker["code"],
            detail=blocker,
        )
        raise
    return w.status()
