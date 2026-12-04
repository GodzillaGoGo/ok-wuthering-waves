from src.char.BaseChar import SwitchPriority
from src.char.Chisa import Chisa as NativeChisa


class Chisa(NativeChisa):
    @property
    def is_in_yangqiansui(self) -> bool:
        return {c.name for c in self.task.chars if c} == {'Chisa', 'Suisui', 'YangYangSp'}

    def macro(self):
        """持宏的秧秧。【按能力找】: 秧秧那份自定义没启用时返回 None, 老老实实走原版。"""
        for char in self.task.chars:
            if char is None or char is self:
                continue
            if hasattr(char, 'perform_opener') and hasattr(char, 'quick_switch'):
                return char
        return None

    def do_perform(self):
        if getattr(self.task, '_ww_macro_busy', False) and self.is_in_yangqiansui:
            return
        if not self.is_in_yangqiansui:
            return super().do_perform()
        macro = self.macro()
        if macro is None:
            self.logger.warning('yangqiansui: YangYangSp custom code is off, '
                                'falling back to the native rotation')
            return super().do_perform()
        if macro.opener_pending():
            self.logger.info('chisa: opener pending -> handing the field over right away')
            return self.switch_next_char()
        if getattr(macro, 'pending_fast_recovery', False):
            return macro.fast_recovery_handoff(self)
        self.logger.info('chisa do_perform in yangqiansui team (macro fell apart) -> native rotation')
        return super().do_perform()

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        """启动轴待跑时返回 NO —— 开局场上得是穗穗, 千咲抢先上场会把整张表错开一格。

        【要写在 super() 之前】: 原版在有变奏时会返回 MUST。
        """
        if self.is_in_yangqiansui:
            macro = self.macro()
            if macro is not None and (macro.opener_pending()
                                      or getattr(macro, 'pending_fast_recovery', False)
                                      or getattr(macro, '_fast_recovery_in_progress', False)):
                return SwitchPriority.NO
        return super().get_switch_priority(current_char, has_intro, target_low_con)
