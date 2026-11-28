"""Small-sample statistics for transaction experiments (AR036)."""

from __future__ import annotations

import math
from typing import Tuple


def wilson(successes: int, n: int, z: float = 1.959964) -> Tuple[float, float]:
    """Wilson score interval; well-behaved at 0% and 100%, unlike the normal approximation."""

    if n == 0:
        return 0.0, 1.0
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def fmt_rate(successes: int, n: int) -> str:
    lo, hi = wilson(successes, n)
    return f"{successes}/{n} = {successes / n:.0%} [{lo:.0%}, {hi:.0%}]" if n else "—"
