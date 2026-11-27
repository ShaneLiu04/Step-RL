"""AR035 F2 unit tests: neutral catalog registry + de-coupled core modules.

Covers T001-T003 (AC2.1, AC2.3-AC2.8 and the boundary matrix of design 6.5):

* ``catalog_registry`` -- ``register_catalog`` / ``scoped_catalog`` / ``lookup``
* ``verifier.compute_progress(..., catalog=None)``
* ``skill_induction.induce_batch_template`` target-name resolution
* ``hierarchical`` / ``observation`` resolving names through the registry

No browser, no network.  Tests never register a new pid permanently except the
unique, harmless ``zz_ar035_perm``.
"""

from __future__ import annotations

import ast
import asyncio
import threading
from pathlib import Path
from typing import Iterable, Sequence

import pytest
from step_rl.edge.catalog_registry import (
    CatalogEntry,
    lookup,
    register_catalog,
    scoped_catalog,
)

from step_rl.edge import site
from step_rl.edge.hierarchical import decompose_task
from step_rl.edge.observation import _missing_keywords
from step_rl.edge.planner import CatalogItem
from step_rl.edge.skill_induction import RecordedStep, induce_batch_template
from step_rl.edge.tasks import TaskSpec
from step_rl.edge.verifier import compute_progress

EDGE_DIR = Path(__file__).resolve().parent.parent / "step_rl" / "edge"
CORE_MODULES = (
    "verifier",
    "skill_induction",
    "hierarchical",
    "observation",
    "expert",
    "skill_memory",
)

T1 = ("t1", "工单打印机", ("工单",))
T2 = ("t2", "审批终端", ("审批",))


def _item(pid: str, name: str, keywords: Sequence[str] = ()) -> CatalogItem:
    return CatalogItem(pid, name, 899, 5, tuple(keywords))


def _items(*specs: tuple[str, str, Sequence[str]]) -> list[CatalogItem]:
    return [_item(*spec) for spec in specs]


def _search_task(
    targets: dict[str, int], search_query: str = "x", tid: str = "ar035_search"
) -> TaskSpec:
    return TaskSpec(
        task_id=tid,
        level=1,
        goal="搜索商品",
        search_query=search_query,
        targets=targets,
        predicates=["search_done"],
    )


def _remove_task(targets: dict[str, int], tid: str = "ar035_rm") -> TaskSpec:
    return TaskSpec(
        task_id=tid,
        level=2,
        goal="批量移除",
        search_query="x",
        targets=targets,
        operation="remove",
        predicates=["cart_without"],
        start_path="/cart",
        seed_cart={pid: 1 for pid in targets},
    )


def _state(query: str = "", visited: Iterable[str] = ()) -> dict:
    return {"query": query, "cart": {}, "form": {}, "order": None, "visited": list(visited)}


def _search_done(task: TaskSpec, state: dict, catalog=None) -> bool:
    result = compute_progress(state, "/", task, catalog) if catalog is not None else compute_progress(state, "/", task)
    assert "search_done" in result.satisfied + result.missing
    return "search_done" in result.satisfied


def _two_block_records(first: str, second: str) -> list[RecordedStep]:
    return [
        RecordedStep(kind="goto", url="/cart"),
        RecordedStep(kind="click", role="button", name=f"移除 {first}"),
        RecordedStep(kind="click", role="button", name=f"移除 {second}"),
    ]


# ---------------------------------------------------------------------------
# AC2.1 -- core modules no longer import PRODUCTS / PROMOS from site
# ---------------------------------------------------------------------------


def _site_catalog_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.endswith("site"):
                for alias in node.names:
                    if alias.name in ("PRODUCTS", "PROMOS", "*"):
                        offenders.append(f"{path.name}:{node.lineno} from {'.' * node.level}{module} import {alias.name}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.endswith(".site"):
                    offenders.append(f"{path.name}:{node.lineno} import {alias.name}")
    return offenders


@pytest.mark.parametrize("module", CORE_MODULES)
def test_core_module_does_not_import_products_or_promos_from_site(module):
    path = EDGE_DIR / f"{module}.py"
    assert path.is_file(), path
    assert _site_catalog_imports(path) == []


def test_all_core_modules_have_no_site_catalog_import():
    offenders = [o for module in CORE_MODULES for o in _site_catalog_imports(EDGE_DIR / f"{module}.py")]
    assert offenders == []


# ---------------------------------------------------------------------------
# AC2.3 / AC2.4 -- compute_progress search_done keyword sources
# ---------------------------------------------------------------------------


def test_search_done_true_via_explicit_catalog_keyword():
    task = _search_task({"t1": 1})
    assert _search_done(task, _state(query="工单"), catalog=_items(T1)) is True


def test_search_done_false_without_catalog_when_pid_unregistered():
    assert lookup("t1") is None
    task = _search_task({"t1": 1})
    assert _search_done(task, _state(query="工单")) is False


def test_search_done_true_via_visited_search_url_with_explicit_catalog():
    task = _search_task({"t1": 1})
    state = _state(query="", visited=["/search?q=工单"])
    assert _search_done(task, state, catalog=_items(T1)) is True


def test_search_done_uses_scoped_registry_when_no_explicit_catalog():
    task = _search_task({"t1": 1})
    with scoped_catalog(_items(T1)):
        assert _search_done(task, _state(query="工单")) is True
    assert _search_done(task, _state(query="工单")) is False


def test_search_done_true_when_query_equals_search_query_and_pid_unknown_anywhere():
    task = _search_task({"zz_ar035_unknown": 1}, search_query="x")
    assert lookup("zz_ar035_unknown") is None
    assert _search_done(task, _state(query="x"), catalog=_items(T1)) is True
    assert _search_done(task, _state(query="x")) is True


def test_search_done_false_for_unrelated_query_and_unknown_pid():
    task = _search_task({"zz_ar035_unknown": 1}, search_query="x")
    assert _search_done(task, _state(query="别的")) is False


def test_search_done_empty_explicit_catalog_falls_back_to_registry():
    # p3 is registered by site; an empty list must not hide its keywords.
    task = _search_task({"p3": 1}, search_query="x")
    assert _search_done(task, _state(query="充电器"), catalog=[]) is True


def test_search_done_registry_default_for_resident_product_without_catalog():
    task = _search_task({"p3": 1}, search_query="x")
    assert _search_done(task, _state(query="无线")) is True


# ---------------------------------------------------------------------------
# AC2.5 / AC2.6 -- induce_batch_template target-name resolution
# ---------------------------------------------------------------------------


def test_induce_batch_template_uses_explicit_catalog_for_unregistered_pids():
    assert lookup("t1") is None and lookup("t2") is None
    task = _remove_task({"t1": 0, "t2": 0})
    records = _two_block_records("工单打印机", "审批终端")
    template = induce_batch_template(task, records, _items(T1, T2))
    assert template is not None
    clicks = [s for s in template["steps"] if s["kind"] == "click"]
    assert len(clicks) == 1
    assert clicks[0]["name"].endswith("移除 {product}")
    assert clicks[0]["name"] == "移除 {product}"


def test_induce_batch_template_resolves_names_from_scoped_registry_with_empty_catalog():
    task = _remove_task({"t1": 0, "t2": 0})
    records = _two_block_records("工单打印机", "审批终端")
    with scoped_catalog(_items(T1, T2)):
        template = induce_batch_template(task, records, [])
    assert template is not None
    assert template["steps"][0] == {"kind": "goto", "url": "/cart"}
    clicks = [s for s in template["steps"] if s["kind"] == "click"]
    assert len(clicks) == 1
    assert clicks[0]["name"] == "移除 {product}"


def test_induce_batch_template_registry_names_merge_into_name_map():
    # Empty explicit catalog: the {product} substitution can only come from
    # names resolved through the registry.
    task = _remove_task({"t1": 0, "t2": 0})
    records = _two_block_records("工单打印机", "审批终端")
    with scoped_catalog(_items(T1, T2)):
        template = induce_batch_template(task, records, [])
    assert template is not None
    assert all("工单打印机" not in s.get("name", "") and "审批终端" not in s.get("name", "") for s in template["steps"])


def test_induce_batch_template_same_result_for_explicit_and_registry_sources():
    task = _remove_task({"t1": 0, "t2": 0})
    records = _two_block_records("工单打印机", "审批终端")
    explicit = induce_batch_template(task, records, _items(T1, T2))
    with scoped_catalog(_items(T1, T2)):
        via_registry = induce_batch_template(task, records, [])
    assert explicit is not None
    assert via_registry == explicit


def test_induce_batch_template_unknown_pids_do_not_raise():
    task = _remove_task({"zz_ar035_a": 0, "zz_ar035_b": 0})
    assert lookup("zz_ar035_a") is None and lookup("zz_ar035_b") is None
    records = _two_block_records("zz_ar035_a", "zz_ar035_b")
    result = induce_batch_template(task, records, [])
    assert result is None or isinstance(result, dict)


def test_induce_batch_template_explicit_catalog_takes_precedence_over_registry():
    task = _remove_task({"t1": 0, "t2": 0})
    records = _two_block_records("工单打印机", "审批终端")
    other = [("t1", "不相干商品", ("不相干",)), ("t2", "也不相干", ("也不",))]
    with scoped_catalog(_items(*other)):
        template = induce_batch_template(task, records, _items(T1, T2))
    assert template is not None
    assert [s["name"] for s in template["steps"] if s["kind"] == "click"] == ["移除 {product}"]


# ---------------------------------------------------------------------------
# AC2.7 -- hierarchical / observation read the registry
# ---------------------------------------------------------------------------


def test_hierarchical_and_observation_use_scoped_registry_entry():
    task = TaskSpec(
        task_id="ar035_h",
        level=4,
        goal="买工单打印机并结算",
        search_query="x",
        targets={"t1": 1},
        require_checkout=True,
    )
    with scoped_catalog(_items(T1)):
        subtasks = decompose_task(task)
        assert subtasks[0].search_query == "工单"
        assert "工单打印机" in subtasks[0].goal
        missing = _missing_keywords(task, ["product_viewed"])
        assert "工单打印机" in missing["product_viewed"]
    assert lookup("t1") is None


def test_hierarchical_and_observation_fall_back_to_pid_and_query_when_unregistered():
    task = TaskSpec(
        task_id="ar035_h2",
        level=4,
        goal="买未知商品并结算",
        search_query="fallback_q",
        targets={"zz_ar035_unknown": 1},
        require_checkout=True,
    )
    subtasks = decompose_task(task)
    assert subtasks[0].search_query == "fallback_q"
    assert "zz_ar035_unknown" in subtasks[0].goal
    assert _missing_keywords(task, ["product_viewed"])["product_viewed"] == ("加入购物车", "数量", "商品")


# ---------------------------------------------------------------------------
# AC2.8 + register_catalog boundaries
# ---------------------------------------------------------------------------


def test_register_catalog_rejects_different_name_for_resident_pid():
    assert lookup("p3").name == "无线充电器"
    with pytest.raises(ValueError):
        register_catalog([_item("p3", "不同名称", site.PRODUCTS["p3"].keywords)])
    assert lookup("p3").name == "无线充电器"


def test_register_catalog_rejects_different_keywords_for_resident_pid():
    original = lookup("p3")
    with pytest.raises(ValueError):
        register_catalog([_item("p3", original.name, ("全新关键词",))])
    assert lookup("p3") == original


def test_register_catalog_empty_iterable_is_noop():
    before = {pid: lookup(pid) for pid in ("p1", "p2", "p3", "p4", "t1")}
    register_catalog([])
    register_catalog(iter(()))
    assert {pid: lookup(pid) for pid in before} == before


def test_register_catalog_identical_resident_definition_is_idempotent():
    before = lookup("p3")
    register_catalog([site.PRODUCTS["p3"]])
    register_catalog([site.PRODUCTS["p3"]])
    assert lookup("p3") == before


def test_register_catalog_new_pid_is_idempotent_and_conflict_checked():
    pid = "zz_ar035_perm"
    item = _item(pid, "永久测试品", ("永久",))
    register_catalog([item])
    register_catalog([_item(pid, "永久测试品", ("永久",))])
    assert lookup(pid) == CatalogEntry("永久测试品", ("永久",))
    with pytest.raises(ValueError):
        register_catalog([_item(pid, "另一名称", ("永久",))])
    assert lookup(pid).name == "永久测试品"


def test_site_import_registers_all_products_in_resident_layer():
    for pid, product in site.PRODUCTS.items():
        entry = lookup(pid)
        assert entry is not None
        assert entry.name == product.name
        assert entry.keywords == tuple(product.keywords)
    assert lookup("p1").name == "iPhone 15 智能手机"
    assert lookup("p3").name == "无线充电器"


# ---------------------------------------------------------------------------
# lookup + CatalogEntry
# ---------------------------------------------------------------------------


def test_lookup_empty_and_unregistered_pid_return_none():
    assert lookup("") is None
    assert lookup("zz_ar035_never_registered") is None


def test_catalog_entry_has_attributes_and_is_a_tuple():
    entry = lookup("p3")
    assert isinstance(entry, tuple)
    assert entry.name == "无线充电器"
    assert entry.keywords == ("无线", "充电器", "charger")
    name, keywords = entry
    assert (name, keywords) == (entry.name, entry.keywords)
    assert entry == ("无线充电器", ("无线", "充电器", "charger"))
    assert CatalogEntry("a", ("b",)) == ("a", ("b",))
    assert CatalogEntry._fields == ("name", "keywords")


# ---------------------------------------------------------------------------
# scoped_catalog
# ---------------------------------------------------------------------------


def test_scoped_catalog_makes_entry_visible_then_resets():
    assert lookup("t1") is None
    with scoped_catalog(_items(T1)):
        assert lookup("t1") == CatalogEntry("工单打印机", ("工单",))
    assert lookup("t1") is None


def test_scoped_catalog_empty_is_noop():
    before = lookup("p1")
    with scoped_catalog([]):
        assert lookup("p1") == before
        assert lookup("t1") is None
    assert lookup("p1") == before


def test_scoped_catalog_identical_to_resident_products_is_allowed_and_keeps_them():
    with scoped_catalog(site.PRODUCTS.values()):
        assert [lookup(pid).name for pid in ("p1", "p2", "p3", "p4")] == [site.PRODUCTS[p].name for p in site.PRODUCTS]
    for pid, product in site.PRODUCTS.items():
        assert lookup(pid) == (product.name, tuple(product.keywords))


def test_scoped_catalog_conflict_with_resident_name_raises_and_leaves_state():
    with pytest.raises(ValueError):
        with scoped_catalog(_items(("p3", "冲突名称", site.PRODUCTS["p3"].keywords))):
            pytest.fail("scope must not be entered")  # pragma: no cover
    assert lookup("p3").name == "无线充电器"


def test_scoped_catalog_conflict_with_resident_keywords_raises():
    with pytest.raises(ValueError):
        with scoped_catalog(_items(("p3", "无线充电器", ("冲突关键词",)))):
            pytest.fail("scope must not be entered")  # pragma: no cover
    assert lookup("p3").keywords == ("无线", "充电器", "charger")


def test_scoped_catalog_conflict_does_not_leak_other_new_pids():
    with pytest.raises(ValueError):
        with scoped_catalog(_items(T1, ("p3", "冲突名称", ()))):
            pytest.fail("scope must not be entered")  # pragma: no cover
    assert lookup("t1") is None


def test_scoped_catalog_nested_inner_exit_keeps_outer_entries():
    with scoped_catalog(_items(T1)):
        with scoped_catalog(_items(T2)):
            assert lookup("t1").name == "工单打印机"
            assert lookup("t2").name == "审批终端"
        assert lookup("t2") is None
        assert lookup("t1").name == "工单打印机"
    assert lookup("t1") is None
    assert lookup("t2") is None


def test_scoped_catalog_inner_conflict_with_outer_raises_and_outer_survives():
    with scoped_catalog(_items(T1)):
        with pytest.raises(ValueError):
            with scoped_catalog(_items(("t1", "另一个名字", ("工单",)), T2)):
                pytest.fail("scope must not be entered")  # pragma: no cover
        assert lookup("t1").name == "工单打印机"
        assert lookup("t2") is None
    assert lookup("t1") is None


def test_scoped_catalog_inner_same_definition_as_outer_is_allowed():
    with scoped_catalog(_items(T1)):
        with scoped_catalog(_items(T1)):
            assert lookup("t1").name == "工单打印机"
        # inner exit must not remove what the outer scope registered
        assert lookup("t1").name == "工单打印机"
    assert lookup("t1") is None


def test_scoped_catalog_resets_after_exception_inside_scope():
    with pytest.raises(RuntimeError, match="boom"):
        with scoped_catalog(_items(T1)):
            assert lookup("t1") is not None
            raise RuntimeError("boom")
    assert lookup("t1") is None


def test_scoped_catalog_nested_exception_restores_outer_state():
    with scoped_catalog(_items(T1)):
        with pytest.raises(RuntimeError, match="inner"):
            with scoped_catalog(_items(T2)):
                raise RuntimeError("inner")
        assert lookup("t2") is None
        assert lookup("t1").name == "工单打印机"
    assert lookup("t1") is None


def test_scoped_catalog_entry_never_reaches_resident_layer():
    pid = "zz_ar035_scoped_only"
    with scoped_catalog(_items((pid, "仅作用域", ("仅",)))):
        assert lookup(pid) is not None
    assert lookup(pid) is None


# ---------------------------------------------------------------------------
# Isolation across asyncio tasks / threads
# ---------------------------------------------------------------------------


def test_scoped_catalog_isolated_between_concurrent_asyncio_tasks():
    seen: dict[str, list[str | None]] = {}

    async def worker(tag: str, name: str, own: asyncio.Event, other: asyncio.Event) -> None:
        samples: list[str | None] = []
        with scoped_catalog(_items(("t9", name, (name,)))):
            own.set()
            await other.wait()  # both scopes are open at the same time
            for _ in range(5):
                entry = lookup("t9")
                samples.append(entry.name if entry else None)
                await asyncio.sleep(0.005)
        samples.append(lookup("t9").name if lookup("t9") else None)
        seen[tag] = samples

    async def main() -> None:
        ev_a, ev_b = asyncio.Event(), asyncio.Event()
        await asyncio.gather(
            worker("a", "名称甲", ev_a, ev_b),
            worker("b", "名称乙", ev_b, ev_a),
        )

    asyncio.run(main())
    assert seen["a"] == ["名称甲"] * 5 + [None]
    assert seen["b"] == ["名称乙"] * 5 + [None]
    assert lookup("t9") is None


def test_scoped_catalog_asyncio_task_scope_not_visible_to_sibling_without_scope():
    observed: list[object] = []

    async def scoped(open_evt: asyncio.Event, done_evt: asyncio.Event) -> None:
        with scoped_catalog(_items(("t9", "仅我可见", ()))):
            open_evt.set()
            await done_evt.wait()

    async def bystander(open_evt: asyncio.Event, done_evt: asyncio.Event) -> None:
        await open_evt.wait()
        observed.append(lookup("t9"))
        done_evt.set()

    async def main() -> None:
        open_evt, done_evt = asyncio.Event(), asyncio.Event()
        await asyncio.gather(scoped(open_evt, done_evt), bystander(open_evt, done_evt))

    asyncio.run(main())
    assert observed == [None]


def test_scoped_catalog_isolated_between_concurrent_threads():
    barrier = threading.Barrier(2, timeout=10)
    results: dict[str, list[str | None]] = {}
    errors: list[BaseException] = []

    def worker(tag: str, name: str) -> None:
        try:
            samples: list[str | None] = []
            with scoped_catalog(_items(("t9", name, (name,)))):
                barrier.wait()  # both scopes are open at the same time
                for _ in range(5):
                    entry = lookup("t9")
                    samples.append(entry.name if entry else None)
                    threading.Event().wait(0.005)
                barrier.wait()  # neither leaves before the other finished sampling
            samples.append(lookup("t9").name if lookup("t9") else None)
            results[tag] = samples
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)
            barrier.abort()

    threads = [
        threading.Thread(target=worker, args=("a", "线程甲")),
        threading.Thread(target=worker, args=("b", "线程乙")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert not any(thread.is_alive() for thread in threads)
    assert errors == []
    assert results["a"] == ["线程甲"] * 5 + [None]
    assert results["b"] == ["线程乙"] * 5 + [None]
    assert lookup("t9") is None


def test_main_thread_scope_is_not_visible_in_new_thread():
    observed: list[object] = []

    def reader() -> None:
        observed.append(lookup("t1"))

    with scoped_catalog(_items(T1)):
        assert lookup("t1") is not None
        thread = threading.Thread(target=reader)
        thread.start()
        thread.join(timeout=10)
        assert not thread.is_alive()
        assert lookup("t1") is not None
    assert observed == [None]


def test_resident_layer_is_visible_in_new_thread():
    observed: list[object] = []

    def reader() -> None:
        observed.append(lookup("p3"))

    thread = threading.Thread(target=reader)
    thread.start()
    thread.join(timeout=10)
    assert observed == [CatalogEntry("无线充电器", ("无线", "充电器", "charger"))]
