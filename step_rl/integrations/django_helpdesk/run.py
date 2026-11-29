"""Command-line runner for the AR037 django-helpdesk experiment.

    step-rl helpdesk-eval --executor scripted --trials 30 --workers 4
    step-rl helpdesk-eval --executor llm --trials 5 --runs raw C

The django-helpdesk venv is found via STEP_RL_HELPDESK_PYTHON or ../venvs/helpdesk.
The LLM executor talks to STEP_RL_LLM_URL (any OpenAI-compatible endpoint;
scripts/llm_server.py serves a local Hugging Face model).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import sys
import time
import urllib.request
from pathlib import Path
from typing import List, Optional

from ...txn import AuditLog
from . import experiment as ex
from .executors import LLMConfig
from .host import REPO, helpdesk_python
from .report import write_report


def build_parser(parser: Optional[argparse.ArgumentParser] = None) -> argparse.ArgumentParser:
    parser = parser or argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executor", choices=("scripted", "llm"), default="scripted")
    parser.add_argument("--trials", type=int, default=30, help="trials per scenario")
    parser.add_argument("--workers", type=int, default=4, help="parallel helpdesk servers (scripted only)")
    parser.add_argument("--scenarios", nargs="*", default=None)
    parser.add_argument("--runs", nargs="*", default=None, help="subset of: raw S C D F")
    parser.add_argument("--workdir", default=str(REPO.parent / "helpdesk_data" / "ar037"))
    parser.add_argument("--out", default=str(REPO / "docs" / "results" / "AR037_helpdesk_eval.json"))
    parser.add_argument("--audit", default=str(REPO / "docs" / "results" / "AR037_audit.jsonl"))
    parser.add_argument("--channel", default="msedge", help="browser channel; empty for bundled Chromium")
    parser.add_argument("--base-port", type=int, default=8700)
    return parser


def run(args: argparse.Namespace) -> int:
    python = helpdesk_python()
    if not python:
        print("django-helpdesk venv not found; set STEP_RL_HELPDESK_PYTHON", file=sys.stderr)
        return 2
    llm = None
    meta = {"python": platform.python_version(), "platform": platform.platform()}
    if args.executor == "llm":
        llm = LLMConfig()
        try:
            with urllib.request.urlopen(llm.url.replace("/v1/chat/completions", "/"), timeout=5) as response:
                meta["llm_model"] = Path(json.loads(response.read()).get("model", llm.model)).name
        except Exception:
            meta["llm_model"] = llm.model
        meta["llm_sampling"] = {"temperature": llm.temperature, "top_p": llm.top_p, "max_steps": llm.max_steps}
    scenarios = args.scenarios or (ex.LLM_SCENARIOS if args.executor == "llm" else ex.SCENARIOS)
    runs = args.runs or (("raw", "C") if args.executor == "llm" else ("raw", "S", "C", "D"))
    workers = 1 if args.executor == "llm" else args.workers
    workdir = Path(args.workdir) / args.executor
    workdir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    rows = asyncio.run(ex.run_experiment(
        python, workdir, kind=args.executor, trials=args.trials, scenarios=scenarios, runs=runs,
        workers=workers, base_port=args.base_port, channel=args.channel or None,
        audit_path=Path(args.audit), llm=llm, progress=lambda m: print(m, flush=True),
        checkpoint=workdir / "rows.jsonl"))
    rows = [r for r in rows if r.executor == args.executor]
    meta[args.executor] = {"trials": args.trials, "runs": list(runs), "scenarios": list(scenarios),
                           "workers": workers, "seconds": round(time.perf_counter() - started, 1), **(
                               {k: meta.pop(k) for k in ("llm_model", "llm_sampling")} if llm else {})}
    audit = AuditLog(Path(args.audit))
    ok, broken = audit.verify_chain()
    meta["audit"] = {"file": Path(args.audit).name, "entries": len(audit.entries()), "intact": ok}
    payload = ex.write_results(rows, Path(args.out), meta)
    report = Path(args.out).with_name(f"{Path(args.out).stem.split('_')[0]}_report.md")
    write_report(payload, report, transcripts=Path(args.workdir) / "llm" / "llm_transcripts",
                 source=Path(args.out).name)
    print(f"audit chain intact={ok} broken_at={broken}; report {report}")
    for scenario, conds in payload["summary"][args.executor].items():
        print(scenario, {c: f"goal {v['goal_met']['k']}/{v['goal_met']['n']} false {v['false_success']['k']} "
                            f"residual {v['residual_corruption']['k']} err {v['errors']}" for c, v in conds.items()})
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
