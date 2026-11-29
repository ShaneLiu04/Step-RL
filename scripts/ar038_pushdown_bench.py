"""AR038: what ReadPlan pushdown saves on the real django-helpdesk REST API.

    python scripts/ar038_pushdown_bench.py [--sizes 12 200 1000] [--reads 20]

For each desk size a copy of the seeded database is grown through
django-helpdesk's own ORM, served by the unmodified app, and read through its
REST API the way the transaction shell reads it: a full export (every ticket
and follow-up, paged) versus the scoped read a bound contract allows (one
``GET /api/tickets/<id>/``).  Timings are wall-clock medians on this machine.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from step_rl.integrations.django_helpdesk import experiment as ex  # noqa: E402
from step_rl.integrations.django_helpdesk.adapter import ApiSession, oracle_state  # noqa: E402
from step_rl.integrations.django_helpdesk.host import (  # noqa: E402
    PROJECT,
    HelpdeskHost,
    build_template,
    helpdesk_python,
)
from step_rl.txn import plan_for  # noqa: E402
from step_rl.txn.plan import VERIFY  # noqa: E402

GROW = """
import os, sys
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "deskhost.settings")
import django
django.setup()
from django.utils import timezone
from helpdesk.models import FollowUp, Queue, Ticket
extra = int(sys.argv[1])
queue = Queue.objects.get(slug="it")
now = timezone.now()
tickets = Ticket.objects.bulk_create([
    Ticket(title=f"Load ticket {i}", queue=queue, submitter_email=f"user{i}@example.org", status=1,
           priority=3, description="generated for the AR038 read benchmark", created=now, modified=now)
    for i in range(extra)])
FollowUp.objects.bulk_create([FollowUp(ticket=t, title="note", comment="first reply", public=True, date=now)
                              for t in tickets])
print(Ticket.objects.count(), FollowUp.objects.count())
"""


def grow(python: str, template: Path, target: Path, extra: int) -> str:
    shutil.copyfile(template, target)
    if extra <= 0:
        return "12 tickets, 0 follow-ups"
    out = subprocess.run([python, "-c", GROW, str(extra)], cwd=PROJECT, check=True, capture_output=True,
                         text=True, env={**os.environ, "DESK_DB": str(target)})
    tickets, followups = out.stdout.split()
    return f"{tickets} tickets, {followups} follow-ups"


def timed(fn, reads: int):
    times, requests = [], []
    for _ in range(reads):
        session_before = fn.__self__.requests
        started = time.perf_counter()
        fn()
        times.append((time.perf_counter() - started) * 1000)
        requests.append(fn.__self__.requests - session_before)
    return statistics.median(times), statistics.median(requests)


def measure(python: str, workdir: Path, size: int, reads: int, port: int) -> dict:
    template = build_template(python, workdir / "template.sqlite3")
    grown = workdir / f"bench-{size}.sqlite3"
    content = grow(python, template, grown, size - 12)
    host = HelpdeskHost(python, workdir, port)
    host.template = grown
    host.start()
    try:
        plan = ex.make_plan("clean", 0, oracle_state(template))
        contract = plan.task.contract()
        session = ApiSession(host.base_url, "reader", "local-eval-only")
        full = session.snapshot()
        verify = plan_for(contract, VERIFY, contract.bindings(full))
        assert session.snapshot(verify) == verify.trim(full), "scoped read differs from the trimmed full read"

        class Reads:
            def __init__(self, plan=None):
                self.requests = 0
                self.plan = plan

            def read(self):
                before = session.requests
                session.snapshot(self.plan)
                self.requests += session.requests - before

        full_ms, full_req = timed(Reads().read, reads)
        scoped_ms, scoped_req = timed(Reads(verify).read, reads)
        return {"size": size, "content": content, "records_full": sum(map(len, full.values())),
                "full": {"median_ms": round(full_ms, 1), "requests": full_req},
                "scoped": {"median_ms": round(scoped_ms, 1), "requests": scoped_req},
                "speedup": round(full_ms / scoped_ms, 1) if scoped_ms else None}
    finally:
        host.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="*", default=[12, 200, 1000])
    parser.add_argument("--reads", type=int, default=20)
    parser.add_argument("--workdir", default=str(REPO.parent / "helpdesk_data" / "ar038_bench"))
    parser.add_argument("--out", default=str(REPO / "docs" / "results" / "AR038_pushdown.json"))
    parser.add_argument("--port", type=int, default=8760)
    args = parser.parse_args()
    python = helpdesk_python()
    if not python:
        print("django-helpdesk venv not found; set STEP_RL_HELPDESK_PYTHON", file=sys.stderr)
        return 2
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, size in enumerate(args.sizes):
        row = measure(python, workdir, size, args.reads, args.port + i)
        rows.append(row)
        print(f"{row['content']:>32}  full {row['full']['median_ms']:>7.1f} ms / {row['full']['requests']:.0f} req"
              f"   scoped {row['scoped']['median_ms']:>6.1f} ms / {row['scoped']['requests']:.0f} req"
              f"   ×{row['speedup']}", flush=True)
    payload = {"meta": {"python": platform.python_version(), "platform": platform.platform(),
                        "reads_per_point": args.reads, "statistic": "median wall-clock per read"},
               "rows": rows}
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"→ {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
