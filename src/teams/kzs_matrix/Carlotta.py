import time

from src.char.Carlotta import Carlotta as NativeCarlotta

from .common import KzsAxisMixin


class Carlotta(KzsAxisMixin, NativeCarlotta):
    """Carlotta rotation from the xiaoxi_v101 matrix baseline."""

    TAG = 'carlotta'

    # ================================================================ 珂莱塔这一棒
    #
    # 轴原文: 首轮「延珂 z-e1闪e2」/「延珂 Z-R」, 循环「延珂 z-e1闪e2」/「延珂 Z-R」。
    # 两段加起来正好把她的能量闭环走完 (帧表 3.7.13):
    #   变奏入场 +3 颗子弹、+30 能量 → 重击(z) +3 颗(满 6) → E1 再 +3(封顶 6)
    #   → E2 一次性清空 6 颗 = 60 能量 → 合计 90;
    #   下一次变奏入场再 +30 → 120 满 → 强化重击(Z, 末路见行) → R。
    # 所以第一次上场用【小写 z 普通重击】, 第二次才是【大写 Z 强化重击】。
    INTRO_ANIM = 1.18        # QTE 第 71F 前不响应输入、不能切人
    # f3/s2 首动作是 forte_heavy（会轮询等提示）: 入场只等 0.4s, 早按的键被 QTE 忽略
    FAST_INTRO_MODES = ('f3', 's2')
    HEAVY_HOLD = 0.45        # 普通重击按住的时长: 第 1F 就给 3 颗子弹, 后摇交给 E1 取消
    E1_TO_DODGE = 0.12       # E1 一按下就闪: 子弹在施放瞬间到手, 闪只断掉第 2 hit
    DODGE_TO_E2 = 0.30
    E2_TAIL = 0.10           # E2 伤害落地就切, 不再等演完 (用户 2026-11-21)
    FORTE_WAIT = 4.0         # 等灵萃满(长按提示)的上限, 期间继续补普攻攒能量
    FORTE_FILL_INTERVAL = 0.22
    # 强化重击 -> R。末路见行一共 6 段, 第 6 段(78F)才是主伤害(削韧 80.16),
    # 大招的中断优先级压得过它, 按早了后面几段直接没了。这个 1.90 是上一版实测
    # 定下来的值(中心 126F, 下界 116F, 第 6 段 90F 判定走完), 别往下压
    HEAVY_TO_LIB = 1.90
    LIB_WINDOW = 6.0
    LIB_RETRY = 0.12
    # ---- 大招 6 枪 (教学视频 25.5→37.8s) ----
    # 第 1 枪由 click_liberation 放出并等动画结束(约 2.7s); 之后还要再按 4 下普攻
    # 打第 2~5 枪, 第 6 枪(致死以终)在 R 后约 10s 自动起手。视频里:
    #   26.0–28.5 第 1 枪演出 / 29.0–34.5 四枪 / 35.5–37.8 收尾 (HUD 全隐)。
    # v3.1.1 在 R 后只补 2s 普攻就切人, 等于只打了第 1 枪, 教学视频的伤害全丢了。
    LIB_HOLD_WINDOW = 7.0          # 长按 R 等收尾的上限（用户 2026-11-21 指定打法）
    LIB_FINISH_MAX = 4.5           # 收尾演出上限（致死以终 190F + 时停）
    LIB_SHOTS = 6                  # 兜底：长按失效时最多按 6 下普攻
    LIB_SHOT_GAP = 1.35            # 兜底：逐下普攻的间隔
    ECHO_TRIES = 0           # 这一圈不用她的声骸 (轴里没有 Q)
    ECHO_RETRY = 0.15
    WHEELCHAIR_OPENER_MODE = 'wf1'

    def _reset_char_state(self):
        # 【必须写在 reset_state 里, 光写 __init__ 保不住】: CharFactory 换类时是先建新
        # 实例再 replacement.__dict__.update(内置实例.__dict__), 凡是「内置也有、我改了值」
        # 的字段都会被静默打回内置值。
        # press_w = 0 / char_zhezhi = None 压掉内置珂莱塔和内置折枝的「联动模式」——
        # 一旦 decide_teammate() 把 char_zhezhi 挂上, 内置 do_perform 会整段跳去另一条轴
        self.press_w = 0
        self.char_zhezhi = None
        # 她不是治疗, 内置值是 True; 不重申的话框架会在每次切人时替她按一下 F
        self.check_f_on_switch = False

    def decide_teammate(self):
        """压掉内置联动模式。见 _reset_char_state。"""
        self.press_w = 0
        self.char_zhezhi = None

    def wait_switch(self):
        """内置版会在入场后一直要求「先别切我」; 这条轴的切人时机是自己算好的。"""
        return False

    # ------------------------------------------------------------------ 节点
    def perform_f1(self):
        """首轮第 0 棒: 场上默认是珂莱塔(一号位), 而首轮要从折枝起手, 所以只做交接。

        【注意 f2 才是她的第一棒】: 首轮第 5 棒(延珂 z-e1闪e2)是 f2、第 7 棒(Z-R)是 f3。
        """
        self._action_handoff('f1', 'Zhezhi.f1')
        self._force_switch_to(self._find_teammate('Zhezhi'), 'f1')

    def perform_f2(self):
        self._action_bullets('f2', 'Zhezhi.f3')
        self._force_switch_to(self._find_teammate('Zhezhi'), 'f3')

    def perform_f3(self):
        self._action_burst('f3', 'Zhezhi.s1')
        self._force_switch_to(self._find_teammate('Zhezhi'), 's1')

    def perform_s1(self):
        self._action_bullets('s1', 'Zhezhi.s3')
        self._force_switch_to(self._find_teammate('Zhezhi'), 's3')

    def perform_s2(self):
        self._action_burst('s2', 'Zhezhi.s1')
        self._force_switch_to(self._find_teammate('Zhezhi'), 's1')

    # ------------------------------------------------------------------ 动作体
    def _action_bullets(self, tag, nxt):
        """z-e1闪e2: 重击拿 3 颗子弹 -> E1 再拿 3 颗 -> 闪避断第 2 hit -> E2 把 6 颗兑成 60 能量。"""
        if self.has_cd('resonance'):
            self.logger.warning(f'{self.TAG}: [{tag.upper()}] E 在冷却, 本节点跳过 z-e1闪e2')
        else:
            self.heavy_attack(self.HEAVY_HOLD)
            self.send_resonance_key()
            self.record_resonance_use()
            self.sleep(self.E1_TO_DODGE)
            self.dodge()
            self.sleep(self.DODGE_TO_E2)
            self.send_resonance_key()
            self.record_resonance_use()
            self.sleep(self.E2_TAIL)
        self._skip_con_check = True
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok reason=done next={nxt}')

    def _action_burst(self, tag, nxt):
        """Z-R: 强化重击(末路见行) -> 第 6 段出伤后 R -> 把大招 6 枪打完。

        教学视频里珂莱塔这一棒是站满大招的 (22.0–37.8s): 第 1 枪 2.5s、中间四枪 5.5s、
        第 6 枪收尾 2.5s。v3.1.1 只打第 1 枪就切人, 大招伤害丢了大半 (用户 2026-11-21 反馈)。
        """
        self.forte_heavy()
        self.sleep(self.HEAVY_TO_LIB)
        ok = self.fire_liberation()
        if ok:
            self.finish_liberation()
            # 用户 2026-11-21: 大招后补 e1闪e2-q, 再切人
            if not self.has_cd('resonance'):
                self.send_resonance_key()
                self.record_resonance_use()
                self.sleep(0.12, check_combat=False)
                self.dodge()
                self.sleep(0.30, check_combat=False)
                self.send_resonance_key()
                self.record_resonance_use()
                self.sleep(0.35, check_combat=False)
                self.fire_echo()
            # 大招打完协奏必满 (日志每次 switch_out 都是 full con), 离场不再重读
            self._con_full_confirmed = True
        # 大招 6 枪打完协奏基本就满了; 没满再补 1s, 保证「延折」交得出去
        self._exit_fill = 1.5
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok={ok} reason=done next={nxt}')

    def finish_liberation(self):
        """R 第 1 枪之后：长按 R 直到大招 6 枪打完、收尾 HUD 消失再恢复。

        用户 2026-11-21 指定：不要逐下点普攻等 1.35s，直接按住 R 让游戏自己连枪；
        19:36 实测逐下点要 8.5s（每枪之间白等 0.35s）。长按最多等 LIB_HOLD_WINDOW，
        没进收尾再退回逐下普攻的兜底。
        """
        first_end = time.time()
        # 第 1 枪收尾到第 2 枪之间约 0.5s (视频 28.5→29.0)
        self.sleep(0.45, check_combat=False)
        key = self.get_liberation_key()
        self.task.send_key_down(key)
        try:
            started = self.task.wait_until(lambda: not self.task.in_team()[0],
                                           time_out=self.LIB_HOLD_WINDOW,
                                           settle_time=0.05)
            if started:
                self.task.wait_until(lambda: self.task.in_team()[0],
                                     time_out=self.LIB_FINISH_MAX, settle_time=0.10)
                self.logger.info(f'{self.TAG}: 长按大招 6 枪打完并收尾 '
                                 f'({time.time() - first_end:.1f}s)')
                return True
        finally:
            self.task.send_key_up(key)
        self.logger.warning(f'{self.TAG}: 长按 R {self.LIB_HOLD_WINDOW:.0f}s 没等到收尾, '
                            f'改逐下普攻')
        return self._click_liberation_shots(first_end)

    def _click_liberation_shots(self, first_end):
        """兜底：长按 R 无效时，逐下普攻等 HUD 消失（第 5 下左右进收尾）。"""
        for i in range(self.LIB_SHOTS):
            self.click()
            if self.task.wait_until(lambda: not self.task.in_team()[0],
                                    time_out=self.LIB_SHOT_GAP, settle_time=0.05):
                self.task.wait_until(lambda: self.task.in_team()[0],
                                     time_out=self.LIB_FINISH_MAX, settle_time=0.10)
                self.logger.info(f'{self.TAG}: 大招收尾演出结束 (按了 {i + 1} 下, '
                                 f'{time.time() - first_end:.1f}s)')
                return True
        self.logger.warning(f'{self.TAG}: 兜底 {self.LIB_SHOTS} 下普攻后仍没收尾')
        return False

    def perform_wf1(self):
        ee = self._cast_ee(ready_timeout=2.0)
        self.sleep(0.10, check_combat=False)
        self._skip_con_check = True
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [WF1] exit: ee={ee} next=ShoreKeeper.wf1')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 'wf1')

    def perform_wf2(self):
        self._wheelchair_burst('wf2', 'ShoreKeeper.ws1')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 'ws1')

    def perform_ws1(self):
        self._wheelchair_burst('ws1', 'ShoreKeeper.ws1')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 'ws1')

    def _resonance_on_real_cd(self):
        """Distinguish real 14s E cooldown after E2 from Carlotta's <=3s E1->E2 sub-timer."""
        get_cd = getattr(self.task, 'get_cd', None)
        if callable(get_cd):
            cd = get_cd('resonance')
            if isinstance(cd, (int, float)):
                return cd >= 5.0
        return self.has_cd('resonance')

    def _cast_ee(self, ready_timeout=3.5, cast_timeout=1.4):
        deadline = time.time() + ready_timeout
        while self.has_cd('resonance'):
            remaining = deadline - time.time()
            if remaining <= 0:
                self.logger.warning(f'{self.TAG}: E 在 {ready_timeout:.1f}s 内未转好')
                return False
            self.check_combat()
            if deadline - time.time() > self.WHEELCHAIR_TAP_HOLD:
                self._tap_normal()
            self.sleep(max(0.0, min(0.18, deadline - time.time())), check_combat=False)
            self.task.next_frame()
        cast_deadline = time.time() + cast_timeout
        next_e = 0.0
        clicked = False
        while time.time() < cast_deadline:
            if not self.task.in_team()[0] or self._resonance_on_real_cd():
                break
            now = time.time()
            if now >= next_e:
                self.send_resonance_key()
                self.record_resonance_use()
                clicked = True
                next_e = now + 0.10
            self.sleep(0.05, check_combat=False)
            self.task.next_frame()
        return clicked

    def _wheelchair_burst(self, tag, nxt):
        self._cast_ee(ready_timeout=3.5)
        self.forte_heavy()
        self.sleep(self.HEAVY_TO_LIB)
        ok = self.fire_liberation(window=8.0)
        if ok:
            self.finish_liberation()
            if self._cast_ee(ready_timeout=0.4):
                if self._f_break_enabled():
                    self._tap_normal()
                    self.sleep(0.25, check_combat=False)
                    self._try_f_break(tag=f'{tag}-postEE', send_timeout=1.80)
            elif self._f_break_enabled():
                self._try_f_break(tag=f'{tag}-postR', send_timeout=1.40)
            self._con_full_confirmed = True
        self._exit_fill = 1.5
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok={ok} reason=done next={nxt}')
