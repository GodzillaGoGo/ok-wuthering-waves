from src.char.BaseChar import SwitchPriority
from src.char.Denia import Denia as NativeDenia

from .macro_kit import start_f_watch
from .rotation import Rotation


class Denia(Rotation, NativeDenia):
    """Denia holds the shared rotation driven by Qingxiao and Mornye."""

    def reset_state(self):
        super().reset_state()
        self.opener_armed = True
        # 物理 F 键监视, 说明见文件顶部 start_f_watch。挂在 task 上, 每个 task 只启一次;
        # 放这里是因为 reset_state 每次重读队伍都会跑, 而 __init__ 里设的字段会被
        # apply_team_char_classes 的 __dict__.update 打回内置值(线程是副作用, 不受影响,
        # 但顺手保证"只要队伍加载过就一定在监视")
        start_f_watch(self.task, self.logger)

    def do_perform(self):
        """本队里达妮娅【不驱动任何一段轴】—— 启动轴由清宵驱动, 循环轴由莫宁驱动。

        走到这里说明宏散了(切人失败/脱战重进), 那就打一小段普攻把场子交出去,
        让清宵或莫宁重新拿到入口。【不要在这里跑循环轴】: 循环轴的第一步假设
        莫宁刚变奏入场且在场上, 从达妮娅这里起跑一定错位。
        """
        if self.is_in_qing_cycle:
            self.logger.info(f'denia do_perform in qing cycle '
                             f'(opener pending={self.opener_pending()}) -> yielding the field')
            self.continues_normal_attack(0.6)
            return self.switch_next_char()
        return super().do_perform()

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        """本队里由宏直接按数字键切人, 框架的选人只在宏散掉之后才起作用。

        启动轴待跑时返回 NO —— 轴的第一个动作是清宵的 R, 达妮娅不该抢先上场。
        (框架至少还有清宵一个 MUST 候选, 不会因为这里返回 NO 就原地打转)
        """
        if self.is_in_qing_cycle and self.opener_pending():
            return SwitchPriority.NO
        return super().get_switch_priority(current_char, has_intro, target_low_con)

    def on_combat_end(self, chars):
        self.release_attack()
        self.poking = False
        return super().on_combat_end(chars)
