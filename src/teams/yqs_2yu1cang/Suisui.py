from src.char.BaseChar import SwitchPriority
from src.char.Suisui import Suisui as NativeSuisui


class Suisui(NativeSuisui):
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
            # 【她就是启动宏的入场角色】: 把自己作为 entry_char 传进去, 宏的第一格
            # (穗穗 A1)直接发在场上的她身上, 不用切人
            self.logger.info('suisui: opener pending -> running it from here (she is the entry)')
            if macro.run_opener_from(self):
                return
            if not getattr(macro, 'pending_fast_recovery', False):
                self.logger.warning('yangqiansui opener aborted, falling back to the native rotation')
                return super().do_perform()
            actor = macro.sync_aborted_macro_actor()
            if actor is not None and actor is not self:
                if actor is macro:
                    macro.pending_fast_recovery = False
                return
        if getattr(macro, 'pending_fast_recovery', False):
            return macro.fast_recovery_handoff(self)
        return super().do_perform()

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        """启动轴待跑时返回 MUST —— 宏的第一格是她的普攻, 场上必须先是她。"""
        if self.is_in_yangqiansui:
            macro = self.macro()
            if macro is not None:
                if macro.opener_pending():
                    return SwitchPriority.MUST
                if (getattr(macro, 'pending_fast_recovery', False)
                        or getattr(macro, '_fast_recovery_in_progress', False)):
                    return SwitchPriority.NO
        return super().get_switch_priority(current_char, has_intro, target_low_con)
