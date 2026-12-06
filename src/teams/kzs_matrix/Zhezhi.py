import time

from src.char.Zhezhi import Zhezhi as NativeZhezhi

from .common import KzsAxisMixin


class Zhezhi(KzsAxisMixin, NativeZhezhi):
    """Zhezhi rotation from the xiaoxi_v101 matrix baseline."""

    TAG = 'zhezhi'
    WHEELCHAIR_OPENER_MODE = 'wf0'

    # ================================================================ 折枝这一棒
    #
    # 轴原文: 首轮「折 q(闪)R-3a」→「折 3a」（两棒）→「折 e-a闪-e闪e跳e跳」;
    #         循环「折 R-3a」→「折 e-a-q闪」→「折 e-a闪-e闪e跳e跳」。
    # 她一圈上场三次: 两次是「R + 3a」这种短棒(攒灵韵/交大力), 一次是 E 连段。
    # 灵韵只有常态攻击和变奏入场能给 (90 点满), 所以轴里那两处 3a 不是凑数。
    INTRO_ANIM = 1.00        # QTE: 第 60F 触发上一角色延奏, 第 66F 才出手
    A3_COUNT = 3
    A_INTERVAL = 0.40        # A1/A2/A3 派生 37F/45F/60F, 点按有缓存, 不必等满
    R_TO_A = 0.20            # 大招演完 -> 第一下普攻
    E_CAST_TIMEOUT = 0.6           # E1 的冷却确认; 再长会白按, 构形也跟着晚
    E_TO_A = 0.25            # E1 之后隔这么久短按普攻才能接出「重击·构形」
    A_TO_DODGE = 0.35              # 构形前摇 ~0.3s, 0.15s 闪会把构形取消
    HEAVY_HOLD = 0.45              # Z 重击按住时长 (用户 2026-11-22: a闪 -> Z)
    Z_TO_E = 0.35                  # 重击后摇/鹤影落地后再发 E
    E_TO_CANCEL = 0.35             # E 后多久接闪/跳 (让伤害结算再取消)
    CANCEL_TO_E = 0.15             # 闪/跳后多久接下一发 E
    JUMP_GAP = 0.12                # 最后一跳前后的间隔
    A_TO_ECHO = 0.15
    ECHO_TO_DODGE = 0.12
    # ---- E 连段 (E1 -> 构形 -> E2 -> E2 -> E3) ----
    # 0 链没有 E4, 轴里的 4 个 e 是 E1 + 3 下 (鹤影只有 3 只, E3 之后没影可瞬移)。
    # 2026-11-21 实测日志: 旧版拿「强化E 高亮暗下去」判结束, 高亮只在 E1 后闪 0.07s
    # 就归零, 结果 0.94s 里发了 4 下、只有 1 个 E2 生效, 协奏只拿到 27.25 点;
    # 一整段应拿 53.69 点 (E1 8 + 构形 6.69 + E2/E2/E3 各 13)。
    # 改法: 不再猜哪一下生效, 在 3.5 游戏秒的窗口里按 0.2s 间隔持续发 E ——
    # 输入缓存只有 0.2s, 密集发键才能保证每段动画结束时手上正好有一下;
    # E1 在 6s 冷却里、3 只鹤影用完就没得放, 窗口内多发不会多打出一段。
    DODGE_TO_E = 0.10             # 闪避动作收尾, 先站稳再开始连段
    E2_INTERVAL = 0.10            # 连段期间的发键间隔 (小于输入缓存 0.2s)
    E_CHAIN_WINDOW = 2.5          # 窗口 (游戏秒): E2 57F + E2 57F + E3 53F ≈ 2.8s + 余量
    E_CHAIN_MIN_FULL = 2.00       # 至少打到 E3 落地附近, 再允许「协奏满就收手」
    E_CHAIN_TAIL = 0.0            # 3e 一结束就接普攻/切人，不再空等收尾
    # 轴里那两下「跳」: 连段期间起跳拿无敌帧躲弹(原生写法也是每 0.4 秒跳一次),
    # 跳会把 E1 的鹤影放到空中, 于是 E2 会瞬移上去 —— 轴里「e-a闪-e闪e跳e跳」的
    # 跳就是这个意思。不想要跳时把这个开关关掉即可
    # 20:17 用户反馈「折枝原地跳」: 跳会取消 E2/E3 的施放, 协奏更少, 还会把后摇带在空中。
    # 轴里的「e跳e跳」暂时关掉, 只保留地面连段; 需要无敌帧时把开关打开即可。
    E_CHAIN_JUMP = False
    E_CHAIN_JUMP_EVERY = 0.95
    LIB_WINDOW = 3.0
    LIB_RETRY = 0.12
    ECHO_TRIES = 1
    ECHO_RETRY = 0.05
    FORTE_WAIT = 3.0
    FORTE_FILL_INTERVAL = 0.22

    def _reset_char_state(self):
        # 内置折枝和内置珂莱塔的「联动模式」开关, 一直按 None 压着
        self.char_carlotta = None
        self._resonance_blue = False
        self.check_f_on_switch = False

    # ------------------------------------------------------------------ 节点
    def perform_f1(self):
        self._action_echo_open('f1', 'ShoreKeeper.f1')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 'f1')

    def perform_f2(self):
        self._action_3a('f2', 'ShoreKeeper.f2')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 'f2')

    def perform_f3(self):
        self.landing_settle()
        self._action_e_chain('f3', 'Carlotta.f3')
        self._force_switch_to(self._find_teammate('Carlotta'), 'f3')

    def perform_s1(self):
        self._action_ult_open('s1', 'ShoreKeeper.s1')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 's1')

    def perform_s2(self):
        self._action_e_echo('s2', 'ShoreKeeper.s2')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 's2')

    def perform_s3(self):
        self.landing_settle()
        self._action_e_chain('s3', 'Carlotta.s2')
        self._force_switch_to(self._find_teammate('Carlotta'), 's2')

    # ------------------------------------------------------------------ 动作体
    def _action_echo_open(self, tag, nxt):
        """q(闪)R-3a: 声骸先挂上, 再开大, 最后 3 下普攻垫灵韵。"""
        # 脱手声骸: q 之后不用闪取消, 直接 R (用户 2026-11-22)
        self.fire_echo()
        ok = self.fire_liberation()
        # 大招结束后的落地: 只给 0.35s + 一下普攻, 不再 wait_down 空耗
        self.settle_after_ult()
        self.sleep(self.R_TO_A)
        self.attack_chain(self.A3_COUNT + 1, self.A_INTERVAL)
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok={ok} reason=done next={nxt}')

    def _action_ult_open(self, tag, nxt):
        """R-4a: 循环首棒。大招 30 秒的状态刚好盖住这一圈。"""
        ok = self.fire_liberation()
        self.settle_after_ult()
        self.sleep(self.R_TO_A)
        # 用户 2026-11-22: 循环 R-3a 也改 4a
        self.attack_chain(self.A3_COUNT + 1, self.A_INTERVAL)
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok={ok} reason=done next={nxt}')

    def _action_3a(self, tag, nxt):
        """4a: 只垫灵韵, 多打一下再走 (用户 2026-11-22: 3a 最后一击老被切人截断)。"""
        self.attack_chain(self.A3_COUNT + 1, self.A_INTERVAL)
        self._skip_con_check = True
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok reason=done next={nxt}')

    def _quick_e(self):
        self.send_resonance_key()
        self.record_resonance_use()

    def _action_e_chain(self, tag, nxt):
        """e-Z-e闪-e跳-e跳: E1 -> Z(重击) -> E2 -> 闪 -> E2 -> 跳 -> E3 -> 跳。

        用户 2026-11-22: 不再连续发 E, 回到文字轴的闪/跳取消；a闪 已改成 Z。
        """
        self.cast_e1()
        self.sleep(self.E_TO_A)
        self.heavy_attack(self.HEAVY_HOLD)      # Z
        self.sleep(self.Z_TO_E)
        self._quick_e()                         # E2
        self.sleep(self.E_TO_CANCEL)
        self.dodge()                            # 闪
        self.sleep(self.CANCEL_TO_E)
        self._quick_e()                         # E2
        self.sleep(self.E_TO_CANCEL)
        self.task.jump(after_sleep=0.01)        # 跳
        self.sleep(self.CANCEL_TO_E)
        self._quick_e()                         # E3
        self.sleep(self.JUMP_GAP)
        self.task.jump(after_sleep=0.01)        # 跳
        self.sleep(self.JUMP_GAP)
        if self.is_con_full():
            self._con_full_confirmed = True
        else:
            # 协奏没满才补平A, 一下一下点, 一满就停
            for _ in range(3):
                self.click()
                self.sleep(0.22, check_combat=False)
                if self.is_con_full():
                    self._con_full_confirmed = True
                    break
        self._exit_fill = 2.5
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok reason=done next={nxt}')

    def _action_e_echo(self, tag, nxt):
        """e-a-q闪: E1 -> 重击·构形 -> 声骸 -> 闪避走人。"""
        self.cast_e1()
        self.sleep(self.E_TO_A)
        # 用户 2026-11-22: a 改成连段两下 a
        self.click()
        self.sleep(self.A_INTERVAL)
        self.click()
        self.sleep(0.38)
        self.sleep(self.A_TO_ECHO)
        # 脱手声骸: q 之后不用闪
        self.fire_echo()
        self._skip_con_check = True
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: ok reason=done next={nxt}')

    # ------------------------------------------------------------------ 动作
    def settle_after_ult(self):
        """大招结束后的落地 + 3a 起手：只等 0.35s、点一下，不再用 wait_down 空耗。

        19:24 实测：flying() 在地面也会读成 True（滑翔翼 UI 不在时白色占比是 0），
        wait_down() 会在平地上连点 1.5–2.5s，把「满协奏 → 切人」硬生生拖慢。
        固定 0.35s 落地 + 1 下普攻（空中就是下落攻击），总上限约 0.55s。
        """
        self.sleep(0.25, check_combat=False)
        self.click()
        self.sleep(0.15, check_combat=False)

    def landing_settle(self):
        """从珂的 E2 空中切过来时, 折会在空中出现 ~0.4s; 先落地/垫一下再 E1。

        21:26 录像 22.36 折在高处出现、22.94 才落地; 期间按 E1 会让整段 E 链
        在空里打完, 构形/鹤影结算不全, 协奏就差一截 (用户 2026-11-21 指出的问题)。
        """
        self.sleep(0.22, check_combat=False)
        self.click()
        self.sleep(0.10, check_combat=False)

    def cast_e1(self):
        """一下 E1。走 click_resonance 而不是裸发键 —— 它会等技能真的进冷却再返回。

        send_click=False: 这条轴上 E 前后都不想插普攻, 插了会把连段带歪。
        """
        # 只发一下、确认 0.10s: click_resonance 要等冷却识别(0.6s)才返回,
        # 会把后面的构形普攻拖到 E1 后 1.0s 以上, 时快时慢 (21:03/21:14 协奏忽满忽差)。
        self.send_resonance_key()
        self.record_resonance_use()
        self.sleep(0.10, check_combat=False)
        return True

    def cast_e_chain(self):
        """在固定窗口里持续发 E，把 E2/E2/E3 串完（见上面常量那段的账）。

        不读高亮判据: 2026-11-21 的日志里它只在 E1 后亮 0.07 秒，拿它当结束条件
        会让连段提前收手。这里按 0.2s 间隔发到 3.5 游戏秒窗口结束 —— 输入缓存
        只有 0.2s，密集发键才能保证每段动画结束的一刻手上正好有一下。
        E1 在 6s 冷却里、3 只鹤影用完就没得放，多发不会多打出一段。
        """
        start = time.time()
        n = 0
        broke_full = False
        next_jump = time.time() + self.E_CHAIN_JUMP_EVERY
        while self.time_elapsed_accounting_for_freeze(start) < self.E_CHAIN_WINDOW:
            self.check_combat()
            self.send_resonance_key()
            n += 1
            # 最后 1.1s 不再跳: 让 E3 在地面收尾, 省掉落地和滑翔翼
            if (self.E_CHAIN_JUMP and time.time() >= next_jump
                    and self.time_elapsed_accounting_for_freeze(start)
                    < self.E_CHAIN_WINDOW - 1.1):
                self.task.jump(after_sleep=0.01)
                next_jump = time.time() + self.E_CHAIN_JUMP_EVERY
            self.sleep(self.E2_INTERVAL)
            # 协奏已经满了就不用再空转到窗口结束 (19:36 实测多等 0.5-0.7s)
            if (self.time_elapsed_accounting_for_freeze(start) >= self.E_CHAIN_MIN_FULL
                    and self.is_con_full()):
                broke_full = True
                break
        used = self.time_elapsed_accounting_for_freeze(start)
        self.logger.info(f'{self.TAG}: E 连段发键 {n} 次 / {used:.2f}s '
                         f'(窗口 {self.E_CHAIN_WINDOW:.1f}s)')
        self.sleep(self.E_CHAIN_TAIL)
        return n, broke_full

    def perform_wf0(self):
        self._skip_con_check = True
        self._action_handoff('wf0', 'Carlotta.wf1')
        self._force_switch_to(self._find_teammate('Carlotta'), 'wf1')

    def perform_wf1(self):
        self._wheelchair_bank_forte('wf1', 'ShoreKeeper.wf2')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 'wf2')

    def perform_wf2(self):
        self._wheelchair_ea_eee_rq('wf2', 'Carlotta.wf2')
        self._force_switch_to(self._find_teammate('Carlotta'), 'wf2')

    def perform_ws1(self):
        self._wheelchair_bank_forte('ws1', 'ShoreKeeper.ws2')
        self._force_switch_to(self._find_teammate('ShoreKeeper'), 'ws2')

    def perform_ws2(self):
        self._wheelchair_ea_eee_rq('ws2', 'Carlotta.ws1')
        self._force_switch_to(self._find_teammate('Carlotta'), 'ws1')

    def _wheelchair_bank_forte(self, tag, nxt):
        deadline = time.time() + 2.4
        for _ in range(3):
            self._tap_normal()
            self.sleep(0.24, check_combat=False)
        self.task.next_frame()
        forte = self._wheelchair_fill_forte(deadline)
        self._skip_con_check = True
        self._exit_fill = 0.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: forte={forte} next={nxt}')

    def _wheelchair_fill_forte(self, deadline):
        forte = self.judge_forte()
        while forte < 3 and deadline - time.time() > self.WHEELCHAIR_TAP_HOLD:
            self._tap_normal()
            self.sleep(max(0.0, min(0.22, deadline - time.time())), check_combat=False)
            self.task.next_frame()
            forte = self.judge_forte()
        return forte

    def _wheelchair_ea_eee_rq(self, tag, nxt):
        forte = self._wheelchair_fill_forte(time.time() + 1.2)
        if forte < 3:
            self.logger.warning(f'{self.TAG}: [{tag.upper()}] E1 前灵韵读数未满 (forte={forte})，仍继续尝试 EA/EEE')
        self.cast_e1()
        converted = self._wheelchair_convert_forte()
        blue_cleared = self._wheelchair_press_blue_e()
        ok = self.fire_liberation(window=4.5)
        self.sleep(0.15, check_combat=False)
        echo = self._fire_echo_wheelchair(tries=2, retry=0.08)
        if self.is_con_full():
            self._con_full_confirmed = True
        self._exit_fill = 2.0
        self.logger.info(f'{self.TAG}: [{tag.upper()}] exit: converted={converted} '
                         f'blue_cleared={blue_cleared} r={ok} echo={echo} next={nxt}')

    def _wheelchair_convert_forte(self):
        for _ in range(2):
            self._tap_normal()
            self.sleep(0.12, check_combat=False)
        deadline = time.time() + 1.8
        converted_frames = 0
        next_attack = time.time()
        while time.time() < deadline:
            now = time.time()
            forte = self.judge_forte()
            blue = bool(self.resonance_blue())
            if forte == 0 and blue:
                converted_frames += 1
                if converted_frames >= 2:
                    return True
            else:
                converted_frames = 0
            if forte > 0 and now >= next_attack:
                self._tap_normal()
                next_attack = now + 0.15
            self.sleep(0.05, check_combat=False)
            self.task.next_frame()
        return False

    def _wheelchair_press_blue_e(self):
        start = time.time()
        next_e = start
        clear_frames = 0
        while (now := time.time()) - start < 3.0:
            if self.resonance_blue():
                clear_frames = 0
                if now >= next_e:
                    self._quick_e()
                    next_e = now + 0.08
            else:
                clear_frames += 1
                if now - start >= 0.35 and clear_frames >= 3:
                    return True
            self.sleep(0.04, check_combat=False)
            self.task.next_frame()
        return False
