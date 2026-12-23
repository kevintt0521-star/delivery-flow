import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import git
from .core import atomic, digest, dump, read, relative, require, run, schema, uid
from .store import query, tx


def acquire(key, owner):
    with tx() as c:
        c.execute("INSERT IGNORE INTO resource_leases VALUES(%s,%s,UTC_TIMESTAMP(6),0)", (key, owner))
        c.execute(
            "UPDATE resource_leases SET owner=%s,lease_until=UTC_TIMESTAMP(6)+INTERVAL 60 SECOND,fencing_token=fencing_token+1 WHERE resource_key=%s AND lease_until<=UTC_TIMESTAMP(6)",
            (owner, key),
        )
        require(c.rowcount == 1, f"{key} 已占用")
        c.execute("SELECT fencing_token FROM resource_leases WHERE resource_key=%s", (key,))
        return c.fetchone()["fencing_token"]


@contextmanager
def lease(key, owner):
    if not key:
        yield 0, lambda: None
        return
    token = acquire(key, owner)
    stop = threading.Event()
    lost = threading.Event()
    where = " WHERE resource_key=%s AND owner=%s AND fencing_token=%s"

    def renew():
        require(
            not lost.is_set()
            and query(
                "UPDATE resource_leases SET lease_until=UTC_TIMESTAMP(6)+INTERVAL 60 SECOND"
                + where
                + " AND lease_until>UTC_TIMESTAMP(6)",
                key,
                owner,
                token,
            )
            == 1,
            "租约失效",
        )

    def heartbeat():
        while not stop.wait(15):
            try:
                renew()
            except Exception:
                lost.set()
                return

    thread = threading.Thread(target=heartbeat)
    thread.start()
    try:
        yield token, renew
    finally:
        stop.set()
        thread.join()
        query("UPDATE resource_leases SET lease_until=UTC_TIMESTAMP(6)" + where, key, owner, token)


def validate_qa(cases, rows, artifacts, cid):
    expected = {c["case_id"]: c for c in cases}
    seen = set()
    errors = []
    for r in rows:
        k = r["case_id"]
        c = expected.get(k)
        try:
            require(c and k not in seen and r["req_id"] == c["req_id"], "用例重复或不匹配")
            require(r["candidate_id"] == cid and r["artifacts"] == artifacts, "候选不一致")
            require(r["status"] == "PASS" and Path(r["evidence"]).read_bytes(), "失败或无证据")
            require(datetime.fromisoformat(r["time"]).tzinfo, "缺时区")
            if c["method"] == "manual":
                require(r["witness"].strip() and Path(r["record"]).read_bytes(), "无见证")
        except (ValueError, OSError) as e:
            errors.append(f"{k} {e}")
        seen.add(k)
    errors.extend("缺少 " + k for k, c in expected.items() if c["required"] and k not in seen)
    require(not errors, ", ".join(errors))


def build(w, folder):
    candidate = w.data["candidate"]
    schema("candidate", candidate)
    cid = candidate["candidate_id"]
    artifacts = {}
    files = {}
    for repo, sha in candidate["commits"].items():
        cfg = w.cfg["repos"][repo]
        dest = folder / repo
        with git.checkout(git.worktree(w, repo), sha) as path:
            git.verify(path, [cfg["build"]], folder / "build" / repo)
            artifact = path / relative(cfg["artifact"])
            require(artifact.resolve().is_relative_to(path.resolve()), "工件越界")
            raw = artifact.read_bytes()
            require(raw, "空工件")
            artifacts[repo] = repo + "@sha256:" + digest(raw)
            files[repo] = str(atomic(dest, raw).resolve())
    manifest = candidate | dict(artifacts=artifacts, files=files)
    atomic(folder / "release-candidate.json", manifest)
    query("UPDATE candidates SET artifacts=%s,state='BUILT' WHERE candidate_id=%s", dump(manifest), cid)
    return manifest


def test(w):
    d = w.data
    cid = d["candidate"]["candidate_id"]
    folder = w.root / "candidates" / cid
    manifest = d.get("manifest") or build(w, folder)
    d["manifest"] = manifest
    w.save("READY")
    artifacts = manifest["artifacts"]
    files = [folder / "release-candidate.json", *map(Path, manifest["files"].values())]
    for repo, file in manifest["files"].items():
        require(artifacts[repo] == repo + "@sha256:" + digest(Path(file).read_bytes()), "工件变动")
    stage = w.cfg.get("staging", {})
    shared = stage.get("shared")
    target = Path(shared) if shared else Path(".flow/demo-env/staging") / cid
    logs = folder / uid()
    with lease(str(target.resolve()) if shared else None, cid) as (token, renew):
        markers = {}
        for repo, artifact in artifacts.items():
            renew()
            info = dict(candidate_id=cid, artifact_id=artifact, file=manifest["files"][repo], token=token)
            markers[atomic(target / (repo + ".json"), info)] = info
        candidate = atomic(
            logs / "candidate.json", manifest | dict(staging=str(target.resolve()), token=token)
        )
        files.append(candidate)
        for kind in ("integration", "qa"):
            renew()
            out = logs / (kind + ".json")
            run([*w.cfg[kind]["command"], "--candidate", str(candidate), "--output", str(out)])
            report = read(out)
            schema(kind, report)
            files.append(out)
            renew()
            for marker, expected in markers.items():
                require(read(marker) == expected, "staging 版本变化")
            if kind == "integration":
                require(
                    report["candidate_id"] == cid
                    and report["artifacts"] == artifacts
                    and report["contract"] == "PASS"
                    and Path(report["evidence"]).read_bytes(),
                    "联调失败",
                )
                integration = report
                files.append(report["evidence"])
            else:
                validate_qa(d["cases"], report, artifacts, cid)
                for r in report:
                    files.extend([r["evidence"]] + ([r["record"]] if r["record"] else []))
        renew()
        query(
            "UPDATE candidates SET environment=%s,integration=%s,qa=%s,state='VERIFIED',qa_at=UTC_TIMESTAMP(6) WHERE candidate_id=%s",
            str(target),
            dump(integration),
            dump(report),
            cid,
        )
    w.validate()
    w.register(files)
    from .release import make_plan

    make_plan(w)
    w.advance()
