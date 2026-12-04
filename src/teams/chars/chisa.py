"""Chisa axis actions for short swaps and the chainsaw burst."""

from time import monotonic
from typing import Callable

from ..framework import ActionResult
from .common import _dodge, _resonance
from .suisui import attack_until, echo, liberation


def _normal(char, *, stage, mode, recovery_policy):
    char.continues_normal_attack(0.75)
    return ActionResult(False, "Chisa A input sent; hit not confirmed")


def _two_normals(char, *, stage, mode, recovery_policy):
    # In the burst, 2A must fill the red forte bar before enhanced E so chainsaw always triggers.
    if stage.id == "l4_chisa_burst":
        def ready_for_chainsaw():
            return bool(char.is_forte_full()) and char.get_current_con() >= 0.28

        confirmed = attack_until(char, ready_for_chainsaw, 1.85, min_duration=0.75)
        return ActionResult(confirmed, "" if confirmed else "Chisa forte not confirmed",
                            cv_metrics={"forte_full": bool(char.is_forte_full()),
                                        "concerto": char.get_current_con()})
    char.continues_normal_attack(1.75)
    return ActionResult(False, "Chisa 2A input sent; hit count not confirmed")


def _skill(char, *, stage, mode, recovery_policy):
    if stage is not None and stage.id == "l2_chisa_era" and bool(getattr(char, "has_intro", False)):
        # Wait for unexpected wave-refresh intro animation to land before casting E-R.
        char.sleep(0.55)
    return _resonance(char, 1)


def _echo(char, *, stage, mode, recovery_policy):
    if stage.id in ("o5_chisa_burst", "l4_chisa_burst") and bool(getattr(char, "has_intro", False)):
        char.sleep(0.45)
    return echo(char, stage=stage, mode=mode, recovery_policy=recovery_policy)


def _cancel_echo(char, *, stage, mode, recovery_policy):
    result = _dodge(char)
    char.sleep(0.18)
    return result


def _enhanced_skill(char, *, stage, mode, recovery_policy):
    if char.flying():
        char.wait_down(click=False)
    ready = bool(char.task.wait_until(char.is_forte_full, time_out=0.25, settle_time=0))
    before_con = char.get_current_con()
    char.send_resonance_key(down_time=1.2)
    char.record_resonance_use()
    forte_full_after = None
    con_delta = None

    def entered_chainsaw():
        nonlocal forte_full_after, con_delta
        if not char.task.in_team()[0]:
            return False
        forte_full_after = bool(char.is_forte_full())
        con_after = char.get_current_con()
        con_delta = con_after - before_con
        return (ready and not forte_full_after) or con_after > before_con + 0.01

    confirmed = bool(char.task.wait_until(entered_chainsaw, time_out=0.45, settle_time=0))
    return ActionResult(confirmed, "" if confirmed else "Chisa enhanced E transition not confirmed",
                        cv_metrics={"forte_ready_before": ready, "forte_full_after": forte_full_after,
                                    "con_delta": con_delta})


def _chainsaw_hold(char, *, stage, mode, recovery_policy):
    seen_full_forte = False
    finisher = False
    try:
        char.task.mouse_down()
        start = monotonic()
        while True:
            elapsed = monotonic() - start
            con_full = bool(char.is_con_full())
            if con_full:
                break
            forte_full = bool(char.is_forte_full())
            # Require at least 4.2s before treating forte loss as the chainsaw finisher so
            # mid-saw forte decay cannot abort the hold before the jump slash completes.
            finisher = elapsed >= 4.2 and seen_full_forte and not forte_full
            if finisher or elapsed >= 4.8:
                break
            seen_full_forte |= forte_full
            char.sleep(min(0.1, 4.8 - elapsed))
    finally:
        char.task.mouse_up()
    return ActionResult(con_full or finisher, "" if con_full or finisher else "Chisa saw finish not confirmed",
                        cv_metrics={"con_full": con_full, "hold_s": elapsed})


CHISA_ACTIONS: dict[tuple[str, str], Callable[..., ActionResult]] = {
    ("Chisa", "A"): _normal,
    ("Chisa", "2A"): _two_normals,
    ("Chisa", "E"): _skill,
    ("Chisa", "R"): liberation,
    ("Chisa", "Q"): _echo,
    ("Chisa", "DODGE"): _cancel_echo,
    ("Chisa", "ENHANCED_E"): _enhanced_skill,
    ("Chisa", "CHAINSAW_HOLD"): _chainsaw_hold,
}
