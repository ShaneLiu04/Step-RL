"""Find timing-dependent tests by running them under CPU starvation (AR039).

A test that passes on an idle laptop and fails when the machine is busy is a
bad test: CI runners and sharded runs are busy.  This starts ``--burn`` busy
processes (default: one per core), then repeats the given test targets
``--rounds`` times and counts failures per test id.

    python scripts/flake_hunt.py tests/test_ar037_fence_watch.py --rounds 8
    python scripts/flake_hunt.py tests/test_ar036_txn_core.py tests/test_ar038_plan_handoff_record.py

Exit code 1 if any test failed at least once.  Standard library only.
"""

from __future__ import annotations

import argparse
import collections
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional, Sequence

REPO = Path(__file__).resolve().parents[1]
BURN = "import time\nwhile True:\n    sum(i*i for i in range(20000))\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("targets", nargs="+")
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--burn", type=int, default=os.cpu_count() or 4)
    parser.add_argument("--idle", action="store_true", help="no CPU burners (control run)")
    args = parser.parse_args(argv)

    burners = [] if args.idle else [subprocess.Popen([sys.executable, "-c", BURN]) for _ in range(args.burn)]
    failures: Dict[str, int] = collections.Counter()
    try:
        for n in range(1, args.rounds + 1):
            proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                   "--tb=line", "--durations=3", *args.targets], cwd=REPO, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace")
            failed = re.findall(r"^FAILED (\S+)", proc.stdout, re.M)
            for test in failed:
                failures[test] += 1
            summary = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "no output"
            print(f"round {n}/{args.rounds}: {summary}", flush=True)
            for line in re.findall(r"^(\d+\.\d+)s (?:call|setup|teardown)\s+(\S+)", proc.stdout, re.M):
                if float(line[0]) > 5:
                    print(f"    slow: {line[0]}s {line[1]}", flush=True)
    finally:
        for b in burners:
            b.kill()
    mode = "idle" if args.idle else f"{args.burn} CPU burners"
    if failures:
        print(f"\nflaky under load ({mode}):")
        for test, count in failures.most_common():
            print(f"  {count}/{args.rounds}  {test}")
        return 1
    print(f"\nstable: {args.rounds} rounds under {mode}, no failures")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
