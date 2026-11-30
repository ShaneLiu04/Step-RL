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


def test_static_files_are_revalidated_so_an_upgrade_is_not_hidden_by_the_browser_cache():
    from fastapi.testclient import TestClient

    from step_rl.console.app import app

    client = TestClient(app)
    first = client.get("/static/styles.css")
    assert first.status_code == 200 and first.headers["cache-control"] == "no-cache"
    again = client.get("/static/styles.css", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304  # still cheap: revalidation, not a full download


def test_stylesheet_has_a_small_screen_layout():
    """At 420 px the title used to wrap one character per line (seen in a real browser)."""

    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert "@media (max-width: 760px)" in css
    small = css.split("@media (max-width: 760px)", 1)[1]
    assert "grid-template-columns: minmax(0, 1fr)" in small and ".sidebar" in small
