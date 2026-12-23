import os

from .core import Refused, need, require


def policy(cfg, repos):
    r = cfg["routing"]
    p = dict(
        default=r["default"],
        nodes=r.get("nodes", {}),
        repos={k: cfg["repos"][k].get("nodes", {}) for k in repos},
        models={k: os.getenv(v) for k, v in cfg["models"].items()},
        allowed=r["dev_override_allowlist"],
    )
    if cfg.get("model_efforts"):
        p["model_efforts"] = cfg["model_efforts"]
    return p


def gate_alias(cfg, stage, repo):
    if repo:
        nodes = cfg["repos"][repo].get("nodes", {})
        return nodes.get(f"gate.{stage}", nodes.get("gate.*"))


def review_effort(cfg, stage, repo=None):
    alias = gate_alias(cfg, stage, repo)
    if alias:
        return model_effort(cfg, alias)
    return cfg.get(f"{stage}_effort" if stage == "route" else f"{stage}_gate_effort")


def model_effort(policy, alias):
    return policy.get("model_efforts", {}).get(alias)


def review_model(cfg, stage, repo=None):
    alias = gate_alias(cfg, stage, repo)
    if alias:
        return need(cfg["models"][alias])
    return need(cfg["route_model_env" if stage == "route" else stage + "_gate_model_env"])


def resolve(p, repo, node, override=None):
    require(node.startswith(("dev.", "spec.")), f"非法节点 {node}")
    repo_nodes = p.get("repos", {}).get(repo, {})
    family = node.split(".", 1)[0] + ".*"
    if override is not None:
        require(node.startswith("dev.") and override in p["allowed"], f"未授权 {override}")
        alias, source = override, "override"
    elif node in repo_nodes or family in repo_nodes:
        alias, source = repo_nodes.get(node, repo_nodes.get(family)), "repo_node"
    elif node in p["nodes"]:
        alias, source = p["nodes"][node], "node"
    else:
        alias, source = p["default"], "default"
    require(p["models"].get(alias), f"模型不可用 {alias}")
    return dict(
        alias=alias,
        source=source,
        requested_model=p["models"][alias],
        reasoning_effort=model_effort(p, alias),
    )


def preview(p, tasks):
    return [
        dict(
            task_id=k,
            repo_id=t["repo_id"],
            node_id=t["node_id"],
            depends=t["depends"],
            **resolve(p, t["repo_id"], t["node_id"]),
            allowed=[m for m in p["allowed"] if p["models"].get(m)],
        )
        for k, t in tasks.items()
    ]


def select(args, tasks, p, busy):
    chosen = {
        k: t
        for k, t in tasks.items()
        if (not args.repo or t["repo_id"] == args.repo)
        and (not args.task or k == args.task)
        and (not args.node or t["node_id"] == args.node)
    }
    if not chosen:
        raise Refused("任务、仓或节点不匹配")
    overrides = {}
    for value in args.model_for:
        k, sep, m = value.partition("=")
        if not sep or k not in chosen or k in overrides or k in busy:
            raise Refused(f"覆盖冲突、已启动或目标不明确 {k}")
        t = chosen[k]
        resolve(p, t["repo_id"], t["node_id"], m)
        overrides[k] = m
    return chosen, overrides
