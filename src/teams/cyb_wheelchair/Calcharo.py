import time

from src.char.Calcharo import Calcharo as BuiltinCalcharo

from .common import CybAxisMixin
from .profiles import profile_config


class Calcharo(CybAxisMixin, BuiltinCalcharo):
    OPENER_MODE = 'f0'
    INTRO_ANIM = 0.65

    def perform_f1(self):
        return self._run_turn()

    def perform_s1(self):
        return self._run_turn()

    def _run_turn(self):
        if not self.liberation_available():
            self._build_energy(stop_when_ready=True, max_s=4.5)
        if self._fire_echo(tries=1):
            self._dodge()
            self._observe_after(0.18)
        if self._fire_liberation(window=3.0):
            self._death_messenger_burst()
        else:
            self._build_energy(stop_when_ready=False, max_s=5.5)

        if self._try_f_break(tag='calcharo_end') and not self.task.in_team()[0]:
            self._require_team_hud()
        if self.resonance_available():
            self._fire_resonance(max_tries=1)
        self._exit_fill = 4.0
        return self._force_switch_to(self._find_teammate('Baizhi'), 's1')

    def _build_energy(self, *, stop_when_ready, max_s=4.5):
        if not self.wait_team_hud():
            return
        deadline = time.monotonic() + max_s
        heavy_used = False
        e_casts = 0
        while time.monotonic() < deadline and self.task.in_team()[0]:
            if stop_when_ready and self.liberation_available():
                return
            if e_casts < 3 and self.resonance_available():
                if self._fire_resonance(max_tries=1):
                    e_casts += 1
                    continue
            if not heavy_used and self.is_mouse_forte_full():
                self.heavy_click_forte(self.is_mouse_forte_full)
                heavy_used = True
                continue
            self._normal_chain(1)

    def _death_messenger_burst(self):
        config = profile_config(self.task)
        deadline = time.monotonic() + config['lib_burst_window_s']
        count = 0
        self._forte_deadline = deadline
        try:
            for _ in range(config['target_death_messengers']):
                fallback_at = time.monotonic() + config['dm_fallback_s']
                confirmed = False
                while time.monotonic() < deadline:
                    if self.is_mouse_forte_full():
                        confirmed = self.heavy_click_forte(self.is_mouse_forte_full)
                        break
                    if time.monotonic() >= fallback_at:
                        break
                    self._normal_chain(1)
                if not confirmed:
                    if time.monotonic() + 0.55 > deadline:
                        break
                    self._timed_heavy()
                count += 1
                if self._cyb_turn is not None:
                    self._cyb_turn['death_messengers'] = count
                    self._cyb_turn['timed_death_messengers'] += int(not confirmed)
                self.sleep(max(0, min(0.22, deadline - time.monotonic())), check_combat=False)
                self.task.next_frame()
        finally:
            self._forte_deadline = None
