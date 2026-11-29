"""``step-rl`` — one entry point for deploying, operating and verifying Step-RL.

    step-rl doctor [--live] [--json]      deployment readiness of this machine
    step-rl studio [--host --port]        launch Step-RL Studio (web console)
    step-rl run "<instruction>"           run one task on the real local shop
    step-rl eval [--suite smoke|unified]  regression suite with verifier verdicts
    step-rl txn-eval [--trials N]         verified-transaction experiment (ServiceDesk)
    step-rl helpdesk-eval [--runs F]      the same layer on unmodified django-helpdesk (AR037/AR038)
    step-rl txn record --url U --read M:F record one run, draft its contract (AR038)
    step-rl txn takeover handoff.json     take over a stopped transaction in a browser
    step-rl txn audit FILE                verify and list a transaction audit log
    step-rl scenarios                     list curated Studio scenarios
    step-rl privacy-scan                  repository privacy gate
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import __version__

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
EXTRA_OF = {"playwright": "browser", "fastapi": "studio", "uvicorn": "studio", "pydantic": "studio",
            "starlette": "studio", "torch": "train", "transformers": "train", "yaml": "train"}


def missing_extra(exc: ModuleNotFoundError) -> str:
    """The pip extra that provides the missing module, or ``""``."""

    return EXTRA_OF.get((exc.name or "").split(".")[0], "")


def _utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass


def cmd_doctor(args: argparse.Namespace) -> int:
    from .ops.doctor import exit_code, render, run_checks

    results = run_checks(live=args.live, privacy=not args.no_privacy, train=args.train)
    print(render(results, as_json=args.json))
    return exit_code(results, strict=args.strict)


def cmd_studio(args: argparse.Namespace) -> int:
    if args.host not in LOOPBACK and not os.environ.get("CONSOLE_TOKEN"):
        print("refusing to bind a non-loopback host without CONSOLE_TOKEN (set it, or use --host 127.0.0.1)",
              file=sys.stderr)
        return 2
    import uvicorn

    print(f"Step-RL Studio v{__version__} → http://{args.host}:{args.port}")
    uvicorn.run("step_rl.console.app:app", host=args.host, port=args.port, log_level=args.log_level)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from .ops.suites import Case, run_case, summarize, write_report

    case = Case(
        id="cli-run",
        instruction=args.instruction,
        expect={},
        layout=args.layout,
        perturb_ids=args.churn,
    )
    if args.scenario:
        from .ops.suites import smoke_cases

        match = [c for c in smoke_cases() if c.id == args.scenario]
        if not match:
            print(f"unknown scenario: {args.scenario}", file=sys.stderr)
            return 2
        case = match[0]
    if not case.expect:
        case = _run_unverified(case, args)
        return 0 if case else 1
    t0 = time.perf_counter()
    print(f"task: {case.instruction}\nexpect (server state): {case.expect}"
          f"{' · promo ' + case.expect_promo if case.expect_promo else ''} · layout {case.layout}\n")
    row = asyncio.run(run_case(case, headless=not args.headed, trace=True))
    summary = summarize([row], time.perf_counter() - t0)
    out = write_report("run", [row], summary)
    for i, step in enumerate(row.get("trace", []), 1):
        params = json.dumps(step["params"], ensure_ascii=False)
        print(f"  {i:>2} {'✓' if step['ok'] else '✗'} {step['source']:<6} {step['action']:<6} {params[:64]}")
    if "satisfied" in row:
        print(f"\nverifier Φ: {len(row['satisfied'])} satisfied · missing {row.get('missing') or 'none'}")
        print(f"server order: total={row.get('order_total')} paid={row.get('order_paid')}"
              f" promo={row.get('promo') or '—'} cart={row.get('cart')}\n")
    _print_row(row)
    print(f"\nevidence → {out.relative_to(Path.cwd()) if out.is_relative_to(Path.cwd()) else out}")
    return 0 if row.get("success") else 1


def _run_unverified(case, args) -> bool:
    """Free-form instruction: no pre-declared target, report the runtime verdict."""
    from .edge.browser import BrowserEnv
    from .edge.runtime import run_task
    from .edge.site import LocalShopServer
    from .edge.tasks import TaskSpec

    async def go() -> dict:
        server = LocalShopServer(layout=case.layout).start()
        channel = os.environ.get("STEP_RL_BROWSER_CHANNEL", "msedge")
        env = BrowserEnv(server, channel=None if channel == "chromium" else channel,
                         headless=not args.headed, semantic=True, perturb_ids=case.perturb_ids)
        try:
            await env.start()
            await env.reset(TaskSpec("cli", 3, case.instruction, "", {}))
            result = await run_task(env, case.instruction, None, None)
            state = await env.get_state()
            return {"result": result, "state": state}
        finally:
            await env.close()
            server.stop()

    out = asyncio.run(go())
    result, state = out["result"], out["state"]
    steps = result.get("steps", [])
    print(f"plan: {result.get('spec')}")
    for i, step in enumerate(steps, 1):
        action = getattr(step, "action", {}) or {}
        mark = "✓" if getattr(step, "exec_ok", False) else "✗"
        print(f"  {i:>2} {mark} {action.get('action', '?'):<8} {json.dumps(action.get('params', {}), ensure_ascii=False)[:70]}")
    order = state.get("order") or {}
    print(f"\nruntime verdict: {'SUCCESS' if result.get('success') else 'FAILED'}"
          f" · order={order.get('id', '—')} total={order.get('total', '—')} paid={order.get('paid', '—')}")
    if result.get("fallback_required"):
        print("not covered by compiled skills → needs LLM fallback (configure a model, see README)")
    return bool(result.get("success"))


def _print_row(row: dict) -> None:
    mark = "PASS" if row.get("success") else "FAIL"
    detail = row.get("error") or ("missing: " + ", ".join(row.get("missing", [])) if row.get("missing") else "")
    print(f"{mark}  {row['id']:<24} {row.get('skill_steps', 0):>3} skill · {row.get('policy_steps', 0)} LLM · "
          f"{row['seconds']:>6.2f}s  {row['instruction'][:34]}  {detail}")


def cmd_eval(args: argparse.Namespace) -> int:
    from .ops.suites import SUITES, run_suite, summarize, write_report

    cases = SUITES[args.suite]()
    if args.limit:
        cases = cases[: args.limit]
    print(f"step-rl eval · suite={args.suite} · {len(cases)} cases · concurrency={args.concurrency}\n")
    t0 = time.perf_counter()
    rows = asyncio.run(run_suite(cases, concurrency=args.concurrency, headless=not args.headed, on_result=_print_row))
    summary = summarize(rows, time.perf_counter() - t0)
    out = write_report(args.suite, rows, summary, Path(args.out) if args.out else None)
    print(f"\n{summary['passed']}/{summary['cases']} passed · {summary['llm_steps']} LLM steps · "
          f"{summary['skill_steps']} skill steps · wall {summary['wall_seconds']}s")
    print(f"report → {out}")
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["passed"] == summary["cases"] else 1


def cmd_txn_eval(args: argparse.Namespace) -> int:
    from .refsys.desk_experiment import CONDITIONS, FAULT_KINDS, run_experiment, summarize, write_report
    from .txn import AuditLog

    faults = args.faults.split(",") if args.faults else list(FAULT_KINDS)
    conditions = list(args.conditions) if args.conditions else list(CONDITIONS)
    unknown = [f for f in faults if f not in FAULT_KINDS] + [c for c in conditions if c not in CONDITIONS]
    if unknown:
        print(f"unknown fault/condition: {unknown}", file=sys.stderr)
        return 2
    out_dir = Path(args.out)
    audit_path = out_dir / "AR036_audit.jsonl"
    audit_path.unlink(missing_ok=True)
    total = args.trials * len(faults) * len(conditions)
    print(f"step-rl txn-eval · {len(conditions)} conditions × {len(faults)} faults × n={args.trials}"
          f" = {total} real-browser trials · workers={args.workers}")

    def progress(done: int, total: int) -> None:
        if done % 50 == 0 or done == total:
            print(f"  {done}/{total}", flush=True)

    t0 = time.perf_counter()
    trials = asyncio.run(run_experiment(
        args.trials, faults=faults, conditions=conditions, workers=args.workers,
        channel=None if args.channel == "chromium" else args.channel, headless=not args.headed,
        audit_path=audit_path, progress=progress,
    ))
    seconds = time.perf_counter() - t0
    audit = AuditLog(audit_path)
    ok, _broken = audit.verify_chain()
    meta = {
        "command": f"step-rl txn-eval --trials {args.trials} --workers {args.workers}",
        "trials": args.trials, "workers": args.workers, "seconds": seconds,
        "faults": faults, "conditions": conditions,
        "audit": {"entries": len(audit.entries()), "ok": ok},
    }
    paths = write_report(trials, out_dir, meta=meta)
    summary = summarize(trials)
    print()
    for cond, block in summary["conditions"].items():
        faulty = block["faulty"]
        print(f"  {cond} {CONDITIONS[cond]:<10} goal {faulty['goal_met']['rate']:>5.0%} · "
              f"false-success {faulty['false_success']['rate']:>5.0%} · "
              f"silent-corruption {faulty['silent_corruption']['rate']:>5.0%} · "
              f"residual-corruption {faulty['residual_corruption']['rate']:>5.0%} · escalated {faulty['escalated']}")
    print(f"\naudit chain: {len(audit.entries())} entries · {'intact' if ok else 'BROKEN'}")
    print(f"report → {paths['markdown']}\njson   → {paths['json']}")
    return 0 if ok else 1


def cmd_txn_record(args: argparse.Namespace) -> int:
    from urllib.parse import urlsplit

    from .ops.txn_tools import load_callable, record, save_recording, url_reader

    if bool(args.read) == bool(args.snapshot_url):
        print("give exactly one read channel: --read module:factory or --snapshot-url URL", file=sys.stderr)
        return 2
    parts = urlsplit(args.url)
    origin = args.origin or f"{parts.scheme}://{parts.netloc}"
    reader = url_reader(args.snapshot_url) if args.snapshot_url else load_callable(args.read)(origin)
    drive = load_callable(args.drive) if args.drive else None
    result = asyncio.run(record(args.url, reader, origin=origin, drive=drive, intent=args.intent,
                                storage_state=args.storage_state or None,
                                headless=True if args.headless else None))
    paths = save_recording(result, Path(args.out))
    draft = result["draft"]
    print(f"recorded {len(result['requests'])} write request(s)")
    for name, ok in draft.checks.items():
        print(f"  {'✓' if ok else '✗'} {name}")
    if draft.notes:
        print("review:")
        for note in draft.notes:
            print(f"  - {note}")
    print(f"\ncontract draft → {paths['contract']}\nrecording      → {paths['recording']}")
    return 0 if draft.ok else 1


def cmd_txn_takeover(args: argparse.Namespace) -> int:
    from .ops.txn_tools import takeover

    bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
    bundle = bundle.get("handoff", bundle)
    print(f"{bundle.get('headline', '')}\nopening the scene in a visible browser; close it when you are done")
    target = asyncio.run(takeover(bundle, url=args.url))
    print(f"handed over at {target}")
    return 0


def cmd_txn_audit(args: argparse.Namespace) -> int:
    from .txn import AuditLog

    log = AuditLog(Path(args.file))
    entries = log.entries()
    ok, broken = log.verify_chain()
    for entry in entries[-args.last:] if args.last else entries:
        body = entry["body"]
        handoff = (body.get("handoff") or {}).get("headline", "")
        print(f"{entry['hash']}  {body.get('outcome', '?'):<11} {body.get('intent', '')[:60]}"
              + (f"\n{'':18}↳ {handoff}" if handoff else ""))
    print(f"\n{len(entries)} entries · chain {'intact' if ok else f'BROKEN at entry {broken}'}")
    return 0 if ok else 1


def cmd_scenarios(args: argparse.Namespace) -> int:
    from .console.scenarios import list_scenarios

    for s in list_scenarios():
        print(f"{s['id']:<18} {s['title']:<14} [{s['evidence']}]  {s['instruction']}")
    return 0


def cmd_privacy(args: argparse.Namespace) -> int:
    from .ops.privacy import load_terms, scan
    from .paths import is_repository, source_root

    checkout = source_root()
    root = Path(args.root or (checkout if is_repository(checkout) else Path.cwd())).resolve()
    findings = scan(root)
    if args.json:
        print(json.dumps([f.to_dict() for f in findings], ensure_ascii=False, indent=2))
    else:
        for f in findings:
            print(f"{f.path}:{f.line}  [{f.kind}]  {f.excerpt}")
        terms = len(load_terms(root))
        print(f"\nprivacy scan: {'CLEAN' if not findings else f'{len(findings)} finding(s)'}"
              f" · generic detectors + {terms} local term(s)")
    return 0 if not findings else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="step-rl", description="Step-RL — verifier-driven edge web agent")
    p.add_argument("--version", action="version", version=f"step-rl {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="check deployment readiness of this machine")
    d.add_argument("--live", action="store_true", help="also launch a real browser against the local shop")
    d.add_argument("--json", action="store_true")
    d.add_argument("--strict", action="store_true", help="exit 2 on warnings")
    d.add_argument("--no-privacy", action="store_true", help="skip the repository privacy gate")
    d.add_argument("--train", action="store_true", help="also check the optional training stack and GPU")
    d.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("studio", help="launch Step-RL Studio")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--log-level", default="warning")
    s.set_defaults(fn=cmd_studio)

    r = sub.add_parser("run", help="run one task on the real local shop")
    r.add_argument("instruction", nargs="?", default="")
    r.add_argument("--scenario", help="curated scenario id (see `step-rl scenarios`)")
    r.add_argument("--layout", default="v1", choices=["v1", "v2", "v3"])
    r.add_argument("--churn", action="store_true", help="randomise element ids every observation")
    r.add_argument("--headed", action="store_true", help="show the browser window")
    r.set_defaults(fn=cmd_run)

    e = sub.add_parser("eval", help="run a regression suite with verifier verdicts")
    e.add_argument("--suite", default="smoke", choices=["smoke", "unified"])
    e.add_argument("--concurrency", type=int, default=2)
    e.add_argument("--limit", type=int, default=0)
    e.add_argument("--out", default="")
    e.add_argument("--headed", action="store_true")
    e.add_argument("--json", action="store_true")
    e.set_defaults(fn=cmd_eval)

    t = sub.add_parser("txn-eval", help="verified-transaction experiment on the ServiceDesk reference system")
    t.add_argument("--trials", type=int, default=30, help="trials per condition × fault cell")
    t.add_argument("--workers", type=int, default=4, help="parallel browser contexts")
    t.add_argument("--faults", default="", help="comma-separated subset of fault types")
    t.add_argument("--conditions", default="", help="subset of A/B/C/D, e.g. CD")
    t.add_argument("--channel", default=os.environ.get("STEP_RL_BROWSER_CHANNEL", "msedge"))
    t.add_argument("--out", default="docs/results")
    t.add_argument("--headed", action="store_true")
    t.set_defaults(fn=cmd_txn_eval)

    from .integrations.django_helpdesk.run import build_parser
    from .integrations.django_helpdesk.run import run as run_helpdesk_eval

    h = sub.add_parser("helpdesk-eval", help="transaction layer vs unmodified django-helpdesk (AR037)")
    build_parser(h).set_defaults(fn=run_helpdesk_eval)

    x = sub.add_parser("txn", help="transaction tools: record a contract, take over a hand-off, read an audit log")
    xs = x.add_subparsers(dest="txn_cmd", required=True)
    rec = xs.add_parser("record", help="record one correct run and draft its contract")
    rec.add_argument("--url", required=True, help="page to start on")
    rec.add_argument("--read", default="", help="module:factory; factory(origin) returns the read channel")
    rec.add_argument("--snapshot-url", default="", help="JSON endpoint returning {collection: [records]}")
    rec.add_argument("--origin", default="", help="origin whose writes are recorded (default: from --url)")
    rec.add_argument("--drive", default="", help="module:coroutine(page, origin) that performs the task")
    rec.add_argument("--intent", default="", help="one sentence describing the task")
    rec.add_argument("--storage-state", default="", help="Playwright session file (log in once, reuse)")
    rec.add_argument("--headless", action="store_true")
    rec.add_argument("--out", default="contract_draft.py")
    rec.set_defaults(fn=cmd_txn_record)
    tk = xs.add_parser("takeover", help="open a hand-off bundle's scene in a visible browser")
    tk.add_argument("bundle", help="handoff-*.json (or an audit body containing one)")
    tk.add_argument("--url", default="", help="open this page instead of the bundle's first link")
    tk.set_defaults(fn=cmd_txn_takeover)
    au = xs.add_parser("audit", help="verify an audit log's hash chain and list its transactions")
    au.add_argument("file")
    au.add_argument("--last", type=int, default=20, help="show the last N entries (0 = all)")
    au.set_defaults(fn=cmd_txn_audit)

    sub.add_parser("scenarios", help="list curated Studio scenarios").set_defaults(fn=cmd_scenarios)

    pv = sub.add_parser("privacy-scan", help="scan the repository for private data")
    pv.add_argument("--root", default="", help="directory to scan (default: this checkout, else the current directory)")
    pv.add_argument("--json", action="store_true")
    pv.set_defaults(fn=cmd_privacy)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    _utf8_stdout()
    args = build_parser().parse_args(argv)
    if args.cmd == "run" and not (args.instruction or args.scenario):
        print("give an instruction or --scenario", file=sys.stderr)
        return 2
    try:
        return int(args.fn(args) or 0)
    except ModuleNotFoundError as exc:
        extra = missing_extra(exc)
        if not extra:
            raise
        from .ops.doctor import install_hint

        print(f"`step-rl {args.cmd}` needs the optional [{extra}] extra ({exc.name} is not installed).\n"
              f"  {install_hint(extra)}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
