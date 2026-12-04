from src.char.BaseChar import SwitchPriority
from src.char.YangYangSp import YangYangSp as NativeYangYangSp

from .rotation import Rotation


class YangYangSp(Rotation, NativeYangYangSp):
    def do_perform(self):
        """本队里秧秧驱动两条轴。两条都在末尾处决(或等完后摇)后返回, 下一次框架调的还是她。"""
        if getattr(self.task, '_ww_macro_busy', False) and self.is_in_yangqiansui:
            return
        if not self.is_in_yangqiansui:
            return super().do_perform()
        blocked = self.opener_blocked_by()
        if blocked is None:
            # 走到这儿说明启动轴待跑但场上是秧秧(穗穗没被框架放上来) ——
            # perform_opener 里会先切回穗穗再开表
            if self.run_opener_from(self):
                return
        else:
            self.logger.info(f'yangqiansui: opener not pending ({blocked}), running the loop')
            if self.perform_loop(self):
                return
        actor = self.sync_aborted_macro_actor()
        if actor is not None and actor is not self:
            self.logger.warning(f'yangqiansui macro aborted with {actor.name} on field; returning to combat dispatch')
            return
        self.pending_fast_recovery = False
        self.logger.warning('yangqiansui macro aborted; falling back to the native YangYangSp rotation')
        return super().do_perform()

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        """宏散掉之后, 框架选人时秧秧优先 —— 她一上场轴就接上了。

        【启动轴待跑时反过来给 NO】: 启动宏的第一格是穗穗的 A, 场上得是穗穗才对得上,
        秧秧抢先上场会把整张表错开一格。失步恢复给 MUST，常规循环给 HIGH。
        """
        if self.is_in_yangqiansui:
            if self.opener_pending():
                return SwitchPriority.NO
            if getattr(self, 'pending_fast_recovery', False) or self._fast_recovery_in_progress:
                return SwitchPriority.MUST
            return SwitchPriority.HIGH
        return super().get_switch_priority(current_char, has_intro, target_low_con)

    def on_combat_end(self, chars):
        self.pending_fast_recovery = False
        self.release_attack()
        self.poking = False
        return super().on_combat_end(chars)
