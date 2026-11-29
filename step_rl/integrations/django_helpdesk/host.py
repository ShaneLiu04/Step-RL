"""Run the unmodified django-helpdesk in its own virtual environment (AR037).

The package is installed from PyPI into a separate venv and never patched;
this module only starts ``manage.py runserver``, resets its SQLite database
between trials and collects the e-mails it sends.
"""

from __future__ import annotations

import os
import shutil
import socket
import sqlite3
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import List, Optional

REPO = Path(__file__).resolve().parents[3]
PROJECT = REPO / "integrations" / "django_helpdesk"
LOCAL_LOGIN = "local-eval-only"


def free_port() -> int:
    """A TCP port nobody is listening on right now (tests must not hard-code one:
    a crashed earlier run or a parallel shard would collide with it)."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def helpdesk_python() -> Optional[str]:
    """The venv interpreter with django-helpdesk installed, or ``None``."""

    candidates = [os.environ.get("STEP_RL_HELPDESK_PYTHON", "")]
    for venv in (REPO.parent / "venvs" / "helpdesk", REPO / ".venv-helpdesk"):
        candidates += [str(venv / "Scripts" / "python.exe"), str(venv / "bin" / "python")]
    return next((c for c in candidates if c and Path(c).is_file()), None)


def build_template(python: str, path: Path) -> Path:
    """Migrate and seed a fresh database once; every trial starts from a copy."""

    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    partial.unlink(missing_ok=True)
    subprocess.run([python, "seed.py"], cwd=PROJECT, check=True, capture_output=True,
                   env={**os.environ, "DESK_DB": str(partial)})
    partial.replace(path)
    return path


class HelpdeskHost:
    def __init__(self, python: str, workdir: Path, port: int) -> None:
        self.python = python
        self.workdir = Path(workdir)
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.template = self.workdir / "template.sqlite3"
        self.db = self.workdir / f"desk-{port}.sqlite3"
        self.generation = 0
        self.mail_dir = self.workdir / f"mail-{port}"
        self.process: Optional[subprocess.Popen] = None

    def start(self, timeout: float = 60.0) -> "HelpdeskHost":
        build_template(self.python, self.template)
        try:
            for suffix in ("", "-journal", "-wal", "-shm"):
                Path(f"{self.db}{suffix}").unlink(missing_ok=True)
        except PermissionError:  # something still holds the old file: move on to a new one
            self.generation += 1
            self.db = self.workdir / f"desk-{self.port}-{self.generation}.sqlite3"
        shutil.copyfile(self.template, self.db)
        self.mail_dir.mkdir(parents=True, exist_ok=True)
        log = open(self.workdir / f"server-{self.port}.log", "wb")
        self.process = subprocess.Popen(
            [self.python, "manage.py", "runserver", "--noreload", f"127.0.0.1:{self.port}"],
            cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, "DESK_DB": str(self.db), "DESK_MAIL_DIR": str(self.mail_dir)},
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"django-helpdesk exited early, see {log.name}")
            try:
                urllib.request.urlopen(f"{self.base_url}/login/", timeout=2).close()
                return self
            except OSError:
                time.sleep(0.3)
        raise TimeoutError(f"django-helpdesk did not answer on {self.base_url}")

    def reset(self, timeout: float = 10.0) -> None:
        """Restore the seeded state in place while the server keeps running.  If
        the database stays locked, restart the server on a fresh copy instead."""

        # sqlite3's backup() retries forever on a locked target; a single
        # IMMEDIATE transaction copying every table gives up after ``timeout``.
        con = sqlite3.connect(self.db, timeout=timeout, isolation_level=None)
        try:
            con.execute("ATTACH DATABASE ? AS tpl", (str(self.template),))
            tables = [row[0] for row in con.execute(
                "SELECT name FROM tpl.sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
            con.execute("BEGIN IMMEDIATE")
            for table in tables + ["sqlite_sequence"]:
                con.execute(f'DELETE FROM main."{table}"')
                con.execute(f'INSERT INTO main."{table}" SELECT * FROM tpl."{table}"')
            con.execute("COMMIT")
            restored = True
        except sqlite3.OperationalError:
            restored = False
        finally:
            con.close()
        if not restored:
            self.restart()
        for item in self.mail_dir.iterdir():
            item.unlink()

    def restart(self) -> None:
        self.stop()
        self.start()

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def ensure_alive(self) -> None:
        """A server that died (crash, MemoryError) must not poison every later trial."""

        if not self.alive():
            self.restart()

    def mails(self) -> List[str]:
        """Raw messages the server has sent since the last reset."""

        messages: List[str] = []
        for item in sorted(self.mail_dir.iterdir()):
            text = item.read_text(encoding="utf-8", errors="replace")
            messages += [m for m in text.split("-" * 79) if m.strip()]
        return messages

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None

    def __enter__(self) -> "HelpdeskHost":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
