"""Unified Agent Runtime: plan -> compiled skills -> replan -> LLM fallback."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

from .backend import SiteBackend, resolve_backend
from .browser import BrowserEnv
from .catalog_registry import scoped_catalog
from .hierarchical import run_hierarchy
from .planner import CatalogItem, PromoInfo, plan_instruction
from .rollout import StepRecord
from .skill_induction import TrajectoryRecorder, induce_skill
from .skill_library import (
    checkout_skill,
    register_induced_skill,
    run_skill,
    run_skill_hierarchy,
    save_induced_skills,
    update_quantity_skill,
)
from .tasks import TaskSpec
from .verifier import compute_progress


def _transform_targets(
    cart: Dict[str, int], expression: str
) -> Tuple[Dict[str, int], str]:
    current = {pid: int(qty) for pid, qty in cart.items()}
    if not current:
        return {}, "cart is empty"
    if expression == "double":
        targets = {pid: qty * 2 for pid, qty in current.items()}
    elif expression.startswith("set:"):
        try:
            value = int(expression.split(":", 1)[1])
        except ValueError:
            return {}, f"invalid transform: {expression}"
        targets = {pid: value for pid in current}
    elif expression.startswith("add:"):
        try:
            value = int(expression.split(":", 1)[1])
        except ValueError:
            return {}, f"invalid transform: {expression}"
        targets = {pid: qty + value for pid, qty in current.items()}
    else:
        return {}, f"unsupported transform: {expression}"
    if any(qty < 1 or qty > 9 for qty in targets.values()):
        return {}, f"transform exceeds site quantity range: {targets}"
    return targets, ""


async def _rollback_cart(env, backend: SiteBackend, changed, original, obs):
    compensated = 0
    for done_pid, original_qty in changed:
        compensation = await run_skill(
            env,
            update_quantity_skill(done_pid, original_qty, adaptive=True),
            initial_obs=obs,
        )
        obs = compensation.observation or await env.observe()
        restored = await backend.state()
        compensated += int(
            compensation.success
            and int((restored.get("cart") or {}).get(done_pid, 0)) == original_qty
        )
    return compensated, obs


async def run_cart_transform(
    env: BrowserEnv, spec: TaskSpec, *, backend: Optional[SiteBackend] = None
) -> Dict[str, Any]:
    """AR027: execute a cart-wide update as a real compensating transaction."""

    site = resolve_backend(env, backend)
    catalog = site.catalog()
    with scoped_catalog(catalog):
        return await _cart_transform(env, spec, site, catalog)


async def _cart_transform(
    env: BrowserEnv,
    spec: TaskSpec,
    backend: SiteBackend,
    catalog: List[CatalogItem],
) -> Dict[str, Any]:
    before = await backend.state()
    original = {pid: int(qty) for pid, qty in (before.get("cart") or {}).items()}
    targets = dict(spec.targets)
    obs = await env.observe()
    changed: List[Tuple[str, int]] = []
    actions: List[Dict[str, Any]] = []
    for pid, target in sorted(targets.items()):
        if original.get(pid, 0) == target:
            continue
        result = await run_skill(
            env,
            update_quantity_skill(pid, target, adaptive=True),
            initial_obs=obs,
        )
        actions.extend(result.actions)
        obs = result.observation or await env.observe()
        current_state = await backend.state()
        verified = (
            result.success
            and int((current_state.get("cart") or {}).get(pid, 0)) == target
        )
        if not verified:
            error = result.error or (
                f"verifier-confirmed mismatch: {pid} target={target}"
            )
            compensated, obs = await _rollback_cart(
                env, backend, changed, original, obs
            )
            return {
                "success": False,
                "spec": targets,
                "attempts": [
                    {
                        "attempt": 1,
                        "mode": "cart_transform",
                        "transform": spec.cart_transform,
                        "success": False,
                        "steps": len(actions),
                        "error": error,
                        "compensated": compensated,
                    }
                ],
                "steps": _skill_records(actions),
                "fallback": False,
                "transform": spec.cart_transform,
                "error": error,
                "compensated": compensated,
            }
        changed.append((pid, original.get(pid, 0)))

    if spec.require_checkout:
        checkout = await run_skill(
            env,
            checkout_skill(spec.promo),
            initial_obs=obs,
        )
        actions.extend(checkout.actions)
        obs = checkout.observation or await env.observe()
        state = await backend.state()
        progress = compute_progress(state, env.page_url_path, spec, catalog=catalog)
        if not checkout.success or not progress.success:
            if state.get("order"):
                await backend.cancel_order(state["order"]["id"])
            compensated, obs = await _rollback_cart(
                env, backend, changed, original, obs
            )
            return {
                "success": False,
                "spec": targets,
                "attempts": [
                    {
                        "attempt": 1,
                        "mode": "cart_to_order",
                        "transform": spec.cart_transform,
                        "success": False,
                        "steps": len(actions),
                        "error": checkout.error or "order verification failed",
                        "compensated": compensated,
                    }
                ],
                "steps": _skill_records(actions),
                "fallback": False,
                "transform": spec.cart_transform,
                "promo": spec.promo,
                "error": checkout.error or "order verification failed",
                "compensated": compensated,
            }

    state = await backend.state()
    progress = compute_progress(state, env.page_url_path, spec, catalog=catalog)
    return {
        "success": progress.success,
        "spec": targets,
        "attempts": [
            {
                "attempt": 1,
                "mode": "cart_transform",
                "transform": spec.cart_transform,
                "success": progress.success,
                "steps": len(actions),
                "compensated": 0,
            }
        ],
        "steps": _skill_records(actions),
        "fallback": False,
        "transform": spec.cart_transform,
    }


def _skill_records(actions: List[Dict[str, Any]]) -> List[StepRecord]:
    return [
        StepRecord(
            prompt="skill",
            prompt_ids=[],
            response_ids=[],
            old_logprobs=[],
            response_text="",
            action=action,
            exec_ok=True,
            error="",
            phi_before=0.0,
            phi_after=0.0,
            source="skill",
        )
        for action in actions
    ]


async def run_task(
    env: BrowserEnv,
    instruction: str,
    model,
    tokenizer,
    *,
    max_attempts: int = 2,
    semantic: bool = True,
    max_steps_per_subtask: int = 12,
    skill_retries: int = 0,
    enable_cart_transform: bool = True,
    enable_compound: bool = True,
    enable_self_healing: bool = True,
    learning_path: str = "",
    backend: Optional[SiteBackend] = None,
) -> Dict[str, Any]:
    """Execute one natural-language task with the full composed runtime.

    ``backend`` defaults to the local shop behind ``env.server``.  Its catalog
    is visible to every nested planner / verifier lookup for the whole run.
    """

    site = resolve_backend(env, backend)
    catalog = site.catalog()
    promos = site.promos()
    with scoped_catalog(catalog):
        return await _run_task(
            env,
            instruction,
            model,
            tokenizer,
            site,
            catalog,
            promos,
            max_attempts=max_attempts,
            semantic=semantic,
            max_steps_per_subtask=max_steps_per_subtask,
            skill_retries=skill_retries,
            enable_cart_transform=enable_cart_transform,
            enable_compound=enable_compound,
            enable_self_healing=enable_self_healing,
            learning_path=learning_path,
        )


async def _run_task(
    env: BrowserEnv,
    instruction: str,
    model,
    tokenizer,
    backend: SiteBackend,
    catalog: List[CatalogItem],
    promos: List[PromoInfo],
    *,
    max_attempts: int,
    semantic: bool,
    max_steps_per_subtask: int,
    skill_retries: int,
    enable_cart_transform: bool,
    enable_compound: bool,
    enable_self_healing: bool,
    learning_path: str,
) -> Dict[str, Any]:
    spec = plan_instruction(
        instruction,
        catalog,
        promos,
        enable_cart_transform=enable_cart_transform,
        enable_compound=enable_compound,
    )
    attempts: List[Dict[str, Any]] = []
    if spec is None:
        return {
            "success": False,
            "spec": None,
            "attempts": attempts,
            "steps": [],
            "fallback": False,
            "fallback_required": True,
        }

    if spec.cart_transform:
        current = await backend.state()
        targets, error = _transform_targets(
            current.get("cart") or {}, spec.cart_transform
        )
        if error:
            return {
                "success": False,
                "spec": {},
                "attempts": [],
                "steps": [],
                "fallback": False,
                "error": error,
                "transform": spec.cart_transform,
            }
        if spec.require_promo:
            prices = {item.pid: item.price for item in catalog}
            total = sum(prices.get(pid, 0) * qty for pid, qty in targets.items())
            promo = next((item for item in promos if item.code == spec.promo), None)
            if promo is None or total < promo.threshold:
                return {
                    "success": False,
                    "spec": targets,
                    "attempts": [],
                    "steps": [],
                    "fallback": False,
                    "error": (
                        f"promo preflight failed: total={total}, "
                        f"threshold={getattr(promo, 'threshold', None)}"
                    ),
                    "transform": spec.cart_transform,
                    "promo": spec.promo,
                    "preflight": True,
                }
        spec = replace(spec, targets=targets)
        return await _cart_transform(env, spec, backend, catalog)

    retries_used = 0
    for attempt in range(1, max_attempts + 1):
        rollout = await run_skill_hierarchy(
            env,
            spec,
            model,
            tokenizer,
            fallback=False,
            semantic=semantic,
            max_steps_per_subtask=max_steps_per_subtask,
        )
        attempts.append(
            {
                "attempt": attempt,
                "targets": dict(spec.targets),
                "success": rollout.success,
                "steps": rollout.total_steps,
                "final_progress": rollout.final_progress,
            }
        )
        if rollout.success:
            return {
                "success": True,
                "spec": dict(spec.targets),
                "attempts": attempts,
                "steps": rollout.steps,
                "fallback": False,
            }

        if retries_used < skill_retries and attempt < max_attempts:
            retries_used += 1
            attempts[-1]["mode"] = "retry"
            continue

        refreshed = backend.catalog()
        new_spec = plan_instruction(
            instruction,
            refreshed,
            promos,
            enable_cart_transform=enable_cart_transform,
        )
        if new_spec is None or new_spec.targets == spec.targets:
            break
        spec = new_spec

    if model is None:
        return {
            "success": False,
            "spec": dict(spec.targets),
            "attempts": attempts,
            "steps": [],
            "fallback": True,
            "fallback_required": True,
        }

    # Skill execution could not satisfy the task (or the plan stayed the same):
    # hand the current state to the LLM hierarchy.  AR034: when self-healing is
    # enabled, a successful fallback trajectory is generalised and registered so
    # the next identical operation runs with zero LLM calls.
    recorder = TrajectoryRecorder(env) if enable_self_healing else None
    rollout = await run_hierarchy(
        recorder or env,
        spec,
        model,
        tokenizer,
        repair=False,
        max_steps_per_subtask=max_steps_per_subtask,
        semantic=semantic,
    )
    healed_skill = ""
    builtin_operations = {"add", "search", "checkout", "update"}
    if (
        enable_self_healing
        and recorder is not None
        and rollout.success
        and spec.operation not in builtin_operations
        and recorder.records
    ):
        template = induce_skill(spec, recorder.records, catalog)
        register_induced_skill(
            spec.operation,
            template["steps"],
            name=str(template.get("name", "")),
        )
        healed_skill = str(template.get("name", ""))
        if learning_path:
            save_induced_skills(learning_path)
    attempts.append(
        {
            "attempt": len(attempts) + 1,
            "targets": dict(spec.targets),
            "success": rollout.success,
            "steps": rollout.total_steps,
            "final_progress": rollout.final_progress,
            "mode": "llm_fallback",
            "self_healing": bool(healed_skill),
            "healed_skill": healed_skill,
        }
    )
    return {
        "success": rollout.success,
        "spec": dict(spec.targets),
        "attempts": attempts,
        "steps": rollout.steps,
        "fallback": True,
        "self_healing": bool(healed_skill),
        "healed_skill": healed_skill,
    }


async def run_order_sequence(
    env: BrowserEnv,
    task: TaskSpec,
    model,
    tokenizer,
    *,
    semantic: bool = True,
    max_steps_per_subtask: int = 12,
    compensate: bool = False,
    backend: Optional[SiteBackend] = None,
) -> Dict[str, Any]:
    """Execute an ordered list of independent orders."""

    site = resolve_backend(env, backend)
    catalog = site.catalog()
    with scoped_catalog(catalog):
        return await _order_sequence(
            env,
            task,
            model,
            tokenizer,
            site,
            catalog,
            semantic=semantic,
            max_steps_per_subtask=max_steps_per_subtask,
            compensate=compensate or task.compensate_on_failure,
        )


async def _order_sequence(
    env: BrowserEnv,
    task: TaskSpec,
    model,
    tokenizer,
    backend: SiteBackend,
    catalog: List[CatalogItem],
    *,
    semantic: bool,
    max_steps_per_subtask: int,
    compensate: bool,
) -> Dict[str, Any]:
    attempts = []
    placed: List[str] = []
    for index, targets in enumerate(task.order_sequence):
        subtask = TaskSpec(
            task_id=f"{task.task_id}_order_{index}",
            level=5 if len(targets) > 1 else 4,
            goal=f"完成第 {index + 1} 笔订单",
            search_query=next(iter(targets)),
            targets=dict(targets),
            require_checkout=True,
        )
        before = await backend.state()
        before_ids = {order["id"] for order in before.get("orders", [])}
        rollout = await run_skill_hierarchy(
            env,
            subtask,
            model,
            tokenizer,
            fallback=False,
            semantic=semantic,
            max_steps_per_subtask=max_steps_per_subtask,
            reset=(index == 0),
        )
        attempts.append(
            {
                "order": index + 1,
                "targets": dict(targets),
                "success": rollout.success,
                "steps": rollout.total_steps,
            }
        )
        if rollout.success:
            after = await backend.state()
            placed.extend(
                order["id"]
                for order in after.get("orders", [])
                if order["id"] not in before_ids
            )
            continue

        if compensate:
            for order_id in placed:
                await backend.cancel_order(order_id)
        break
    state = await backend.state()
    progress = compute_progress(state, env.page_url_path, task, catalog=catalog)
    return {
        "success": progress.success,
        "orders": state.get("orders", []),
        "attempts": attempts,
        "steps": [],
    }
