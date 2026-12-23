import argparse
import json
import sys


def main():
    p = argparse.ArgumentParser(prog="flow", allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True)
    for name in "doctor db begin status check approve reopen plan run archive".split():
        c = sub.add_parser(name, allow_abbrev=False)
        if name == "doctor":
            continue
        if name == "db":
            c.add_argument("operation", choices=["migrate"])
            continue
        c.add_argument("id")
        if name == "status":
            c.add_argument("--json", action="store_true")
        if name in ("check", "approve", "reopen", "plan", "run"):
            c.add_argument("stage")
        if name == "approve":
            c.add_argument("revision", type=int)
            c.add_argument("--confirm-token", default=None)
        if name == "reopen":
            c.add_argument("--reason", required=True)
        if name == "run":
            for key in ("repo", "task", "node", "request-id"):
                c.add_argument("--" + key)
            c.add_argument("--model-for", action="append", default=[])
    args = p.parse_args()
    from .core import Refused, load_env
    from .store import doctor, migrate

    load_env()
    try:
        if args.action == "doctor":
            result = doctor()
            print(json.dumps(result, ensure_ascii=False))
            return int(bool(result["errors"]))
        if args.action == "db":
            result = migrate()
        else:
            from .workflow import execute

            result = execute(args)
        print(json.dumps(result, ensure_ascii=False, default=str))
    except Exception as e:
        from .core import safe_error

        print(safe_error(e), file=sys.stderr)
        return 2 if isinstance(e, Refused) else 1
