"""Opener and alternating loops for the v1.0.2 rotation."""

import time
from contextlib import contextmanager

from .macro_kit import MacroKit, f_settings
from .macro_tables import PROFILE_OVERRIDES, PROFILES as PROFILES
from .telemetry import RoundSummary
from .vision_gates import VisionGates


class Rotation(VisionGates, MacroKit):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.opener_armed = True
        self.last_opener = -1
        # 【这一局跑到第几轮循环轴了】。莫宁的 R 从第二轮才开始放, 见 loop_seg_mornye。
        # 【故意不在 reset_state 里清】: 那个方法在战斗判定抖一下重读队伍时也会跑,
        # 清了会让轮数倒退回去、R 又不放了。每局的重置放在 perform_opener 里 ——
        # 那是一局一次的。(同 intro_pending 那条坑, 见 工具-macro-pitfalls)
        self.loop_count = 0
        self.profile = 'baseline'
        self.round_summary = None
        self.macro_t0 = 0.0
        self.macro_marks = []
        self.cur = None              # 宏执行期间"现在场上是谁", 交接记账要用
        self.mor_hold_con0 = None    # 莫宁按下重击那一刻的协奏, mor_wait_hit 拿它当基线
        self.holding_attack = False  # 长按要跨过切人, 按下和松开不在同一个方法里
        self.poking = False          # 【持续普攻】总开关, 见类文档

    @property
    def is_in_qing_cycle(self) -> bool:
        team_members = 0
        for char in self.task.chars:
            if char and char.name in {'Mornye', 'Qingxiao'}:
                team_members += 1
        return team_members == 2

    def teammate(self, name):
        for char in self.task.chars:
            if char is not None and char.name == name:
                return char
        return None

    def opener_pending(self):
        return self.opener_blocked_by() is None

    def opener_blocked_by(self):
        """启动轴不跑的原因; 返回 None 表示该跑。

        【这里不查任何"某个技能可用"】(爱琳莫那条轴上的教训): BaseChar.available()
        对场上/场下用的是两套机制 —— 场上读屏幕图标, 场下读该角色【上次在场时
        OCR 到的 CD 记录】。而大招是能量门控、图标上没有 CD 数字, 场下那条路读的
        是残值。于是"莫宁在场时判清宵的大招"会得到一个假答案, 表现出来就是
        "开场愣一下, 切个人再切回来才开始"。
        防重入靠 opener_armed + OPENER_MIN_GAP 就够。
        """
        if not self.is_in_qing_cycle:
            return 'team is not qingxiao/denia/mornye'
        if not self.opener_armed:
            return 'already armed-down (ran once this combat)'
        # 【玩家按过 F 就当成"真的重开了一局", 直接放行】: 60 秒门槛分不清
        # "战斗判定抖动"和"玩家重开副本", 而物理 F 键正好能分 —— 抖动不会有人按 F。
        # (宏自己按的 F 走 PostMessage, GetAsyncKeyState 读不到, 不会误判)
        f_press = getattr(self.task, '_f_last_press', -1)
        if f_press > self.last_opener:
            # 【F 之后等一会儿再起手】: 界面上那个"时间", 用来等怪刷出来。等的期间照常
            # 返回一个 reason(=挡住), 框架先按常规打, 时间到了下一次判定自然就放行
            waited = time.time() - f_press
            delay = f_settings(self.task)[1]
            if waited < delay:
                return f'F pressed {waited:.2f}s ago, waiting {delay:.2f}s for the mobs'
            return None
        if self.last_opener >= 0 and time.time() - self.last_opener < self.OPENER_MIN_GAP:
            return f'ran {time.time() - self.last_opener:.1f}s ago (< {self.OPENER_MIN_GAP:.0f}s)'
        if not self.task.use_liberation:
            return 'task.use_liberation is off'
        return None

    def select_profile(self):
        requested = (getattr(self.task, '_qdm_profile', None)
                     or getattr(self.task, '_custom_team_profile', None))
        for key in PROFILE_OVERRIDES[self.profile]:
            self.__dict__.pop(key, None)
        self.profile = requested if requested in PROFILES else 'baseline'
        self.__dict__.update(PROFILE_OVERRIDES[self.profile])

    @contextmanager
    def _round(self, name):
        self.select_profile()
        summary = RoundSummary(self.task, name, self.profile, time.time())
        self.round_summary = summary
        previous = getattr(self.task, 'skip_combat_check', False)
        prior_marks = self.macro_marks
        try:
            yield summary
        except BaseException as exc:
            summary.broken_reason = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            try:
                self.release_attack()
            except BaseException as exc:
                if summary.broken_reason is None:
                    summary.broken_reason = f'{type(exc).__name__}: {exc}'
                    raise
                self.logger.warning(f'qdm: attack release failed: {exc}')
            finally:
                self.poking = False
                self.task.skip_combat_check = previous
                self.round_summary = None
                try:
                    started = self.macro_marks is not prior_marks
                    game_s = self.time_elapsed_accounting_for_freeze(
                        self.macro_t0 if started else summary.started)
                    summary.finish(self.macro_marks if started else (), game_s, time.time())
                except (OSError, ValueError) as exc:
                    self.logger.warning(f'qdm: summary write failed: {exc}')

    @contextmanager
    def _segment(self, phase, tag):
        marks = len(self.macro_marks)
        try:
            yield
        finally:
            timeline = self.macro_timeline(marks)
            if self.round_summary is not None:
                self.round_summary.segment(phase, tag, timeline)
        self.logger.info(f'{phase} {tag} timeline: {timeline}')

    def perform_opener(self, entry_char=None):
        """启动轴。正常由清宵的 do_perform 调进来(轴的第一个动作是她的"跳A+E")。

        轴(左侧步骤条 12 步, 视频 16.9~96.5 那一段):
          1  清宵  跳A-E              -> 切莫宁
          2  莫宁  (下落)A-A          -> 切达妮娅
          3  达妮娅 E-R-2A            -> 切莫宁
          4  莫宁  A-R-重击           -> 切达妮娅
          5  达妮娅 2A-跳-2A
          6  达妮娅 2E-R-Q            -> 变奏清宵
          7~11 清宵 空中a1-E下落-E-a4-处决-Z-强化4A-强化Z-R-2A-Q -> 变奏莫

        Args:
            entry_char: 调用方自己 —— 框架就是因为他在场才调的 do_perform,
                所以这是"现在场上是谁"最便宜也最可靠的答案。
                【不要让它去读屏判断】: in_team() 在战斗开局的头 0.8 秒会说谎
                (HUD 还在渐入, 三个槽位的文本不是同时出现的)。
        """
        with self._round('opener') as summary:
            qing = self.teammate('Qingxiao')
            mor = self.teammate('Mornye')
            if qing is None or mor is None:
                summary.broken_reason = 'missing Qingxiao or Mornye'
                return False

            # HUD can disappear during swaps and skill animations.
            self.task.skip_combat_check = True
            self.cur = entry_char or self.on_field_char() or self
            self.poking = False
            raw_in_team, raw_index, raw_count = self.task.in_team()
            flags = ' '.join(f'{c.name}{"*" if c.is_current_char else ""}'
                             for c in self.task.chars if c is not None)
            self.logger.info(
                f'qing 5R opener entry: {self.cur.name} '
                f'({"passed in by caller" if entry_char else "read off screen"}) | '
                f'in_team={raw_in_team} index={raw_index} count={raw_count} | flags: {flags}')
            self.macro_start()
            # 【新的一局: 循环轮数从头数】。莫宁的 R 从第二轮循环才放
            self.loop_count = 0
            # 【处决全程由宏自己按】: 留着框架的自动 F 会在切人时插一发, 而击破动画
            # 带全局时停 + HUD 消失, 正好把切人循环判成脱战
            self.check_f_on_switch = False
            qing.check_f_on_switch = False
            mor.check_f_on_switch = False

            with self._segment('opener', 'JUMP'):
                self.opener_qing_jump(qing, mor)
            with self._segment('opener', 'MOR-FALL'):
                self.opener_mor_fall(mor)
            with self._segment('opener', 'DEN-ER'):
                self.opener_den_e_r(mor)
            with self._segment('opener', 'MOR-R'):
                self.opener_mor_r_heavy(mor)
            with self._segment('opener', 'DEN-EE'):
                self.opener_den_jump_ee(qing)
            with self._segment('opener', 'QING'):
                self.seg_qingxiao(qing, mor, with_a4=True,
                                  z2_anim=self.O_QING_Z2_ANIM,
                                  r_spam=self.O_QING_R_SPAM)
            self.logger.info(
                f'opener total {self.time_elapsed_accounting_for_freeze(self.macro_t0):.2f}s '
                f'(wall {time.time() - self.macro_t0:.2f}s) — 视频里这一段 49.4 秒')

            if self.CHAIN_LOOP_AFTER_OPENER:
                self.logger.info('chaining straight into the loop')
                self.run_loop_body(qing, mor)
        return True

    def opener_qing_jump(self, qing, mor):
        """STEP 1 清宵「跳A-E」-> 切莫宁。视频有效时刻 17.77/17.90/18.00/18.07。

        【全轴最紧的一格, 0.30 秒走完, 一次读屏都没有】。
        为什么开局要跳: 清宵的空中A/重击【位置状态都是空中】(帧表 r1141/r1154),
        而"天心空明"进战斗那一刻就有, 期间 A/空中A 的琴心/剑韵获取量 +100%
        (帧表 r1255) —— 跳起来打空中A 就是吃这一份双倍。
        那一发 E 是【空中输入E】(帧表 r1149), 打出来的是空中A3-下落E, 不是 E1-行罚。
        """
        # 【开局在场的不一定是清宵】: 战斗开始时框架不选人, 场上是探索时用的那个人。
        # 正常路径靠 Qingxiao.get_switch_priority 返回 MUST 把她摆上来, 但两条路都要能走
        if self.cur is not qing:
            self.quick_switch(qing)
        self.poking = False
        self.task.jump()
        self.macro_mark('qingJump')
        self.macro_wait(self.O_QING_JUMP_SETTLE)
        self.macro_spam(self.O_QING_AIR_A_WINDOW, self.A_INTERVAL, tag='qingAirA1',
                        max_clicks=1)
        # 【这一发只铺两下、贴着发】: 视频里 A -> E 隔 0.10、E -> 切人隔 0.07,
        # 整格 0.30 秒。默认的 KEY_INTERVAL(0.10) 会把它铺成 0.17 秒, 把切人推晚
        self.spam_key(qing.send_resonance_key, self.O_QING_AIR_E_WINDOW,
                      tag='qingAirE0', poke=False,
                      presses=2, interval=self.O_QING_AIR_E_INTERVAL)
        qing.record_resonance_use()
        self.macro_wait(self.O_QING_E_TO_SWITCH)
        # 【切人时不点】: 清宵还在空中, 多点一下就是下落攻击, 会改掉莫宁接手时的高度
        self.quick_switch(mor, click_during=False)

    def opener_mor_fall(self, mor):
        """STEP 2 莫宁「(下落)A-A」-> 切达妮娅。视频有效 18.10~19.07, 在场 1.13 秒。

        她接在【空中的】清宵后面上场, 所以第一下 A 是下落攻击
        (帧表 r4250 空中攻击-下落 32F / r4251 落地 派生10F)。这一格不读屏 ——
        下落攻击没有任何可读信号, 目的是把人送到地面顺手起个连段。
        """
        self.poking = False
        self.macro_spam(self.O_MOR_FALL_WINDOW, self.A_INTERVAL, tag='morFallA')
        self.quick_switch(self, click_during=True)

    def opener_den_e_r(self, mor):
        """STEP 3 达妮娅「E-R-2A」-> 切莫宁。视频有效 19.30 E / 19.83 R / 23.43.. 2A。

        【这个 R 是白大招】(帧表 r4463: 隐藏HUD 252F=4.20s, 第130F 切换至黑形态)——
        它把她变成黑形态, 后面 2A/2E/R2 全是黑形态的招。
        """
        self.poking = False
        # 【E 发两下, 然后留 O_DEN_E_TO_R 再发 R】。
        # 那个间隔调过两轮, 两头都撞过墙, 记一下免得再来一次:
        #   0.50(照视频量的) -> 用户"慢了0.6s": 那 0.5 秒是站着不动, 白给的;
        #   0.0             -> 用户"E之后R放的太快了": 两个技能键挤在一起,
        #                      游戏只认后按的那个, R 把 E 顶掉了;
        #   0.10            <- 现在这个。E 先被消费掉, 而 R 并不会因此变晚 ——
        #                      白E-2 的派生帧是 53F(0.88 秒), R 早按也是等到那时
        self.spam_key(self.send_resonance_key, self.O_DEN_E_WINDOW,
                      tag='denE0', poke=False,
                      presses=2, interval=self.O_DEN_E_INTERVAL)
        self.record_resonance_use()
        self.macro_wait(self.O_DEN_E_TO_R)
        self.poking = True
        if self.fire_lib(self, tag='denR1'):
            self.note_lib1()
        self.poke_until_hud_back(tag='denR1anim', tail=self.O_DEN_R1_TAIL)
        self.poking = False
        self.macro_spam(self.O_DEN_A2_WINDOW, self.A_INTERVAL, tag='denA2')
        self.quick_switch(mor, click_during=True)

    def opener_mor_r_heavy(self, mor):
        """STEP 4 莫宁「A-R-重击」-> 切达妮娅。
        视频有效 26.93 A / 27.03 R / [演出3.44s] / 30.47 长按1.80s / 31.90 切人。

        【这一发强化重击是整条轴的地基】: 帧表 r4255「第48F获得30秒观测状态、
        清空核心」, 位置状态【地转空】—— 她升天并铺开谐振场(r4256, 1500F=25 秒),
        轴名「谐振场·5R」就是这个场。没有它后面 25 秒的全队增益都没有。
        【这一格没有 Q、也不变奏】: 轴图上这里是蓝色箭头(普通切人), 莫宁的 Q
        在启动轴里一次都不放。
        """
        self.poking = False
        self.macro_spam(self.O_MOR_A_WINDOW, self.A_INTERVAL, tag='morA1', max_clicks=1)
        self.macro_wait(self.O_MOR_A_TO_R)
        self.poking = True
        self.fire_lib(mor, tag='morR')
        # 【R 一发出去就按住, 一路按穿整个大招演出】(用户 2026-09-07: "莫宁R的时候
        # 就要开始预输入重击, 等R动画已结束就会自动升天, 然后马上切达妮娅")。
        # 上一版是"等演出结束(poke_until_hud_back) -> 再按下去", 那中间白白多了
        # 一次读屏确认 + 一次按下沿; 现在按住的状态跨过整段演出, 演出一放行
        # 游戏自己就开始连打, 核心满了强化重击直接接上。
        # 【演出期间一下都不能点】: click() 会把按住松开, 所以 poking 必须关掉 ——
        # 原来那句 poke_until_hud_back 就是靠点普攻撑过演出的, 现在由"按住"接管。
        # 【判据的锚点已经换成 HUD】(见 mor_hold_burst): 演出那 4.8 秒不计时,
        # 否则 MOR_HOLD_BLIND 会在演出中途松手
        self.poking = False
        # 【没确认出手就再按一轮】: 被打断的那一轮核心充不满, 打出来的是普通重击 ——
        # 那就既没有观测状态也没有谐振场。重试只花"再充一次核心"的时间(约 1.75 秒)
        for attempt in range(1, self.O_MOR_BURST_TRIES + 1):
            if self.mor_hold_burst(mor, tag='morHeavy' if attempt == 1
                                   else f'morHeavyR{attempt}',
                                   cap=self.O_MOR_BURST_CAP, keep_down=True,
                                   air_is_enough=True):
                break
            if attempt < self.O_MOR_BURST_TRIES:
                self.logger.warning(f'mornye: 强化重击第 {attempt} 次没确认出手, '
                                    f'再按一轮(核心不会因为这次失败清掉)')
        # 【切人键跟长按重叠着发】(用户 2026-09-07 实机: 这一格慢了 0.85 秒,
        # 倒计时 56s56 -> 55s71)。
        # 上一版是"确认出手 -> 等 tail 0.1 -> 松手 -> 才开始发切人键", 而强化重击是
        # 【地转空】(帧表 r4255, 动作结束 72F=1.20 秒) —— 那一段游戏拒绝切人,
        # 于是那几步全落在"反正也切不动"的时间里, 等我们发出第一个数字键时
        # 动画早结束了, 白丢一个读屏往返。
        # 视频里作者也是【长按还没松就按了切人键】(长按到 32.27, 数字键 31.90)。
        # quick_switch 本来就会一直重发数字键到切过去为止, 所以让它压着动画发,
        # 动画一放行的那一帧就切走。
        # 【click_during 必须关掉】: 那个点击会把按住松开, 松开就等于放弃了这个重叠。
        try:
            self.quick_switch(self, click_during=False)
        finally:
            # 【到场就松手】: 再按下去达妮娅会接着蓄她自己的重击, 而轴上她下一格是 2A。
            # (切人生效到读屏确认之间她可能已经吃到一下平A —— 那正好是 2A 的第一下)
            self.release_attack()

    def opener_den_jump_ee(self, qing):
        """STEP 5+6 达妮娅「2A-跳-2A」+「2E-R-Q」-> 变奏清宵。
        视频有效 32.37 到场 / 33.80 跳 / 35.17.. 空中2A / 35.77+36.47 EE
        / 37.10 R / 39.80 Q / 41.33 变奏。

        【跳是为了把黑A4 换成空中版】(帧表 r4477「* 空中状态用黑A4」);
        轴图写"跳/闪-2A", 跳和闪避都行 —— 用跳是因为它没有方向依赖。
        """
        self.poking = False
        self.macro_spam(self.O_DEN_GROUND_A2, self.A_INTERVAL, tag='denGndA2')
        self.task.jump()
        self.macro_mark('denJump')
        self.macro_wait(self.O_DEN_JUMP_SETTLE)
        # 【空中这一格要封顶】: 多出来的点击会变成下落攻击, 她会提前落地。
        # 但几下【不能贴着发】(0.12 秒里发完会被起跳过程整个吞掉), 所以把允许的
        # 下数均匀铺在窗口里: 间隔 = 窗口 / 下数
        self.macro_spam(self.O_DEN_AIR_A2,
                        self.O_DEN_AIR_A2 / max(self.O_DEN_AIR_A_MAX, 1),
                        tag='denAirA2', max_clicks=self.O_DEN_AIR_A_MAX)
        self.den_ee_r2_q(qing)

    def perform_loop(self, entry_char=None):
        """循环轴。由莫宁的 do_perform 调进来 —— 上一轮(或启动轴)的末尾是"变奏莫",
        所以她刚变奏入场、就在场上。每次调用跑【一整轮】然后还给框架。

        轴(左侧步骤条 13 步; 时间全部抄自视频 152~199 那一段的完整演示,
        那一段一处定格都没有, 视频时间就是墙钟):
          1  莫宁  3A-E-重击 (一路长按, E 插在 2.33 秒)
          2  莫宁  R-Q                -> 变奏达妮娅
          3  达妮娅 a4-E-R            (白大招)
          4  达妮娅 (处决)-2A         -> 切清宵
          5  清宵  3A                 -> 切回达妮娅
          6  达妮娅 2A-2E-R-Q         (黑大招) -> 变奏清宵
          7~12 清宵 空中a1-E下落-E-处决-Z-强化4A-强化Z-R-2A-Q -> 变奏莫
        一圈 5 次切人, 视频里 46.6 秒。
        """
        with self._round(f'loop_{self.loop_count + 1}') as summary:
            qing = self.teammate('Qingxiao')
            mor = self.teammate('Mornye')
            if qing is None or mor is None:
                summary.broken_reason = 'missing Qingxiao or Mornye'
                return False
            self.task.skip_combat_check = True
            self.cur = entry_char or self.on_field_char() or mor
            self.poking = False
            self.logger.info(f'qing 5R loop entry: {self.cur.name} '
                             f'({"passed in by caller" if entry_char else "read off screen"})')
            self.macro_start()
            self.check_f_on_switch = False
            qing.check_f_on_switch = False
            mor.check_f_on_switch = False
            self.run_loop_body(qing, mor)
        return True

    def run_loop_body(self, qing, mor):
        """一整轮循环轴。单独拆出来是为了让启动轴能直接接上去(CHAIN_LOOP_AFTER_OPENER)。"""
        if self.cur is not mor:
            # 【兜底】: 正常路径进来时莫宁就在场(上一段末尾变奏切给她的)。
            # 走到这里说明宏散过一次, 补一次切人比从错的人身上起跑强
            self.logger.info(f'loop: on field is {self.cur.name}, switching to mornye first')
            self.quick_switch(mor, read_con=True)
        self.loop_count = getattr(self, 'loop_count', 0) + 1
        with self._segment('loop', 'MORNYE'):
            self.loop_seg_mornye(mor)
        with self._segment('loop', 'DENIA'):
            self.loop_seg_denia(qing, mor)

        # In odd loops Denia takes the F opportunity; profile controls whether
        # Qingxiao pre-holds during E2 or finishes E2 cleanly before holding.
        is_odd = getattr(self, 'loop_count', 0) % 2 == 1
        with self._segment('loop', 'QING'):
            self.seg_qingxiao(qing, mor, with_a4=False,
                              z2_anim=self.L_QING_Z2_ANIM,
                              r_spam=self.L_QING_R_SPAM,
                              hold_at_e2=is_odd and bool(self.ODD_LOOP_HOLD_AT_E2),
                              skip_f1=is_odd and bool(self.ODD_LOOP_SKIP_F1))
        self.logger.info(
            f'loop total {self.time_elapsed_accounting_for_freeze(self.macro_t0):.2f}s '
            f'(wall {time.time() - self.macro_t0:.2f}s) — 视频里这一圈 46.6 秒')

    def loop_seg_mornye(self, mor):
        """L1 莫宁「3A-E-重击」+「R-Q」-> 变奏达妮娅。她是变奏入场的, 已经在场上。
        视频墙钟: 按下@+0.33 / E@+2.33 / 松手@+5.00 / R@+6.13 / Q@+10.30 / 变奏@+11.33。

        【三步的顺序是硬的: 重击放出去 -> R 放出去 -> 协奏满】
        (用户 2026-08-22: "首先要确保重击释放了再释放R; 就算在此之前协奏值满了
         也不能切人, 先确保重击和R, 此后再确保协奏值")。
        前两步各自带重试, 协奏那道门排在最后(在 mor_finish 里) —— 前两步没做完
        根本走不到它, 所以"协奏早满了"不会变成提前离场的理由。
        """
        self.poking = False
        # 【变奏入场不用先点掉动画】: 她的 QTE 写着"第80F前不能切人、不响应输入"
        # (1.33 秒), 那一段里的点击会被整个吞掉 —— 而按住是持续状态, 不响应期一过
        # 游戏自己就开始连打。视频里作者也是切人后 0.33 秒直接按下去。
        # 【锚点是"她到场那一刻", 不是"进这个函数那一刻"】: 上一段末尾切完人之后,
        # 控制权要经过框架的一整轮才回到这里(实测约 0.7 秒), 从进函数算就等成 1 秒多了
        since = time.time() - getattr(mor, 'last_switch_in_time', 0)
        self.macro_wait(max(0.0, self.L_MOR_SWITCH_TO_HOLD - since))
        # 【形状照爱琳莫: 点着攒核心 -> 图标一亮按住 0.6 秒】, 见 mor_click_heavy。
        # 【不重试】: 重试那一轮实机是 morHeavyR2_up(blind,2.42s), 纯白按
        self.mor_click_heavy(mor, tag='morHeavy', e_after=self.L_MOR_HOLD_TO_E)

        # ---- 重击打到 -> (第二轮起才放 R) -> Q -> 变奏达妮娅 ----
        # 【第一轮循环不放 R, 第二轮开始放】(用户 2026-09-07: "第一次循环莫宁直接Q
        #  不用发R, 但是从第二次循环开始要放R再接Q切人")。
        # 轴图上那一格写的就是 "(R)-Q" —— 括号 = 可选, 现在知道括号的含义了:
        # 第一轮她的大招能量还没攒够(启动轴那一发 R 刚用掉), 从第二轮才转得回来。
        if getattr(self, 'loop_count', 0) >= 2:
            # 【重击 -> R 的间隔比 -> Q 长得多】(用户 2026-09-07: "循环轴第二次
            #  开始莫宁重击接R太快了, 慢1.2s试试")。
            # 【跟第一轮那条分开】: 第一轮是"重击 -> Q", 0.60 秒够(Q 是脱手技能,
            # 只要别被收招吞掉); 而 R 要等重击的伤害真结算完 —— 早放的 R 会把
            # 重击打断, 那一发的观测状态和谐振场就没了
            self.macro_wait(self.L_MOR_HEAVY_TO_R)
            if not self.fire_lib(mor, tag='morR'):
                # 没放出来就接着打两下再试一次 —— 大招是能量门控, 打就是攒
                self.attack_until_lib(mor, self.L_MOR_R_RETRY_A, tag='morRwait')
                self.fire_lib(mor, tag='morRr2')
            self.poke_until_hud_back(tag='morRanim', tail=self.L_MOR_R_TAIL)
        else:
            self.macro_wait(self.L_MOR_HEAVY_TO_Q)
            self.logger.info(f'mornye: 第 {getattr(self, "loop_count", 0)} 轮循环, '
                             f'按轴不放 R, 直接 Q 切人')
        # ---- 协奏 -> Q -> 变奏达妮娅 ----
        # 【循环轴的莫宁段不打处决】: 轴上这一格本来就没有, 而处决那一下会把
        # "强化重击 -> R -> 协奏补满就走"这条线整个拖慢
        self.mor_finish(mor, do_f=False)

    def loop_seg_denia(self, qing, mor):
        """L2~L5 达妮娅「a4-E-R」-> (处决)-2A -> [切清宵打3A再切回来] -> 2A-2E-R-Q
        -> 变奏清宵。视频墙钟 163.40~176.80, 共 13.4 秒。

        【中间那次"切清宵打 3A 再切回来"是轴的一部分, 不是多余动作】:
        视频 169.97 按 1、171.40 按 2, 步骤条上是独立的两步(「3A」和「2A-2E-R-Q」)。
        那一格是普通切人(达妮娅这时协奏还没满), 作用是给清宵攒剑韵
        (帧表: 她的 A2/A3 给核心回收2 = 剑韵), 顺手把达妮娅的换人 CD 空过去。
        """
        # ---- L2 a4 -> E -> R1(白大招) ----
        self.poking = False
        # 【a4 = 打到普攻第4段, 不是点4下】: 白A1 派生16F + 白A2 派生30F +
        # 白A3 派生38F = 84F(1.40 秒)才轮到 A4 起手; 白A4 给 30 点虚质粒子(帧表 r4452),
        # 而虚质粒子>0 才有后面的强化黑A/强化黑E
        self.macro_spam(self.L_DEN_INTRO_A4, self.A_INTERVAL, tag='denIntroA4')
        self.macro_wait(self.L_DEN_A4_TO_E)
        self.spam_key(self.send_resonance_key, self.L_DEN_E_WINDOW,
                      tag='denE0', poke=False)
        self.record_resonance_use()
        self.macro_wait(self.L_DEN_E_TO_R)
        self.poking = True
        if self.fire_lib(self, tag='denR1'):
            self.note_lib1()
        self.poke_until_hud_back(tag='denR1anim', tail=self.L_DEN_R1_TAIL)

        # ---- L3 (只有第一轮循环有)处决 -> 2A -> 切清宵 ----
        # 【处决排在 R1 之后, 因为击破槽是靠 R1 那一发大招的伤害打满的】。
        # 排在 E 和 R 中间试过三版(giveup 0.10/0.55/0.20)全是 skip —— 那会儿
        # 提示压根还没亮, 不是 F 被 E 的动画吞。
        # 【盲发不读屏】(用户 2026-09-07: "不需要检测, 直接F, R1结束后马上F"):
        # f_break_persist 每轮要先做一次屏幕中央找图才决定按不按, 那几十毫秒
        # 加上"第一轮没命中就先点一下A"就是他看到的"A动作出去了才接处决"。
        # 【处决在奇数轮循环才给达妮娅】(用户 2026-09-08: "循环轴1 达妮娅可以在
        #  R1后接处决, 循环轴2里那里就没有处决给她放了…启动轴后是循环轴1然后是
        #  循环轴2再1再2, 所以每轮处决都不一样")。
        # 也就是【处决位置按单双轮交替】—— 正是轴图那条虚线写的"1莫单双处决循环":
        # 每圈只有一次击破机会, 奇数轮归达妮娅, 偶数轮归清宵。
        # 偶数轮整段跳过, 连 S_DEN_F_TO_A 那 0.6 秒也省掉, 一共快 1.4 秒,
        # 这一格就跟启动轴那格一样直接打 2A。
        if getattr(self, 'loop_count', 0) % 2 == 1:
            # 【先查一次是不是拾取提示】: F 同时是拾取/交互键, 盲发会播拾取动画
            # 把后面的 2A 吞掉。这一次找图几十毫秒, 不影响"马上F"
            if self.task.is_pick_f():
                self.macro_mark('denF_pick(skip)')
                self.logger.info('denia: 那个 F 是拾取提示不是击破, 这轮不发')
            else:
                self.spam_f(self.S_DEN_F_SPAM, tag='denF',
                            interval=self.S_DEN_F_INTERVAL)
            # 【F 和 2A 之间空出处决的动画】(用户 2026-09-08: "处决的动画跟A的时间
            # 重叠了, A被吞了一部分导致切人提前")。
            # 【只能按时间躲】: 试过 macro_spam_live(HUD 掉的那段不计入窗口), 实机
            # denA2a(x8,live1.11) 连 froze 字段都没有 —— 处决动画不让 HUD 消失,
            # 只有击破那一瞬的全局时停会, 而 0.06 秒一次的读屏整个错过了
            self.macro_wait(self.S_DEN_F_TO_A)
        else:
            self.macro_mark('denF_none(loop%d,双轮)' % getattr(self, 'loop_count', 0))
        self.poking = False
        self.macro_spam_live(self.L_DEN_A2_WINDOW, self.A_INTERVAL, tag='denA2a')
        self.quick_switch(qing, click_during=True)
        # ---- L4 清宵 3A -> 切回达妮娅 ----
        self.macro_spam(self.L_QING_MID_A, self.A_INTERVAL, tag='qingMid3A')
        self.macro_wait(self.L_QING_MID_TO_SWITCH)
        self.quick_switch(self, click_during=True)

        # ---- L5 2A -> 2E -> R2(黑大招) -> Q -> 变奏清宵 ----
        self.macro_spam(self.L_DEN_A2_BEFORE_E, self.A_INTERVAL, tag='denA2b')
        # 【跟启动轴共用一套 EE 参数】(用户 2026-09-07 指定), 见 O_DEN_EE_GAP 那段
        self.den_ee_r2_q(qing)

    def send_echo_now(self, char, tag='Q', presses=2, window=0.0):
        """立刻放 Q。【三个角色统一走这里, 而且都放在离场前的最后一步】
        (用户 2026-08-21: "因为声骸套装不一样, 统一设定最后放")。

        【不读屏】: click_echo(time_out=0) 的第一件事是读屏 echo_available(),
        读到 False 就掉进慢路径 —— 那条路要 OCR 一次 echo 的 CD, 再轮询最多 1 秒。
        而 Q 的位置个个都在处决/大招刚结束那一带, 那几帧的读数正是最不可信的时候。
        发键不读屏: 落在 CD 上是空操作, 不花钱。
        """
        self.spam_key(char.send_echo_key, window, interval=0.0, tag=tag,
                      presses=presses, poke=False)
        char.record_echo_use()

    def mor_finish(self, mor, do_f=True):
        """莫宁收尾: 【等协奏满】-> (处决) -> Q + 切达妮娅(尽快离场)。

        【等协奏这道门要放在 Q 之前】(用户 2026-08-21: "升天后莫宁没确认协奏圈满的
        情况下不要Q切人, 一定要确保可以变奏再Q切人"): Q 之后紧跟着就是切人, 那时
        才发现圈不满就只剩干等, 而【干等涨不了协奏】(圈靠打中涨); 放在 Q 前面,
        没满的那段是在继续输出顺带把圈打满。
        门【一满就返回】, 所以圈本来就满的轮次几乎不花时间; 读数一直不动就提前放弃
        (MOR_CON_STALL) —— 那说明这几下打空了, 多等纯亏。
        """
        if do_f:
            self.spam_f(self.F_WINDOW, tag='morFspam')
        full = True
        if self.MOR_CON_WAIT > 0:
            full = bool(self.wait_con_for_intro(mor, 'denia', poke=True,
                                                time_out=self.MOR_CON_WAIT,
                                                stall_give_up=self.MOR_CON_STALL))
        if not full:
            self.logger.warning('mornye: con still not full, leaving anyway — '
                                'denia 会空手入场, 那一格的 a4 会少一份变奏加成')
        if do_f:
            self.f_break_persist(window=self.F_WINDOW, tag='morF')
        self.send_echo_now(mor, tag='morQ')
        self.poking = True
        self.quick_switch(self, read_con=True, click_during=True)

    def note_lib1(self):
        """原版 Denia.do_perform 用 lib_1_casted / lib_2 决定下一发大招是不是收尾的
        那一发(Labels.denia_end_lib)。我们绕开了 click_liberation, 记账要自己补,
        否则宏一旦中断、控制权交回原版轮换, 她会拿着错的状态乱放。"""
        self.lib_1_casted = True

    def note_lib2(self):
        self.lib_2 = time.time()
        self.lib_1_casted = False

    def seg_qingxiao(self, qing, mor, with_a4, z2_anim=None, r_spam=None,
                     hold_at_e2=False, skip_f1=None):
        """[已变奏入场] 空中a1 -> E下落 -> E -> [a4] -> 处决 -> 长按(弦剑+仙身+
        强化4A+天钧荡煞) -> R -> 2A -> Q -> 变奏莫。

        Args:
            with_a4: 启动轴要补一段 a4, 循环轴不补。
            z2_anim: 天钧荡煞演出期(只点普攻)的时长。
                【两条轴分开传】(用户 2026-09-08: "循环轴要跟启动轴分开,
                只改启动那块, 循环那块照旧") —— 这一段的终点就是 R 的首发时刻,
                所以它是"清宵的 R 什么时候按"的唯一旋钮。
            r_spam: 连发 R 的窗口。同样两条轴分开传 —— 它管的是"按多久",
                跟 z2_anim 管的"什么时候开始按"是两件事。
            hold_at_e2: 循环轴奇数轮专用 —— E2 的同时就按住攻击键, 跳过
                "等回路(qingE2wait)"和"试处决(qingF1)"这两格。见 qing_air_open。
                【只对第一遍(rot==1)有效】: 重跑那一遍手早松开了, 照常按下。
        """
        z2_anim = self.S_QING_Z2_ANIM if z2_anim is None else z2_anim
        r_spam = self.S_QING_R_SPAM if r_spam is None else r_spam
        prev_h1 = False
        for rot in range(1, self.S_QING_HOLD_TRIES + 1):
            hold_since = None
            if rot == 1:
                hold_since = self.qing_air_open(qing, with_a4=with_a4,
                                                hold_at_e2=hold_at_e2)
            else:
                # 【重跑不是从头再攒一次】: 琴心/剑韵/心剑意都不会因为上一遍失败清掉,
                # 所以第二遍只要接着打普攻把差的那点补上就行, 不用再走一遍 E/a4
                self.logger.warning(f'qing: 天钧荡煞第 {rot - 1} 遍没确认出来, '
                                    f'接着打普攻再按一次(资源不会清)')
                self.macro_spam(self.S_QING_A4_WINDOW, self.A_INTERVAL, tag=f'qingRefill{rot}')
            # 【处决顺手试一下就走】: 见 S_QING_F_SPAM 那段 —— 每一圈只有一次击破
            # 机会, 位置在单双轮之间换, 所以每个可能的点都试, 但绝不为它等。
            # 【手已经按住的那一轮跳过】: f_break_window 是连点普攻的, 会把长按松开;
            # 而那一轮的击破机会本来就归达妮娅(见 hold_at_e2)。仅限 rot==1 跳过,
            # 重试遍(rot>1)仍保持原版逻辑。
            skip_first_f1 = (bool(hold_at_e2) if skip_f1 is None else bool(skip_f1)) and rot == 1
            if hold_since is None and not skip_first_f1:
                self.f_break_window(self.S_QING_F_SPAM, giveup=self.S_QING_F_GIVEUP,
                                    tag='qingF1', check_every=1,
                                    interval=self.S_QING_F_INTERVAL)
            # by_hud 只进日志了 —— 上一版靠它决定"要不要先盲等 3 秒",
            # 现在 fire_lib_through_anim 两种情况都能处理, 调用方不用管
            hold_kwargs = dict(tag=f'qingHold{rot}' if rot > 1 else 'qingHold',
                               hold_since=hold_since)
            if rot > 1 and prev_h1 and self.QING_RETRY_SKIP_Z1:
                hold_kwargs['skip_z1'] = True
            h1, h2, _by_hud = self.qing_hold_burst(qing, **hold_kwargs)
            prev_h1 = prev_h1 or bool(h1)
            if h2:
                break

        # ---- 天钧荡煞的演出【里】就把 R 发出去 ----
        # (用户 2026-09-07: "最后一个强化重击是段动画, 你貌似并没有在强化攻击图标
        #  暗下的时候马上接R, 而是等动画结束了HUD回来了才按的, 有没有办法能优化一下")
        # 上一版在这里【盲等 S_QING_Z2_ANIM=3 秒 + wait_hud_back】, 为的是绕开
        # "天钧荡煞隐藏 HUD 180F 会让 fire_lib 当场假成功"那个坑 —— 代价正是他看到的
        # "图标暗下之后干等三秒多才按 R"。
        # 现在换成 fire_lib_through_anim: 判据改成【HUD 回来过之后再掉下去】,
        # R 在整段演出里一直发, 演出结束的第一个合法帧就被吃到。
        # 【R 前那次处决(qingF2)撤掉了】: 它挡在最前面, 而这一格的目的就是尽早发 R;
        # 处决还留着长按之前那一次(qingF1), 轴图演示版的步骤条也是把它画在重击之前的。
        # 【这一段不点普攻】: 演出结束的第一帧只能吃一个键, 给了普攻 R 就要再等一个动作
        self.poking = False
        # 【lead_in 从 fire_lib_through_anim 里挪出来, 中间插处决】
        # (用户 2026-09-07: "第二个强化重击后要接F处决, 处决完了再开R,
        #  但是我们要考虑到如果没有处决怎么办, 最好就是处决和R的时间靠的近一些")。
        # 这一段等待本来就是必须的(天钧荡煞动作结束帧 180F=3.00 秒, 而大招的中断
        # 优先级 10 > 重击 6, R 发早了会把它打断) —— 把处决塞进这段等待【之后】,
        # 【有处决就打, 没有 giveup 0.12 秒就走】, 没处决的轮次几乎不多花时间
        # ---- 天钧荡煞的演出: 先只点普攻, 演完了才按 F, 最后发 R ----
        # 【为什么要分两段】(用户 2026-09-07: "清宵第二个重击接R都快了, 为什么;
        #  循环轴处决也错了, 提前按了")。
        # 【根因: "图标暗下"不等于"这一发打完了"】—— 心剑意是在天钧荡煞的【第 1 帧】
        # 就被清空的(帧表 r1206 核心回收=-100), 所以图标暗下那一刻它【才刚起手】,
        # 后面还有整整 3.00 秒的演出(动作结束帧 180F)。
        # 之前不管填 2.00 还是 0.40, 加上 tail 也只有 2.30 / 0.70 秒 —— 从来没够过,
        # R 一直是在演出中途把它打断的。
        # 【两段各有各的理由】:
        #   1) 演出期间【只点普攻】: 普攻的中断优先级是 2, 打不断优先级 6 的重击,
        #      所以点着是安全的 —— 而且必须点, 不点就丢索敌、处决提示永远不出现;
        #   2) 【F 要等演完再按】: 处决(击破)能打断天钧荡煞, 提前按就把这一发切了,
        #      那正是"处决提前按了"的现象。
        self.macro_spam(z2_anim, self.A_INTERVAL, tag='qingZ2A')
        self.spam_attack_and_f(self.S_QING_Z2_TO_R, tag='qingZ2AF', lib_char=qing)
        # 【循环轴才补普攻】: 它的 r_spam 是 3.50 秒(启动轴 2.50), R 没转好的轮次
        # 干站着的时间最长; 启动轴那边正在按 0.05 秒的粒度调 R 的时机, 不动它
        self.fire_lib_through_anim(qing, tag='qingR', lead_in=0.0, spam=r_spam,
                                   poke_after_hud=not with_a4)
        # 【等大招演出结束】: R 出手了它就等到演出完; 没出手 HUD 一直在, 0.35 秒返回
        self.poke_until_hud_back(tag='qingRanim', tail=self.S_QING_R_TAIL)

        # ---- R 之后: 3A -> Q ----
        # 【R 之后不再单独打处决了】: 处决挪回重击和 R 之间那 0.4 秒里(跟攻击键
        # 一起发), 那才是索敌还在、提示会出现的时候
        self.macro_spam(self.S_QING_A_AFTER_R, self.A_INTERVAL, tag='qingA3')
        self.send_echo_now(qing, tag='qingQ')
        self.macro_wait(self.S_QING_Q_TO_CON)

        # ---- 变奏莫 ---- (下一轮循环从莫宁开始)
        self.wait_con_for_intro(qing, 'mornye', poke=True)
        self.poking = False
        self.quick_switch(mor, read_con=True, click_during=True)

    def den_ee_r2_q(self, qing):
        """达妮娅收尾: 2E(黑强化E1+E2) 和 R2(黑大招)【一起连发】-> Q -> 变奏清宵。
        启动轴和循环轴共用。

        =============== 为什么 E 和 R 要一起连发 (用户 2026-09-07) ===============
        原话: "达妮娅的EER没有一直持续连放, 先是放了第一个E持续了一点时间,
        再放的第二个E, 这样不对, 要一直持续放到R好了, 我们要压缩时间"。

        上一版是【E1 铺一个窗口 -> 干等 gap -> E2 铺一个窗口 -> 才发 R】, 那个
        gap(0.65) 是照黑强化E1 的派生帧 52F=0.87 秒留的 —— 可那段时间是【干等】,
        而 E 多发几次落在充能上本来就是空操作。
        现在整段合成一个循环: 【每一轮 E 和 R 各发一次】, 发到大招的演出开始为止。
          · E1 的派生帧没到时, 后面那些 E 被丢掉, 不花钱;
          · 共形能量没满 100 时 R 被游戏拒绝, 也不花钱;
          · E2 一生效(+40 共形)就满, 下一发 R 立刻被接受 —— 中间没有任何干等。
        """
        self.poking = False
        # 【发之前等一下"回路条右边那一格的 E 图标"】(用户 2026-09-06 要求)。
        # 【实测这一格读不到, cap 已经设成 0】—— 她刚跳完人在空中, 见 S_DEN_FORTE_E_CAP
        self.wait_forte_e(self, tag='denForteE', cap=self.S_DEN_FORTE_E_CAP)
        fired = self.den_ee_into_r()
        if fired:
            self.note_lib2()
        else:
            # 连发一整个窗口都没进演出: 多半是共形能量没攒够(那两发强化E 没打中),
            # 退回原来那套"打几下 + 补 E + 再试"的重试
            self.logger.info('denia: EE+R 连发没把大招送出去, 转重试路径')
            self.den_fire_r2()
        self.poke_until_hud_back(tag='denR2anim', tail=self.L_DEN_R2_TAIL)
        self.send_echo_now(self, tag='denQ',
                           presses=self.S_DEN_Q_PRESSES, window=self.S_DEN_Q_WINDOW)
        self.macro_wait(self.S_DEN_Q_TO_SWITCH)
        # ---- 变奏清宵 ----
        self.poking = True
        if not self.wait_con_for_intro(self, 'qingxiao', poke=True,
                                       time_out=self.S_DEN_OUT_CON_WAIT,
                                       stall_give_up=self.S_DEN_OUT_CON_STALL):
            self.logger.warning('denia: con not full on leaving — 清宵没有变奏入场, '
                                '她开头那 30 点剑韵和下一发 E1 的 +30 琴心都会少')
        self.quick_switch(qing, read_con=True, click_during=True,
                          time_out=self.SWITCH_THROUGH_LIB_TIME_OUT)
