"""Yangyang: Xuanling axis actions for the Cang and Yu follow-ups."""

from typing import Callable

from ..framework import ActionResult
from .common import _resonance
from .suisui import attack_until, echo, liberation


def _skill(char, *, stage, mode, recovery_policy):
    return _resonance(char, 1)


def _four_normals(char, *, stage, mode, recovery_policy):
    char.continues_normal_attack(1.8)
    return ActionResult(False, "YangYangSp 4A input sent; hit count not confirmed")


def _enhanced_skill(char, *, stage, mode, recovery_policy):
    ready = bool(char.task.wait_until(char.resonance_available, time_out=0.6, settle_time=0))
    if not ready:
        return ActionResult(False, "YangYangSp enhanced E readiness not confirmed",
                            cv_metrics={"resonance_ready": False})
    return _resonance(char, 1)


def _heavy(char, duration):
    try:
        char.task.mouse_down()
        char.sleep(duration)
    finally:
        try:
            char.task.mouse_up()
        finally:
            char.sleep(0.1, check_combat=False)
    return ActionResult(False, "YangYangSp heavy input sent; hit not confirmed")


def _cang_heavy(char, *, stage, mode, recovery_policy):
    return _heavy(char, 1.2)


def _yu_heavy(char, *, stage, mode, recovery_policy):
    return _heavy(char, 1.3)


def _plunge(char, *, stage, mode, recovery_policy):
    if not char.flying():
        char.sleep(0.15)
    airborne = bool(char.flying())
    char.click()
    char.sleep(0.55)
    return ActionResult(False, "YangYangSp plunge input sent; hit not confirmed",
                        cv_metrics={"airborne_before": airborne, "airborne_after": bool(char.flying())})


def _three_normals(char, *, stage, mode, recovery_policy):
    confirmed = attack_until(char, char.is_con_full, 2.0)
    return ActionResult(confirmed, "" if confirmed else "YangYangSp concerto not confirmed",
                        cv_metrics={"con_full": confirmed})


YANGYANG_SP_ACTIONS: dict[tuple[str, str], Callable[..., ActionResult]] = {
    ("YangYangSp", "E"): _skill,
    ("YangYangSp", "4A"): _four_normals,
    ("YangYangSp", "ENHANCED_E"): _enhanced_skill,
    ("YangYangSp", "CANG_HEAVY"): _cang_heavy,
    ("YangYangSp", "Q"): echo,
    ("YangYangSp", "R"): liberation,
    ("YangYangSp", "YU_HEAVY"): _yu_heavy,
    ("YangYangSp", "PLUNGE_A"): _plunge,
    ("YangYangSp", "3A"): _three_normals,
}
