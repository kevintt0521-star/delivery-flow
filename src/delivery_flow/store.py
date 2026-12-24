import fcntl
import sys
from contextlib import contextmanager
from pathlib import Path

import mysql.connector

from .core import config, need, require, run, safe_error


def connect():
    host = need("FLOW_DB_HOST")
    tls = (
        {}
        if host in ["localhost", "127.0.0.1", "::1"]
        else dict(ssl_ca=need("FLOW_DB_CA"), ssl_verify_cert=True, ssl_verify_identity=True)
    )
    return mysql.connector.connect(
        host=host,
        port=int(need("FLOW_DB_PORT")),
        user=need("FLOW_DB_USER"),
        password=need("FLOW_DB_PASSWORD"),
        database=need("FLOW_DB_NAME"),
        time_zone="+00:00",
        charset="utf8mb4",
        collation="utf8mb4_bin",
        connection_timeout=5,
        **tls,
    )


@contextmanager
def tx():
    with connect() as db, db.cursor(dictionary=True, buffered=True) as c:
        yield c
        db.commit()


def query(sql, *params):
    with tx() as c:
        c.execute(sql, params)
        return c.fetchall() if c.with_rows else c.rowcount


@contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def migrate():
    applied = []
    with tx() as c:
        c.execute("SELECT GET_LOCK(CONCAT('flow.',DATABASE()),10) AS acquired")
        require(c.fetchone()["acquired"] == 1, "迁移锁超时")
        c.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations(version VARCHAR(100) PRIMARY KEY) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"
        )
        for path in sorted(Path("migrations").glob("*.sql")):
            c.execute("SELECT version FROM schema_migrations WHERE version=%s", (path.name,))
            if c.fetchone():
                continue
            for sql in path.read_text().split(";"):
                if sql.strip():
                    c.execute(sql + " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin")
            c.execute("INSERT INTO schema_migrations VALUES(%s)", (path.name,))
            applied.append(path.name)
    return dict(applied=applied)


def doctor():
    result = {"python": sys.version.split()[0], "errors": []}

    def check(name, fn):
        try:
            result[name] = fn()
            require(result[name] is not False, "检查失败")
        except Exception as e:
            result["errors"].append(name + " " + safe_error(e))

    def version(cmd, expected):
        v = run(cmd)
        require(v.startswith(expected), v)
        return v

    def database():
        with connect() as db, db.cursor() as c:
            c.execute("SELECT VERSION()")
            v = c.fetchone()[0]
            require(v.startswith("8.4."), v)
            c.execute("SELECT version FROM schema_migrations")
            require(
                {x[0] for x in c} == {p.name for p in Path("migrations").glob("*.sql")}
                and list(Path("migrations").glob("*.sql")),
                "请迁移",
            )
            c.execute("INSERT INTO runs(change_id) VALUES(UUID())")
            db.rollback()
            return v

    for tool in ["git", "codex", "npm"]:
        check(tool, lambda: run([tool, "--version"]))
    check("node", lambda: version(["node", "--version"], "v22."))
    check("openspec", lambda: version(["node_modules/.bin/openspec", "--version"], "1.14.1"))
    from .superpowers import check_install

    check("superpowers", check_install)
    check("mysql", database)
    for name in [
        "delivery-flow",
        "prd",
        "route-gate",
        "spec-gate",
        "dev-gate",
        "openspec-explore",
        "openspec-propose",
    ]:
        check(name, lambda: bool(Path(".agents/skills", name, "SKILL.md").read_text()))

    def settings():
        from .model_router import review_model
        from .scope import registry

        cfg = config()
        check("repos", lambda: registry(cfg))
        for name, repo in cfg["repos"].items():
            if not repo.get("read_only"):
                check(
                    name + ".build", lambda: bool(repo["build"][0] and repo["artifact"] and repo["verify"][0])
                )
        repos = cfg["repos"]
        aliases = set(cfg["routing"].get("dev_override_allowlist", []))
        for repo in repos.values():
            nodes = repo.get("nodes", {})
            aliases.update(nodes.values())
            if not repo.get("read_only") and not {"dev.*", "spec.*"} <= nodes.keys():
                aliases.add(cfg["routing"]["default"])
                aliases.update(cfg["routing"].get("nodes", {}).values())
        for alias in sorted(aliases):
            check("models." + alias, lambda: bool(need(cfg["models"][alias])))
        for stage in ("route", "spec", "dev"):
            repo = next(iter(repos)) if len(repos) == 1 else None
            check("gate." + stage, lambda: bool(review_model(cfg, stage, repo)))
        for repo in repos:
            if repos[repo].get("read_only"):
                continue
            check(repo + ".gate.dev", lambda: bool(review_model(cfg, "dev", repo)))
        return True

    check("config", settings)
    return result
