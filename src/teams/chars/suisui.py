"""Suisui axis actions, with reusable timed attack and skill adapters."""

from math import isfinite
from time import monotonic
from typing import Callable

from src.Labels import Labels

from ..framework import MODE_BOUNDED_RECOVERY, ActionResult
from .common import _echo, _liberation, _resonance


def attack_until(char, condition, duration):
    deadline = monotonic() + duration
    while not condition():
        remaining = deadline - monotonic()
        if remaining <= 0:
            return False
        char.click()
        char.sleep(min(0.1, remaining))
    return True


def echo(char, *, stage, mode, recovery_policy):
    return _echo(char)


def liberation(char, *, stage, mode, recovery_policy):
    recovery_key = "liberation_low_energy"
    rule = recovery_policy.get(recovery_key) if mode == MODE_BOUNDED_RECOVERY else None
    recovery_used = None
    if rule and rule.get("action") == "topup_normal" and rule.get("preserve_order") is True:
        budget = rule.get("max_seconds")
        if (type(budget) in (float, int) and isfinite(budget) and budget > 0
                and char.task.use_liberation and not char.task.in_liberation
                and not char.liberation_available() and not char.has_cd("liberation")):
            attack_until(char, char.liberation_available, budget)
            recovery_used = recovery_key
    result = _liberation(char)
    return ActionResult(result.verified, result.reason, recovery_used=recovery_used)


def _three_normals(char, *, stage, mode, recovery_policy):
    char.continues_normal_attack(1.1)
    return ActionResult(False, "Suisui 3A input sent; hit count not confirmed", cv_metrics={
        "forte2": bool(char.forte2_available()),
        "forte3": bool(char.forte3_available()),
    })


def _skill(char, *, stage, mode, recovery_policy):
    task = char.task
    if not task.find_one(Labels.suisui_e1):
        return _resonance(char, 1)

    was_ready = char.resonance_available()
    char.record_resonance_use()
    char.send_resonance_key()
    confirmed = bool(task.wait_until(
        lambda: task.in_team()[0] and (
            (was_ready and not char.resonance_available()) or not task.find_one(Labels.suisui_e1)
        ),
        time_out=0.25, settle_time=0,
    ))
    return ActionResult(confirmed, "" if confirmed else "Suisui E sent; skill transition not confirmed")


def _four_normals(char, *, stage, mode, recovery_policy):
    forte_ready = getattr(char, "forte3_available", None) or char.is_forte_full
    confirmed = attack_until(char, forte_ready, 3.2)
    return ActionResult(confirmed, "" if confirmed else "suisui forte3 not confirmed",
                        cv_metrics={"forte3": confirmed})


SUISUI_ACTIONS: dict[tuple[str, str], Callable[..., ActionResult]] = {
    ("Suisui", "3A"): _three_normals,
    ("Suisui", "E"): _skill,
    ("Suisui", "4A"): _four_normals,
    ("Suisui", "Q"): echo,
    ("Suisui", "R"): liberation,
}
