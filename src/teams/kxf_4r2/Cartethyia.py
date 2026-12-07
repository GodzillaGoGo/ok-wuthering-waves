from ok.device.interaction_methods.post_message import PostMessageInteraction

from src.char.Cartethyia import Cartethyia as NativeCartethyia

from .lshan_macro import LshanKxfMacroMixin
from .telemetry import record_cycle


class Cartethyia(LshanKxfMacroMixin, NativeCartethyia):
    def perform_opener(self, entry_char=None):
        return self._record_rotation('opener', super().perform_opener, entry_char)

    def perform_loop(self, entry_char=None):
        return self._record_rotation('loop', super().perform_loop, entry_char)

    def _record_rotation(self, kind, perform, entry_char):
        if not self.is_in_cart_cycle:
            return False
        if not isinstance(self.task.executor.interaction, PostMessageInteraction):
            raise RuntimeError('KXF requires the PostMessage interaction backend')
        with record_cycle(self, kind) as cycle:
            completed = perform(entry_char)
            if not completed:
                cycle['error'] = 'handoff_failed'
            return completed

    def on_combat_end(self, chars):
        try:
            self.release_attack()
        finally:
            self.poking = False
            self.cur = None
            result = super().on_combat_end(chars)
        return result
