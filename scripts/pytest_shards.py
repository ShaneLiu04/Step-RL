"""Run the test suite on several CPU cores without third-party plugins.

``pytest-xdist`` is not always installable (offline / mirror-restricted
machines), so this shards whole test *files* across worker processes.  Files
are balanced by their measured duration from the previous run (kept in
``outputs/test_durations.json``; unseen files fall back to file size), so the
slowest real-browser files do not end up on the same worker.

    python scripts/pytest_shards.py                # all cores (max 8)
    python scripts/pytest_shards.py -j 4 -k txn    # extra args go to pytest
    python scripts/pytest_shards.py --plan         # show the shards only

Exit code is non-zero if any shard fails.  Each shard gets its own
``STEP_RL_HOME`` so workers never share data directories.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Sequence

REPO = Path(__file__).resolve().parents[1]
DURATIONS = REPO / "outputs" / "test_durations.json"


def test_files() -> List[Path]:
    return sorted((REPO / "tests").glob("test_*.py"))


def load_durations() -> Dict[str, float]:
    try:
        return json.loads(DURATIONS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def weight(path: Path, known: Dict[str, float]) -> float:
    if path.name in known:
        return known[path.name]
    return max(1.0, path.stat().st_size / 20_000)  # ~1 s per 20 kB when never measured


def plan(files: Sequence[Path], jobs: int, known: Dict[str, float]) -> List[List[Path]]:
    """Longest-processing-time-first assignment: each file goes to the lightest shard."""

    shards: List[List[Path]] = [[] for _ in range(jobs)]
    load = [0.0] * jobs
    for path in sorted(files, key=lambda p: weight(p, known), reverse=True):
        i = load.index(min(load))
        shards[i].append(path)
        load[i] += weight(path, known)
    return [s for s in shards if s]


def file_times(junit: Path) -> Dict[str, float]:
    """Seconds per test file from a junit report (classname ``tests.test_x.Class``)."""

    out: Dict[str, float] = {}
    try:
        root = ET.parse(junit).getroot()
    except (OSError, ET.ParseError):
        return out
    for case in root.iter("testcase"):
        parts = case.get("classname", "").split(".")
        module = next((p for p in parts if p.startswith("test_")), None)
        if module:
            out[module + ".py"] = out.get(module + ".py", 0.0) + float(case.get("time", 0) or 0)
    return out


def main(argv: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-j", "--jobs", type=int, default=min(8, os.cpu_count() or 2))
    parser.add_argument("--plan", action="store_true", help="print the shards and exit")
    args, extra = parser.parse_known_args(list(argv) or sys.argv[1:])

    known = load_durations()
    shards = plan(test_files(), max(1, args.jobs), known)
    if args.plan:
        for i, shard in enumerate(shards):
            total = sum(weight(p, known) for p in shard)
            print(f"shard {i}: ~{total:5.0f}s  {', '.join(p.name for p in shard[:4])}{' ...' if len(shard) > 4 else ''}")
        return 0

    started = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="srl_shards_"))
    procs = []
    for i, shard in enumerate(shards):
        env = {**os.environ, "STEP_RL_HOME": str(tmp / f"home{i}")}
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={tmp / f'junit{i}.xml'}",
               *extra, *[str(p) for p in shard]]
        log = open(tmp / f"shard{i}.log", "w", encoding="utf-8")
        procs.append((i, subprocess.Popen(cmd, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT), log))

    failed = 0
    measured: Dict[str, float] = {}
    for i, proc, log in procs:
        code = proc.wait()
        log.close()
        tail = (tmp / f"shard{i}.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()
        summary = next((line for line in reversed(tail) if " passed" in line or " failed" in line or "error" in line),
                       tail[-1] if tail else "")
        print(f"shard {i}: exit {code} · {summary}")
        if code not in (0, 5):  # 5 = nothing selected by -k
            failed += 1
            print("\n".join(tail[-40:]))
        measured.update(file_times(tmp / f"junit{i}.xml"))

    if measured and not extra:  # only a full run is a representative timing
        DURATIONS.parent.mkdir(parents=True, exist_ok=True)
        DURATIONS.write_text(json.dumps({k: round(v, 2) for k, v in sorted(measured.items())}, indent=1), encoding="utf-8")
    print(f"{len(shards)} shards in {time.time() - started:.0f}s · logs in {tmp}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
