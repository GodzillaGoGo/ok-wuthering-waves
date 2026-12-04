"""Opener and loop scheduler for the 2羽1苍 variant."""

import time

from ok.task.exceptions import FinishedException, TaskDisabledException

from .macro_kit import AxisWatch, MacroKit, f_settings
from .macro_tables import MacroTables
from .telemetry import RoundSummary
from .vision_gates import VisionGates


class Rotation(VisionGates, MacroKit, MacroTables):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.opener_armed = True
        self.last_opener = -1
        self.macro_t0 = 0.0
        self.macro_marks = []
        self.cur = None
        self.holding_attack = False
        self.si_holding = False        # 左键是不是 SendInput 按下去的(松开也得走 SendInput)
        self.yy_ex_verify_pending = None  # 'EY' 按完 E 还没回头检查(挪到紧跟的长按里做)
        self.hold_credit = 0.0         # 上一格核对剑式超出宏表的时间, 由紧跟的长按扣回来
        self.skip_cang = False         # 变奏后流响没空, 这一轮不放苍(见 YY_SKIP_CANG)
        self.win_log = []              # 烟岚窗口里每次切人: (切给谁, 按键时的窗口游戏时间)
        self.poking = False
        self.switch_press_at = 0.0
        self.lib_press_at = 0.0
        self.loop_count = 0
        self.macro_desync = 0
        self.pending_fast_recovery = False
        self._fast_recovery_in_progress = False
        self.last_was_switch = False
        self.chi_in_saw = False        # 千咲进没进电锯模式(E* 那一格的结果)
        self.chi_r_fired = False       # 千咲的 R 这一轮放出去没有(R! 那一格的结果)
        self.switch_key_at = 0.0       # 最近一次宏里切人键按下的时刻
        self.switch_arrived_at = 0.0   # 最近一次宏里切人确认到场的时刻
        self.tight = False             # 在不在烟岚窗口里('WIN' 到 '>YY^')
        self.win_armed = False         # 'WIN' 之后还没碰到切人(窗口起点待定)
        self.win_t0 = 0.0              # 烟岚窗口起点(穗穗大招后切秧秧那一下的按键时刻)
        self.select_profile()
        AxisWatch.start(self.task, self.logger)

    def reset_state(self):
        super().reset_state()
        self.opener_armed = True
        self.pending_fast_recovery = False
        AxisWatch.start(self.task, self.logger)

    @property
    def is_in_yangqiansui(self) -> bool:
        """本队 = 千咲 + 穗穗 + 秧秧·玄翎。【按类名判】。"""
        return {c.name for c in self.task.chars if c} == {'Chisa', 'Suisui', 'YangYangSp'}

    def teammate(self, name):
        for char in self.task.chars:
            if char is not None and char.name == name:
                return char
        return None

    def opener_pending(self):
        return self.opener_blocked_by() is None

    def sync_aborted_macro_actor(self):
        actor = getattr(self, '_confirmed_actor', None) or self.cur
        try:
            if self.capture_fresh_frame():
                actor = self.hud_actor(self.read_hud(), trusted=True) or actor
        except (FinishedException, TaskDisabledException, TimeoutError):
            raise
        except Exception as exc:
            self.logger.info(f'yangqiansui: abort HUD read failed ({exc})')
        if actor is not None:
            self.cur = actor
            # The outer combat loop dispatches by is_current_char.
            for char in self.task.chars:
                if char is not None:
                    char.is_current_char = char is actor
        return actor

    def fast_recovery_handoff(self, actor):
        self.pending_fast_recovery = False
        # Target selection can run again during this switch if concerto fills.
        self._fast_recovery_in_progress = True
        try:
            actor.logger.info(f'{actor.name.lower()}: macro aborted -> fast handoff to YangYangSp (preserving R CD)')
            return actor.switch_next_char()
        finally:
            self._fast_recovery_in_progress = False

    def opener_blocked_by(self):
        """启动轴不跑的原因; 返回 None 表示该跑。

        【这里不查任何"某个技能可用"】: 场下角色的可用性读的是上次在场时 OCR 到的 CD 残值,
        拿它当门会开场愣一下。防重入靠 opener_armed + OPENER_MIN_GAP。
        """
        if getattr(self.task, '_ww_macro_busy', False):
            return 'macro already running'
        if not self.is_in_yangqiansui:
            return 'team is not chisa/suisui/yangyangsp'
        if not self.opener_armed:
            # 【玩家开关过自动战斗就放行】。手动停任务不走 combat_end(), 这个标记会跨局
            # 留在 False; 重开时角色对象又常常被粘性复用, reset_state() 根本不跑。
            # 见文件顶部 start_enable_watch 那段
            restarted = getattr(self.task, '_ww_task_restarted_at', -1)
            if restarted > self.last_opener:
                self.logger.info('auto combat 重开过 — 启动轴重新武装, 从头跑')
                self.opener_armed = True
                return None
            if getattr(self.task, '_f_last_press', -1) <= self.last_opener:
                return 'already armed-down (ran once this combat)'
        # 玩家按过 F = 真的重开了一局, 直接放行(战斗判定抖动不会有人按 F)
        f_press = getattr(self.task, '_f_last_press', -1)
        if f_press > self.last_opener:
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

    def macro_key(self, act, hold, gap):
        """把宏表里的一格发出去(不含切人)。技能键【发给当时在场的那个人】。

        走 char.send_*_key 而不是硬编码 'E'/'R'/'Q': 玩家改过键位也认。
        record_*_use 是框架自己的 CD 记账, 不记的话宏散掉之后内置逻辑会以为技能还能用。

        返回【这一格的 gap 是不是已经在这里面用掉了】—— 带保底的那两格要自己管时间。
        """
        # 【char 要在所有分支之前取】: 'A~' 那一支也要用它。原来这一行在 A/W/SPACE 后面,
        # 2026-09-22 加 'A~' 时插在了它前面 -> UnboundLocalError, 实机当场停任务
        char = self.cur if self.cur is not None else self
        # 上一格核对剑式超出的时间, 只给紧跟着的这一格(长按)扣, 见 after_form_check
        credit, self.hold_credit = self.hold_credit, 0.0
        if act == 'AX':
            # 600 长按之后就是羽强化A, 再也扣不动流响 —— 剩得多的话只能趁现在打, 见 YY_DRAIN_ABOVE
            if self.SAFETY and self.YY_EX_GATE:
                self.drain_liuxiang(f'{char.name[:2]}流响')
            act = 'A'
        if act == 'A~':
            # 千咲的电锯长按。【先确认在电锯模式】: E*(齿轨轮回)被吞的话这一下退化成普通普攻。
            # 【入场等待要提到补 E 前面】: 这一格紧跟在切人后, 补的那发 E 一样会被入场动画吞。
            # 等完把 last_was_switch 清掉, 免得下面的 'A' 分支再等一次
            self.settle_before_hold(hold)
            self.last_was_switch = False
            # 【先补 R 再补 E】: R 回 40 点残响, 顺带把 E 的条件垫上
            if (self.SAFETY and self.CHI_R_RETRY and not self.chi_r_fired
                    and self.lib_ready_now(char, 2)):
                self.logger.info(f'{char.name}: R! 那一格没放出来, 电锯前补一次 '
                                 f'(万缕·汇终要盖住后面这串锯环·疾攻)')
                self.macro_mark(f'{char.name[:2]}电锯补R')
                if self.fire_r(char, f'{char.name[:2]}R补', self.LIB_FIRE_WINDOW):
                    self.chi_r_fired = True
                    self.wait_hud_back(tag=f'{char.name[:2]}R补anim',
                                       time_out=self.LIB_ANIM_TIME_OUT)
            state = self.chi_saw_state() if (self.SAFETY and self.CHI_SAW_CHECK) else None
            if self.SAFETY and self.CHI_SAW_GATE and state == 'gear':
                # 回场时图标还是齿轨轮回 = 上一格那下强化E 没放出去, 现在补(见 CHI_SAW_CHECK)
                self.logger.info(f'{char.name}: 电锯前 E 图标还是齿轨轮回 — 上一格强化E 没生效, 补按')
                char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
                char.record_resonance_use()
                self.summary.gate('gear_retry', status='sent')
                self.macro_mark(f'{char.name[:2]}电锯补E(还是齿轨轮回)')
                self.chi_in_saw = True
            elif self.SAFETY and self.CHI_SAW_GATE and state == 'e1':
                if not self.chi_in_saw:
                    self.macro_mark(f'{char.name[:2]}电锯前E是解弦之眼(不补)')
            elif self.SAFETY and self.CHI_SAW_GATE and not self.chi_in_saw:
                self.logger.info(f'{char.name}: 上一格没进电锯模式 — 长按前补一发 E(齿轨轮回)')
                self.macro_mark(f'{char.name[:2]}电锯补E')
                self.chi_in_saw = self.cast_enhanced_e(char, tag=f'{char.name[:2]}补',
                                                       cap=self.CHI_SAW_RETRY_WAIT)
            act = 'A'
            self.chi_in_saw = False      # 这一串打完接着就是锯环·终结, 电锯模式随之结束
        if act == 'A':
            # 【切人之后紧跟着的长按要多等一下】, 见 HOLD_AFTER_SWITCH
            self.settle_before_hold(hold)
            self.tap(hold)
            return False
        if act == 'AYC' and self.skip_cang:
            # 变奏后流响没空, 这一轮不放苍(见 YY_SKIP_CANG): 不长按, 等变奏入场演完就接 Q
            self.skip_cang = False
            self.summary.action('cang', 'skipped', reason='EY0_unlit')
            self.macro_mark(f'{char.name[:2]}跳过1苍')
            self.macro_wait(self.YY_SKIP_CANG_WAIT)
            return True
        heavy = None
        if act == 'AYC':
            heavy = 'cang'
            # 1苍: 重击早就出手了, 松手时刻只决定后面 Q/R 什么时候按, 见 YY_CANG_TRIM
            trim = self.OPENER_CANG_TRIM if self.loop_count == 0 else self.YY_CANG_TRIM
            hold = max(0.0, hold - trim)
            act = 'AY'
        elif act == 'AY' and hold >= 1:
            self.feathers += 1
            heavy = f'yu{self.feathers}'
        if act == 'AY' and credit > 0:
            # 上一格(E)核对剑式多用的时间从这下长按里扣: 重击是跟着 E 的动作出的, 不跟按下时刻,
            # 松手时刻照宏表不变
            hold = max(hold * 0.5, hold - credit)
        if act == 'AY':
            # 秧秧的长按(1苍/1羽/第2羽)。按满表里的时长, 期间只读图标打日志
            self.hold_traced(hold, f'{char.name[:2]}左键{hold:.2f}', heavy)
            return False
        if act == 'RY':
            if char is self and self.profile == 'yanlan_tune':
                cd = self.echo_cd_now(char)
                action = self.summary.data['actions']['Q']
                status = 'verified' if action.get('before_q_cd') is False and cd is True else action['status']
                self.summary.action('Q', status, before_r_cd=cd)
            return self.cast_yy_lib(char, hold, gap)
        if act == 'F?':
            return self.break_or_wait_tail()
        if act == 'W':
            # 向前走一下(循环宏第一格)。WASD 是游戏默认键位, 框架没把它放进 key_config
            self.task.send_key('w', down_time=hold)
            self.macro_mark('走W')
            return False
        if act == 'SPACE':
            self.task.send_key(self.task.key_config.get('Jump Key'), down_time=hold)
            self.macro_mark('跳')
            return False
        if act == 'E+':
            # 强化E1: 在同样长的一格里连发, 盖过变奏入场的 QTE 锁。见 E_SPAM_INTERVAL
            if not self.SAFETY:
                char.send_resonance_key(down_time=hold)
                char.record_resonance_use()
                self.macro_mark(f'{char.name[:2]}强化E1')
                return False
            self.spam_key(char.send_resonance_key, hold + gap, interval=self.E_SPAM_INTERVAL,
                          tag=f'{char.name[:2]}强化E1', poke=False)
            char.record_resonance_use()
            return True
        if act == 'E#':
            # 按到这个技能进 CD 为止。【先见过亮才认暗】(press_key_until_cd), 刚切进来那几帧
            # 技能栏还是上一个人的, 不带这道门会当场假成功
            if not self.SAFETY:
                char.send_resonance_key(down_time=hold)
                char.record_resonance_use()
                self.macro_mark(f'{char.name[:2]}E')
                return False
            entry = time.time()
            self.press_res_until_cd(char, self.E_CD_CAP, tag=f'{char.name[:2]}E',
                                     ready_grace=self.E_READY_GRACE)
            char.record_resonance_use()
            # 【判据成立也要把这一格的时间走完】: 提前走等于把后面每一格都往前挪,
            # 宏的节奏就不是宏表那个节奏了(切人确认也是这么处理的)
            left = (hold + gap) - (time.time() - entry)
            if left > 0:
                self.macro_wait(left)
            return True
        if act == 'E1':
            # 穗穗的强化E(醒春潮)。判据是 suisui_e1 这张图, 见 SUI_E1_GATE 那段注释
            if not self.SAFETY or not self.SUI_E1_GATE:
                char.send_resonance_key(down_time=hold)
                char.record_resonance_use()
                self.macro_mark(f'{char.name[:2]}E')
                return False
            entry = time.time()
            tag = char.name[:2]
            if self.fill_sui_e1(char, tag):
                self.cast_sui_e1(char, tag)
                char.record_resonance_use()
            elif self.SUI_E1_SKIP_IF_NOT_READY:
                # 【回路没满就不按】—— 按下去是普通E, 白吃一次 CD 还是进不了濯雨时
                self.macro_mark(f'{tag}强化E跳过(回路没满)')
            else:
                char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
                char.record_resonance_use()
                self.macro_mark(f'{tag}E(普通, 回路没满)')
            # 【判据成立也要把这一格的时间走完】: 提前走等于把后面每一格都往前挪
            left = (hold + gap) - (time.time() - entry)
            if left > 0:
                self.macro_wait(left)
            return True
        if act in ('R!', 'R3'):
            if act == 'R3':
                # 【穗穗专用的回路闸】: 三段回路没满就先接着点普攻, 满了立刻往下走
                self.wait_forte3(f'{char.name[:2]}回路')
            tag = f'{char.name[:2]}R'
            if self.tight and self.SAFETY:
                # 烟岚窗口里: 先直接连发, 没进才攒能量, 见 fire_r_tight
                fired = self.fire_r_tight(char, tag)
                if char.name == 'Chisa':
                    self.chi_r_fired = fired
                if fired:
                    self.wait_hud_back(tag=f'{tag}anim', time_out=self.LIB_ANIM_TIME_OUT)
                else:
                    self.macro_mark(f'{tag}_没出手(不补演出gap)')
                return True
            # 【能量不够就先点普攻攒】。放在回路闸后面: 那一段本来就在点 A, 能量顺带也涨了,
            # 先让它跑完再读, 免得白等一轮
            # 【接住返回值】: 它是"图标到底亮没亮", 下面决定还要不要走补救轮
            filled = self.fill_liberation(char, f'{char.name[:2]}能量')
            if not self.SAFETY:
                char.send_liberation_key(down_time=hold)
                char.record_liberation_use()
                self.macro_mark(f'{char.name[:2]}R')
                return False
            # 【连发到 HUD 消失, 不是"发一次然后盯着"】(2026-09-22 实机改的)。
            # 宏表里穗穗/千咲的 Q 那格【gap 就是 0】, R 紧跟着 Q 按下去会落在声骸动作里
            # 被游戏丢掉 —— 演出期间的按键是被丢弃的、不排队, 盖住整段只能靠连发。
            # 旧写法是"发一次 + watch_hud_gone 盯满整格", 症状是【白烧掉一整格 4.35 秒】
            # 才发现没出手再去补救(实录 SuR(没出,A x22) / ChR(没出,A x19))。
            # 启动轮之所以碰巧是好的, 是因为回路闸在前面等了 1.3 秒, 正好给了 Q 演完的时间
            fired = self.fire_r(char, tag, self.LIB_FIRE_WINDOW)
            if not fired and filled:
                # 【只有"能量闸说满了却没出手"才值得补救】—— 那种是按键被吞(收招/入场锁),
                # 多按几下能救回来。
                # 【能量闸自己就说没满的, 补救是白烧】: 它刚盯着 liberation_available()
                # 点了几秒图标都没亮 = 能量真的不够, 这时大招按 100 下也不出手。
                # 实机 21:31 那一轮正是这样: `ChR(x24, icon lit=False)` 之后
                # `ChR补救(x40, icon lit=False)` —— 整整 2 秒按了 40 下, 一次都没可能中。
                # 这 2 秒是千咲"站着不动"里最没道理的一段
                self.logger.info(f'{char.name}: 大招连发 {self.LIB_FIRE_WINDOW:.1f}s 没出手 — 再补救')
                fired = self.fire_r(char, f'{tag}补救', self.R_EXTRA_CAP)
            elif not fired:
                self.macro_mark(f'{tag}_能量不够(跳过补救)')
                self.logger.info(f'{char.name}: 能量闸就没攒满, 大招这一格直接放弃 — '
                                 f'补救那 {self.R_EXTRA_CAP:.1f}s 按不出来, 留给后面的格子')
            if char.name == 'Chisa':
                self.chi_r_fired = fired
            if fired:
                self.wait_hud_back(tag=f'{tag}anim', time_out=self.LIB_ANIM_TIME_OUT)
                # 【演出结束就走, 不补足 gap】(2026-09-22 实机: 千咲强化E "还是卡一下")。
                # 表里这一格的 gap 写的【就是演出时长】(千咲 3700 / 穗穗 4350), 是作者
                # 拿秒表估的; 而 wait_hud_back 是等 HUD 真的回来 —— 它比 gap 准。
                # 演出实测 3.49s 而 gap 给 3.75s, 补足那 0.26s 是纯站着, 紧跟着的强化E
                # 就被这 0.26 秒往后推。其余格子照旧补足(那些 gap 是节奏, 不是演出时长)
                return True
            # 【没出手就不补 gap】: 这一格的 gap(千咲 3700 / 穗穗 4350)写的【就是演出时长】,
            # 上面 fired 那一支的注释已经说了。既然大招压根没放出来, 也就没有演出要等 ——
            # 补足它只是让千咲多站 0.5 秒, 后面每一格跟着往后推
            self.macro_mark(f'{tag}_没出手(不补演出gap)')
            return True
        if act == 'E*':
            # 千咲的强化E。【先等收招】: 上一格是她的大招, HUD 回来 != 能出招
            if not self.SAFETY or not self.CHI_E_STAR:
                char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
                char.record_resonance_use()
                self.macro_mark(f'{char.name[:2]}E')
                return False
            entry = time.time()
            quick = False
            if self.tight and self.CHI_E_QUICK:
                # 收招那 TIGHT_CHI_R_TO_E 不干等, 趁 HUD 刚回来图标还没闪先认一次, 见 CHI_E_QUICK
                quick, w = self.chi_e_quick_lit(self.TIGHT_CHI_R_TO_E)
            self.macro_wait(max(0.0, (self.TIGHT_CHI_R_TO_E if self.tight else self.CHI_R_TO_E)
                                - (time.time() - entry)))
            if self.tight:
                # 烟岚窗口里的快速版: 读一次 -> 不亮才短攒 -> 按一次就走, 不回头确认。
                # 为什么这么做见 TIGHT_CHI_FILL_SAW。结果(按之前亮没亮)留给 A~ 那一格
                # 【稳定亮够 CHI_E_LIT_HOLD 才算】, 单帧/两帧会被技能栏闪白骗(见 CHI_E_LIT_MAX)
                ready = quick
                if not ready:
                    ready, w = self.chi_e_stable_lit(self.TIGHT_CHI_E_READ)
                if not ready and self.TIGHT_CHI_FILL_SAW > 0:
                    ready = self.fill_saw_resonance(char, tag=char.name[:2],
                                                    cap=self.TIGHT_CHI_FILL_SAW)
                self.send_e_once(f'{char.name[:2]}强化E({"快" if quick else "亮" if ready else "没亮"},'
                                 f'白{w:.3f},{time.time() - entry:.2f}s)', char)
                self.summary.gate('chisa_e', path='quick' if quick else 'slow', ready=ready,
                                  white=w, elapsed_s=round(time.time() - entry, 3))
                self.chi_in_saw = ready
                if not ready:
                    self.logger.info(f'{char.name}: 残响没攒满就按了强化E — 电锯那一格会补一发')
                left = (hold + gap) - (time.time() - entry)
                if left > 0:
                    self.macro_wait(left)
                return True
            # 残响不够就先点普攻攒够 —— 干等是等不来的。
            # 【它返回的就是"够没够"】, 所以下面直接按, 不再走 cast_enhanced_e 的
            # "等图标亮"那一遍: 同一个图标刚读过, 再确认一次纯粹多花 0.12 秒读屏,
            # 而用户要的就是"R 完就按"
            ready = self.fill_saw_resonance(char, tag=char.name[:2])
            self.send_e_once(f'{char.name[:2]}强化E({"亮" if ready else "没亮"})', char)
            self.chi_in_saw = ready and self.confirm_saw_mode(char, char.name[:2])
            if not ready:
                self.logger.info(f'{char.name}: 残响没攒满就按了强化E — 这一轮多半没进电锯')
            left = (hold + gap) - (time.time() - entry)
            if left > 0:
                self.macro_wait(left)
            return True
        if act in ('EY', 'EY0'):
            if not self.SAFETY or not self.YY_EX_GATE:
                char.send_resonance_key(down_time=hold)
                char.record_resonance_use()
                self.macro_mark(f'{char.name[:2]}E')
                return False
            entry = time.time()
            tag = f'{char.name[:2]}强化E'
            ready, clicks = self.wait_yy_ex(tag, fill=0.0 if act == 'EY0' else None, gate=act)
            if act == 'EY0' and ready is False and self.YY_SKIP_CANG:
                self.skip_cang = True
                self.macro_mark(f'{tag}流响没空,不按E,这一轮不放苍')
                self.logger.warning(f'{tag}: 变奏后流响没空(前面普攻没打中?) —— 普通E 在羽剑式按不出来, '
                                    f'这一轮放弃 1苍, 直接 Q R, 保住后面两个羽; 见 YY_SKIP_CANG')
                self.after_form_check(entry, hold, gap)
                return True
            self.send_e_once(f'{tag}({"照走" if ready else "没亮"},A x{clicks},'
                             f'{time.time() - entry:.2f}s)', char)
            self.fix_yy_form(tag, '羽' if act == 'EY' else '苍', char)
            if self.YY_EX_SNAPSHOT:
                self.yy_ex_snapshot('after')
            self.after_form_check(entry, hold, gap)
            return True
        if act in ('E苍', 'E羽'):
            entry = time.time()
            if self.already_form(act[1]):
                self.summary.gate('sword_form', target=act[1], observed=act[1], fixes=0)
                # 已经是这个剑式了(上一轮/这一轮前面错过一次), 再按反而翻走 —— 不按
                self.macro_mark(f'{char.name[:2]}E(已是{act[1]},不按)')
                self.after_form_check(entry, hold, gap)
                return True
            char.send_resonance_key(down_time=hold)
            char.record_resonance_use()
            self.macro_mark(f'{char.name[:2]}E')
            self.fix_yy_form(f'{char.name[:2]}E', act[1], char)
            self.after_form_check(entry, hold, gap)
            return True
        if act == 'E':
            char.send_resonance_key(down_time=hold)
            char.record_resonance_use()
        elif act == 'R':
            char.send_liberation_key(down_time=hold)
            char.record_liberation_use()
        elif act == 'Q':
            before_q = None
            if char is self and self.profile == 'yanlan_tune':
                before_q = self.echo_cd_now(char)
            char.send_echo_key(down_time=hold)
            if char is self:
                self.summary.action('Q', 'sent', self.input_backend(), before_q_cd=before_q, after_r_cd=None)
            char.record_echo_use()
        else:
            raise ValueError('unknown macro action ' + repr(act))
        self.macro_mark(f'{char.name[:2]}{act}')
        return False

    def run_macro(self, table, tag):
        """逐条回放一张宏表。中间【一次读屏都没有】, 时间到就走下一格。"""
        self.pending_fast_recovery = False
        chi = self.teammate('Chisa')
        sui = self.teammate('Suisui')
        if chi is None or sui is None:
            return False
        chars = {'YY': self, 'CHI': chi, 'SUI': sui}
        planned = sum(h + g for _, h, g, _ in table) / 1000.0 * self.MACRO_SPEED
        start = time.time()
        marks = len(self.macro_marks)
        self.chi_in_saw = False        # 每轮重新记账: 电锯模式不跨轮
        self.chi_r_fired = False
        self.skip_cang = False
        self.tight = False
        self.win_armed = False
        finished = False
        try:
            finished = self.play_rows(table, tag, chars, marks)
        finally:
            if not finished:
                # 【任务被停/出错也要留时间轴】: 手动停任务是异常一路抛上来的, 不写的话
                # 这一轮跑到哪、哪一格出的问题就全没了(09-26 18:27/18:29 两局就是这样)
                self.logger.info(f'{tag}(没跑完): {self.macro_timeline(marks)}')
        if finished:
            self.logger.info(f'{tag}: {len(table)} keys in {time.time() - start:.2f}s '
                             f'(table says {planned:.2f}s) — {self.macro_timeline(marks)}')
        elif self.macro_desync >= self.MACRO_ABORT_DESYNC:
            self.pending_fast_recovery = True
        return finished

    def play_rows(self, table, tag, chars, marks):
        """run_macro 的主体: 逐格回放。返回是不是整张表跑完了(失步放弃返回 False)。"""
        con_peeked = False
        for i, (act, hold_ms, gap_ms, _note) in enumerate(table):
            hold = hold_ms / 1000.0 * self.MACRO_SPEED
            gap = gap_ms / 1000.0 * self.MACRO_SPEED
            nxt = table[i + 1][0] if i + 1 < len(table) else ''
            if act == 'WIN':
                # 只是标记, 不按键不占时间: 窗口起点是【下一个切人键按下】那一刻
                self.tight = True
                self.win_armed = True
                self.summary.data['last_completed_row'] = i + 1
                continue
            if act.startswith('>'):
                con_full = act.endswith('^')
                target = chars.get(act[1:].rstrip('^'))
                if con_full and con_peeked:
                    self.summary.gate('concerto', actor=self.cur.name, full=True, early=True, elapsed_s=0.0)
                    self.macro_mark('协奏已满(提前读)')
                elif con_full and self.CON_GATE_BEFORE_INTRO and self.CON_GATE_WAIT > 0:
                    # 【变奏那一格之前先把协奏打满】, 见 CON_GATE_BEFORE_INTRO。
                    # 读到的是【现在场上那个人】的协奏圈 —— 变奏是他交出去的
                    holder = self.cur if self.cur is not None else self
                    # 【先把缓存打掉再读】: BaseChar.get_current_con() 开头是
                    # `if self.current_con == 1: return 1` —— 上一轮留下的 1 会让
                    # 整个闸门【一帧屏都不读就放行】, 等于没加。缓存只在"满协奏切出"
                    # 和重读队伍时才清, 中途切人失败那一类根本走不到那里。
                    # 清掉不影响记账: 下面拿到的 con_full 才是喂给 switch_out 的那个值
                    holder.current_con = 0
                    # 【读之前先刷一帧】: wait_con_at_least 内部不调 next_frame(),
                    # 读的是 task.frame 那张缓存帧 —— 上一格如果是纯 macro_wait(比如
                    # 末尾那格前面的 A 之后等 400ms), 读到的就是 400 毫秒前的画面。
                    # 实机见过 `等协奏(1.00,ok,A x0,0.01s)`: 0.01 秒、一下没点就"满",
                    # 快得不像真读了一次协奏环
                    self.task.next_frame()
                    to_me = target is self
                    watch = None
                    if (self.SAFETY and self.CHI_CON_E2 and holder is chars.get('CHI')):
                        self._chi_e2_done = False
                        self._chi_e2_next = 0.0
                        watch = lambda h=holder: self.chi_con_e2(h)
                    con_full = self.wait_con_at_least(
                        holder, self.CON_FULL_LEVEL,
                        tag=f'{holder.name[:2]}等协奏{"→秧" if to_me else ""}',
                        cap=self.CON_GATE_WAIT_INTRO if to_me else self.CON_GATE_WAIT,
                        on_poll=watch)
                    if not con_full:
                        # 【文案要跟着目标走】: 带 ^ 的格子现在有两个(交秧秧的、交穗穗的),
                        # 后果不一样 —— 只有交给秧秧那次丢的是羽挟苍空
                        who = target.name if target is not None else '下一个人'
                        extra = ('(羽挟苍空没了, 末尾的 1苍 会打空; 烟岚也拿不到)'
                                 if target is self else '')
                        self.logger.warning(
                            f'{tag}: {holder.name} 协奏没打满就到变奏格了 — 这一下按平切记账, '
                            f'{who} 拿不到变奏入场{extra}')
                if self.tight and act.endswith('^') and self.win_t0 > 0 and self.SAFETY:
                    # 翾舞1 之前千咲不能走(前置还没挂上), 见 YANLAN_MIN
                    early = self.YANLAN_MIN - self.time_elapsed_accounting_for_freeze(self.win_t0)
                    if early > 0:
                        self.macro_mark(f'等翾舞1({early:.2f})')
                        self.macro_wait(early)
                self.switch_confirmed = False
                consumed = self.macro_switch(target, hold, con_full, gap, row=i + 1)
                self.last_was_switch = True
                if self.win_armed:
                    self.win_armed = False
                    self.win_t0 = self.switch_key_at
                    self.win_log = []
                    self.window_start_confirmed = self.switch_confirmed
                    self.macro_mark(f'烟岚窗口起(按键@{self.win_t0 - self.macro_t0:.2f})')
                elif self.tight:
                    key_game = self.time_elapsed_accounting_for_freeze(self.win_t0) - (time.time() - self.switch_key_at)
                    self.win_log.append((act[1:].rstrip('^'), key_game, self.switch_confirmed))
                    if target is chars['CHI']:
                        confirmed = key_game + self.switch_arrived_at - self.switch_key_at
                        self.summary.data.update(last_chisa_press_game_s=round(key_game, 3),
                                                 last_chisa_confirm_game_s=round(confirmed, 3) if self.switch_confirmed else None)
                    if act.endswith('^'):
                        self.close_yanlan_window(tag, con_full)
            else:
                consumed = self.macro_key(act, hold, gap)
                self.last_was_switch = False
            con_peeked = False
            if not consumed:
                if (nxt.startswith('>') and nxt.endswith('^') and self.SAFETY
                        and self.CON_GATE_BEFORE_INTRO and self.CON_GATE_WAIT > 0
                        and gap >= self.CON_PEEK_LEAD + 0.05):
                    # 下一格是变奏: 趁这段空等提前读一次协奏, 见 CON_PEEK_LEAD
                    end = time.time() + gap
                    self.macro_wait(gap - self.CON_PEEK_LEAD)
                    con_peeked = self.peek_con_full(self.cur if self.cur is not None else self)
                    left = end - time.time()
                    if left > 0:
                        self.macro_wait(left)
                else:
                    self.macro_wait(gap)
            if self.macro_desync >= self.MACRO_ABORT_DESYNC:
                self.tight = False
                self.summary.data['abort_row'] = i + 1
                self.macro_mark(f'{tag}_放弃(失步x{self.macro_desync})')
                self.logger.warning(
                    f'{tag}: 切人累计 {self.macro_desync} 次没确认, 这一轮宏放弃 —— '
                    f'交回框架, 下一次从循环宏开头重来 (被打断了?)')
                return False
            self.summary.data['last_completed_row'] = i + 1
        return True

    def close_yanlan_window(self, tag, con_full):
        """变奏切秧秧那一下按出去了: 算烟岚窗口花掉的游戏时间, 打进日志。只记不改流程。

        起点和终点都是【切人键按下】的时刻(协奏闸在按键之前, 所以等协奏的时间算在里面)。
        游戏时间 = 墙钟扣掉窗口里大招演出的时停(wait_hud_back 记进 freeze 的那几段)。
        """
        self.tight = False
        wall = self.switch_key_at - self.win_t0
        game = (self.time_elapsed_accounting_for_freeze(self.win_t0)
                - (time.time() - self.switch_key_at))
        # 翾舞1(YANLAN_XUANWU)那一刻场上是谁: 窗口里最后一次切给千咲 ~ 这一下变奏
        chi_in = self.summary.data['last_chisa_press_game_s']
        on_chi = chi_in is not None and 0 <= chi_in <= self.YANLAN_XUANWU <= game
        actor = 'YY' if self.window_start_confirmed else None
        for who, at, confirmed in self.win_log:
            if at <= self.YANLAN_XUANWU:
                actor = who if confirmed else None
        interval_confirmed = all(ok for _, _, ok in self.win_log) and self.window_start_confirmed
        self.summary.data['yanlan'] = {
            'wall_s': round(wall, 3), 'game_s': round(game, 3), 'freeze_s': round(wall - game, 3),
            'xuanwu_actor_estimate': actor, 'predicted_hit': on_chi if interval_confirmed else None,
            'full_concerto_intro': bool(con_full and self.switch_confirmed),
            'buff_icon_status': 'unknown',
        }

    def settle_before_hold(self, hold):
        """切人之后紧跟着的长按, 先等入场演完再按下去(见 HOLD_AFTER_SWITCH)。

        【从确认到场那一刻算, 只补差额】; 烟岚窗口里换成 TIGHT_HOLD_AFTER_SWITCH。
        """
        if not (self.SAFETY and self.last_was_switch and hold >= self.HOLD_SETTLE_MIN):
            return
        settle = self.TIGHT_HOLD_AFTER_SWITCH if self.tight else self.HOLD_AFTER_SWITCH
        left = settle - (time.time() - self.switch_arrived_at)
        if left > 0:
            self.macro_wait(left)
            self.macro_mark(f'长按前等入场({left:.2f})')

    def hold_traced(self, hold, tag, heavy):
        """按住左键 hold 秒, 【中途一下都不松】; 期间隔一会儿读一次重击就绪图标打日志。

        前台时走 SendInput(见 YY_TAIL_SENDINPUT), 时间轴里 SI = SendInput, PM = PostMessage。

        秧秧的重击要连续按住才派生, 松开重按会把蓄力打断(09-22 实机 12 轮栽 10 轮),
        所以这里只读不动 —— 读屏不发输入, 不影响按住的状态。
        """
        foreground = self.game_foreground()
        direct = self.attack_down(self.YY_TAIL_SENDINPUT and foreground)
        if heavy:
            self.summary.action(heavy, 'sent', 'SI' if direct else self.input_backend(),
                                foreground=foreground, hold_s=round(hold, 3), released=False)
        start = time.time()
        trace = []
        unknown_samples = []
        next_read = 0.0
        try:
            while True:
                left = hold - (time.time() - start)
                if left <= 0:
                    break
                # 快到点了就别再读屏: 一次读屏几十毫秒, 会把松手推迟
                pending = getattr(self, 'yy_ex_verify_pending', None)
                if pending and time.time() - start >= 0.20 and left > 0.10:
                    self.yy_ex_verify_pending = None
                    self.yy_ex_after_check(pending)
                if (self.M_YU_TRACE and left > 0.10
                        and time.time() - start >= next_read):
                    next_read = (time.time() - start) + self.M_YU_TRACE_EVERY
                    self.task.next_frame()
                    hud = (False, None, 0)
                    reason = None
                    try:
                        hud = self.read_hud()
                        lit = bool(self.is_mouse_forte_full()) if hud[0] else None
                        if lit is None:
                            reason = 'no_hud'
                    except Exception:
                        lit = None
                        reason = 'read_error'
                    elapsed = round(time.time() - start, 2)
                    trace.append((elapsed, lit))
                    if heavy and lit is None:
                        actor = self.hud_actor(hud)
                        unknown_samples.append(dict(elapsed_s=elapsed, reason=reason, hud_count=hud[2],
                                                    observed_actor=actor.name if actor else None))
                self.macro_wait(min(0.05, max(0.0, hold - (time.time() - start))))
        finally:
            self.release_attack()
            if heavy:
                self.summary.action(heavy, 'sent', released=True, forte_icon_trace=trace,
                                    forte_icon_unknown=unknown_samples)
        self.macro_mark(f'{tag}({time.time() - start:.2f}s,{"SI" if direct else "PM"})')
        if trace:
            self.logger.info(f'{tag}: forte icon trace {trace}')

    def cast_yy_lib(self, char, hold, gap):
        """秧秧的大招('RY'): 连发到出手 -> 等演出结束 -> 落地 -> 等收招 M_R_TO_E。

        后面紧跟的 E 是单发(剑式切换不能连发), 被收招吞了, 后面那一路长按打出来的就是
        苍剑式普攻 —— 所以按"HUD 回来 + M_R_TO_E"走, 不按表里的 5000 盲等。
        返回【gap 是不是已经在这里用掉了】(跟 macro_key 一致)。
        """
        tag = f'{char.name[:2]}R'
        if not self.SAFETY:
            char.send_liberation_key(down_time=hold)
            char.record_liberation_use()
            self.macro_mark(tag)
            return False
        spent = 0.0
        if self.fire_r(char, tag, self.M_R_WINDOW):
            self.wait_hud_back(tag=f'{tag}anim', time_out=self.LIB_ANIM_TIME_OUT)
            t0 = time.time()
            self.check_echo_used(char)
            spent = time.time() - t0      # 读声骸那一下算在收招的等待里, 不往后推 E
        else:
            self.logger.info(f'{tag}: 秧秧大招没出手(能量没满?), 照走 —— 少 1 点苍翎, '
                             f'1羽 可能打不出来')
        if self.M_WAIT_DOWN_BEFORE_E and self.flying():
            self.logger.info(f'{tag}: 大招收尾人还在空中, 先等落地再按 E')
            self.macro_mark(f'{tag}等落地')
            self.wait_down()
        self.macro_wait(max(0.0, self.M_R_TO_E - spent))
        return True

    def settle_after_break(self):
        """处决完等秧秧收招(见 YU_AFTER_BREAK_SETTLE), 不点不按 —— 下一条宏第一格就是 W/E。"""
        if self.YU_AFTER_BREAK_SETTLE > 0:
            self.macro_wait(self.YU_AFTER_BREAK_SETTLE)
            self.macro_mark(f'处决后等收招({self.YU_AFTER_BREAK_SETTLE:.2f})')

    def break_or_wait_tail(self):
        """两条宏的最后一格('F?')。返回 True(时间自己管)。

        有处决提示就按 —— 处决取消羽的后摇, try_f_break 等 HUD 回来才返回, 再等 YU_AFTER_BREAK_SETTLE 收招。
        没有就等 YU_NO_BREAK_TAIL 让后摇演完, 期间一直探, 提示晚几帧才亮也照按。
        """
        if self.try_f_break('收尾'):
            self.settle_after_break()
            return True
        end = time.time() + self.YU_NO_BREAK_TAIL
        while True:
            left = end - time.time()
            if left <= 0:
                break
            self.macro_wait(min(self.YU_BREAK_POLL, left))
            if time.time() < end and self.try_f_break('收尾(后摇里)'):
                self.settle_after_break()
                return True
        self.macro_mark(f'没处决等后摇({self.YU_NO_BREAK_TAIL:.2f})')
        return True

    def perform_opener(self, entry_char=None):
        return self._perform_round(entry_char, opener=True)

    def perform_loop(self, entry_char=None):
        return self._perform_round(entry_char, opener=False)

    def _perform_round(self, entry_char, opener):
        if getattr(self.task, '_ww_macro_busy', False) or not self.is_in_yangqiansui:
            return False
        self.select_profile()
        self.loop_count = 0 if opener else self.loop_count + 1
        self.feathers = 0
        self.hold_credit = 0.0
        self.last_was_switch = False
        self.yy_ex_verify_pending = None
        self.win_t0 = 0.0
        name = 'opener' if opener else f'loop#{self.loop_count}'
        self.summary = RoundSummary(self.task, name, self.profile)
        previous = getattr(self.task, 'skip_combat_check', False)
        f_on_switch = [(c, c.check_f_on_switch) for c in self.task.chars]
        self.macro_start()
        completed = False
        try:
            self.macro_enter(entry_char)
            first = self.teammate('Suisui') if opener else self
            if self.cur is not first and not self.quick_switch(first):
                return False
            table = self.OPENER_MACRO if opener else self.LOOP_MACRO
            completed = self.run_macro(table, name)
            return completed
        finally:
            try:
                self.release_attack()
            finally:
                for char, enabled in f_on_switch:
                    char.check_f_on_switch = enabled
                self.task.skip_combat_check = previous
                self.mark_busy(False)
                self.tight = self.win_armed = self.poking = False
                self.summary.finish(completed, time.time() - self.macro_t0,
                                    self.time_elapsed_accounting_for_freeze(self.macro_t0))

    def run_opener_from(self, entry_char):
        if not self.opener_pending():
            return False
        self.opener_armed = False
        self.last_opener = time.time()
        return self.perform_opener(entry_char)
