"""Run with a disposable, migrated MySQL database. Uses isolated Git repositories."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from delivery_flow.core import atomic, dump, read, run

ROOT = Path(__file__).resolve().parents[1]
QUERY = """import json,sys
def select(status):
    return [1,2]

def main():
    print(json.dumps(select(sys.argv[1])))
"""
ENTRY = """import sys,subprocess
def accepts(status):
    return True

def main():
    path,status=sys.argv[1:]
    if not accepts(status):print(400)
    else:subprocess.run([sys.executable,path,status],check=True)
"""
CASES = {
    "T-01": "按 completed 筛选且空值保留全部，非法状态返回 400",
    "T-02": "接入层拒绝非法状态",
    "T-03": "补充 pending 状态及回归测试",
    "T-04": "接入层允许清空状态",
}


def init(path):
    path.mkdir(parents=True, exist_ok=True)
    for cmd in [
        ["init", "-b", "main"],
        ["config", "user.email", "demo@example.invalid"],
        ["config", "user.name", "Demo"],
    ]:
        run(["git", *cmd], path)


def setup(tmp):
    os.chdir(tmp)
    os.environ["CODEX_THREAD_ID"] = "demo-parent"
    init(Path("."))
    for key in [
        "FLOW_DB_HOST",
        "FLOW_DB_NAME",
        "FLOW_DB_PASSWORD",
        "FLOW_DB_PORT",
        "FLOW_DB_USER",
        "FLOW_DB_CA",
    ]:
        if key in os.environ:
            continue
        if key != "FLOW_DB_CA" and __name__ == "__main__":
            raise ValueError("缺少 " + key)
    for name in ["node_modules", ".agents", "schemas", "templates", "migrations", "tools"]:
        Path(name).symlink_to(ROOT / name)
    Path(".deps").mkdir()
    Path(".deps/superpowers").symlink_to(ROOT / ".deps/superpowers")
    Path("openspec/specs").mkdir(parents=True)
    os.environ["PATH"] = str(ROOT / "tests/fixtures") + os.pathsep + os.environ["PATH"]
    for line in (ROOT / ".env.example").read_text().splitlines():
        key = line.split("=")[0]
        if key.endswith("_MODEL"):
            os.environ[key] = key.lower()
    cfg = (ROOT / "workflow.example.toml").read_text().replace('path = "../', 'path = "repos/')
    cfg = cfg.replace('# route_effort = "low"', 'route_effort = "low"')
    cfg = cfg.replace('# spec_gate_effort = "high"', 'spec_gate_effort = "high"')
    cfg = cfg.replace('# dev_gate_effort = "high"', 'dev_gate_effort = "high"')
    cfg += '\n[model_efforts]\ncoding = "medium"\nquery = "medium"\nregression = "low"\nspecial = "high"\n'
    Path("workflow.toml").write_text(cfg)
    for k, source in [("query", QUERY), ("entry", ENTRY), ("audit", "# legacy event")]:
        p = Path("repos/order-" + k)
        init(p)
        (p / "src").mkdir()
        (p / "tests").mkdir()
        (p / "AGENTS.md").write_text("Use unittest.")
        (p / "src" / f"{k}.py").write_text(source)
        (p / "tests/test_load.py").write_text(
            f"import unittest\nfrom src import {k}\nclass Test(unittest.TestCase):\n def test_load(self):self.assertTrue({k})\n"
        )
        run(["git", "add", "."], p)
        run(["git", "commit", "-m", "baseline"], p)


def flow(*args, fail=False):
    proc = subprocess.run([sys.executable, str(ROOT / "tools/fixture_flow.py"), *map(str, args)], text=True, capture_output=True)
    if fail:
        assert proc.returncode, args
        return proc.stderr
    if proc.returncode:
        raise RuntimeError((args, proc.stderr))
    return json.loads(proc.stdout)


def prepare(k, route):
    f = Path("delivery") / k
    full = route == "FULL"
    ids = ["order-query", "order-entry", "order-audit"] if full else ["order-query"]
    (f / "explore.md").write_text("筛选、清空和非法值，参考 src/query.py。")
    atomic(
        f / "route-input.json",
        dict(
            goal="筛选",
            acceptance="三条回归",
            local=True,
            reversible=True,
            risks=[],
            unknowns=[],
            repos=ids,
            proposal=route == "LITE_PROPOSE",
            baseline_change=False,
            author_threads=["author"],
        ),
    )
    cases = [
        dict(
            case_id="TC-0" + str(i),
            req_id="R-0" + str(i),
            repo_id=ids[1] if full and i == 3 else ids[0],
            input=x,
            expected=y,
            method="auto",
            required=True,
        )
        for i, (x, y) in enumerate([("completed", "1"), ("empty", "1,2"), ("invalid", "400")], 1)
    ]
    atomic(f / "cases.json", cases)
    entries = []
    text = " ".join(c["req_id"] + " " + c["case_id"] for c in cases)
    req_rows = "\n".join(
        f"| {c['req_id']} | 需求 {i} | system | 当输入为 {c['input']} 时，系统应返回预期结果 {c['expected']}。 | P0 | {c['case_id']} |"
        for i, c in enumerate(cases, 1)
    )
    case_rows = "\n".join(
        f"| {c['case_id']} | {c['req_id']} | 请求筛选 | {c['input']} | {c['expected']} | {c['method']} |"
        for c in cases
    )
    (f / "prd.md").write_text(
        f"""# 【PRD】筛选需求

## 文档信息

| 项目 | 内容 |
| --- | --- |
| change_id | {k} |
| 路由 | {route} |
| 需求来源 | delivery/{k}/explore.md |
| 执行基线 | 见 delivery/{k}/baseline.json |
| 文档版本 | v0.1 |

## 一、需求背景与目标

### 1.1 现状与问题

筛选、清空和非法值处理缺少可验证行为。

### 1.2 目标与收益

提供一致的筛选与非法值处理结果。

### 1.3 本期范围与非目标

| 类型 | 内容 |
| --- | --- |
| 本期范围 | 筛选、清空和非法值处理 |
| 非目标 | 不新增其他查询能力 |

## 二、用户、角色与权限边界

| 角色 | 使用场景 | 可执行操作 | 权限与禁止边界 |
| --- | --- | --- | --- |
| 调用方 | 查询订单 | 传入状态条件 | 不得修改其他模块 |

## 三、业务规则与约束

| 规则编号 | 规则名称 | 适用场景 | 规则内容（可验证） | 异常/边界 |
| --- | --- | --- | --- | --- |
| BR-01 | 状态筛选 | 查询订单 | 按输入筛选并返回可观测结果 | 非法输入返回 400 |

## 四、需求清单（EARS）

| 需求 ID | 需求名称 | actor | EARS 需求描述 | 优先级 | 验收用例 |
| --- | --- | --- | --- | --- | --- |
{req_rows}

## 五、场景与验收

| 用例 ID | 需求 ID | 触发/前置 | 输入/操作 | 可观测预期 | 验证方式 |
| --- | --- | --- | --- | --- | --- |
{case_rows}

### 5.1 异常与失败处理

| 场景 | 触发条件 | 系统行为 | 关联用例 |
| --- | --- | --- | --- |
| 非法输入 | status 非法 | 返回 400 | TC-03 |

### 5.2 兼容性与边界

| 兼容对象 | 约束/兼容行为 | 验证用例 |
| --- | --- | --- |
| 空状态 | 保留全部结果 | TC-02 |

## 六、与技术需求的差异

| 差异项 | 技术需求 | PRD 决策 | 原因 |
| --- | --- | --- | --- |
| 无 | 同 explore.md | 保持一致 | 未扩大范围 |

## 七、待确认事项

| 编号 | 待确认内容 | 负责确认人 | 状态 |
| --- | --- | --- | --- |
| Q-01 | 无 | - | 已确认 |

## 八、仓库影响表
<!-- scope -->
"""
    )
    if full:
        (f / "contracts").mkdir()
        shutil.copyfile("templates/contract.yaml", f / "contracts/C-01.yaml")
        contract = yaml.safe_load((f / "contracts/C-01.yaml").read_text())
    for i, rid in enumerate(ids):
        e = dict(
            repo_id=rid,
            access="read_only" if i == 2 else "modify",
            req_ids=[c["req_id"] for c in cases],
            case_ids=[c["case_id"] for c in cases],
            responsibility="验收筛选",
            forbidden=["private"],
            contract_ids=["C-01"] if full and i != 2 else [],
            evidence=["src/" + rid[6:] + ".py"],
        )
        entries.append(e)
        if i == 2:
            continue
        tasks = []
        for j in [i + 1, i + 3] if full else [1]:
            tid = "T-0" + str(j)
            tasks.append(
                dict(
                    task_id=tid,
                    repo_id=rid,
                    paths=[f"src/{rid[6:]}.py", f"tests/test_task{j}.py"],
                    node_id="dev.test" if j == 3 else "dev.implement",
                    depends=["T-0" + str(j - 2)] if j > 2 else [],
                    req_ids=e["req_ids"],
                    case_ids=e["case_ids"],
                    contract_ids=e["contract_ids"],
                    verify=[["python3", "-m", "unittest", "discover", "-s", "tests"]],
                    expected=CASES[tid],
                    rollback="revert",
                )
            )
        if full:
            d = f / "repos" / rid
            d.mkdir(parents=True)
            (d / "constraints.md").write_text("AGENTS.md")
            (d / "design.md").write_text("AGENTS.md " + text + " C-01 " + dump(contract))
            (d / "plan.md").write_text(
                "# Order filter\n\n## Global Constraints\n保留已有用例，仅修改授权路径。\n"
                + "".join(
                    f"\n### Task {n}: {t['task_id']}\n{t['expected']}\n"
                    f"Files: {', '.join(t['paths'])}\n"
                    "先新增测试并观察断言失败，再最小实现并复验。\n"
                    "Run: python3 -m unittest discover -s tests\nExpected: OK\n"
                    for n, t in enumerate(tasks, 1)
                )
            )
            atomic(d / "tasks.md", tasks)
        else:
            atomic(f / "tasks.json", tasks)
    atomic(f / "repo-scope.json", entries)
    if route != "LITE_DIRECT":
        change = Path("delivery") / k / "openspec"
        change.mkdir(parents=True, exist_ok=True)
        (change / ".openspec.yaml").write_text("schema: spec-driven\ncreated: 2026-12-24\n")
        (change / "proposal.md").write_text("## Why\nFilter orders\n## What Changes\nAdd filter")
        (change / "design.md").write_text(text)
        s = change / "specs/filter"
        s.mkdir(parents=True)
        (s / "spec.md").write_text(
            "## ADDED Requirements\n\n### Requirement: Filter\nThe service SHALL support "
            + text
            + "\n\n#### Scenario: Query\n- **WHEN** filtered\n- **THEN** matching orders appear\n"
        )


def scenario(route):
    k = "demo-" + uuid.uuid4().hex[:10]
    print(k, route, flush=True)
    flow("begin", k)
    prepare(k, route)
    flow("run", k, "dev", fail=True)

    def status():
        return flow("status", k, "--json")

    def approve(s):
        current = status()
        n = current["revision"]
        token = (current.get("confirmation") or {}).get("token")
        flow("approve", k, s, n + 1, "--confirm-token", token, fail=True)
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(lambda _: flow("approve", k, s, n, "--confirm-token", token), range(2))
        assert a == b

    flow("check", k, "route")
    approve("route")
    if route == "FULL":
        for s in ["prd", "design"]:
            flow("check", k, s)
            approve(s)
    elif route == "LITE_PROPOSE":
        flow("check", k, "prd")
        approve("prd")
    if route != "LITE_DIRECT":
        flow("run", k, "dev", fail=True)
        flow("check", k, "spec")
        approve("spec")
    plan = flow("plan", k, "dev")
    assert not status()["jobs"]
    if route == "FULL":
        assert {t["task_id"]: t["alias"] for t in plan} == {
            "T-01": "query",
            "T-02": "coding",
            "T-03": "regression",
            "T-04": "coding",
        }
        flow("run", k, "dev", "--model-for", "T-02=missing", fail=True)
        flow("run", k, "dev", "--model-for", "T-02=query", "--model-for", "T-02=special", fail=True)
        assert not status()["jobs"]
        cmd = ["run", k, "dev", "--task", "T-02", "--model-for", "T-02=special", "--request-id", "first"]
        result = flow(*cmd)
        assert result == flow(*cmd)
        assert result["dispatches"][0]["source"] == "override"
        flow("run", k, "test", fail=True)
    flow("run", k, "dev")
    assert status()["stage"] == "test"
    flow("run", k, "test")
    flow("check", k, "release")
    approve("release")
    flow("run", k, "deploy")
    final = flow("archive", k)
    assert final["state"] == "DEMO_VERIFIED"
    assert not (Path(".flow") / k / "worktrees/order-audit").exists()
    assert not run(["git", "status", "--porcelain"], Path("repos/order-audit"))
    root = Path(".flow") / k
    for job in final["jobs"]:
        log = Path(job["log_ref"])
        requested = read(log / "model.json")
        event = json.loads((log / "events.jsonl").read_text().splitlines()[0])
        assert event["effort"] == requested["reasoning_effort"]
        assert event["effort"] in ("low", "medium", "high")
        result = read(log / "result.json")
        assert "FAILED" in result["red"] and "OK" in result["green"]
        if route == "LITE_DIRECT":
            assert not (log / "progress.md").exists()
            continue
        payload = read(log / "input.json")
        n = payload["task"]["plan_number"]
        assert f"### Task {n}: {job['work_item_id']}" in payload["task_brief"]
        assert f"Task {n}: complete" in (log / "progress.md").read_text()
        assert "OK" in (log / f"task-{n}-tests.log").read_text()
    if route != "LITE_DIRECT":
        for repo, sha in read(next((root / "dev").glob("*/candidate.json")))["commits"].items():
            package = next((root / "dev").glob(f"*/{repo}/review.diff"))
            assert ".." + sha in package.read_text()
            assert any(
                str(package) in read(file)["files"] for file in (root / "reviews").glob("*/input.json")
            )
    for log in (root / "reviews").glob("*/input.json"):
        stage = read(log)["meta"]["stage"]
        event = json.loads(log.with_name("events.jsonl").read_text().splitlines()[0])
        assert event["effort"] == ("low" if stage == "route" else "high")
    return k


if __name__ == "__main__":
    from delivery_flow.core import load_env

    load_env()
    root = ROOT / ".flow"
    root.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="demo-", dir=root))
    print(tmp, flush=True)
    setup(tmp)
    for name in sys.argv[1:] or ["LITE_DIRECT", "LITE_PROPOSE", "FULL"]:
        scenario(name)
