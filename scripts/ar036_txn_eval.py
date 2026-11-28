"""Reproduce the AR036 verified-transaction experiment.

    python scripts/ar036_txn_eval.py --trials 60 --workers 6
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from step_rl.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["txn-eval", *sys.argv[1:]]))
