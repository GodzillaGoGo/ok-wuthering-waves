from src.char.BaseChar import SwitchPriority
from src.char.Hiyuki import Hiyuki as NativeHiyuki

from .macro_kit import start_enable_watch, start_f_watch
from .rotation import Rotation


class Hiyuki(Rotation, NativeHiyuki):
    def reset_state(self):
        super().reset_state()
        self.opener_armed = True
        self.consecutive_sw_fails = 0
        # 内置非治疗角色默认 True, 换类时会被打回, 所以在这里重申(这条轴自己按处决)
        self.check_f_on_switch = False
        start_f_watch(self.task, self.logger)
        start_enable_watch(self.task, self.logger)

    # ==================== 队伍判定 ====================
    def do_perform(self):
        if not self.is_in_hls:
            return super().do_perform()
        if self.drive(self) is False:
            return super().do_perform()

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        """启动轴待跑时不让框架把绯雪切上来(宏自己切)。"""
        if self.is_in_hls and self.opener_pending():
            return SwitchPriority.NO
        return super().get_switch_priority(current_char, has_intro, target_low_con)

    def on_combat_end(self, chars):
        self.release_all()
        return super().on_combat_end(chars)
