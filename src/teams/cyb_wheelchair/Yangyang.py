from src.char.Yangyang import Yangyang as BuiltinYangyang

from .common import CybAxisMixin


class Yangyang(CybAxisMixin, BuiltinYangyang):
    OPENER_MODE = 'f0'
    INTRO_ANIM = 0.70

    def perform_f1(self):
        return self._run_turn('f1')

    def perform_s1(self):
        return self._run_turn('s1')

    def _run_turn(self, next_mode):
        self._fire_resonance(max_tries=2)
        self._fire_liberation(window=2.5)
        self._normal_chain(2)
        if self.is_mouse_forte_full():
            self.heavy_click_forte(self.is_mouse_forte_full)
        self._normal_chain(2)
        self._fire_echo(tries=2)
        self._exit_fill = 4.5
        return self._force_switch_to(self._find_teammate('Calcharo'), next_mode)
