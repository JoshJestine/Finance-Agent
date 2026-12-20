"""CLI: python -m agent {run,schema,check-llm,explain,replay,eval,alerts}"""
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
    ex = sub.add_parser("explain", help="explain one logged model decision: inputs, attempts, review, result")
    ex.add_argument("ref", nargs="?", help="decision id or prefix, e.g. 2026-12-18T14 (default: latest)")
    rp = sub.add_parser("replay", help="re-derive a logged decision from its stored inputs and re-check it (no model call)")
    rp.add_argument("ref", nargs="?", help="decision id or prefix (default: latest)")
    rp.add_argument("--all", action="store_true", help="verify every logged decision")
    ev = sub.add_parser("eval", help="run the guardrail suite and decision metrics; optionally replay against the live model")
    ev.add_argument("--live", type=int, default=0, metavar="N",
                    help="also re-send the last N logged prompts to the current model (uses allowance)")
    ev.add_argument("--days", type=int, default=30)
    ev.add_argument("--strict", action="store_true", help="exit 1 unless every guardrail case passes")
    al = sub.add_parser("alerts", help="print active alerts (used by the workflow to open or close an issue)")
    al.add_argument("--format", choices=["json", "count", "title", "markdown"], default="json")
    for sp in (r, ex, rp, ev, sub.choices["alerts"]):
        if sp is not r:
            sp.add_argument("--data-dir", type=Path, help="data directory (default ./data or $DATA_DIR)")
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

    if getattr(args, "data_dir", None):
        env = env.model_copy(update={"data_dir": args.data_dir})
    from agent.store import Store
    store = Store(env.data_dir)

    if args.cmd in ("explain", "replay"):
        from agent import audit
        if args.cmd == "replay" and args.all:
            rows = [audit.verify(r, settings) for r in audit.load(store)]
            bad = [r for r in rows if r.get("prompt_reproduced") is False or r.get("still_valid") is False]
            print(json.dumps({"checked": len(rows), "problems": bad}, indent=2))
            return 1 if bad else 0
        rec = audit.find(store, args.ref)
        if not rec:
            print("No logged decision found" + (f" for {args.ref!r}" if args.ref else "") + f" in {env.data_dir}.")
            return 1
        if args.cmd == "explain":
            print(audit.explain(rec, settings))
            return 0
        res = audit.verify(rec, settings)
        print(json.dumps(res, indent=2))
        return 0 if res.get("prompt_reproduced") is not False and res.get("still_valid") is not False else 1

    if args.cmd == "eval":
        from datetime import datetime, timezone

        from agent import evals
        now = datetime.now(timezone.utc)
        g = evals.guardrail_suite(settings)
        print(f"Guardrail suite: {g['passed']}/{g['total']} passed")
        for c in g["cases"]:
            print(f"  {'PASS' if c['passed'] else 'FAIL'}  [{c['layer']}] {c['name']}  ->  {c['detail']}")
        m = evals.decision_metrics(store, now, settings, args.days)
        print(f"\nDecisions, last {args.days} days: {m['calls']} model calls, {m['published']} published")
        for k in ("first_draft_pass_rate", "sent_back_rate", "publish_rate", "avg_citation_repairs",
                  "avg_input_tokens", "avg_output_tokens", "avg_latency_s", "quarantined_headlines", "quality_warnings"):
            print(f"  {k}: {m[k]}")
        print(f"  sent back because: {m['sent_back_reasons']}  verdicts: {m['review_verdicts']}  errors: {m['errors']}")
        rg = m["regression"]
        print(f"  regression: {rg['still_valid']}/{rg['checked']} published outlooks still pass today's rules; "
              f"{rg['prompt_reproduced']}/{rg['checked']} prompts reproduced from stored inputs")
        if args.live:
            from agent.llm import LLMError
            try:
                lr = evals.live_replay(store, args.live, env, settings)
            except LLMError as exc:
                print(f"\nLive replay FAILED ({exc.kind}): {exc}")
                return 1
            print(f"\nLive replay of {lr['n']} decisions (prompt version {lr['prompt_version']}): "
                  f"direction agreement {lr['direction_agreement']}%, pass rate {lr['pass_rate']}%, "
                  f"mean |confidence change| {lr['mean_abs_confidence_delta']}")
            for row in lr["rows"]:
                print(f"  {row['id']}: {row['published']} -> {row['replayed']}  checks {'ok' if row['passes_checks'] else row['problems']}")
        return 1 if args.strict and g["passed"] < g["total"] else 0

    if args.cmd == "alerts":
        alerts = (store.read("health.json", {}) or {}).get("alerts") or []
        if args.format == "count":
            print(len(alerts))
        elif args.format == "title":
            print("Agent alert: " + (alerts[0]["title"] if alerts else "none"))
        elif args.format == "markdown":
            print("\n".join(f"- **{a['title']}**. {a['detail']}".rstrip(". ") + "." for a in alerts))
            print("\nOpened automatically by the agent workflow. It closes itself when the condition clears.")
        else:
            print(json.dumps(alerts))
        return 0

    from agent.run import run
    try:
        rec = run(force=args.force, retry_model=args.retry_model, fake_llm=args.fake_llm, settings=settings, env=env)
    except Exception:
        return 1
    return 1 if rec.get("status") == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
