"""Where Step-RL reads its own files and where it may write.

A source checkout keeps everything under the repository (``outputs/``,
``docs/results/``).  An installed package must never write into
``site-packages`` or scan it as if it were a repository, so it uses a per-user
data directory instead.  ``STEP_RL_HOME`` overrides both.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

PACKAGE = Path(__file__).resolve().parent


def source_root() -> Optional[Path]:
    """The repository root when running from a checkout, else ``None``."""

    root = PACKAGE.parent
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return None
    try:
        head = pyproject.read_text(encoding="utf-8")[:2000]
    except OSError:
        return None
    return root if 'name = "step-rl"' in head else None


def is_repository(root: Optional[Path]) -> bool:
    return root is not None and (root / ".git").exists()


def data_dir() -> Path:
    """Writable home for sessions, audit logs and reports."""

    override = os.environ.get("STEP_RL_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    root = source_root()
    if root is not None:
        return root / "outputs"
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "step-rl"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "step-rl"


def results_dir() -> Optional[Path]:
    """Published experiment results; only a checkout ships them."""

    root = source_root()
    path = root / "docs" / "results" if root is not None else None
    return path if path is not None and path.is_dir() else None
