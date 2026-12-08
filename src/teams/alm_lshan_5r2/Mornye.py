from ok.device.interaction_methods.post_message import PostMessageInteraction

from src.char.Mornye import Mornye as NativeMornye

from .lshan_macro import LshanAlmMacroMixin


class Mornye(LshanAlmMacroMixin, NativeMornye):
    def _require_postmessage(self):
        if not isinstance(self.task.executor.interaction, PostMessageInteraction):
            raise RuntimeError('ALM Lshan 5R2 requires the PostMessage interaction backend')

    def perform_opener(self, entry_char=None):
        self._require_postmessage()
        return super().perform_opener(entry_char)

    def perform_loop(self):
        self._require_postmessage()
        return super().perform_loop()

    def on_combat_end(self, chars):
        try:
            self.release_attack()
        finally:
            return super().on_combat_end(chars)
