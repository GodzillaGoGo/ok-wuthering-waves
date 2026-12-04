"""Suisui axis actions, with reusable timed attack and skill adapters."""

from math import isfinite
from time import monotonic
from typing import Callable

from src.Labels import Labels

from ..framework import MODE_BOUNDED_RECOVERY, ActionResult
from .common import _echo, _liberation, _resonance


def attack_until(char, condition, duration, *, min_duration=0.0):
    start = monotonic()
    earliest = start + min_duration
    deadline = start + duration
    while True:
        if monotonic() >= earliest and condition():
            return True
        remaining = deadline - monotonic()
        if remaining <= 0:
            return False
        char.click()
        char.sleep(min(0.1, remaining))


def echo(char, *, stage, mode, recovery_policy):
    return _echo(char)


def liberation(char, *, stage, mode, recovery_policy):
    if getattr(char, "flying", None) and char.flying():
        char.wait_down(click=False)
    recovery_key = "liberation_low_energy"
    rule = recovery_policy.get(recovery_key) if mode == MODE_BOUNDED_RECOVERY else None
    recovery_used = None
    if rule and rule.get("action") == "topup_normal" and rule.get("preserve_order") is True:
        budget = rule.get("max_seconds")
        if (type(budget) in (float, int) and isfinite(budget) and budget > 0
                and char.task.use_liberation and not char.task.in_liberation
                and not char.liberation_available()):
            attack_until(char, char.liberation_available, budget)
            recovery_used = recovery_key
    if (char.task.use_liberation and not char.task.in_liberation
            and not char.liberation_available() and not char.has_cd("liberation")):
        char.task.wait_until(char.liberation_available, time_out=0.5, settle_time=0)
    result = _liberation(char)
    if (not result.verified and char.task.use_liberation and not char.task.in_liberation
            and char.liberation_available()):
        # Retry once if the first R press was absorbed by intro or skill recovery frames.
        char.sleep(0.25)
        result = _liberation(char)
    return ActionResult(result.verified, result.reason, recovery_used=recovery_used)


def _three_normals(char, *, stage, mode, recovery_policy):
    start = monotonic()
    metrics = {}

    def target_reached():
        forte2 = bool(char.forte2_available())
        forte3 = bool(char.forte3_available())
        concerto = char.get_current_con()
        metrics.update(forte2=forte2, forte3=forte3, concerto=concerto)
        return forte2 or forte3 or concerto >= 0.30

    attack_until(char, target_reached, 1.95, min_duration=1.35)
    metrics["elapsed_s"] = monotonic() - start
    return ActionResult(False, "Suisui 3A input sent; hit count not confirmed", cv_metrics=metrics)


def _skill(char, *, stage, mode, recovery_policy):
    is_loop_entry = stage is not None and stage.id == "l1_suisui_e"
    if is_loop_entry and bool(getattr(char, "has_intro", False)):
        # Let Suisui's intro animation land and grant intro concerto/energy before casting E.
        char.sleep(0.50)

    task = char.task
    if not task.find_one(Labels.suisui_e1):
        result = _resonance(char, 1)
    else:
        was_ready = char.resonance_available()
        char.record_resonance_use()
        char.send_resonance_key()
        confirmed = bool(task.wait_until(
            lambda: task.in_team()[0] and (
                (was_ready and not char.resonance_available()) or not task.find_one(Labels.suisui_e1)
            ),
            time_out=0.25, settle_time=0,
        ))
        result = ActionResult(confirmed, "" if confirmed else "Suisui E sent; skill transition not confirmed")

    if is_loop_entry:
        # Leave a brief settle window so E registers its concerto/particles before short-swapping.
        char.sleep(0.20 if bool(getattr(char, "has_intro", False)) else 0.35)
    return result


def _four_normals(char, *, stage, mode, recovery_policy):
    start = monotonic()
    metrics = {}
    read_forte3 = getattr(char, "forte3_available", None)

    def forte_ready():
        forte3 = bool(read_forte3 and read_forte3())
        forte_full = bool(char.is_forte_full())
        concerto = char.get_current_con()
        metrics.update(forte3=forte3, forte_full=forte_full, concerto=concerto)
        return forte3 or concerto >= 0.68

    is_loop_stage = stage is not None and stage.id == "l3_suisui_4aqr"
    max_duration = 3.5 if is_loop_stage else 3.4
    min_duration = 1.65 if is_loop_stage else 1.8
    confirmed = attack_until(char, forte_ready, max_duration, min_duration=min_duration)
    metrics["elapsed_s"] = monotonic() - start
    return ActionResult(confirmed, "" if confirmed else "Suisui full forte not confirmed", cv_metrics=metrics)


SUISUI_ACTIONS: dict[tuple[str, str], Callable[..., ActionResult]] = {
    ("Suisui", "3A"): _three_normals,
    ("Suisui", "E"): _skill,
    ("Suisui", "4A"): _four_normals,
    ("Suisui", "Q"): echo,
    ("Suisui", "R"): liberation,
}
