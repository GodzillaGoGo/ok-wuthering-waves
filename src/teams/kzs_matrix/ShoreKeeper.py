import time

from src.char.ShoreKeeper import ShoreKeeper as NativeShoreKeeper

from .common import KzsAxisMixin


class ShoreKeeper(KzsAxisMixin, NativeShoreKeeper):
    """ShoreKeeper rotation from the xiaoxi_v101 matrix baseline."""

    TAG = 'shorekeeper'

    # ================================================================ 守岸人这一棒
    #
    # 轴原文: 首轮「守 3ae」→「守 3a-Z闪-3a-Z-qR」; 循环「守 3ae-2a-Z」→「守 3a-Z-qR」。
    #
    # 【Z 必须在 R 之前】: 视频 52~54 秒作者自己打了红字标注「此处有失误: 守回路必须
    # 打出去后R」。回路(核心)满 5 层时按住普攻放出的核心被动会把场上的茧全催成蝶,
    # 蝴蝶命中才给协奏; 先 R 的话这些协奏就吃不到, 后面的延奏交不出去。
    #
    # 【她两次上场之间只隔 4 个节点】: 所以这里必须走按数字键的直切, 框架那条
    # 「满协奏下场 16 秒内不许切回来」的锁会正好卡住她第二次上场。
    #
    # 【开场她在场上时不能直接 3ae】: 轴的首轮第一棒是折枝 q(闪)R-3a, 不是守岸人。
    # 实测 2026-11-21 的三局都是从她开场, 前面漏掉折 f1 后整条轴错位一格。所以
    # 自然入场走 f0(只交接), f1(3ae) 只在被明确交接过来时才跑。
    OPENER_MODE = 'f0'
    INTRO_ANIM = 1.45        # QTE: 第 86F 前不响应输入、第 65F 前不能切人
    A_INTERVAL = 0.32
    A_TO_E = 0.12
    E_TO_A = 0.55            # E-地面 派生 40F, 演完才轮得到下一组普攻
    A_TO_HEAVY = 0.15
    GROUP1_A = 3             # 轴里的「3a」
    GROUP2_A = 2             # 轴里的「2a」
    HEAVY_TO_ECHO = 0.12
    ECHO_TO_LIB = 0.04
    FORTE_WAIT = 5.0         # 等核心满(长按提示)的上限, 期间继续补普攻
    FORTE_FILL_INTERVAL = 0.20
    E_CAST_TIMEOUT = 0.9
    E_RETRIES = 2
    ECHO_TRIES = 1
    ECHO_RETRY = 0.05
    LIB_WINDOW = 4.0
    LIB_RETRY = 0.15
    WHEELCHAIR_OPENER_MODE = 'wf0'
    FAST_INTRO_MODES = ('ws1',)

    def _reset_char_state(self):
        # 她登记的是 HEALER, BaseChar.__init__ 里 check_f_on_switch 已经是 False。
        # 再写一遍是防上游改默认值 —— 这条轴上没有要她按的处决
        self.check_f_on_switch = False
        # 原生 ShoreKeeper.switch_next_char() 里那两个记账字段: 队友的
        # shorekeeper_auto_dodge() 靠它们决定还能不能替人闪避。这里不走原生切人,
        # 所以自己维护 (见 _finish_qr)
        self.outrotime = -1
        self.dodge_count = 0

    def skip_combat_check(self):
        """大招演出期间照样算在战斗里: 她的大招有 3 秒以上全屏动画, HUD 全隐。"""
        return self.has_intro or self.flying()

    def switch_out(self, con_full=False):
        """满协奏离场时给全队开「替他闪避」窗口。

        原生 ShoreKeeper.switch_next_char() 里本来就有一段这个记账, 但本队走的是
        按数字键的直切, 绕开它了, 所以在 switch_out 这一层补上 —— 而 switch_out
        正好由 handoff_to() 带着 con_full 调, 拿到的就是「到底满没满」。
        """
        if con_full:
            self.outrotime = time.time()
            self.dodge_count = 5
        super().switch_out(con_full=con_full)

    # ------------------------------------------------------------------ 节点
    def perform_f0(self):
        """开场就在场上时只做交接: 轴的第一棒是折枝, 她按完 q(闪)R-3a 才轮到守 3ae。"""
        self._action_handoff('f0', 'Zhezhi.f1')
        self._force_switch_to(self._find_teammate('Zhezhi'), 'f1')

    def perform_f1(self):
        self._action_3ae('f1', 'Zhezhi.f2')
        self._force_switch_to(self._find_teammate('Zhezhi'), 'f2')

    def perform_f2(self):
        self._action_zigzag('f2', 'Carlotta.f2')
        self._force_switch_to(self._find_teammate('Carlotta'), 'f2')

    def perform_s1(self):
        self._action_3ae_2a_z('s1', 'Zhezhi.s2')
        self._force_switch_to(self._find_teammate('Zhezhi'), 's2')

    def perform_s2(self):
        self._action_3a_z_qr('s2', 'Carlotta.s1')
        self._force_switch_to(self._find_teammate('Carlotta'), 's1')

    # ------------------------------------------------------------------ 动作体
    def _action_3ae(self, tag, nxt):
        """3ae: 3 段普攻铺茧 + 攒核心, E 出来奶一口、撒 5 只蝴蝶 (协奏 +20/+10)。"""
        self.attack_chain(self.GROUP1_A, self.A_INTERVAL, last_interval=self.A_TO_E)
        ok = self.cast_resonance()
        self._skip_con_check = True
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok={ok} reason=done next={nxt}')

    def _action_3ae_2a_z(self, tag, nxt):
        """3ae-2a-Z: 3a -> E -> 2a -> 回路重击(核心被动, 把茧全催成蝶)。"""
        self.attack_chain(self.GROUP1_A, self.A_INTERVAL, last_interval=self.A_TO_E)
        ok = self.cast_resonance()
        self.sleep(self.E_TO_A)
        self.attack_chain(self.GROUP2_A, self.A_INTERVAL, last_interval=self.A_TO_HEAVY)
        heavy = self.forte_heavy()
        self._skip_con_check = True
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok={ok and heavy} '
                         f'reason=done next={nxt}')

    def _action_zigzag(self, tag, nxt):
        """3a-Z闪-3a-Z-qR: 两组「3a + 回路重击」, 第一组后面闪一下断后摇, 最后 Q + R。"""
        self.attack_chain(self.GROUP1_A, self.A_INTERVAL, last_interval=self.A_TO_HEAVY)
        self.forte_heavy(dodge=True)
        # 第一次 Z 后的闪避会把后摇带在空中; 第二组 3a 前先落一下地,
        # 否则普攻打不到核心, 第二次 Z 要等 2s+ (19:36/19:50 实测 2.0–2.1s)
        self.sleep(0.20, check_combat=False)
        self._normal_click()
        self.sleep(0.25, check_combat=False)
        # 第二组打 5a: 3a 只给 4 层核心, 第二段 Z 要等 1.6–2.1s;
        # 多打两下 A 换掉那段空等 (用户要求压时间)
        self.attack_chain(self.GROUP1_A + 2, self.A_INTERVAL, last_interval=self.A_TO_HEAVY)
        self.forte_heavy()
        self._finish_qr(tag, nxt)

    def _action_3a_z_qr(self, tag, nxt):
        """3a-Z-qR: 循环那一棒, 少打一组。"""
        self.attack_chain(self.GROUP1_A, self.A_INTERVAL, last_interval=self.A_TO_HEAVY)
        self.forte_heavy()
        self._finish_qr(tag, nxt)

    def _finish_qr(self, tag, nxt):
        """Q -> R 收工。R 之后这一段是「延珂」: 没满就补最多 1.0 秒普攻再走。"""
        self.sleep(self.HEAVY_TO_ECHO)
        self.fire_echo()
        self.sleep(self.ECHO_TO_LIB)
        ok = self.fire_liberation()
        if ok:
            # R 打完协奏必满 (日志 switch_out 每次都是 full con), 离场不再重读
            self._con_full_confirmed = True
        # 满协奏离场的记账在 switch_out() 里 (见那里的注释)
        self._exit_fill = 1.5
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok={ok} reason=done next={nxt}')

    # ------------------------------------------------------------------ 动作
    def cast_resonance(self):
        """E —— 发键后确认它真的进了冷却; 被受击打断就补一下普攻再重发。

        【不用 click_resonance】: 它内部按白色像素决定发不发键, 特效糊屏时会一路
        空转到超时; 这里要的只是「按下去了、真进冷却了」。
        """
        for attempt in range(self.E_RETRIES):
            self.check_combat()
            self.send_resonance_key()
            if self.task.wait_until(lambda: not self.resonance_available(),
                                    time_out=self.E_CAST_TIMEOUT):
                self.record_resonance_use()
                return True
            if attempt + 1 < self.E_RETRIES:
                self.logger.warning(f'{self.TAG}: E 第 {attempt + 1} 次没生效, 补普攻后重发')
                self.click()
                self.sleep(0.25)
        self.logger.warning(f'{self.TAG}: E 两次都没进冷却, 跳过')
        return False

    def perform_wf0(self):
        self._skip_con_check = True
        self._action_handoff('wf0', 'Carlotta.wf1')
        self._force_switch_to(self._find_teammate('Carlotta'), 'wf1')

    def perform_wf1(self):
        self._action_3ae('wf1', 'Zhezhi.wf1')
        self._force_switch_to(self._find_teammate('Zhezhi'), 'wf1')

    def perform_wf2(self):
        self._action_zigzag('wf2', 'Zhezhi.wf2')
        self._force_switch_to(self._find_teammate('Zhezhi'), 'wf2')

    def perform_ws1(self):
        self._action_3ae('ws1', 'Zhezhi.ws1')
        self._try_f_break(tag='ws1-postE')
        self._force_switch_to(self._find_teammate('Zhezhi'), 'ws1')

    def perform_ws2(self):
        self.forte_heavy()
        self._finish_qr('ws2', 'Zhezhi.ws2')
        self._force_switch_to(self._find_teammate('Zhezhi'), 'ws2')
