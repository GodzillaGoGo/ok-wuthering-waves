from ok.device.interaction_methods.post_message import PostMessageInteraction

from src.char.Phrolova import Phrolova as NativePhrolova

from .lshan_macro import LshanFkwMacroMixin
from .telemetry import record_cycle


class Phrolova(LshanFkwMacroMixin, NativePhrolova):
    def perform_opener(self, entry_char=None):
        return self._record_rotation('opener', super().perform_opener, entry_char)

    def perform_loop(self, entry_char=None):
        return self._record_rotation('loop', super().perform_loop, entry_char)

    def _record_rotation(self, kind, perform, entry_char):
        if not self.is_in_phro_cycle:
            return False
        if not isinstance(self.task.executor.interaction, PostMessageInteraction):
            raise RuntimeError('FKW requires the PostMessage interaction backend')
        with record_cycle(self, kind) as cycle:
            completed = perform(entry_char)
            if not completed:
                cycle['error'] = 'handoff_failed'
            return completed

    def seg_cantarella(self, can):
        result = super().seg_cantarella(can)
        # The reference handoff already sets has_intro from Cantarella's concerto.
        self._can_con_full = self.cur is self and bool(self.has_intro)
        return result

    def on_combat_end(self, chars):
        try:
            self.release_attack()
        finally:
            self.poking = False
            self.cur = None
            self.prehold_at = None
            self.can_buff_at = None
        return super().on_combat_end(chars)
