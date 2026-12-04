"""Yangyang: Xuanling axis actions for the Cang and Yu follow-ups."""

from time import monotonic
from typing import Callable

from ..framework import ActionResult
from .suisui import attack_until, echo, liberation


def _cast_e(char, *, wait_ready_s: float = 0.0) -> ActionResult:
    task = char.task
    if wait_ready_s > 0:
        ready_before = bool(task.wait_until(char.resonance_available, time_out=wait_ready_s, settle_time=0))
    try:
        before_con = char.get_current_con()
    except Exception:
        before_con = 0.0
    before_forte = bool(char.is_forte_full())
    was_ready = bool(char.resonance_available())
    if wait_ready_s <= 0:
        ready_before = was_ready

    char.send_resonance_key()
    char.record_resonance_use()
    metrics = {"ready_before": ready_before, "was_ready": was_ready, "con_before": before_con,
               "forte_full_before": before_forte, "presses": 1}

    def state_changed():
        if not task.in_team()[0]:
            return False
        if was_ready and not char.resonance_available():
            metrics["resonance_became_unavailable"] = True
            return True
        con_after = char.get_current_con()
        forte_after = bool(char.is_forte_full())
        metrics.update(con_after=con_after, forte_full_after=forte_after)
        return con_after > before_con + 0.01 or forte_after != before_forte

    confirmed = bool(task.wait_until(state_changed, time_out=0.20, settle_time=0))
    if not confirmed and wait_ready_s > 0:
        # Retry once if the first press was absorbed by liberation recovery frames.
        char.send_resonance_key()
        metrics["presses"] = 2
        confirmed = bool(task.wait_until(state_changed, time_out=0.22, settle_time=0))
    return ActionResult(confirmed, "" if confirmed else "YangYangSp E sent; state change not confirmed",
                        cv_metrics=metrics)


def _skill(char, *, stage, mode, recovery_policy):
    return _cast_e(char, wait_ready_s=0.0)


def _four_normals(char, *, stage, mode, recovery_policy):
    char.continues_normal_attack(2.25)
    return ActionResult(False, "YangYangSp 4A input sent; hit count not confirmed")


def _enhanced_skill(char, *, stage, mode, recovery_policy):
    return _cast_e(char, wait_ready_s=0.45)


def _heavy(char, min_duration: float, max_duration: float, *, stop_on_airborne: bool = False) -> ActionResult:
    forte_before = bool(char.is_forte_full())
    seen_forte = forte_before
    forte_after = forte_before
    airborne_after = False
    elapsed = 0.0
    try:
        char.task.mouse_down()
        start = monotonic()
        while True:
            elapsed = monotonic() - start
            forte_now = bool(char.is_forte_full())
            seen_forte |= forte_now
            forte_after = forte_now
            if elapsed >= min_duration:
                if bool(char.is_con_full()):
                    break
                if stop_on_airborne and bool(char.flying()):
                    airborne_after = True
                    break
                if seen_forte and not forte_now:
                    break
            remaining = max_duration - elapsed
            if remaining <= 0:
                break
            char.sleep(min(0.1, remaining))
        if stop_on_airborne and not airborne_after:
            airborne_after = bool(char.flying())
    finally:
        try:
            char.task.mouse_up()
        finally:
            char.sleep(0.1, check_combat=False)
    return ActionResult(
        False,
        "YangYangSp heavy input sent; hit not confirmed",
        cv_metrics={
            "hold_s": elapsed,
            "forte_before": forte_before,
            "forte_after": forte_after,
            "airborne_after": airborne_after,
        },
    )


def _cang_heavy(char, *, stage, mode, recovery_policy):
    return _heavy(char, 1.25, 1.50, stop_on_airborne=False)


def _yu_heavy(char, *, stage, mode, recovery_policy):
    return _heavy(char, 1.55, 1.85, stop_on_airborne=True)


def _plunge(char, *, stage, mode, recovery_policy):
    if not char.flying():
        char.sleep(0.10)
    airborne = bool(char.flying())
    char.click()
    char.sleep(0.40)
    return ActionResult(False, "YangYangSp plunge input sent; hit not confirmed",
                        cv_metrics={"airborne_before": airborne, "airborne_after": bool(char.flying())})


def _three_normals(char, *, stage, mode, recovery_policy):
    confirmed = attack_until(char, char.is_con_full, 3.8, min_duration=0.8)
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
