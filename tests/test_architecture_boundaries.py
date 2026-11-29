"""AR036 AC6.4: the product core never imports the research packages.

Training, reward models, continual learning and friends stay available for
experiments, but nothing a user runs may depend on them.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / "step_rl"
CORE = ("edge", "txn", "refsys", "integrations", "console", "ops")
RESEARCH = ("training", "reward", "continual", "memory", "monitoring", "environment",
            "evaluation", "inference", "demo", "utils")
STDLIB_ONLY = ("txn",)


def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = path.relative_to(PKG.parent).with_suffix("").parts[: -node.level]
                yield ".".join((*base, node.module or ""))
            elif node.module:
                yield node.module


def _core_files():
    files = [PKG / "cli.py"]
    for package in CORE:
        files.extend(sorted((PKG / package).rglob("*.py")))
    return files


@pytest.mark.parametrize("path", _core_files(), ids=lambda p: str(p.relative_to(PKG)))
def test_core_does_not_import_research(path):
    offending = [
        name for name in _imports(path)
        if any(name == f"step_rl.{r}" or name.startswith(f"step_rl.{r}.") for r in RESEARCH)
    ]
    assert not offending, f"{path.relative_to(PKG)} imports research code: {offending}"


def test_txn_core_uses_standard_library_only():
    import sys

    allowed = set(sys.stdlib_module_names) | {"step_rl"}
    for package in STDLIB_ONLY:
        for path in (PKG / package).rglob("*.py"):
            for name in _imports(path):
                assert name.split(".")[0] in allowed, f"{path.name} imports {name}"
                if name.startswith("step_rl."):
                    assert name.startswith(f"step_rl.{package}"), f"{path.name} imports {name}"
