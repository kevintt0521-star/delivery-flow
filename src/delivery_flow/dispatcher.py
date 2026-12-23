import getpass
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import gates, git, superpowers
from .codex import invoke
from .core import (
    Refused,
    atomic,
    dump,
    fingerprint,
    freeze,
    ident,
    read,
    require,
    safe_error,
    uid,
    verify,
)
from .model_router import model_effort, resolve, select
from .store import lock, query, tx


def ready(tasks, done, blocked, limit):
    repos = set()
    batch = []
    for k, t in tasks.items():
        if k not in done and k not in blocked and set(t["depends"]) <= done and t["repo_id"] not in repos:
            repos.add(t["repo_id"])
            batch.append(k)
            if len(batch) == limit:
                break
    return batch


def response(w, rid):
    return dict(
        request_id=rid,
        dispatches=query(
            "SELECT dispatch_id,work_item_id,requested_model,source,state FROM jobs WHERE change_id=%s AND request_id=%s ORDER BY dispatch_id",
            w.id,
            rid,
        ),
    )


def replay(w, a):
    rows = query(
        "SELECT request_digest FROM dispatch_requests WHERE change_id=%s AND request_id=%s",
        w.id,
        ident(a.request_id),
    )
    if rows:
        if rows[0]["request_digest"] != fingerprint(vars(a)):
            raise Refused("请求键冲突")
        return response(w, a.request_id)


def register(w, a, chosen, overrides, batch, first):
    d = w.data
    rev = d["plan_revision"]
    p = d["policy"]
    user = getpass.getuser()
    jobs = []
    with tx() as c:
        c.execute("SELECT run_version FROM runs WHERE change_id=%s FOR UPDATE", (w.id,))
        require(c.fetchone()["run_version"] == w.version, "派发修订冲突")
        if first:
            c.execute(
                "INSERT INTO dispatch_requests VALUES(%s,%s,%s,%s)",
                (w.id, a.request_id, fingerprint(vars(a)), rev),
            )
        for k in sorted(set(batch) | overrides.keys()):
            t = chosen[k]
            repo = t["repo_id"]
            node = t["node_id"]
            key = (w.id, rev, repo, k, node)
            c.execute(
                "SELECT COALESCE(MAX(attempt),0)+1 AS n FROM jobs WHERE change_id=%s AND plan_revision=%s AND repo_id=%s AND work_item_id=%s AND node_id=%s",
                key,
            )
            attempt = int(c.fetchone()["n"])
            key += (attempt,)
            where = "change_id=%s AND plan_revision=%s AND repo_id=%s AND work_item_id=%s AND node_id=%s AND attempt=%s"
            c.execute("SELECT model FROM dispatch_choices WHERE " + where + " AND state='PENDING'", key)
            pending = c.fetchone()
            if k in overrides:
                if pending:
                    raise Refused(f"{k} 已预选")
                c.execute(
                    "INSERT INTO dispatch_choices(change_id,plan_revision,repo_id,work_item_id,node_id,attempt,model,selected_by,state) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'PENDING')",
                    key + (overrides[k], user),
                )
            if k not in batch:
                continue
            model = resolve(p, repo, node, pending["model"] if pending else overrides.get(k))
            jid = uid()
            logs = w.root / "jobs" / jid
            inputs = {dep: d["done"][dep].get("artifact", d["done"][dep]["commit"]) for dep in t["depends"]}
            c.execute(
                """INSERT INTO jobs(change_id,plan_revision,repo_id,work_item_id,node_id,attempt,dispatch_id,request_id,policy_version,default_model,requested_model,alias,source,operator_name,input_digest,state,log_ref,inputs)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'STARTING',%s,%s)""",
                key
                + (
                    jid,
                    a.request_id,
                    fingerprint(p),
                    resolve(p, repo, node)["alias"],
                    model["requested_model"],
                    model["alias"],
                    model["source"],
                    user,
                    fingerprint([t, inputs]),
                    str(logs),
                    dump(inputs),
                ),
            )
            c.execute(
                "UPDATE dispatch_choices SET state='CONSUMED',dispatch_id=%s WHERE "
                + where
                + " AND state='PENDING'",
                (jid,) + key,
            )
            jobs.append((k, jid, logs, model["requested_model"], inputs, model["reasoning_effort"]))
    return jobs


def finish(w, k, jid, logs, path, inputs):
    receipt = read(logs / "commit.json")
    sha = git.head(path)
    require(
        git.git(path, "rev-parse", "HEAD^") == receipt["base"]
        and git.git(path, "rev-parse", "HEAD^{tree}") == receipt["tree"]
        and git.git(path, "log", "-1", "--format=%s") == f"{k} {jid}",
        "提交范围未知，需要人工对账",
    )
    git.clean(path)
    if w.route != "LITE_DIRECT":
        task = w.data["tasks"][k]
        plan = superpowers.frozen_plan(w, task["repo_id"])
        superpowers.complete(path, plan, task["plan_number"], receipt["base"], task["verify"], logs)
        require(git.head(path) == sha, "task-done 期间 HEAD 变化")
        git.clean(path)
    query(
        "UPDATE jobs SET state='DONE',end_commit=%s,finished_at=UTC_TIMESTAMP(6) WHERE dispatch_id=%s",
        sha,
        jid,
    )
    return dict(commit=sha, inputs=inputs, logs=str(logs), dispatch_id=jid)


def worker(w, k, jid, logs, model, inputs, effort=None):
    d = w.data
    t = d["tasks"][k]
    repo = t["repo_id"]
    info = d["repos"][repo]
    with lock(w.root / (repo + ".lock")):
        path = git.worktree(w, repo)
        base = git.head(path)
        git.clean(path)
        require(base == d.get("heads", {}).get(repo, info["base_commit"]), "基线不匹配")
        git.verify(path, w.cfg["repos"][repo]["verify"], logs / "baseline")

        def started(pid):
            query(
                "UPDATE jobs SET state='RUNNING',pgid=%s,start_marker=%s,start_commit=%s WHERE dispatch_id=%s",
                pid,
                subprocess.check_output(["ps", "-o", "lstart=", "-p", str(pid)], text=True).strip(),
                base,
                jid,
            )

        previous = query(
            "SELECT dispatch_id,end_commit,state,log_ref FROM jobs WHERE change_id=%s AND plan_revision=%s AND work_item_id=%s AND dispatch_id<>%s ORDER BY attempt DESC LIMIT 1",
            w.id,
            d["plan_revision"],
            k,
            jid,
        )
        brief = dict(
            task=t,
            inputs=inputs,
            previous=previous,
            base=base,
            contracts={cid: d["contracts"][cid] for cid in t["contract_ids"]},
            cases=[x for x in d["cases"] if x["case_id"] in t["case_ids"]],
            instructions="仅修改授权路径。按计划先 RED 再 GREEN，返回两次真实命令和结果。禁止提交、审批、派发。如发现范围扩大，停止并报告 risks。",
        )
        if w.route == "FULL":
            folder = w.folder / "repos" / repo
            brief.update({name: (folder / name).read_text() for name in ["constraints.md", "design.md"]})
        prior = w.data.get("recheck")
        if prior:
            brief["prior_recheck"] = prior
        if w.route != "LITE_DIRECT":
            plan = superpowers.frozen_plan(w, repo)
            brief["task_brief"] = superpowers.start(path, plan, t["plan_number"], base, logs)
            brief["skills"] = [
                (superpowers.SKILLS / name / "SKILL.md").read_text()
                for name in ("test-driven-development", "verification-before-completion")
            ]
            brief["instructions"] += (
                " 只执行 task_brief 中本任务的步骤，工作树、提交、台账和审查由控制器负责。"
            )
        result, thread, reported = invoke(model, brief, "worker", logs, path, started, effort=effort)
        query("UPDATE jobs SET thread_id=%s,reported_model=%s WHERE dispatch_id=%s", thread, reported, jid)
        require(
            result["task_id"] == k
            and result["red"].strip()
            and result["green"].strip()
            and result["red"] != result["green"],
            "TDD 证据缺失",
        )
        require(not result["risks"], f"范围扩大，重新路由 {result['risks']}")
        if w.route != "LITE_DIRECT":
            superpowers.check_ledger(path, plan, logs)
        git.changed(path, base, t["paths"])
        git.verify(path, t["verify"], logs / "green")
        changed = git.changed(path, base, t["paths"])
        require(changed, "缺任务差异")
        git.git(path, "--literal-pathspecs", "add", "--", *changed)
        atomic(logs / "commit.json", dict(base=base, tree=git.git(path, "write-tree")))
        require(
            query("UPDATE jobs SET state='PREPARED' WHERE dispatch_id=%s AND state='RUNNING'", jid) == 1,
            "任务已过期",
        )
        git.git(path, "commit", "-m", f"{k} {jid}")
        return finish(w, k, jid, logs, path, inputs)


def record(w, k, item):
    d = w.data
    repo = d["tasks"][k]["repo_id"]
    d.setdefault("heads", {})[repo] = item["commit"]
    d["done"][k] = item
    d.setdefault("reviews", {}).pop(repo, None)


def recover(w):
    d = w.data
    for row in query(
        "SELECT * FROM jobs WHERE change_id=%s AND plan_revision=%s AND state IN ('STARTING','RUNNING','PREPARED','DONE') ORDER BY created_at",
        w.id,
        d["plan_revision"],
    ):
        k = row["work_item_id"]
        jid = row["dispatch_id"]
        logs = Path(row["log_ref"])
        if row["state"] == "DONE":
            if jid not in d.get("retired", []) and k not in d["done"]:
                record(
                    w,
                    k,
                    dict(
                        commit=row["end_commit"],
                        inputs=json.loads(row["inputs"]),
                        logs=str(logs),
                        dispatch_id=jid,
                    ),
                )
            continue
        if row["state"] == "PREPARED":
            path = git.worktree(w, row["repo_id"])
            if git.head(path) == row["start_commit"]:
                require(git.git(path, "write-tree") == read(logs / "commit.json")["tree"], "暂存区变化")
                git.git(path, "commit", "-m", f"{k} {jid}")
            record(w, k, finish(w, k, jid, logs, path, json.loads(row["inputs"])))
            continue
        if row["state"] == "STARTING" and not row["pgid"]:
            effort = model_effort(d["policy"], row["alias"])
            record(w, k, worker(w, k, jid, logs, row["requested_model"], json.loads(row["inputs"]), effort))
            continue
        if row["pgid"]:
            proc = subprocess.run(
                ["ps", "-o", "lstart=", "-p", str(row["pgid"])], capture_output=True, text=True
            )
            if proc.returncode == 0 and proc.stdout.strip() == row["start_marker"]:
                raise Refused(f"原进程组仍存活 {jid} {row['pgid']}")
        raise Refused(f"暂停对账 {jid} 进程组 {row['pgid']} 启动 {row['start_marker']} 日志 {logs}")


def invalidate(d, keys):
    while keys:
        k = keys.pop()
        old = d["done"].pop(k, None)
        if old:
            d.setdefault("retired", []).append(old["dispatch_id"])
            d.get("reviews", {}).pop(d["tasks"][k]["repo_id"], None)
            keys.update(i for i, x in d["done"].items() if k in x["inputs"])


def verify_heads(w):
    for repo, sha in w.data["candidate"]["commits"].items():
        require((w.root / "worktrees" / repo).is_dir(), f"{repo} 工作树缺失")
        path = git.worktree(w, repo)
        require(git.head(path) == sha, f"{repo} HEAD 已变化")
        git.clean(path)


def audit(w):
    d = w.data
    heads = d["heads"]
    reviews = d.setdefault("reviews", {})
    require(set(d["done"]) == set(d["tasks"]), "任务未完成")
    for k, item in d["done"].items():
        require(
            query(
                "SELECT dispatch_id FROM jobs WHERE dispatch_id=%s AND state='DONE' AND end_commit=%s AND (reported_model IS NULL OR reported_model=requested_model)",
                item["dispatch_id"],
                item["commit"],
            ),
            "执行记录不符",
        )
        require(
            all(
                (
                    d["done"][dep].get("artifact", d["done"][dep]["commit"]) == sha
                    or d["tasks"][dep]["repo_id"] == d["tasks"][k]["repo_id"]
                    and d["done"][dep]["commit"] == sha
                )
                for dep, sha in item["inputs"].items()
            ),
            f"{k} 依赖过期",
        )
    files = [name for ref in d["refs"].values() for name in ref["files"]]
    base = w.root / "dev" / uid()
    for repo, info in d["repos"].items():
        if info["access"] == "read_only":
            for i, f in enumerate(info["evidence"]):
                files.append(
                    atomic(
                        base / repo / str(i),
                        git.git(d["roots"][repo]["root"], "show", info["base_commit"] + ":" + f).encode(),
                    )
                )
            continue
        path = git.worktree(w, repo)
        git.clean(path)
        sha = heads[repo]
        require(git.head(path) == sha, f"{repo} HEAD 已变化")
        if repo in reviews:
            verify(reviews[repo], reviews[repo]["revision"])
            continue
        logs = base / repo
        with git.checkout(path, sha) as dest:
            git.verify(dest, w.cfg["repos"][repo]["verify"], logs)
            for k, t in d["tasks"].items():
                if t["repo_id"] == repo:
                    git.verify(dest, t["verify"], logs / k)
            git.clean(dest)
        if w.route == "LITE_DIRECT":
            atomic(logs / "diff", git.git(path, "diff", info["base_commit"], sha).encode())
        else:
            superpowers.review(path, superpowers.frozen_plan(w, repo), info["base_commit"], sha, logs)
        jobs = {k: v for k, v in d["done"].items() if d["tasks"][k]["repo_id"] == repo}
        atomic(
            logs / "tasks.json",
            dict(
                head=sha,
                tasks=jobs,
                dispatches=query(
                    "SELECT * FROM jobs WHERE change_id=%s AND plan_revision=%s AND repo_id=%s",
                    w.id,
                    d["plan_revision"],
                    repo,
                ),
            ),
        )
        evidence = [
            p
            for root in [logs, *[Path(x["logs"]) for x in jobs.values()]]
            for p in root.rglob("*")
            if p.is_file()
        ]
        _, out = gates.review(w, "dev", "repo:" + repo, files + evidence)
        reviews[repo] = freeze(base / "verified", w.rev, evidence + out)
        w.save("READY")
    for ref in reviews.values():
        files.extend(ref["files"])
    if len(d["repos"]) > 1:
        _, out = gates.review(w, "dev", "cross-repo", files)
        files += out
    w.validate()
    candidate = dict(candidate_id=uid(), commits=heads.copy())
    d["candidate"] = candidate
    verify_heads(w)
    files.append(atomic(base / "candidate.json", candidate))
    w.register(files)
    query(
        "INSERT INTO candidates(candidate_id,change_id,revision,commits,state) VALUES(%s,%s,%s,%s,'REVIEWED')",
        candidate["candidate_id"],
        w.id,
        w.rev,
        dump(heads),
    )
    if w.route != "LITE_DIRECT":
        path = w.change / "tasks.md"
        atomic(path, path.read_bytes().replace(b"- [ ] ", b"- [x] "))
        d["progress_file"] = str(path)
    w.advance()


def dispatch(w, a):
    d = w.data
    done = d.setdefault("done", {})
    a.request_id = a.request_id or uid()
    recover(w)
    retry = {a.task} if a.task in done and d.get("retry_requested") else set()
    chosen, overrides = select(a, d["tasks"], d["policy"], set(done) - retry)
    if retry:
        invalidate(d, retry)
    d.pop("retry_requested", None)
    blocked = set()
    errors = []
    first = True
    limit = w.cfg["max_parallel"]
    require(limit > 0, "max_parallel")
    with ThreadPoolExecutor(max_workers=limit) as pool:
        while True:
            batch = ready(chosen, set(done), blocked, limit)
            if not first and not batch:
                break
            w.validate()
            jobs = register(w, a, chosen, overrides, batch, first)
            overrides = {}
            first = False
            futures = {pool.submit(worker, w, *j): j for j in jobs}
            for future in as_completed(futures):
                k, jid, *_ = futures[future]
                try:
                    record(w, k, future.result())
                except Exception as e:
                    blocked.add(k)
                    errors.append(f"{k} {safe_error(e)}")
                    query(
                        "UPDATE jobs SET state='FAILED',finished_at=UTC_TIMESTAMP(6) WHERE dispatch_id=%s AND state!='PREPARED'",
                        jid,
                    )
            w.save("READY")
            if any("范围扩大" in e for e in errors):
                w.reopen("route", str(errors))
                break
    require(not errors, str(errors))
    if len(done) == len(d["tasks"]):
        audit(w)
    return response(w, a.request_id)
