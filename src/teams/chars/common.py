"""Reusable BaseChar actions and HUD-confirmed, fixed-target switching."""

from __future__ import annotations

from dataclasses import replace
from math import isfinite
from time import time
from typing import Callable

from ..framework.engine import MODE_BOUNDED_RECOVERY, ActionResult, AxisIO, HandoffResult
from ..framework.telemetry import sample_hud_state


def _normal(char, count):
    for index in range(count):
        if index:
            char.sleep(0.1)
        char.normal_attack()
    return ActionResult(False, "normal attack input sent; hit not confirmed")


def _resonance(char, count):
    from src.char.BaseChar import BaseChar

    reasons = []
    for index in range(count):
        # Role-specific overrides can add inputs or use a different signature.
        pressed, _, animated = BaseChar.click_resonance(char, send_click=False, click_f=False)
        if not pressed:
            reasons.append(f"E #{index + 1} unavailable or not sent")
        elif not animated and char.resonance_available():
            reasons.append(f"E #{index + 1} sent; cooldown or animation not confirmed")
    return ActionResult(not reasons, ", ".join(reasons))


def _liberation(char):
    from src.char.BaseChar import BaseChar

    # BaseChar observes the liberation animation before reporting success.
    verified = BaseChar.click_liberation(char, send_click=False, click_f=False)
    return ActionResult(bool(verified), "" if verified else "liberation animation not confirmed")


def _echo(char):
    from src.char.BaseChar import BaseChar

    pressed = BaseChar.click_echo(char)
    verified = pressed and not char.echo_available()
    return ActionResult(bool(verified), "" if verified else "echo cooldown not confirmed")


def _heavy(char):
    from src.char.BaseChar import BaseChar

    BaseChar.heavy_attack(char)
    return ActionResult(False, "heavy attack input sent; outcome not confirmed")


def _dodge(char):
    char.task.click(key="right")
    return ActionResult(False, "dodge input sent; outcome not confirmed")


def _f_break(char):
    task = char.task
    if not task.check_f_break():
        return ActionResult(False, "F break prompt not confirmed")
    # The native f_break helper also clicks normal attack during its polling loop.
    task.send_key("f")
    task.can_break = False
    return ActionResult(False, "F break input sent; execution not confirmed")


_ACTIONS = {
    "A1": lambda char: _normal(char, 1),
    "A2": lambda char: _normal(char, 2),
    "E": lambda char: _resonance(char, 1),
    "EE": lambda char: _resonance(char, 2),
    "Z": _heavy,
    "R": _liberation,
    "Q": _echo,
    "DODGE": _dodge,
    "F_BREAK": _f_break,
}


class LiveAxisIO(AxisIO):
    """Use a task's existing character instances without changing native classes.

    Custom handlers receive the character and keyword arguments stage, mode and
    recovery_policy. They must return an ActionResult and respect the supplied
    recovery allowlist before performing additional inputs.
    """

    def __init__(self, task, *, switch_timeout_s: float = 2.5):
        if not isfinite(switch_timeout_s) or switch_timeout_s <= 0:
            raise ValueError("switch_timeout_s must be finite and positive")
        self.task = task
        self.switch_timeout_s = switch_timeout_s
        self._actions: dict[tuple[str, str], Callable[..., ActionResult]] = {}

    def register_action(self, actor: str, action: str, fn: Callable[..., ActionResult]):
        self._actions[actor, action] = fn

    def _find(self, actor):
        return next((char for char in self.task.chars if char is not None and char.name == actor), None)

    def _observed_char(self):
        in_team, index, _ = self.task.in_team()
        if in_team:
            return next((char for char in self.task.chars if char is not None and char.index == index), None)
        return None

    def _full_con(self, char):
        try:
            read_live = getattr(self.task, "is_con_full", None)
            if read_live is not None:
                return bool(read_live())
            return bool(char.is_con_full() or char.get_current_con() == 1)
        except Exception:
            return False

    def _set_current(self, active):
        for char in self.task.chars:
            if char is not None:
                char.is_current_char = char is active

    def _switch_to(self, target, current):
        # The native selector may pick another slot, send normal attacks or trigger F.
        start = self.now()
        last_send = start - 1
        full_con = False
        while self.now() - start < self.switch_timeout_s:
            observed = self._observed_char()
            if observed is target:
                self._record_switch(current, target, full_con)
                return True, full_con
            if observed is not None and observed is not current:
                break
            now = self.now()
            if observed is current and now - last_send >= 0.1:
                full_con = self._full_con(current)
                self.task.send_key(target.index + 1)
                last_send = now
            self.task.next_frame()
        return False, False

    def _record_switch(self, current, target, full_con):
        self.task.in_liberation = False
        self.task._apply_intro_flags(current, target, full_con)
        current.switch_out(con_full=full_con)
        self._set_current(target)
        target.last_switch_in_time = time()
        self.task._record_switch_chain(current, target, full_con)
        if full_con:
            self.task.add_freeze_duration(target.last_switch_in_time, target.intro_motion_freeze_duration, -100)
            current.last_outro_time = target.last_switch_in_time

    def select_actor(self, actor):
        target = self._find(actor)
        current = self._observed_char()
        if target is None or current is None:
            return False
        self._set_current(current)
        return current is target or self._switch_to(target, current)[0]

    def execute_action(self, actor, action, *, mode, recovery_policy, stage):
        char = self._find(actor)
        if char is None or self._observed_char() is not char:
            result = ActionResult(False, "action actor not confirmed")
        elif handler := self._actions.get((actor, action)):
            result = handler(char, mode=mode, recovery_policy=recovery_policy, stage=stage)
        elif handler := _ACTIONS.get(action):
            result = handler(char)
        else:
            result = ActionResult(False, f"unregistered action {action!r}")
        if not result.verified and result.frame is None:
            return replace(result, frame=getattr(self.task, "frame", None))
        return result

    def handoff(self, from_actor, to_actor, mode, *, engine_mode, recovery_policy, stage):
        current, target = self._find(from_actor), self._find(to_actor)
        if current is None or target is None or self._observed_char() is not current:
            return self._failed_handoff("handoff source or target not confirmed")
        if current is target:
            return HandoffResult(True) if mode == "short_swap" else self._failed_handoff("outro needs a different slot")
        recovery_used = None
        if mode == "outro" and engine_mode == MODE_BOUNDED_RECOVERY and not self._full_con(current):
            recovery_key = "outro_missing_concerto"
            rule = recovery_policy.get(recovery_key)
            if rule and rule.get("action") == "topup_normal" and rule.get("preserve_order") is True:
                budget = rule.get("max_seconds")
                if type(budget) in (float, int) and isfinite(budget) and budget > 0:
                    recovery_used = recovery_key
                    self._topup_concerto(current, budget)
        switched, full_con = self._switch_to(target, current)
        if not switched:
            return self._failed_handoff("target slot not confirmed", recovery_used=recovery_used)
        if mode == "outro" and not full_con:
            return self._failed_handoff("switched to target; full concerto not confirmed", recovery_used=recovery_used)
        if mode == "short_swap" and full_con:
            return self._failed_handoff("switched with full concerto on a short_swap", outro_confirmed=True)
        return HandoffResult(True, outro_confirmed=full_con, recovery_used=recovery_used)

    def _topup_concerto(self, current, budget):
        deadline = self.now() + budget
        while self._observed_char() is current and not self._full_con(current):
            remaining = deadline - self.now()
            if remaining <= 0:
                break
            current.click()
            current.sleep(min(0.1, remaining))

    def _failed_handoff(self, reason, *, outro_confirmed=False, recovery_used=None):
        return HandoffResult(False, outro_confirmed, reason, recovery_used=recovery_used,
                             frame=getattr(self.task, "frame", None))

    def sample_state(self, actor):
        char = self._find(actor)
        if char is not None and char is self._observed_char():
            return sample_hud_state(char)
        # The HUD belongs to the active slot. Avoid attributing it to a benched character.
        return {**sample_hud_state(None), "actor": actor, "slot": getattr(char, "index", None)}

    def release_inputs(self):
        # The only held input in the stock actions is BaseChar.heavy_attack's LMB.
        self.task.mouse_up()

