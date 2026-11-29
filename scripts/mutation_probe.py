"""Mutation probe for the transaction core (AR039).

Line coverage says a line ran; it does not say a test would notice if the line
were wrong.  This flips one operator at a time in ``step_rl/txn`` and reruns the
fast (no browser) tests.  A mutant that no test fails on is a *survivor*: either
an equivalent change or a real hole in the tests.

    python scripts/mutation_probe.py                    # every module, 8 workers
    python scripts/mutation_probe.py -m plan snapshot   # chosen modules
    python scripts/mutation_probe.py --max 40 --seed 3  # sample per module

Mutants: ``==``/``!=``, ``<``/``>=``, ``>``/``<=``, ``in``/``not in``,
``is``/``is not``, ``and``/``or``, dropped ``not``, ``True``/``False``.
A line ending in ``# no-mutate`` is skipped.  Standard library only; each
worker runs in its own copy of the tree, so the checkout is never modified.
"""

from __future__ import annotations

import argparse
import ast
import json
import random
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

REPO = Path(__file__).resolve().parents[1]
MODULES = ["snapshot", "plan", "contract", "fence", "transaction", "handoff", "record", "audit"]
FAST_TESTS = [
    "tests/test_ar036_txn_core.py",
    "tests/test_ar037_fence_watch.py",
    "tests/test_ar038_plan_handoff_record.py",
    "tests/test_ar038_first_impression.py",
    "tests/test_ar039_model_based.py",
    "tests/test_ar039_gaps.py",
]
SWAPS = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt,
         ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}


@dataclass
class Mutant:
    module: str
    line: int
    kind: str
    source_line: str
    status: str = "pending"  # killed | survived | timeout
    seconds: float = 0.0


def docstring_lines(tree: ast.AST) -> set:
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
                skip.update(range(body[0].lineno, body[0].end_lineno + 1))
    return skip


class Apply(ast.NodeTransformer):
    """Apply exactly the ``target``-th mutation site."""

    def __init__(self, target: int):
        self.target, self.seen = target, -1

    def _hit(self) -> bool:
        self.seen += 1
        return self.seen == self.target

    def visit_Compare(self, node: ast.Compare):
        self.generic_visit(node)
        for i, op in enumerate(node.ops):
            if type(op) in SWAPS:
                if self._hit():
                    node.ops[i] = SWAPS[type(op)]()
        return node

    def visit_BoolOp(self, node: ast.BoolOp):
        self.generic_visit(node)
        if self._hit():
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        return node

    def visit_UnaryOp(self, node: ast.UnaryOp):
        self.generic_visit(node)
        if isinstance(node.op, ast.Not) and self._hit():
            return node.operand
        return node

    def visit_Constant(self, node: ast.Constant):
        if isinstance(node.value, bool) and self._hit():
            return ast.copy_location(ast.Constant(value=not node.value), node)
        return node


def sites(path: Path) -> List[Mutant]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    tree = ast.parse(text)
    skip = docstring_lines(tree)
    out: List[Mutant] = []

    class Collect(ast.NodeVisitor):
        n = -1  # counts *every* site in the same order Apply does, skipped or not

        def add(self, node, kind):
            self.n += 1
            if node.lineno in skip or "no-mutate" in lines[node.lineno - 1]:
                return
            out.append(Mutant(path.stem, node.lineno, f"{self.n}|{kind}", lines[node.lineno - 1].strip()[:90]))

        def visit_Compare(self, node):
            self.generic_visit(node)
            for op in node.ops:
                if type(op) in SWAPS:
                    self.add(node, f"{type(op).__name__}->{SWAPS[type(op)].__name__}")

        def visit_BoolOp(self, node):
            self.generic_visit(node)
            self.add(node, "and<->or")

        def visit_UnaryOp(self, node):
            self.generic_visit(node)
            if isinstance(node.op, ast.Not):
                self.add(node, "drop not")

        def visit_Constant(self, node):
            if isinstance(node.value, bool):
                self.add(node, f"{node.value}->{not node.value}")

    Collect().visit(tree)
    return out


def mutated_source(path: Path, site: int) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    transformer = Apply(site)
    tree = transformer.visit(tree)
    ast.fix_missing_locations(tree)
    return ast.unparse(tree)


def make_copy(root: Path) -> Path:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "outputs", ".git", "docs", "specs", "scripts")
    for name in ("step_rl", "tests"):
        shutil.copytree(REPO / name, root / name, ignore=ignore)
    for name in ("pyproject.toml", ".gitignore"):
        shutil.copy2(REPO / name, root / name)
    (root / "docs" / "results").mkdir(parents=True)  # path-model tests expect a checkout layout
    return root


def baseline_passes(workdir: Path) -> bool:
    """The unmutated copy must pass, or every mutant would be 'killed' by the copy itself."""

    cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *FAST_TESTS]
    proc = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        print("baseline run FAILED in the copied tree - the probe's scores would be meaningless:\n"
              + "\n".join(proc.stdout.strip().splitlines()[-15:]))
    return proc.returncode == 0


def run_mutant(workdir: Path, mutant: Mutant, timeout: int) -> None:
    site = int(mutant.kind.split("|", 1)[0])  # -1: control run, nothing is changed (must survive)
    target = workdir / "step_rl" / "txn" / f"{mutant.module}.py"
    original = target.read_text(encoding="utf-8")
    started = time.time()
    try:
        target.write_text(mutated_source(REPO / "step_rl" / "txn" / f"{mutant.module}.py", site), encoding="utf-8")
        for pyc in (workdir / "step_rl" / "txn" / "__pycache__").glob(f"{mutant.module}*"):
            pyc.unlink(missing_ok=True)
        cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *FAST_TESTS]
        try:
            proc = subprocess.run(cmd, cwd=workdir, capture_output=True, timeout=timeout)
            out = proc.stdout.decode("utf-8", "replace")
            if proc.returncode == 0:
                mutant.status = "survived"
            elif "error" in out.lower().rsplit("\n", 3)[-2] and " failed" not in out.rsplit("\n", 3)[-2]:
                mutant.status = "broken"  # did not import / collect: proves nothing about the tests
            else:
                mutant.status = "killed"
        except subprocess.TimeoutExpired:
            mutant.status = "timeout"
    finally:
        target.write_text(original, encoding="utf-8")
        mutant.seconds = round(time.time() - started, 1)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-m", "--modules", nargs="*", default=MODULES)
    parser.add_argument("--max", type=int, default=0, help="sample at most N mutants per module (0 = all)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("-j", "--jobs", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--control", action="store_true",
                        help="sanity check: re-run every module unchanged (round-tripped through ast.unparse); "
                             "all must survive, otherwise the harness itself is what is failing the tests")
    parser.add_argument("--out", default=str(REPO / "docs" / "results" / "AR039_mutation.json"))
    args = parser.parse_args(argv)

    rng = random.Random(args.seed)
    mutants: List[Mutant] = []
    for name in args.modules:
        found = sites(REPO / "step_rl" / "txn" / f"{name}.py")
        if args.control:
            found = [Mutant(name, 0, "-1|control", "(unchanged)")]
        if args.max and len(found) > args.max:
            found = sorted(rng.sample(found, args.max), key=lambda m: m.line)
        mutants.extend(found)
    print(f"{len(mutants)} mutants over {len(args.modules)} modules, {args.jobs} workers", flush=True)

    root = Path(tempfile.mkdtemp(prefix="srl_mut_"))
    workdirs = [make_copy(root / f"w{i}") for i in range(args.jobs)]
    if not baseline_passes(workdirs[0]):
        shutil.rmtree(root, ignore_errors=True)
        return 2
    free = list(workdirs)
    import threading

    lock = threading.Lock()
    done = [0]

    def work(mutant: Mutant) -> None:
        with lock:
            wd = free.pop()
        try:
            run_mutant(wd, mutant, args.timeout)
        finally:
            with lock:
                free.append(wd)
                done[0] += 1
                if done[0] % 10 == 0:
                    print(f"  {done[0]}/{len(mutants)}", flush=True)

    started = time.time()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(work, mutants))

    by_module: Dict[str, Dict[str, int]] = {}
    for m in mutants:
        row = by_module.setdefault(m.module, {"killed": 0, "survived": 0, "timeout": 0, "broken": 0})
        row[m.status] += 1
    print(f"\n{'module':<12} {'mutants':>7} {'killed':>7} {'timeout':>8} {'broken':>7} {'survived':>9}  score")
    for name, row in by_module.items():
        total = sum(row.values())
        valid = total - row["broken"]
        print(f"{name:<12} {total:>7} {row['killed']:>7} {row['timeout']:>8} {row['broken']:>7} {row['survived']:>9}  "
              f"{(row['killed'] + row['timeout']) / max(1, valid):6.1%}")
    survivors = [m for m in mutants if m.status == "survived"]
    print(f"\n{len(survivors)} survivors:")
    for m in survivors:
        print(f"  {m.module}.py:{m.line:<4} {m.kind.split('|', 1)[1]:<18} {m.source_line}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"seed": args.seed, "seconds": round(time.time() - started), "by_module": by_module,
                               "mutants": [asdict(m) for m in mutants]}, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
