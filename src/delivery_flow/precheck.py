"""Deterministic gate precheck.

Computes mechanically verifiable facts before the gate model runs. The packet is
advisory evidence for the reviewer; deterministic failures short-circuit in
gates.review and cannot be overturned by the model.
"""

from __future__ import annotations

import json
from graphlib import TopologicalSorter
from pathlib import Path

from . import git
from .core import relative
from .model_router import resolve
from .store import query

VERSION = "1"
PACKET_VERSION = "1"

CONTRACT_FIELDS = "provider consumers version request response errors null_behavior compatibility order".split()

INSTRUCTIONS = (
    "先阅读 precheck：status=fail 的检查已由编排器短路为 FAIL，不得改写为通过；"
    "status=pass 的可机械核验事实不得忽略或弱化，发现确凿反证时仍可判该检查 FAIL；"
    "status=pending 的检查必须读取 files 的 copy 快照独立裁决，不得猜测通过。"
    "若输入包含 prior_recheck，逐项核对之前失败项是否已修复；未修复必须在对应检查判 FAIL，"
    "并在 findings.recheck 中复述复验条件。"
    "逐项核对 checks，每项恰好出现一次；evidence_refs 只能引用 files 的原始键。"
    "原样返回 meta 各字段，只输出 schema 要求的 JSON。"
)


class Context:
    def __init__(self, w, stage, scope, checks, files):
        self.w = w
        self.d = w.data if isinstance(w.data, dict) else {}
        self.stage = stage
        self.scope = scope
        self.checks = list(checks)
        self.files = [Path(p) for p in files]
        self.keys = [str(p) for p in files]
        self.route = getattr(w, "route", None)
        self.cfg = getattr(w, "cfg", {}) or {}

    def res(self, check_id, status, summary, evidence=None, actual=None, recheck=None):
        item = {"id": check_id, "status": status, "summary": summary}
        refs = [str(e) for e in (evidence or []) if e]
        if refs:
            item["evidence_refs"] = refs
        if actual is not None:
            item["actual"] = actual
        if recheck:
            item["recheck"] = recheck
        return item

    def find(self, predicate):
        return [p for p in self.files if predicate(p)]

    def suffix(self, suffix):
        for p in self.files:
            if str(p).endswith(suffix):
                return str(p)
        return None


def _finish(ctx, check_id, errors, ok_summary, evidence=None, recheck="修复预检失败项后重新提交审查", actual=None):
    if errors:
        return ctx.res(
            check_id,
            "fail",
            "; ".join(str(e) for e in errors[:8]),
            evidence=evidence,
            actual={"errors": errors[:20]},
            recheck=recheck,
        )
    return ctx.res(check_id, "pass", ok_summary, evidence=evidence, actual=actual)


def _safe(ctx, check_id, fn):
    try:
        return fn(ctx)
    except Exception as exc:  # precheck failures stay pending, never pass
        return ctx.res(check_id, "pending", f"预检无法完成：{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# route


def _route_facts(ctx):
    path = ctx.w.folder / "route-input.json"
    if not path.is_file():
        existing = ctx.find(lambda p: p.name == "route-input.json" and p.is_file())
        if existing:
            path = existing[-1]
    if not path.is_file():
        return None, None, "缺少 route-input.json"
    try:
        facts = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, None, f"route-input.json 无法解析：{exc}"
    return path, facts, None


def _route_inputs(ctx):
    path, facts, err = _route_facts(ctx)
    if err:
        return ctx.res("inputs", "fail", err, recheck="补齐合法的 route-input.json 后重新检查")
    errors = []
    if not isinstance(facts, dict):
        errors.append("route-input.json 根节点必须为对象")
    else:
        for key in ("goal", "acceptance"):
            if not isinstance(facts.get(key), str) or not facts.get(key).strip():
                errors.append(f"{key} 必须为非空字符串")
        if not isinstance(facts.get("repos"), list) or not facts.get("repos"):
            errors.append("repos 必须为非空数组")
        if not isinstance(facts.get("risks"), list):
            errors.append("risks 必须为数组")
        if not isinstance(facts.get("unknowns"), list):
            errors.append("unknowns 必须为数组")
        for key in ("local", "reversible", "proposal", "baseline_change"):
            if not isinstance(facts.get(key), bool):
                errors.append(f"{key} 必须为布尔值")
    return _finish(
        ctx,
        "inputs",
        errors,
        "route-input.json 字段与类型完整",
        [str(path)],
        recheck="补齐探索输入后重新检查",
    )


def _route_registry(ctx):
    from . import scope as scope_module

    path, facts, err = _route_facts(ctx)
    if err:
        return ctx.res("registry", "pending", err)
    if not isinstance(facts, dict) or not isinstance(facts.get("repos"), list) or not facts.get("repos"):
        return ctx.res("registry", "pending", "路由输入缺少可核对的仓库列表")
    try:
        live = scope_module.registry(ctx.cfg, facts["repos"])
    except Exception as exc:
        return ctx.res(
            "registry",
            "fail",
            f"仓库登记失败：{exc}",
            [str(path)],
            recheck="修正仓库清单或注册表后重新检查",
        )
    scan = next((p for p in ctx.files if p.name == "scan.json"), None)
    if scan is None:
        return ctx.res("registry", "fail", "缺少登记扫描回执 scan.json", [str(path)], recheck="重新执行路由检查")
    try:
        scanned = json.loads(scan.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return ctx.res(
            "registry", "fail", f"scan.json 无法解析：{exc}", [str(scan)], recheck="重新执行路由检查"
        )
    if scanned != live:
        return ctx.res(
            "registry",
            "fail",
            "仓库根目录或基线扫描结果与当前登记不一致",
            [str(path), str(scan)],
            recheck="确认仓库与基线未变化后重新检查",
        )
    return ctx.res(
        "registry", "pass", f"{len(live)} 个受影响仓均已登记且基线与扫描一致", [str(path), str(scan)]
    )


def _route_policy(ctx):
    from .workflow import route as route_policy

    path, facts, err = _route_facts(ctx)
    if err or not isinstance(facts, dict):
        return ctx.res("route", "pending", err or "route-input.json 根节点非对象")
    try:
        route = route_policy(facts)
    except Exception as exc:
        return ctx.res(
            "route", "fail", f"路由策略计算失败：{exc}", [str(path)], recheck="修复 route-input.json 后重新检查"
        )
    if route == "BLOCKED":
        return ctx.res(
            "route",
            "fail",
            "存在未决事实，路由为 BLOCKED",
            [str(path)],
            actual={"route": "BLOCKED"},
            recheck="补全目标、验收、仓库并清空 unknowns 后重新检查",
        )
    return ctx.res(
        "route",
        "pass",
        f"确定性路由策略给出 {route}",
        [str(path)],
        actual={"route": route, "affected_repos": sorted(facts.get("repos") or [])},
    )


# ---------------------------------------------------------------------------
# spec


def _spec_context(ctx, check_id):
    d = ctx.d
    if not all(k in d for k in ("repos", "cases", "tasks")):
        return ctx.res(check_id, "pending", "缺少 repos/cases/tasks 上下文")
    if not isinstance(d.get("repos"), dict) or not isinstance(d.get("cases"), list) or not isinstance(d.get("tasks"), dict):
        return ctx.res(check_id, "pending", "repos/cases/tasks 上下文格式不符")
    return None


def _spec_traceability(ctx):
    blocked = _spec_context(ctx, "traceability")
    if blocked:
        return blocked
    d = ctx.d
    repos, cases, tasks = d["repos"], d["cases"], d["tasks"]
    errors = []
    case_map = {c["case_id"]: c for c in cases if isinstance(c, dict) and c.get("case_id")}
    for tid, t in tasks.items():
        if not isinstance(t, dict):
            errors.append(f"{tid} 任务格式错误")
            continue
        rid = t.get("repo_id")
        repo = repos.get(rid)
        if not isinstance(repo, dict):
            errors.append(f"{tid} 归属仓 {rid} 不在范围")
            continue
        for field in ("case_ids", "req_ids", "contract_ids"):
            extra = sorted(set(t.get(field) or []) - set(repo.get(field) or []))
            if extra:
                errors.append(f"{tid} {field} 超出仓库范围 {extra}")
        for cid in t.get("case_ids") or []:
            case = case_map.get(cid)
            if not case:
                errors.append(f"{tid} 引用未知用例 {cid}")
            elif case.get("req_id") not in (t.get("req_ids") or []):
                errors.append(f"{tid} 用例 {cid} 未声明其需求 {case.get('req_id')}")
    spec_files = [p for p in ctx.files if p.name == "spec.md" and "specs" in p.parts and p.is_file()]
    if ctx.route in ("FULL", "LITE_PROPOSE"):
        if not spec_files:
            specs_dir = ctx.w.change / "specs"
            if specs_dir.is_dir():
                spec_files = list(specs_dir.glob("*/spec.md"))
        if not spec_files:
            errors.append("缺少 openspec 差量规格 spec.md")
        else:
            text = "\n".join(p.read_text(encoding="utf-8") for p in spec_files if p.is_file())
            for c in cases:
                if not isinstance(c, dict):
                    continue
                for field in ("case_id", "req_id"):
                    value = c.get(field)
                    if value and value not in text:
                        errors.append(f"规格缺少 {field} {value}")
    if ctx.route == "FULL":
        prd_ref = (d.get("refs") or {}).get("prd")
        if not isinstance(prd_ref, dict):
            errors.append("缺少已冻结的 PRD 快照")
        else:
            copies = [
                Path(v["copy"])
                for k, v in (prd_ref.get("files") or {}).items()
                if k.endswith("prd.md") and isinstance(v, dict) and v.get("copy")
            ]
            copies = [p for p in copies if p.is_file()]
            if not copies:
                errors.append("PRD 快照缺少 prd.md")
            else:
                text = copies[0].read_text(encoding="utf-8")
                for c in cases:
                    if not isinstance(c, dict):
                        continue
                    for field in ("case_id", "req_id"):
                        value = c.get(field)
                        if value and value not in text:
                            errors.append(f"PRD 缺少 {field} {value}")
    evidence = [ctx.suffix("tasks.json") or ctx.suffix("tasks.md"), ctx.suffix("cases.json")]
    evidence += [str(p) for p in spec_files]
    return _finish(ctx, "traceability", errors, "需求、用例、任务与规格/PRD 锚点一致", evidence)


def _spec_case_coverage(ctx):
    blocked = _spec_context(ctx, "case_coverage")
    if blocked:
        return blocked
    d = ctx.d
    repos, cases, tasks = d["repos"], d["cases"], d["tasks"]
    errors = []
    for c in cases:
        if not isinstance(c, dict):
            continue
        cid, rid, req = c.get("case_id"), c.get("repo_id"), c.get("req_id")
        repo = repos.get(rid)
        if not isinstance(repo, dict):
            errors.append(f"用例 {cid} 归属仓未注册 {rid}")
            continue
        if cid not in (repo.get("case_ids") or []):
            errors.append(f"{rid} 未声明用例 {cid}")
        if req not in (repo.get("req_ids") or []):
            errors.append(f"{rid} 未声明需求 {req}")
        if c.get("required"):
            covered = any(
                isinstance(t, dict)
                and t.get("repo_id") == rid
                and cid in (t.get("case_ids") or [])
                and req in (t.get("req_ids") or [])
                for t in tasks.values()
            )
            if not covered:
                errors.append(f"必测用例 {cid} 未被 {rid} 任务覆盖")
    for tid, t in tasks.items():
        if isinstance(t, dict) and not (t.get("case_ids") or []):
            errors.append(f"{tid} 未绑定用例")
    evidence = [ctx.suffix("cases.json"), ctx.suffix("tasks.json") or ctx.suffix("tasks.md")]
    return _finish(ctx, "case_coverage", errors, "必测用例均有任务覆盖且归属正确", evidence)


def _spec_constraints(ctx):
    d = ctx.d
    if not all(k in d for k in ("repos", "tasks", "roots")):
        return ctx.res("constraints", "pending", "缺少 repos/tasks/roots 上下文")
    repos, tasks, roots = d["repos"], d["tasks"], d["roots"]
    if not isinstance(repos, dict) or not isinstance(tasks, dict) or not isinstance(roots, dict):
        return ctx.res("constraints", "pending", "repos/tasks/roots 上下文格式不符")
    errors = []
    for rid, r in repos.items():
        if not isinstance(r, dict):
            continue
        root = roots.get(rid)
        if not isinstance(root, dict):
            errors.append(f"{rid} 缺登记根")
            continue
        if r.get("access") not in ("modify", "read_only"):
            errors.append(f"{rid} access 非法 {r.get('access')}")
        if root.get("read_only") and r.get("access") != "read_only":
            errors.append(f"只读仓 {rid} 被声明为可写")
    for tid, t in tasks.items():
        if not isinstance(t, dict):
            continue
        rid = t.get("repo_id")
        r = repos.get(rid)
        if not isinstance(r, dict):
            continue
        if r.get("access") != "modify":
            errors.append(f"只读仓 {rid} 出现写任务 {tid}")
        for name in t.get("paths") or []:
            try:
                p = relative(name)
            except Exception as exc:
                errors.append(f"{tid} 路径非法 {name}: {exc}")
                continue
            for forbidden in r.get("forbidden") or []:
                try:
                    fp = relative(forbidden)
                except Exception:
                    fp = Path(str(forbidden))
                if p.is_relative_to(fp) or fp.is_relative_to(p):
                    errors.append(f"{tid} 路径 {name} 触及禁止范围 {forbidden}")
    for rid, r in repos.items():
        if not isinstance(r, dict):
            continue
        if r.get("access") == "modify":
            if not any(isinstance(t, dict) and t.get("repo_id") == rid for t in tasks.values()):
                errors.append(f"可写仓 {rid} 没有任务")
            if ctx.route == "FULL":
                design_ref = (d.get("refs") or {}).get("design")
                keys = list((design_ref or {}).get("files", {}).keys())
                for name in ("constraints.md", "design.md"):
                    if not any(k.endswith(f"repos/{rid}/{name}") for k in keys):
                        errors.append(f"{rid} 缺少已确认的 {name}")
        elif r.get("access") == "read_only":
            if (ctx.w.folder / "repos" / rid / "tasks.md").is_file():
                errors.append(f"只读仓 {rid} 存在写任务文件 tasks.md")
    evidence = [str(p) for p in ctx.files if p.name in ("repo-scope.json", "cases.json", "tasks.json")]
    return _finish(ctx, "constraints", errors, "只读边界、路径授权与仓库约束一致", evidence)


def _contract_errors(d, done=None):
    repos = d.get("repos") or {}
    contracts = d.get("contracts") or {}
    tasks = d.get("tasks") or {}
    errors = []
    if not isinstance(contracts, dict):
        return ["contracts 上下文格式错误"]
    for cid, c in contracts.items():
        if not isinstance(c, dict):
            errors.append(f"{cid} 契约格式错误")
            continue
        for key in CONTRACT_FIELDS:
            if not c.get(key):
                errors.append(f"{cid} 缺 {key}")
        consumers = c.get("consumers")
        if not isinstance(consumers, list):
            errors.append(f"{cid} consumers 必须为数组")
            consumers = []
        order = c.get("order")
        if not isinstance(order, list):
            errors.append(f"{cid} order 必须为数组")
            order = []
        provider = c.get("provider")
        parties = {provider, *consumers}
        owners = {
            rid for rid, r in repos.items() if isinstance(r, dict) and cid in (r.get("contract_ids") or [])
        }
        if len(parties) <= 1:
            errors.append(f"{cid} 至少需要提供方与消费方")
        if set(order) != parties:
            errors.append(f"{cid} order 集合与契约方不一致")
        if owners != parties:
            errors.append(f"{cid} 契约方 {sorted(parties, key=str)} 与范围声明 {sorted(owners)} 不一致")
        for rid in sorted(parties, key=str):
            r = repos.get(rid)
            if not isinstance(r, dict):
                errors.append(f"{cid} 契约方 {rid} 不在范围")
                continue
            if r.get("access") == "modify":
                matching = [
                    tid
                    for tid, t in tasks.items()
                    if isinstance(t, dict) and t.get("repo_id") == rid and cid in (t.get("contract_ids") or [])
                ]
                if not matching:
                    errors.append(f"{cid} 可写契约方 {rid} 无任务引用")
                elif done is not None and not any(tid in done for tid in matching):
                    errors.append(f"{cid} 契约方 {rid} 的任务未完成")
    for tid, t in tasks.items():
        if isinstance(t, dict):
            for cid in t.get("contract_ids") or []:
                if cid not in contracts:
                    errors.append(f"{tid} 引用未知契约 {cid}")
    return errors


def _spec_contracts(ctx):
    d = ctx.d
    if not all(k in d for k in ("contracts", "repos", "tasks")):
        return ctx.res("contracts", "pending", "缺少 contracts/repos/tasks 上下文")
    if not isinstance(d.get("contracts"), dict):
        return ctx.res("contracts", "pending", "contracts 上下文格式不符")
    errors = _contract_errors(d)
    evidence = [ctx.suffix(f"contracts/{cid}.yaml") for cid in d["contracts"]]
    return _finish(ctx, "contracts", errors, "契约字段、双方与任务引用一致", evidence)


def _spec_plan(ctx):
    d = ctx.d
    if not isinstance(d.get("tasks"), dict) or not isinstance(d.get("repos"), dict):
        return ctx.res("plan", "pending", "缺少 tasks/repos 上下文")
    tasks, repos = d["tasks"], d["repos"]
    if not tasks:
        return ctx.res("plan", "fail", "任务清单为空", recheck="补充可执行任务后重新审查")
    errors = []
    try:
        list(
            TopologicalSorter(
                {k: list(t.get("depends") or []) for k, t in tasks.items() if isinstance(t, dict)}
            ).static_order()
        )
    except Exception as exc:
        errors.append(f"任务依赖非法或成环：{exc}")
    for tid, t in tasks.items():
        if not isinstance(t, dict):
            errors.append(f"{tid} 任务格式错误")
            continue
        for field in ("verify", "expected", "rollback", "paths"):
            if not t.get(field):
                errors.append(f"{tid} 缺 {field}")
        if not str(t.get("node_id", "")).startswith("dev."):
            errors.append(f"{tid} node_id 非法 {t.get('node_id')}")
        for cmd in t.get("verify") or []:
            if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) and x for x in cmd):
                errors.append(f"{tid} verify 命令格式非法")
    if ctx.route == "FULL":
        for rid, r in repos.items():
            if not isinstance(r, dict) or r.get("access") != "modify":
                continue
            plan_key = ctx.suffix(f"repos/{rid}/plan.md")
            tasks_key = ctx.suffix(f"repos/{rid}/tasks.md")
            if not plan_key:
                errors.append(f"{rid} 缺 plan.md")
            else:
                try:
                    text = Path(plan_key).read_text(encoding="utf-8")
                except OSError as exc:
                    errors.append(f"{rid} plan.md 不可读：{exc}")
                    text = ""
                for tid, t in tasks.items():
                    if not isinstance(t, dict) or t.get("repo_id") != rid:
                        continue
                    n = t.get("plan_number")
                    if n is None:
                        errors.append(f"{tid} 缺 plan_number")
                    elif f"### Task {n}: {tid}" not in text:
                        errors.append(f"{rid} plan.md 缺 ### Task {n}: {tid}")
            if not tasks_key:
                errors.append(f"{rid} 缺 tasks.md")
    elif ctx.route == "LITE_PROPOSE":
        index = ctx.w.change / "tasks.md"
        if not index.is_file():
            errors.append("缺少 openspec 任务索引 tasks.md")
        else:
            text = index.read_text(encoding="utf-8")
            for tid in tasks:
                if tid not in text:
                    errors.append(f"tasks.md 缺任务 {tid}")
    evidence = [ctx.suffix("tasks.json") or ctx.suffix("tasks.md"), ctx.suffix("plan.md")]
    return _finish(ctx, "plan", errors, "任务字段、依赖图和计划文件完整", evidence)


def _spec_models(ctx):
    d = ctx.d
    if not isinstance(d.get("policy"), dict) or not isinstance(d.get("tasks"), dict):
        return ctx.res("models", "pending", "缺少 policy/tasks 上下文")
    p, tasks = d["policy"], d["tasks"]
    errors = []
    if not (p.get("models") or {}).get(p.get("default") or ""):
        errors.append("默认模型别名未配置")
    resolved = {}
    for tid, t in tasks.items():
        if not isinstance(t, dict):
            continue
        try:
            model = resolve(p, t["repo_id"], t["node_id"])
            resolved[tid] = model["alias"]
            if not model.get("requested_model"):
                errors.append(f"{tid} 模型 ID 为空")
        except Exception as exc:
            errors.append(f"{tid} 模型不可解析：{exc}")
    return _finish(
        ctx,
        "models",
        errors,
        f"全部 {len(resolved)} 个任务可解析授权模型",
        actual=resolved or None,
    )


def _spec_strict(ctx):
    path = ctx.w.root / str(ctx.w.rev) / "strict.json"
    if not path.is_file():
        existing = ctx.find(lambda p: p.name == "strict.json" and p.is_file())
        if existing:
            path = existing[-1]
        else:
            return ctx.res("strict", "pending", "缺少 strict.json 严格校验回执")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return ctx.res(
            "strict",
            "fail",
            f"strict.json 无法解析：{exc}",
            [str(path)],
            recheck="重新运行 openspec 严格校验",
        )
    items = data.get("items") if isinstance(data, dict) else None
    ok = (
        isinstance(items, list)
        and len(items) == 1
        and isinstance(items[0], dict)
        and items[0].get("id") == ctx.w.id
        and items[0].get("valid") is True
    )
    if not ok:
        return ctx.res(
            "strict",
            "fail",
            "严格校验回执未通过或与当前变更不匹配",
            [str(path)],
            actual=data if isinstance(data, dict) else None,
            recheck="修复 openspec 产物后重跑严格校验",
        )
    return ctx.res("strict", "pass", "OpenSpec 严格校验通过且目标为当前变更", [str(path)])


# ---------------------------------------------------------------------------
# dev (single repository)


def _repo_parts(ctx):
    repo = ctx.scope.split(":", 1)[1] if ":" in ctx.scope else ""
    d = ctx.d
    if not repo:
        return None, "scope 缺少仓库标识"
    if not all(k in d for k in ("repos", "roots", "tasks", "done", "heads")):
        return None, "缺少 repos/roots/tasks/done/heads 上下文"
    if not all(isinstance(d.get(k), dict) for k in ("repos", "roots", "tasks", "done", "heads")):
        return None, "repos/roots/tasks/done/heads 上下文格式不符"
    return repo, None


def _repo_head(ctx):
    repo, err = _repo_parts(ctx)
    if err:
        return ctx.res("head", "pending", err)
    d = ctx.d
    r = d["repos"].get(repo)
    if not isinstance(r, dict):
        return ctx.res("head", "fail", f"仓库 {repo} 不在本次范围", recheck="核对 repo-scope.json 仓库清单")
    if r.get("access") != "modify":
        return ctx.res("head", "fail", f"只读仓 {repo} 不应进入 Dev 审查", recheck="从可写范围移除或调整 repo-scope")
    root = d["roots"].get(repo)
    sha = d["heads"].get(repo)
    path = ctx.w.root / "worktrees" / repo
    errors = []
    if not isinstance(root, dict):
        errors.append("缺登记根")
    if not sha:
        errors.append("缺候选 HEAD")
    if not path.is_dir():
        errors.append("工作树缺失")
    evidence = [str(p) for p in ctx.find(lambda p: p.name == "tasks.json" and p.parent.name == repo)]
    if not errors:
        try:
            actual = git.head(path)
            if actual != sha:
                errors.append(f"工作树 HEAD {actual[:12]} 与记录 {sha[:12]} 不一致")
            git.clean(path)
        except Exception as exc:
            errors.append(f"工作树校验失败：{exc}")
        try:
            git.git(path, "merge-base", "--is-ancestor", root["base_commit"], sha)
        except Exception:
            errors.append("基线不是候选 HEAD 的祖先")
        for tid, t in d["tasks"].items():
            if not isinstance(t, dict) or t.get("repo_id") != repo:
                continue
            item = d["done"].get(tid)
            if not isinstance(item, dict):
                errors.append(f"{tid} 未完成")
                continue
            commit = item.get("commit")
            if not commit:
                errors.append(f"{tid} 缺提交")
                continue
            try:
                git.git(path, "merge-base", "--is-ancestor", commit, sha)
                subject = git.git(path, "log", "-1", "--format=%s", commit)
                if subject != f"{tid} {item.get('dispatch_id')}":
                    errors.append(f"{tid} 提交标题不符：{subject}")
            except Exception as exc:
                errors.append(f"{tid} 提交不可达：{exc}")
    return _finish(ctx, "head", errors, f"{repo} HEAD 与任务提交一致且工作树干净", evidence)


def _repo_tasks(ctx):
    repo, err = _repo_parts(ctx)
    if err:
        return ctx.res("tasks", "pending", err)
    d = ctx.d
    tasks = d["tasks"]
    done = d["done"]
    repo_tasks = {k: t for k, t in tasks.items() if isinstance(t, dict) and t.get("repo_id") == repo}
    errors = []
    if not repo_tasks:
        errors.append("可写仓没有任务")
    missing = sorted(set(repo_tasks) - set(done))
    if missing:
        errors.append("任务未完成：" + ",".join(missing))
    try:
        list(
            TopologicalSorter(
                {k: list(t.get("depends") or []) for k, t in tasks.items() if isinstance(t, dict)}
            ).static_order()
        )
    except Exception as exc:
        errors.append(f"任务依赖非法或成环：{exc}")
    evidence = []
    for tid, t in repo_tasks.items():
        item = done.get(tid)
        if not isinstance(item, dict):
            continue
        for key in ("commit", "dispatch_id", "logs"):
            if not item.get(key):
                errors.append(f"{tid} 完成记录缺 {key}")
        if not isinstance(item.get("inputs"), dict):
            errors.append(f"{tid} 完成记录缺 inputs")
        commit = item.get("commit")
        jid = item.get("dispatch_id")
        if commit and jid:
            try:
                rows = query(
                    "SELECT state,end_commit,requested_model,reported_model FROM jobs WHERE dispatch_id=%s",
                    jid,
                )
            except Exception as exc:
                return ctx.res("tasks", "pending", f"派发记录不可查：{exc}")
            if len(rows) != 1:
                errors.append(f"{tid} 缺派发记录")
            else:
                row = rows[0]
                if row.get("state") != "DONE":
                    errors.append(f"{tid} 派发状态为 {row.get('state')}")
                if row.get("end_commit") != commit:
                    errors.append(f"{tid} 派发记录提交与完成记录不一致")
                if row.get("reported_model") and row.get("reported_model") != row.get("requested_model"):
                    errors.append(f"{tid} 实际模型与请求模型不一致")
        deps = set(t.get("depends") or [])
        inputs = item.get("inputs") if isinstance(item.get("inputs"), dict) else {}
        if set(inputs) != deps:
            errors.append(f"{tid} 依赖输入与任务声明不一致")
        for dep, value in inputs.items():
            prev = done.get(dep)
            if not isinstance(prev, dict):
                errors.append(f"{tid} 依赖 {dep} 未完成")
                continue
            expected = prev.get("artifact", prev.get("commit"))
            same_repo = (tasks.get(dep) or {}).get("repo_id") == t.get("repo_id")
            if expected != value and not (same_repo and prev.get("commit") == value):
                errors.append(f"{tid} 依赖 {dep} 产物版本过期")
        logs = Path(str(item.get("logs"))) if item.get("logs") else None
        if logs is None:
            continue
        result = logs / "result.json"
        if result.is_file():
            evidence.append(str(result))
            try:
                data = json.loads(result.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                errors.append(f"{tid} 执行回执无法解析：{exc}")
            else:
                if not isinstance(data, dict) or data.get("task_id") != tid:
                    errors.append(f"{tid} 执行回执 task_id 不符")
                else:
                    red, green = data.get("red"), data.get("green")
                    if not (
                        isinstance(red, str)
                        and red.strip()
                        and isinstance(green, str)
                        and green.strip()
                        and red != green
                    ):
                        errors.append(f"{tid} RED/GREEN 证据缺失")
        else:
            errors.append(f"{tid} 缺执行回执 result.json")
        if ctx.route != "LITE_DIRECT":
            n = t.get("plan_number")
            if n is None:
                errors.append(f"{tid} 缺 plan_number")
            else:
                progress = logs / "progress.md"
                tests_log = logs / f"task-{n}-tests.log"
                if not (logs / "task-start.txt").is_file():
                    errors.append(f"{tid} 缺 task-start.txt")
                if not progress.is_file():
                    errors.append(f"{tid} 缺 progress.md")
                else:
                    lines = [
                        line
                        for line in progress.read_text(encoding="utf-8").splitlines()
                        if f"Task {n}: complete" in line
                    ]
                    if not lines:
                        errors.append(f"{tid} 台账未记录 Task {n}: complete")
                    elif not any("→ exit 0" in line for line in lines):
                        errors.append(f"{tid} 台账未记录 Task {n} exit 0")
                if not tests_log.is_file():
                    errors.append(f"{tid} 缺 task-{n}-tests.log")
    return _finish(ctx, "tasks", errors, f"{repo} 全部 {len(repo_tasks)} 个任务完成且回执齐备", evidence)


def _repo_diff(ctx):
    repo, err = _repo_parts(ctx)
    if err:
        return ctx.res("diff", "pending", err)
    d = ctx.d
    root = d["roots"].get(repo)
    sha = d["heads"].get(repo)
    if not isinstance(root, dict) or not root.get("base_commit"):
        return ctx.res("diff", "fail", "缺少登记基线", recheck="重新登记仓库基线")
    if not sha:
        return ctx.res("diff", "fail", "缺少候选 HEAD", recheck="重新完成开发任务")
    path = ctx.w.root / "worktrees" / repo
    base = root["base_commit"]
    if not path.is_dir():
        return ctx.res("diff", "fail", "工作树缺失", recheck="核对 worktree 后重跑")
    evidence = []
    try:
        changed = [
            line
            for line in git.git(path, "diff", "--no-renames", "--name-only", base, sha).splitlines()
            if line
        ]
    except Exception as exc:
        return ctx.res("diff", "fail", f"无法读取真实差异：{exc}", recheck="核对 Git 基线后重跑审查")
    errors = []
    if not changed:
        errors.append("base..HEAD 无实际改动")
    allowed = [
        Path(a)
        for t in (d["tasks"] or {}).values()
        if isinstance(t, dict) and t.get("repo_id") == repo
        for a in (t.get("paths") or [])
    ]
    forbidden = ((d["repos"].get(repo) or {}).get("forbidden") or [])
    for name in changed:
        try:
            p = relative(name)
        except Exception:
            errors.append(f"非法变更路径 {name}")
            continue
        if not any(p.is_relative_to(a) for a in allowed):
            errors.append(f"越界修改 {name}")
        for item in forbidden:
            try:
                fp = relative(item)
            except Exception:
                fp = Path(str(item))
            if p.is_relative_to(fp) or fp.is_relative_to(p):
                errors.append(f"修改禁止路径 {name}")
                break
    diff_name = "diff" if ctx.route == "LITE_DIRECT" else "review.diff"
    diff_files = [p for p in ctx.files if p.name == diff_name and p.is_file()]
    if not diff_files:
        errors.append(f"缺少差异证据 {diff_name}")
    else:
        evidence.extend(str(p) for p in diff_files)
        try:
            if diff_files[0].stat().st_size == 0:
                errors.append(f"差异证据 {diff_name} 为空")
        except OSError:
            pass
    return _finish(
        ctx,
        "diff",
        errors,
        f"base..HEAD 共 {len(changed)} 个文件均在授权路径内",
        evidence,
        recheck="只修改授权路径并重新提交审查",
    )


def _repo_tests(ctx):
    repo, err = _repo_parts(ctx)
    if err:
        return ctx.res("tests", "pending", err)
    d = ctx.d
    errors = []
    evidence = []
    cfg_verify = ((ctx.cfg.get("repos") or {}).get(repo) or {}).get("verify") or []
    if not cfg_verify:
        errors.append("仓库配置缺少 verify 命令")
    repo_logs = None
    for p in ctx.files:
        if p.name == "tasks.json" and p.parent.name == repo and len(p.parts) >= 4 and p.parts[-4] == "dev":
            repo_logs = p.parent
            break
    if repo_logs is None:
        for p in ctx.files:
            if p.name == "tasks.json" and p.parent.name == repo:
                repo_logs = p.parent
                break
    if repo_logs is None:
        errors.append("缺少审查验证日志目录")
    else:
        for i in range(len(cfg_verify)):
            log = repo_logs / f"{i}.log"
            if log.is_file():
                evidence.append(str(log))
            else:
                errors.append(f"缺整仓验证日志 {i}.log")
        repo_tasks = {
            k: t for k, t in d["tasks"].items() if isinstance(t, dict) and t.get("repo_id") == repo
        }
        for tid, t in repo_tasks.items():
            task_logs = repo_logs / tid
            cmds = t.get("verify") or []
            if not cmds:
                errors.append(f"{tid} 缺少 verify 命令")
                continue
            for i in range(len(cmds)):
                log = task_logs / f"{i}.log"
                if log.is_file():
                    evidence.append(str(log))
                else:
                    errors.append(f"缺任务验证日志 {tid}/{i}.log")
    for tid, t in d["tasks"].items():
        if not isinstance(t, dict) or t.get("repo_id") != repo:
            continue
        item = d["done"].get(tid)
        if not isinstance(item, dict):
            errors.append(f"{tid} 未完成，缺验证日志")
            continue
        logs = Path(str(item.get("logs"))) if item.get("logs") else None
        if logs is None:
            errors.append(f"{tid} 缺派发日志路径")
            continue
        for i in range(len(t.get("verify") or [])):
            log = logs / "green" / f"{i}.log"
            if log.is_file():
                evidence.append(str(log))
            else:
                errors.append(f"{tid} 缺 GREEN 验证日志 green/{i}.log")
        for i in range(len(cfg_verify)):
            log = logs / "baseline" / f"{i}.log"
            if log.is_file():
                evidence.append(str(log))
            else:
                errors.append(f"{tid} 缺基线验证日志 baseline/{i}.log")
    return _finish(
        ctx,
        "tests",
        errors,
        f"{repo} 整仓、任务与 worker 验证日志完整",
        evidence,
        recheck="重跑未通过的验证并保留日志后重新审查",
    )


def _repo_regression(ctx):
    repo, err = _repo_parts(ctx)
    if err:
        return ctx.res("regression", "pending", err)
    d = ctx.d
    cfg_verify = ((ctx.cfg.get("repos") or {}).get(repo) or {}).get("verify") or []
    errors = []
    evidence = []
    for tid, t in d["tasks"].items():
        if not isinstance(t, dict) or t.get("repo_id") != repo:
            continue
        item = d["done"].get(tid)
        if not isinstance(item, dict):
            errors.append(f"{tid} 未完成")
            continue
        logs = Path(str(item.get("logs"))) if item.get("logs") else None
        if logs is None:
            errors.append(f"{tid} 缺派发日志路径")
            continue
        for i in range(len(cfg_verify)):
            log = logs / "baseline" / f"{i}.log"
            if log.is_file():
                evidence.append(str(log))
            else:
                errors.append(f"{tid} 缺基线验证日志 baseline/{i}.log")
    if errors:
        return _finish(ctx, "regression", errors, "基线验证日志完整", evidence, recheck="在基线重新执行验证并保留日志")
    return ctx.res(
        "regression",
        "pending",
        "基线验证日志完整；是否遗漏错误分支、破坏兼容性或引入回归需结合差异与测试独立判断",
        evidence=evidence,
    )


# ---------------------------------------------------------------------------
# dev (cross repository)


def _cross_context(ctx, check_id):
    d = ctx.d
    if not all(k in d for k in ("repos", "tasks", "done")):
        return ctx.res(check_id, "pending", "缺少 repos/tasks/done 上下文")
    if not all(isinstance(d.get(k), dict) for k in ("repos", "tasks", "done")):
        return ctx.res(check_id, "pending", "repos/tasks/done 上下文格式不符")
    return None


def _cross_contracts(ctx):
    blocked = _cross_context(ctx, "contracts")
    if blocked:
        return blocked
    d = ctx.d
    errors = _contract_errors(d, done=d["done"])
    evidence = [ctx.suffix(f"contracts/{cid}.yaml") for cid in (d.get("contracts") or {})]
    return _finish(ctx, "contracts", errors, "跨仓契约双方、字段与任务引用一致", evidence)


def _cross_dependencies(ctx):
    blocked = _cross_context(ctx, "dependencies")
    if blocked:
        return blocked
    d = ctx.d
    tasks, done = d["tasks"], d["done"]
    errors = []
    if set(done) != set(tasks):
        missing = sorted(set(tasks) - set(done))
        extra = sorted(set(done) - set(tasks))
        if missing:
            errors.append("任务未完成：" + ",".join(missing))
        if extra:
            errors.append("完成记录含未知任务：" + ",".join(extra))
    try:
        list(
            TopologicalSorter(
                {k: list(t.get("depends") or []) for k, t in tasks.items() if isinstance(t, dict)}
            ).static_order()
        )
    except Exception as exc:
        errors.append(f"任务依赖非法或成环：{exc}")
    for tid, t in tasks.items():
        if not isinstance(t, dict):
            continue
        item = done.get(tid)
        if not isinstance(item, dict):
            continue
        deps = set(t.get("depends") or [])
        inputs = item.get("inputs") if isinstance(item.get("inputs"), dict) else {}
        if set(inputs) != deps:
            errors.append(f"{tid} 依赖输入与任务声明不一致")
        for dep, value in inputs.items():
            prev = done.get(dep)
            if not isinstance(prev, dict):
                errors.append(f"{tid} 依赖 {dep} 未完成")
                continue
            expected = prev.get("artifact", prev.get("commit"))
            same_repo = (tasks.get(dep) or {}).get("repo_id") == t.get("repo_id")
            if expected != value and not (same_repo and prev.get("commit") == value):
                errors.append(f"{tid} 依赖 {dep} 产物版本与当前不一致")
    evidence = [str(p) for p in ctx.files if p.name == "tasks.json"]
    return _finish(ctx, "dependencies", errors, "跨仓任务依赖、完成记录与产物版本一致", evidence)


def _cross_release_order(ctx):
    blocked = _cross_context(ctx, "release_order")
    if blocked:
        return blocked
    d = ctx.d
    repos = d["repos"]
    contracts = d.get("contracts") or {}
    errors = []
    graph = {rid: set() for rid in repos}
    for cid, c in contracts.items():
        if not isinstance(c, dict):
            errors.append(f"{cid} 契约格式错误")
            continue
        provider = c.get("provider")
        consumers = c.get("consumers") if isinstance(c.get("consumers"), list) else []
        order = c.get("order") if isinstance(c.get("order"), list) else []
        parties = {provider, *consumers}
        if set(order) != parties:
            errors.append(f"{cid} order 集合与契约方不一致")
        if len(order) != len(set(order)):
            errors.append(f"{cid} order 存在重复仓")
        if provider in order:
            idx = order.index(provider)
            for consumer in consumers:
                if consumer in order and order.index(consumer) < idx:
                    errors.append(f"{cid} 消费方 {consumer} 排在提供方 {provider} 之前")
        for rid in parties:
            if rid not in repos:
                errors.append(f"{cid} 契约方 {rid} 不在范围")
        for before, after in zip(order, order[1:]):
            if before in graph and after in graph:
                graph[after].add(before)
    try:
        list(TopologicalSorter(graph).static_order())
    except Exception as exc:
        errors.append(f"多契约合并发布顺序成环：{exc}")
    evidence = [ctx.suffix(f"contracts/{cid}.yaml") for cid in contracts]
    return _finish(ctx, "release_order", errors, "契约顺序包含双方、提供方在前且多契约无环", evidence)


def _cross_compatibility(ctx):
    blocked = _cross_context(ctx, "compatibility")
    if blocked:
        return blocked
    d = ctx.d
    repos = d["repos"]
    roots = d.get("roots") or {}
    errors = []
    read_only = [
        rid for rid, r in repos.items() if isinstance(r, dict) and r.get("access") == "read_only"
    ]
    for rid in read_only:
        r = repos[rid]
        if not isinstance(roots.get(rid), dict):
            errors.append(f"只读仓 {rid} 缺登记根")
        expected = len(r.get("evidence") or [])
        snapshots = [p for p in ctx.files if rid in p.parts and "dev" in p.parts]
        if len(snapshots) < expected:
            errors.append(f"只读仓 {rid} 缺少实际代码快照（需 {expected}，实得 {len(snapshots)}）")
    if errors:
        return _finish(
            ctx, "compatibility", errors, "只读仓快照完整", recheck="补齐只读仓基线快照后重新审查"
        )
    return ctx.res(
        "compatibility",
        "pending",
        "只读仓快照完整；字段、默认值、错误码、版本与发布顺序的契约兼容性需结合差异语义判断",
    )


_CHECKERS = {
    ("route", "change"): {"inputs": _route_inputs, "registry": _route_registry, "route": _route_policy},
    ("spec", "change"): {
        "traceability": _spec_traceability,
        "case_coverage": _spec_case_coverage,
        "constraints": _spec_constraints,
        "contracts": _spec_contracts,
        "plan": _spec_plan,
        "models": _spec_models,
        "strict": _spec_strict,
    },
    ("dev", "repo"): {
        "head": _repo_head,
        "tasks": _repo_tasks,
        "diff": _repo_diff,
        "tests": _repo_tests,
        "regression": _repo_regression,
    },
    ("dev", "cross"): {
        "contracts": _cross_contracts,
        "dependencies": _cross_dependencies,
        "release_order": _cross_release_order,
        "compatibility": _cross_compatibility,
    },
}


def build(w, stage, scope, checks, files):
    ctx = Context(w, stage, scope, checks, files)
    if stage == "route":
        key = ("route", "change")
    elif stage == "dev":
        key = ("dev", "repo" if scope.startswith("repo:") else "cross")
    else:
        key = (stage, scope)
    table = _CHECKERS.get(key, {})
    results = []
    for check_id in checks:
        fn = table.get(check_id)
        if fn is None:
            results.append(ctx.res(check_id, "pending", f"未知检查项 {check_id}"))
            continue
        results.append(_safe(ctx, check_id, fn))
    statuses = {item["status"] for item in results}
    overall = "fail" if "fail" in statuses else "pending" if "pending" in statuses else "pass"
    return {
        "packet_version": PACKET_VERSION,
        "precheck_version": VERSION,
        "stage": stage,
        "scope": scope,
        "checks": results,
        "overall": overall,
    }


def enforce(report, packet):
    """Reject a model report that overturns a deterministic failure or route."""
    if not isinstance(packet, dict) or not isinstance(report, dict):
        return
    checks = packet.get("checks") or []
    fail_ids = {c.get("id") for c in checks if isinstance(c, dict) and c.get("status") == "fail"}
    if fail_ids:
        if report.get("verdict") == "PASS" or report.get("route") not in (None, "BLOCKED"):
            raise ValueError(f"模型试图推翻确定性失败：{sorted(fail_ids)}")
        for check in report.get("checks") or []:
            if isinstance(check, dict) and check.get("id") in fail_ids and check.get("status") != "FAIL":
                raise ValueError(f"模型未维持确定性失败检查 {check.get('id')}")
    if packet.get("stage") == "route":
        expected = None
        for check in checks:
            if isinstance(check, dict) and check.get("id") == "route" and isinstance(check.get("actual"), dict):
                expected = check["actual"].get("route")
        if expected and report.get("route") != expected:
            raise ValueError(f"路由结论与确定性预检不一致：期望 {expected}，实际 {report.get('route')}")
