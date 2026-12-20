"""CLI: python -m agent {run,schema,check-llm}"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    from agent.logging_setup import setup_logging

    setup_logging()
    p = argparse.ArgumentParser(prog="agent", description="US market outlook agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one cycle (ingest, analyze, publish JSON)")
    r.add_argument("--force", action="store_true", help="ignore the slot lock and materiality gate (not the cooldown)")
    r.add_argument("--retry-model", action="store_true",
                   help="lift the usage-limit/auth back-off once and call the model now (implies --force)")
    r.add_argument("--fake-llm", action="store_true", help="use the rule-based placeholder instead of Claude")
    r.add_argument("--data-dir", type=Path, help="output directory (default ./data or $DATA_DIR)")
    sub.add_parser("schema", help="print the outlook JSON schema")
    sub.add_parser("check-llm", help="make one tiny Claude call to verify auth (uses a little allowance)")
    args = p.parse_args(argv)

    if args.cmd == "schema":
        from agent.schema import json_schema
        print(json.dumps(json_schema(), indent=2))
        return 0

    from agent.config import Env, get_settings
    settings = get_settings()
    env = Env.from_environ(settings)

    if args.cmd == "check-llm":
        from agent.llm import LLMError, call_claude
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
                  "additionalProperties": False}
        try:
            res = call_claude("Return ok=true.", "Return JSON only.", schema, env, settings)
        except LLMError as exc:
            print(f"Claude check FAILED ({exc.kind}): {exc}")
            return 1
        print(f"Claude check OK: model={res.meta.get('model')} output={res.data}")
        return 0

    if args.data_dir:
        env = env.model_copy(update={"data_dir": args.data_dir})
    from agent.run import run
    try:
        rec = run(force=args.force, retry_model=args.retry_model, fake_llm=args.fake_llm, settings=settings, env=env)
    except Exception:
        return 1
    return 1 if rec.get("status") == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
