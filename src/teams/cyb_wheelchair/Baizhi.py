from src.char.Baizhi import Baizhi as BuiltinBaizhi

from .common import CybAxisMixin


class Baizhi(CybAxisMixin, BuiltinBaizhi):
    OPENER_MODE = 'f1'
    INTRO_ANIM = 0.65

    def perform_f1(self):
        return self._run_turn('f1', liberation_window=2.6, exit_fill=6.0)

    def perform_s1(self):
        return self._run_turn('s1', liberation_window=2.8, exit_fill=5.0)

    def _run_turn(self, next_mode, liberation_window, exit_fill):
        self._normal_chain(4)
        self._fire_resonance()
        self._fire_echo(tries=2)
        self._fire_liberation(window=liberation_window)
        self._exit_fill = exit_fill
        return self._force_switch_to(self._find_teammate('Yangyang'), next_mode)
