"""Chisa axis actions for short swaps and the chainsaw burst."""

from time import monotonic
from typing import Callable

from ..framework import ActionResult
from .common import _dodge, _resonance
from .suisui import attack_until, echo, liberation


def _normal(char, *, stage, mode, recovery_policy):
    char.continues_normal_attack(0.45)
    return ActionResult(False, "Chisa A input sent; hit not confirmed")


def _two_normals(char, *, stage, mode, recovery_policy):
    # In the burst, 2A fills the red forte bar for the following enhanced E.
    if stage.id == "l4_chisa_burst":
        confirmed = attack_until(char, char.is_forte_full, 0.95)
        return ActionResult(confirmed, "" if confirmed else "Chisa forte not confirmed",
                            cv_metrics={"forte_full": confirmed})
    char.continues_normal_attack(0.95)
    return ActionResult(False, "Chisa 2A input sent; hit count not confirmed")


def _skill(char, *, stage, mode, recovery_policy):
    return _resonance(char, 1)


def _cancel_echo(char, *, stage, mode, recovery_policy):
    result = _dodge(char)
    char.sleep(0.18)
    return result


def _enhanced_skill(char, *, stage, mode, recovery_policy):
    if char.flying():
        char.wait_down(click=False)
    ready = char.task.wait_until(
        lambda: char.is_forte_full() and char.resonance_available(),
        time_out=0.6, settle_time=0,
    )
    if not ready:
        return ActionResult(False, "Chisa enhanced E readiness not confirmed",
                            cv_metrics={"enhanced_e_ready": False})

    char.send_resonance_key(down_time=1.2)
    char.record_resonance_use()
    forte_full = True
    resonance_ready = True

    def entered_chainsaw():
        nonlocal forte_full, resonance_ready
        if not char.task.in_team()[0]:
            return False
        forte_full = bool(char.is_forte_full())
        resonance_ready = bool(char.resonance_available())
        return not forte_full or not resonance_ready

    confirmed = bool(char.task.wait_until(entered_chainsaw, time_out=0.4, settle_time=0))
    return ActionResult(confirmed, "" if confirmed else "Chisa enhanced E transition not confirmed",
                        cv_metrics={"enhanced_e_ready": True, "forte_full": forte_full,
                                    "resonance_ready": resonance_ready})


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
            # Enhanced E can already have cleared the full-forte signal on entry.
            # Require an observed full bar during this hold to use its loss as evidence.
            finisher = elapsed >= 2.2 and seen_full_forte and not forte_full
            if finisher or elapsed >= 3.8:
                break
            seen_full_forte |= forte_full
            char.sleep(min(0.1, 3.8 - elapsed))
    finally:
        char.task.mouse_up()
    return ActionResult(con_full or finisher, "" if con_full or finisher else "Chisa saw finish not confirmed",
                        cv_metrics={"con_full": con_full, "hold_s": elapsed})


CHISA_ACTIONS: dict[tuple[str, str], Callable[..., ActionResult]] = {
    ("Chisa", "A"): _normal,
    ("Chisa", "2A"): _two_normals,
    ("Chisa", "E"): _skill,
    ("Chisa", "R"): liberation,
    ("Chisa", "Q"): echo,
    ("Chisa", "DODGE"): _cancel_echo,
    ("Chisa", "ENHANCED_E"): _enhanced_skill,
    ("Chisa", "CHAINSAW_HOLD"): _chainsaw_hold,
}
