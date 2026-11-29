"""Studio's front end is plain JavaScript with no build step, so a typo only shows up in a
browser.  Parse every shipped script (and check the page references each of them)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "step_rl" / "console" / "static"
SCRIPTS = sorted(STATIC.glob("*.js"))


def test_every_script_is_referenced_by_the_page():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    assert SCRIPTS, "no scripts found"
    for script in SCRIPTS:
        assert f"/static/{script.name}" in page or f'"{script.name}"' in page or script.name in page, \
            f"{script.name} is shipped but index.html never loads it"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_script_parses(script):
    proc = subprocess.run(["node", "--check", str(script)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr[-600:]
