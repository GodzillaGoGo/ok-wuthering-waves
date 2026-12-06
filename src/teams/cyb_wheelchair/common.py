"""Fixed CYB rotation, HUD recovery and background input."""

import time
from contextlib import suppress

from src.char.BaseChar import SwitchPriority
from src.Labels import Labels
from src.task.BaseCombatTask import NotInCombatException

from .profiles import profile_config
from .telemetry import record_turn


class CybAxisMixin:
    TEAM = frozenset(('Baizhi', 'Calcharo', 'Yangyang'))
    CON_CONFIRM_WAIT = 0.12
    WAVE_RESET_GRACE_TTL = 12.0
    SWITCH_TIMEOUT = 2.0
    INTRO_ANIM = 0.65

    _entry_mode = None
    _startup_done = False
    _last_active_at = None
    _force_switch_me = False
    _flat_switch_fallback = False
    _skip_con_check = False
    _con_full_confirmed = False
    _exit_fill = 0.0
    _cyb_turn = None
    _forte_deadline = None
    intro_pending = False
    handoff_source = None

    def _role(self, char):
        name = char.__class__.__name__
        return name if name in self.TEAM else getattr(char, 'name', name)

    def _is_target_team(self):
        chars = self.task.chars
        return len(chars) == 3 and {self._role(char) for char in chars} == self.TEAM

    def _find_teammate(self, class_name):
        return next((char for char in self.task.chars if self._role(char) == class_name), None)

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        if not self._is_target_team():
            return super().get_switch_priority(current_char, has_intro, target_low_con)
        if self._force_switch_me:
            return SwitchPriority.MUST
        if any(getattr(char, '_force_switch_me', False) for char in self.task.chars):
            return SwitchPriority.NO
        return SwitchPriority.NORMAL

    def do_perform(self):
        if not self._is_target_team():
            return super().do_perform()
        with record_turn(self) as turn:
            self._cyb_turn = turn
            try:
                return self._perform_turn()
            finally:
                self._cyb_turn = None

    def _perform_turn(self):
        entry = self._entry_mode
        mode = entry or ('s1' if self._startup_done else self.OPENER_MODE)
        self._entry_mode = None
        intro = self.has_intro or self.intro_pending
        self.has_intro = intro
        self.intro_pending = False
        source, self.handoff_source = self.handoff_source, None
        if self._cyb_turn is not None:
            self._cyb_turn.update(node=mode, entry='forced' if entry else 'natural',
                                  intro=intro, source=source)
        self.check_f_on_switch = False
        self._touch_team()
        if intro:
            elapsed = time.time() - self.last_switch_in_time
            remaining = self.INTRO_ANIM - elapsed if 0 <= elapsed <= 1.5 else self.INTRO_ANIM
            if remaining > 0:
                self._observe_after(remaining)
        return getattr(self, 'perform_' + mode)()

    def perform_f0(self):
        self._skip_con_check = True
        return self._force_switch_to(self._find_teammate('Baizhi'), 'f1')

    def _touch_team(self):
        now = time.monotonic()
        for char in self.task.chars:
            char._last_active_at = now

    def _clear_rotation(self):
        self._startup_done = False
        self._last_active_at = None
        self._entry_mode = None
        self.intro_pending = False
        self.handoff_source = None
        self.has_intro = False

    def reset_fixed_rotation(self, chars):
        for char in chars:
            if isinstance(char, CybAxisMixin):
                char._clear_rotation()
                char._clear_exit_state()
                char._force_switch_me = False

    def _clear_exit_state(self):
        self._exit_fill = 0.0
        self._con_full_confirmed = False
        self._skip_con_check = False

    def reset_state(self):
        super().reset_state()
        active = self._last_active_at
        if active is None or time.monotonic() - active > self.WAVE_RESET_GRACE_TTL:
            self._clear_rotation()
        self._clear_exit_state()
        self._force_switch_me = False

    def release_all(self):
        with suppress(Exception):
            self.task.mouse_up()
        with suppress(Exception):
            self.task.send_key_up(self.get_liberation_key())

    def on_combat_end(self, chars):
        try:
            self.reset_fixed_rotation(chars)
            super().on_combat_end(chars)
        finally:
            self.release_all()

    def _observe_after(self, duration):
        self.sleep(duration, check_combat=False)
        self.task.next_frame()

    def wait_team_hud(self):
        deadline = time.monotonic() + profile_config(self.task)['team_hud_wait']
        while not self.task.in_team()[0]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self._observe_after(min(0.08, remaining))
        return True

    def switch_to_index(self, index):
        deadline = time.monotonic() + self.SWITCH_TIMEOUT
        while time.monotonic() < deadline:
            visible, current, _ = self.task.in_team()
            if visible:
                if current == index:
                    return True
                self.task.send_key(index + 1, after_sleep=0)
            self._observe_after(0.12)
        visible, current, _ = self.task.in_team()
        return visible and current == index

    def handoff_to(self, target, has_intro):
        now = time.time()
        self.task.in_liberation = False
        self.switch_out(con_full=has_intro)
        target.is_current_char = True
        target.has_intro = has_intro
        target.has_sub_dps_intro = False
        target.intro_pending = has_intro
        target.handoff_source = self._role(self)
        target.last_switch_in_time = now
        if has_intro:
            self.task.add_freeze_duration(now, target.intro_motion_freeze_duration, -100)
            self.last_outro_time = now

    def _read_con_full(self):
        # BaseChar can short-circuit on cached full concerto. Read fresh HUD for both checks.
        self.current_con = self.task.get_current_con()
        return self.current_con == 1

    def get_current_con(self):
        if self._flat_switch_fallback:
            return min(self.current_con, 0.99)
        return super().get_current_con()

    def is_con_full(self):
        return not self._flat_switch_fallback and super().is_con_full()

    def wait_con_full(self, timeout=0.30):
        deadline = time.monotonic() + timeout
        while self.task.in_team()[0]:
            if self._read_con_full():
                self._observe_after(self.CON_CONFIRM_WAIT)
                if not self.task.in_team()[0]:
                    self.current_con = 0
                    break
                if self._read_con_full():
                    return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._observe_after(min(0.08, remaining))
        return False

    def _exit_intro(self):
        skip, confirmed, fill = self._skip_con_check, self._con_full_confirmed, self._exit_fill
        self._clear_exit_state()
        if skip:
            return False
        if confirmed or self.wait_con_full(timeout=0):
            return True
        deadline = time.monotonic() + fill
        while time.monotonic() < deadline and self.task.in_team()[0]:
            if not self.check_combat():
                break
            self._normal_chain(1)
            if self.wait_con_full(timeout=0):
                return True
        return False

    def _require_team_hud(self):
        if not self.wait_team_hud() and not self.task.in_team()[0]:
            raise NotInCombatException('team hud missing before switch')

    def _force_switch_to(self, target, mode):
        self._require_team_hud()
        if target is None:
            return self.switch_next_char()
        has_intro = self._exit_intro()
        if not self.task.in_team()[0]:
            self._require_team_hud()

        turn = self._cyb_turn
        if turn is not None:
            turn.update(next_target=self._role(target), next_mode=mode)
        if self.switch_to_index(target.index):
            self.handoff_to(target, has_intro)
        else:
            if not self.task.in_team()[0]:
                self._require_team_hud()
            target._force_switch_me = True
            # The framework also checks concerto as it retries. Keep a flat handoff flat.
            self._flat_switch_fallback = not has_intro
            try:
                self.switch_next_char(free_intro=has_intro)
            finally:
                self._flat_switch_fallback = False
                target._force_switch_me = False
            if not target.is_current_char:
                return False
            has_intro = target.has_intro
            target.intro_pending = has_intro
            target.handoff_source = self._role(self)

        target._entry_mode = mode
        if mode == 's1':
            for char in self.task.chars:
                char._startup_done = True
        self._touch_team()
        if turn is not None:
            turn['handoff_intro'] = has_intro
        return True

    def check_combat(self):
        if not self._is_target_team():
            return super().check_combat()
        task = self.task
        if task.in_team()[0] and task.check_health_bar():
            if not task.target_visible():
                task.middle_click(after_sleep=0)
            return True

        timeout = task.target_enemy_time_out
        task.target_enemy_time_out = min(timeout, 1.5)
        try:
            super().check_combat()
            return True
        except NotInCombatException:
            deadline = time.monotonic() + 2.5
            while task.in_team()[0] and time.monotonic() < deadline:
                task.middle_click(after_sleep=0)
                self._observe_after(min(0.25, deadline - time.monotonic()))
                if not task.in_team()[0] or time.monotonic() >= deadline:
                    break
                task.target_enemy_time_out = min(timeout, 1.5, deadline - time.monotonic())
                try:
                    # The native exception path can reset the combat flag before raising.
                    if getattr(task, '_in_combat', True) is False:
                        if task.target_visible() and task.in_combat():
                            return True
                    else:
                        super().check_combat()
                        return True
                except NotInCombatException:
                    continue
            raise
        finally:
            task.target_enemy_time_out = timeout

    def _f_break_prompt_ready(self):
        box = self.task.box_of_screen(0.2, 0.2, 0.75, 0.8, hcenter=True, vcenter=True)
        return (self.task.find_one('f_break', box=box, target_height=720, threshold=0.92)
                or self.task.find_one(Labels.f_break_full, threshold=0.92))

    def _try_f_break(self, tag='break'):
        if (not profile_config(self.task)['f_break'] or not self.task.in_team()[0]
                or not self._f_break_prompt_ready() or self.task.is_pick_f()):
            return False
        try:
            self.task.send_key('f', down_time=0.06, after_sleep=0)
            deadline = time.monotonic() + 1.80
            missing = 0
            while time.monotonic() < deadline:
                self._observe_after(min(0.08, deadline - time.monotonic()))
                if not self.task.in_team()[0]:
                    break
                missing = 0 if self._f_break_prompt_ready() else missing + 1
                if missing == 2:
                    break
            else:
                return False
            if self._cyb_turn is not None:
                self._cyb_turn['f_breaks'] += 1
            self.logger.info(f'{tag}: F break confirmed')
            return True
        finally:
            self.task.can_break = False

    def _tap_normal(self, hold=0.06):
        self._timed_heavy(hold)

    def _timed_heavy(self, hold=0.55):
        try:
            self.task.mouse_down()
            self.sleep(hold, check_combat=False)
        finally:
            self.task.mouse_up()

    def _normal_chain(self, count):
        for _ in range(count):
            self._tap_normal()
            self._observe_after(0.18)

    def heavy_click_forte(self, check_fun=None):
        if not self._is_target_team():
            return super().heavy_click_forte(check_fun)
        check_fun = check_fun or self.is_forte_full
        if not check_fun():
            return False
        timeout = 2.0
        if self._forte_deadline is not None:
            timeout = min(timeout, self._forte_deadline - time.monotonic())
        if timeout <= 0:
            return False
        try:
            self.task.mouse_down()
            return self.task.wait_until(lambda: not check_fun(), time_out=timeout)
        finally:
            self.task.mouse_up()

    def _fire_resonance(self, max_tries=2, retry=0.18):
        for _ in range(max_tries):
            if not self.resonance_available():
                return False
            self.send_resonance_key()
            self._observe_after(retry)
            if not self.resonance_available() or self.has_cd('resonance'):
                self.record_resonance_use()
                return True
        return False

    def _dodge(self):
        click = getattr(self.task, 'click', None)
        if callable(click):
            click(key='right')

    def _fire_liberation(self, window=2.2):
        self.task.in_liberation = False
        if not self.wait_team_hud():
            return False
        if self.flying():
            self._observe_after(0.30)
        deadline = time.monotonic() + window
        while self.task.in_team()[0]:
            if self.liberation_available():
                if self.click_liberation(wait_if_cd_ready=0.3, click_f=False):
                    return True
                if time.monotonic() >= deadline:
                    break
                self._observe_after(min(0.18, deadline - time.monotonic()))
                continue
            if time.monotonic() >= deadline:
                break
            self._normal_chain(1)
        return False

    def _fire_echo(self, tries=2, retry=0.14):
        for _ in range(tries):
            was_available = self.echo_available()
            self.send_echo_key()
            self.record_echo_use()
            self._observe_after(retry)
            if was_available and not self.echo_available():
                return True
        return False

    def _forte_heavy(self, wait_s=1.2, fallback_hold=0.55):
        deadline = time.monotonic() + wait_s
        while True:
            if self.is_mouse_forte_full() and self.heavy_click_forte(self.is_mouse_forte_full):
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._observe_after(min(0.08, remaining))
        if fallback_hold > 0:
            self._timed_heavy(fallback_hold)
        return False
