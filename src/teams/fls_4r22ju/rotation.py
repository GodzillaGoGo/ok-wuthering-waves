"""绯洛穗启动轴与循环轴，基于楽山 v1.0.0。"""

import os
import time

from src.Labels import Labels

from .macro_kit import MacroBroken, MacroKit, f_settings, start_enable_watch
from .macro_tables import MacroTables
from .telemetry import RoundSummary
from .vision_gates import VisionGates


PROFILES = {
    'baseline': {},
    'sig_tune': {
        'SU_PRE_R1_CON_GATE': True,
        'SU_PRE_R1_CON_TARGET': 0.78,
        'SU_PRE_R1_CON_CAP': 3.6,
        'SU_PRE_R_CON_GATE': False,
        'SU_CON_GATE': True,
        'SU_CON_SETTLE': 0.15,
        'SU_CON_CONFIRM': 2,
        'SU_CON_CAP': 1.5,
        'SU_CON_TAP_GAP': 0.13,
        'DSL_REPULSE_AT': (2.60, 4.20),
        'LU_FAIL_DIAG': True,
        'R1_CAP': 4.00,
        'R1_ENERGY_POKE': True,
        'DEAD_FALLBACK_MAX': 2,
    },
}


class Rotation(MacroTables, MacroKit, VisionGates):
    """绯雪。绯洛穗(绯雪/洛瑟菈/穗穗)手打宏轴里她是【整条轴的持宏者】, 三个人的 do_perform 都转到 drive()。

    ================= 轴的出处 =================
    群友 2026-10-30 用跑轴记录插件手打的一局(反馈包 20261030_204846_手打_Hiyuki__Lucilla__Suisui, 2560x1440,
    带 NVIDIA 录屏 + 键位浮层)。启动轴 + 一圈循环轴, 两遍手打的同一步误差基本在 ±0.03s 内, 宏表就是这两遍的按键时刻。
    作者编队 1 穗穗 / 2 洛瑟菈 / 3 绯雪; 代码【按角色切人】, 编队随意。闪避用右键。

    ================= 轴的形状 =================
    前段(左键一路按着, 换上来的人接着打; 启动轴从穗穗开始, 循环轴从 R2 演完的绯雪开始):
        启动: 切绯雪 -> 切穗穗 E -> 切绯雪 E -> 切穗穗 E -> 切绯雪 Q R1(见心, 变身预求身)
        循环: 切穗穗 -> 切绯雪 E -> 切穗穗 E -> 切绯雪 Q R1
    R1 演完: 绯雪 E -> 切穗穗 (启动轴 Q) R -> 穗穗大招演出里松左键
    穗穗演完: 切洛瑟菈 长按 E 1.00s(完美焦距, 手打 0.85 卡在变金起点上) -> 追光到账后 Q R
    洛瑟菈演完: A A -> 切绯雪 A + 按住左键 + 跳 -> 按着左键切回洛瑟菈 = 追忆断舍离 -> 断舍离演出里松左键
    断舍离演出快完(HUD 消失后 1.34s, 演出里按)切绯雪(变奏) -> 主段(按表: 闪避进居合架势 -> 居合 -> 跳/E 取消,
        3 居合后长按枯霜, 有处决就处决) -> R2(归刃)
    R2 演完 = 一圈结束, 交回框架; 下一次框架调进来就是循环轴。

    ================= 判据 =================
    几乎全按时间走(作者原话: 很多操作要完全按照宏来, 没什么判定的时间)。只在下面几处读屏:
    - 切人: 按数字键后读队伍 HUD 认上场的人, 后面第一下技能键等它认到再按(切人失败 1.5s 放弃整圈)。
    - 大招/演出: R 连按到 HUD 连续消失 = 出手; 演完 = HUD 回来, 下一段以 HUD 回来那一刻为锚。
    - 【预求身回路条上没有直接的"居合次数"】, 能读到的是三样:
      · 剑身两颗徽记 = 寒意够几次居合(每 100 一颗, 最多显示 2 颗)。寒意满 300 时居合扣 100 还剩 2 颗, 徽记不变 ——
        10-30 23:08 实机前 3 次居合都打出来了(画面上居合 1+4 段伤害), 徽记一直 2 颗。所以徽记只记日志, 不拿来判"居合没出"。
      · 徽记蓝 = 这一颗的居合带武霜(给淬寒), 淡 = 不带; 3 点武霜用完全变淡。
      · 【淬寒满 3 层(= 3 次带武霜的居合) = 回路条右边鼠标小图标换成长按枯霜那个(框架模板 hiyuki_lib_forte)】:
        手打录屏两遍, 第 3 次居合按下后 0.16 / 0.19s 亮(2K 0.82~0.91, 1080 0.81~0.87), 一直亮到枯霜放完, 其他时间 0。
    - 闪避门: 进居合架势的那下闪避, 闪避键图标要是披风(框架模板 hiyuki_right)。到点亮着就照表按; 不亮就补一下普攻
      (攻击动作之后才闪得进架势, 普攻后 ~0.1s 就亮), 亮了再按, 后面整段顺延。手打两遍每一下到点都亮着, 照手打的情况走不会多等。
      【手打的走法跟 Boss 冻没冻住有关】: 居合命中时目标霜冻效应 >=10 层才冻成冰块(霜结)。手打第 1 刀居合就把「虚幻珍宝」冻住,
      绯雪落在冰块上, 第 2 刀后的跳+E 是从地面起的白玉切; 没冻住(23:36 打「燎照之骑」、10-31 01:11/01:12 虚幻珍宝第 1 刀后
      破盾白闪+处决提示)绯雪从第 1 次跳起一直在空中, 跳+E 成了空中落华, 落华之后 1.3s 披风都不亮。
    - 启动轴主段 6 刀进架势后的居合: 比手打早 OP_IAI_LEAD 按(游戏缓存到能出手那帧才出); 第 1 刀的跳挪到闪避后 0.616s
      (手打 0.566s 那下跳会把还没出手的居合顶掉, 补上 3A 之后常常居合没出、Boss 没冻住)。
    - 启动轴的 R2 最好在穗穗的烟岚里放: 烟岚 = 洛瑟菈延奏(绯雪变奏第 30F)给绯雪, 持续 14s 游戏时间(全局时停里不走),
      没有图标。按 R2 时离切人 ~13.9s 游戏时间, 比手打慢就赶不上:
      绯雪晚到的那 0.05~0.07s 是真晚到(烟岚也跟着晚, 不吃烟岚), 照样顺延; 处决前刚看到过提示就到点直接按;
      但三次跳起来之后那下进架势的闪避都要等落地那一下打出来(认定落地后 0.09s)再闪: 闪早了少寒意, 居合 6 后面那下 A
      接不成第 7 刀居合(见 DL_HIT_GAP)。第 1 刀等架势、绯雪晚到顺延的, 在居 2、居 3 后那下跳追回来(手打那两下跳在居合出手后
      0.11~0.13s 才按, 有富余, 见 IAI_J_MIN), 不早于手打; R2 前那次读怪提前读掉, 到点直接按。
    - 空中/地面: E 图标在空中换成落华样式(模板见文件头)。手打每一下进架势的闪避、每一下跳都在地上, 所以
      闪避门之前人在空中就先等落地(跳起/落华后最多 0.8s; 没冻住时站在倒地的宝箱上也算空中, 超过就不等), 主段表上的跳碰上人在空中就不按(不然是二段跳, 越飘越高)。
    - 枯霜门: 到点时 hiyuki_lib_forte 亮着就照表按; 不亮再等一会儿, 还不亮(淬寒没满)且还有徽记才补一刀 闪避->居合, 补完亮了再按。
    - 切回洛瑟菈后按着左键一直打到断舍离(协奏满)才照常演出里切绯雪变奏; 转火那圈前面两下 A 没算上, 会晚 1~2s, 6s 都不出才照切。
    - 切人有 ~1s 冷却(刚换下来的人 1s 内切不回来, 手打最紧的一次 1.03s): 按数字键前先等够, 免得按了被吞再重按。
    - 处决只在怪身上有 F 提示时按(F 也是拾取键)。提示跟着 Boss 满屏跑(冰块被打到屏幕边缘、镜头贴脸时在右上),
      读框用全宽; 主段里顺手每 0.5s 看一眼, 到点那一帧被挡住但 1.2s 内看到过也照按。
      循环轴那格到点读一次就定(不再多等), 没提示(转火刚换上的新怪偏谐是空的)就连点普攻 2.0s(BRK_SPAM), 比处决那段多出的时间后面整段顺延。
    - 转火(矩阵奇藏一轮一只, 打死了刷下一只): 有没有怪 = 锁定图标锁着 / Boss 破盾图标 / 血条 任一读到。宏里离下一个按键
      够远时每 0.3s 顺手读一次; 有怪、锁定图标明确是没锁就按中键锁上。只在三处判"没怪"并等新怪: R2 前(最多 5s, R2 留给
      下一只)、R2 演完(最多 10s, 不然穗穗变奏打空没协奏)、循环轴圈首。前段/主段中途死了不停(按着的键和增益都在走)。

    ================= 改这个文件之前先读 =================
    - 引擎原语(切人记账 / F 监视 / 开关监视 / HUD 看门狗)抄自 skill 自带 Hsin__Rover__Suisui/Hsin.py。
    - 【所有按键走 SendInput】: 按住左键跨切人只有系统级输入做得到; 不在前台退回 PostMessage 只能凑合。
    - 宏表时刻是"相对锚点的秒", 锚点 = 段开头那个可读的事件(按下左键 / R 演完 HUD 回来 / 切人那一下)。
      某一步因为等切人/补居合/处决晚了, 后面整段跟着顺延(self.shift), 保持手打的间隔。
    - 自定义 __init__ 里跟内置版同名的字段会被打回内置值, 要保住就在 reset_state() 里重申。
    """

    SU_PRE_R1_CON_GATE = False
    SU_PRE_R1_CON_TARGET = 0.76
    SU_PRE_R1_CON_CAP = 3.5
    SU_PRE_R_CON_GATE = False
    SU_CON_GATE = False
    SU_CON_SETTLE = 0.0
    SU_CON_CONFIRM = 1
    DSL_REPULSE_AT = ()
    LU_FAIL_DIAG = False
    R1_ENERGY_POKE = False
    DEAD_FALLBACK_MAX = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.opener_armed = True
        self.last_opener = -1
        self.macro_t0 = 0.0
        self.macro_marks = []
        self.cur = None
        self.use_si = True
        self.held = {}                 # 按着的键 -> 走的哪条路('si' / 'pm'), 松开要走同一条
        self.vk_cache = {}
        self.shift = 0.0               # 本段因为等切人/补居合/处决累计顺延了多少秒
        self.worst_late = 0.0
        self.sw_target = None          # 按了数字键还没认到的那个人
        self.sw_source = None
        self.sw_at = 0.0
        self.sw_last = 0.0
        self.sw_n = 0
        self.sw_untrusted = 0
        self.sw_out_at = {}            # 类名 -> 认到被换下来的时刻(切人冷却用)
        self.poll_at = 0.0
        self.hud_seen_at = 0.0         # 最后一次读到队伍 HUD 在场的时刻(HUD_LOST_ABORT 用)
        self.hud_watch = False
        self.drive_log_at = 0.0
        self.timeline_logged = True
        self.loop_count = 0
        self.hy_form = None            # 'base' = 没变身, 'yq' = 预求身(R1 之后、R2 之前); None = 不知道
        self.r2_back_at = -99.0
        self.iai_box = None
        self.iai_box_size = None
        self.iai_reset()
        self.tf_reset()
        self.profile = 'baseline'
        self.consecutive_sw_fails = 0
        self.summary = None
        self.warmed = None             # 预热过模板的画面尺寸
        # reset_state() 只在 load_chars() 时跑, 而角色对象会被粘性复用 —— 这里也要启一次
        try:
            start_enable_watch(self.task, self.logger)
        except Exception:
            pass


    @property
    def is_in_hls(self) -> bool:
        """本队 = 绯雪 + 洛瑟菈 + 穗穗。按类名判。"""
        members = 0
        for char in self.task.chars:
            if char and char.name in {'Lucilla', 'Suisui'}:
                members += 1
        return members == 2

    def teammate(self, name):
        if name == self.name:
            return self
        for char in self.task.chars:
            if char is not None and char.name == name:
                return char
        return None

    def opener_pending(self):
        return self.opener_blocked_by() is None

    def opener_blocked_by(self):
        """启动轴不跑的原因; 返回 None 表示该跑。"""
        if not self.is_in_hls:
            return 'team is not hiyuki/lucilla/suisui'
        if not self.opener_armed:
            restarted = getattr(self.task, '_ww_task_restarted_at', -1)
            if restarted > self.last_opener:
                self.logger.info('auto combat 重开过 — 启动轴重新武装, 从头跑')
                self.opener_armed = True
                return None
            return 'already armed-down (ran once this combat)'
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

    # ==================== 档位与轮末摘要 ====================
    def select_profile(self):
        requested = (getattr(self.task, '_fls_profile', None)
                     or getattr(self.task, '_custom_team_profile', None)
                     or os.getenv('OKWW_FLS_PROFILE') or 'sig_tune')
        for key in PROFILES[self.profile]:
            self.__dict__.pop(key, None)
        self.profile = requested if requested in PROFILES else 'sig_tune'
        self.__dict__.update(PROFILES[self.profile])

    def begin_summary(self, name):
        self.summary = RoundSummary(self.task, name, self.profile, self.use_si, self.macro_t0)

    def finish_round(self, previous, broken_reason):
        try:
            self.macro_exit(previous)
        finally:
            summary, self.summary = self.summary, None
            if summary is not None:
                try:
                    summary.finish(broken_reason, time.time(), self.shift, self.macro_timeline())
                except (OSError, ValueError) as exc:
                    self.logger.warning(f'hls: summary write failed: {exc}')

    def play_segment(self, rows, anchor, tag):
        try:
            self.play(rows, anchor, tag)
        finally:
            if self.summary is not None:
                self.summary.segment(tag, anchor, self.shift)

    def handoff(self, from_char, to_char):
        super().handoff(from_char, to_char)
        if self.DEAD_FALLBACK_MAX:
            self.consecutive_sw_fails = 0

    def _read_con(self, char):
        # BaseChar.is_con_full() trusts a cached 1, even after the HUD value changes.
        char.current_con = 0
        try:
            full = bool(char.is_con_full())
        except Exception:
            full = False
        try:
            con = float(self.task.get_current_con())
        except Exception:
            con = None
        return full or con == 1.0, con

    def _suisui_e1_lit(self):
        try:
            return bool(self.task.find_one(Labels.suisui_e1, threshold=0.75))
        except Exception:
            return False

    def _suisui_forte3_lit(self):
        try:
            return bool(self.task.find_one(Labels.suisui_forte3, threshold=0.75))
        except Exception:
            return False

    def wait_suisui_pre_r_con(self, su, tag):
        self.need_field(f'{tag}穗')
        start = time.time()
        deadline = start + self.SU_PRE_R_CON_CAP
        full, before = self._read_con(su)
        after = before
        target = self.SU_PRE_R_CON_TARGET
        hit = full or (before is not None and before >= target)
        taps = 0
        e1_used = False
        wait_s = 0.0
        if not hit:
            self.press('LMB', True)
            next_tap = start
            while not hit and time.time() + self.KEY_TAP <= deadline:
                if time.time() >= next_tap:
                    use_e1 = not e1_used and self._suisui_e1_lit()
                    now = time.time()
                    if now + self.KEY_TAP > deadline:
                        break
                    self.tap_now('E' if use_e1 else 'LMB', self.KEY_TAP)
                    e1_used = e1_used or use_e1
                    next_tap = now + self.SU_CON_TAP_GAP
                    taps += 1
                self.poll()
                full, after = self._read_con(su)
                hit = full or (after is not None and
                               (after >= target or (after >= 0.68 and self._suisui_forte3_lit())))
            wait_s = time.time() - start
        self.record_gate('suisui_pre_r_con', before_con=before, after_con=after,
                         hit=hit, wait_s=wait_s, taps=taps, e1_used=e1_used)
        self.macro_mark(f'{tag}穗R前协奏({before}->{after},hit={hit},x{taps},E1={e1_used},{wait_s:.2f}s)')

    def wait_suisui_pre_r1_con(self, su, tag):
        start = time.time()
        self.need_field(f'{tag}穗')
        su.current_con = 0
        self.poll()
        full, before = self._read_con(su)
        after = before
        target = self.SU_PRE_R1_CON_TARGET
        hit = full or (before is not None and before >= target)
        taps = 0
        e1_used = False
        if not hit:
            was_lmb_held = 'LMB' in self.held
            self.press('LMB', True)
            next_tap = time.time()
            deadline = next_tap + self.SU_PRE_R1_CON_CAP
            while not hit and time.time() + self.KEY_TAP <= deadline:
                if time.time() >= next_tap:
                    use_e1 = not e1_used and self._suisui_e1_lit()
                    now = time.time()
                    if now + self.KEY_TAP > deadline:
                        break
                    self.tap_now('E' if use_e1 else 'LMB', self.KEY_TAP)
                    e1_used = e1_used or use_e1
                    next_tap = now + self.SU_CON_TAP_GAP
                    taps += 1
                self.poll()
                full, after = self._read_con(su)
                hit = full or (after is not None and after >= target)
            if was_lmb_held:
                self.press('LMB', False)
        # 把到点后的读帧和补攻一起计入顺延，保留切人、Q、R1 的表内间距。
        extra = time.time() - start
        self.shift += extra
        self.record_gate('suisui_pre_r1_con', before_con=before, after_con=after,
                         hit=hit, wait_s=extra, taps=taps, e1_used=e1_used)
        self.macro_mark(f'{tag}穗R1前协奏({before}->{after},hit={hit},x{taps},E1={e1_used},{extra:.2f}s)')
        return extra

    def wait_suisui_con(self, su, tag):
        if self.SU_CON_SETTLE > 0:
            self.macro_wait(self.SU_CON_SETTLE)
            self.poll()
        start = time.time()
        deadline = start + self.SU_CON_CAP
        confirm = self.SU_CON_CONFIRM

        def sample():
            full, con = self._read_con(su)
            return (con is not None and con >= 0.999 if confirm >= 2 else full), con

        matched, before = sample()
        after = before
        streak = int(matched)
        while 0 < streak < confirm and time.time() < deadline:
            self.poll()
            matched, after = sample()
            streak = streak + 1 if matched else 0

        wait_s = 0.0
        next_tap = start
        taps = 0
        if streak < confirm:
            while streak < confirm:
                now = time.time()
                if now >= deadline:
                    break
                if not streak and now >= next_tap:
                    if now + self.KEY_TAP > deadline:
                        break
                    self.tap_now('LMB', self.KEY_TAP)
                    next_tap = now + self.SU_CON_TAP_GAP
                    taps += 1
                self.poll()
                matched, after = sample()
                streak = streak + 1 if matched else 0
            wait_s = time.time() - start
        anchor = time.time()
        full = streak >= confirm
        self.record_gate('suisui_con_gate', before_con=before, after_con=after,
                         full=full, wait_s=wait_s, taps=taps)
        self.macro_mark(f'{tag}穗协奏({before}->{after},full={full},x{taps},{wait_s:.2f}s)')
        return anchor

    def wait_disengage_with_repulse(self, tag, dsl_start):
        until = dsl_start + self.DSL_GONE_CAP
        gone = 0
        gone_at = None
        count = 0
        while time.time() < until:
            if not self.poll():
                gone += 1
                if gone_at is None:
                    gone_at = time.time()
                if gone >= self.LIB_GONE_CONFIRM:
                    self.macro_mark(f'{tag}断舍离(进演出)')
                    return gone_at
                continue

            gone = 0
            gone_at = None
            if count < len(self.DSL_REPULSE_AT):
                at_s = self.DSL_REPULSE_AT[count]
                now = time.time()
                if dsl_start + at_s <= now and now + 0.04 <= until:
                    self.press('LMB', True)
                    self.macro_wait(0.04)
                    self.press('LMB', False)
                    count += 1
                    self.record_gate('dsl_repulse', at_s=at_s, count=count)
                    self.macro_mark(f'{tag}断续按#{count}')
        self.macro_mark(f'{tag}断舍离(没进演出)')
        return None

    def record_lucilla_r_failure(self, tag):
        try:
            con = self.task.get_current_con()
        except Exception:
            con = None
        try:
            e_cd = self.task.get_cd('resonance')
        except Exception:
            e_cd = None
        self.record_gate('lucilla_r_diag', con=con, e_cd=e_cd)
        self.logger.warning(f'{tag}洛R: con={con}, e_cd={e_cd}')

    # ==================== 大招 ====================

    def fire_lib(self, char, tag, cap, every, hold=None):
        """char 在场时连按 R 到 HUD 连续消失。返回第一帧消失的时刻, 放不出来返回 None。"""
        hold = self.KEY_TAP if hold is None else hold
        self.need_field(tag)
        if self.cur is not char:
            raise MacroBroken(f'{tag}: 场上是 {getattr(self.cur, "name", None)} 不是 {char.name}')
        start = time.time()
        skill = 'R1' if char is self else f'{char.name}.R'
        n = gone = 0
        pokes = 0
        e_used = False
        energy_poke = self.R1_ENERGY_POKE and char is self
        gone_at = None
        next_press = start
        while time.time() - start < cap:
            pressed = gone == 0 and time.time() >= next_press
            if pressed:
                self.tap_now('R', hold)
                n += 1
                next_press = time.time() + max(0.0, every - hold)
            if not self.poll():
                gone += 1
                if gone_at is None:
                    gone_at = time.time()
                if gone >= self.LIB_GONE_CONFIRM:
                    self.task.skip_combat_check = True
                    try:
                        char.record_liberation_use()
                    except Exception:
                        pass
                    self.macro_mark(f'{tag}(出手,x{n},{gone_at - start:.2f}s)')
                    if pokes:
                        self.record_gate('r1_energy_poke', pokes=pokes, elapsed_s=round(gone_at - start, 3))
                        self.macro_mark(f'{tag}补能x{pokes}')
                    if self.summary is not None:
                        self.summary.skill(skill, True, gone_at - start, n)
                    return gone_at
            else:
                gone = 0
                gone_at = None
                if energy_poke and pressed and n >= 3:
                    try:
                        needs_energy = not char.liberation_available()
                    except Exception:
                        needs_energy = False
                    if needs_energy:
                        use_e = False
                        if not e_used:
                            try:
                                use_e = char.resonance_available()
                            except Exception:
                                pass
                        # 补能点按放在本次 R 的重试间隙，保留下一次 R 的时刻。
                        if time.time() + self.KEY_TAP <= min(next_press, start + cap):
                            if not pokes:
                                self.press('LMB', True)
                            self.tap_now('E' if use_e else 'LMB', self.KEY_TAP)
                            e_used = e_used or use_e
                            pokes += 1
        try:
            lit = bool(char.liberation_available())
        except Exception:
            lit = 'err'
        self.macro_mark(f'{tag}没出(x{n})')
        self.logger.warning(f'{tag}: {char.name} 的 R 按了 {n} 次没进演出 (图标亮={lit})')
        if self.summary is not None:
            self.summary.skill(skill, False, time.time() - start, n)
        return None

    def fire_r2(self, tag, hold):
        """绯雪 R2。点按版(hold 短)按完 R2_TAP_WINDOW 内看 HUD 消失; 按住版【整段按住不重发】, 松手后 R2_HOLD_WINDOW 内看。
        hold=None: 一直按住到游戏自己放(HUD 连续消失才松, 最多 R2_AUTO_CAP)。
        没进演出就整个再来一次, 最多 R2_TRIES 次。返回第一帧消失的时刻或 None。"""
        self.need_field(tag)
        if self.cur is not self:
            raise MacroBroken(f'{tag}: 场上是 {getattr(self.cur, "name", None)} 不是绯雪')
        auto = hold is None
        window = self.R2_TAP_WINDOW if not auto and hold < 0.3 else self.R2_HOLD_WINDOW
        started = None
        recovery = tag.endswith('收尾')
        for i in range(self.R2_TRIES):
            self.press('R', False)
            t_down = time.time()
            if i == 0:
                started = t_down
                if self.summary is not None and self.summary.intro_at is not None:
                    self.summary.yanlan(started)
            gone = 0
            gone_at = None
            try:
                end = t_down + (self.R2_AUTO_CAP if auto else hold)
                while time.time() < end:
                    left = end - time.time()
                    if left >= self.READ_MIN_GAP:
                        if not self.poll():
                            gone += 1
                            gone_at = gone_at or time.time()
                            if auto and gone >= self.LIB_GONE_CONFIRM:
                                break
                        else:
                            gone = 0
                            gone_at = None
                    else:
                        time.sleep(max(0.0, left))
            finally:
                self.press('R', True)
            if auto:
                self.macro_mark(f'{tag}R2按住{time.time() - t_down:.2f}s{"自己放了" if gone >= self.LIB_GONE_CONFIRM else "没放,松手"}')
            if gone < self.LIB_GONE_CONFIRM:
                gone_at = self.wait_hud_gone(f'{tag}R2{"" if i == 0 else f"重按#{i}"}', time.time() + window)
            if gone_at is not None:
                self.task.skip_combat_check = True
                try:
                    self.record_liberation_use()
                except Exception:
                    pass
                if self.summary is not None:
                    self.summary.r2(recovery, True, gone_at - started, i + 1, hold)
                return gone_at
        self.logger.warning(f'{tag}: R2 按了 {self.R2_TRIES} 次没进演出')
        if self.summary is not None and started is not None:
            self.summary.r2(recovery, False, time.time() - started, self.R2_TRIES, hold)
        return None

    def hy_finish_form(self, tag):
        """上一圈断在 R1 之后(还在预求身): 先把 R2 放掉再开新一圈, 免得前段的 R1 按成 R2。"""
        self.macro_mark(f'{tag}还在预求身,先放R2')
        g = self.fire_r2(f'{tag}收尾', self.FIN_R2_HOLD)
        if g is not None:
            self.wait_hud_back(f'{tag}收尾R2演出', g, self.R2_ANIM_CAP, self.R2_MIN_GONE, confirm=2)
        else:
            self.logger.warning(f'{tag}: 预求身收尾的 R2 没放出来, 当作已经变回去了')
        self.hy_form = 'base'

    # ==================== 一圈 ====================

    def run_round(self, opener, anchor, tag):
        """前段 -> R1 -> 穗穗 R -> 洛瑟菈 E Q R -> 断舍离 -> 绯雪主段 -> R2 演完。"""
        marks = len(self.macro_marks)
        self.timeline_logged = False
        self.worst_late = 0.0
        su = self.teammate('Suisui')
        luc = self.teammate('Lucilla')

        # ---- 前段(左键一路按着) ----
        self.shift = 0.0
        pre_rows = self.OP_PRE if opener else self.LP_PRE
        if self.SU_PRE_R1_CON_GATE:
            split = max(i for i, (_, kind, role) in enumerate(pre_rows) if (kind, role) == ('sw', 'Hiyuki'))
            pre_head, pre_tail = pre_rows[:split], pre_rows[split:]
            self.play_segment(pre_head, anchor, f'{tag}前')
            self.idle_until(anchor + pre_tail[0][0] + self.shift)
            self.wait_suisui_pre_r1_con(su, tag)
            self.play_segment(pre_tail, anchor, f'{tag}前尾')
        else:
            self.play_segment(pre_rows, anchor, f'{tag}前')
        self.idle_until(anchor + (self.OP_R1_AT if opener else self.LP_R1_AT) + self.shift)
        if self.hy_form == 'yq':
            raise MacroBroken('绯雪还在预求身, 这一下 R 会放成 R2')
        g = self.fire_lib(self, f'{tag}R1', self.R1_CAP, self.R1_EVERY)
        if g is None:
            raise MacroBroken('R1(见心)没放出来')
        self.hy_form = 'yq'
        h1 = self.wait_hud_back(f'{tag}R1演出', g, self.R1_ANIM_CAP, self.R1_MIN_GONE)

        # ---- R1 演完: 绯雪 E -> 穗穗 (Q) R ----
        self.shift = 0.0
        self.play_segment(self.OP_POST if opener else self.LP_POST, h1, f'{tag}穗')
        self.idle_until(h1 + (self.OP_SU_R_AT if opener else self.LP_SU_R_AT) + self.shift)
        if self.SU_PRE_R_CON_GATE:
            self.wait_suisui_pre_r_con(su, tag)
        g = self.fire_lib(su, f'{tag}穗R', self.SU_R_CAP, self.SU_R_EVERY)
        if g is None:
            self.press('LMB', True)
            h2 = time.time()
        else:
            self.idle_until(g + self.SU_LMB_UP)
            self.press('LMB', True)
            h2 = self.wait_hud_back(f'{tag}穗R演出', g, self.SU_R_ANIM_CAP, self.SU_R_MIN_GONE)
        if self.SU_CON_GATE:
            h2 = self.wait_suisui_con(su, tag)

        # ---- 洛瑟菈: 长按 E -> Q R ----
        self.shift = 0.0
        self.play_segment(self.OP_LU if opener else self.LP_LU, h2, f'{tag}洛')
        self.idle_until(h2 + (self.OP_LU_R_AT if opener else self.LP_LU_R_AT) + self.shift)
        g = self.fire_lib(luc, f'{tag}洛R', self.LU_R_CAP, self.LU_R_EVERY)
        if g is None:
            if self.LU_FAIL_DIAG:
                self.record_lucilla_r_failure(tag)
            lur = time.time()
        else:
            lur = self.wait_hud_back(f'{tag}洛R演出', g, self.LU_R_ANIM_CAP, self.LU_R_MIN_GONE)

        # ---- 洛瑟菈演完: A A -> 绯雪 A 按住 跳 -> 按着切回洛瑟菈 = 断舍离 ----
        self.shift = 0.0
        self.play_segment(self.LUR, lur, f'{tag}断')
        if self.DSL_REPULSE_AT:
            dsl_start = lur + self.LUR_SW_BACK + self.shift
            g = self.wait_disengage_with_repulse(tag, dsl_start)
        else:
            g = self.wait_hud_gone(f'{tag}断舍离', lur + self.LUR_SW_BACK + self.shift + self.DSL_GONE_CAP)
        if self.summary is not None:
            self.summary.gate('disengage', confirmed=g is not None, timeout_s=self.DSL_GONE_CAP)
        if g is None:
            self.press('LMB', True)
            t_main = time.time()
        else:
            self.idle_until(g + self.DSL_LMB_UP)
            self.press('LMB', True)
            # 演出还没完就按切绯雪(游戏缓存到演完才切), 主段从这一下起算; 等读到 HUD 回来再按会整段晚 0.05s
            t_main = g + self.DSL_SW_AT
            self.idle_until(t_main)
            self.add_freeze_duration(g, self.DSL_SW_AT)
            if self.summary is not None:
                self.summary.freezes.append((g, t_main))

        # ---- 绯雪主段(变奏入场) ----
        self.release_all()
        self.iai_reset()
        self.iai_on = True
        self.sw_press('Hiyuki', f'{tag}绯')
        if g is not None:
            self.sw_blind = True
        # 主段按绯雪真正上场那一刻起算: 变奏后那下 A 要落在变奏的接招窗口里才是预求身第 2 段, 下一下才是第 3 段(冰环)
        self.need_field(f'{tag}绯')
        late = time.time() - self.MAIN_ARRIVE_OFS - t_main
        if late > 0.0:
            t_main += late
            self.macro_mark(f'{tag}绯晚到{late:.2f}')
        self.shift = 0.0
        if self.summary is not None:
            # 烟岚在绯雪变奏第 30F 生效，以主段锚点估算。
            self.summary.intro_at = t_main + 0.5
        self.play_segment(self.op_main_rows() if opener else self.LP_MAIN, t_main, f'{tag}绯')
        r2_due = t_main + (self.OP_R2_AT if opener else self.LP_R2_AT) + self.shift
        if opener:
            # R2 前那次「有没有怪」到点才现读会晚一帧(11-01 17:04 晚 0.016s), 提前读掉, 到点直接按
            self.idle_until(r2_due - self.R2_PRECHECK)
            self.poll(tf_gap=0.0)
            self.tf_gate(f'{tag}R2前', self.TF_R2_WAIT)
            r2_due = max(r2_due, time.time())
        self.idle_until(r2_due)
        if self.iai_watch is not None and not self.iai_watch.get('done'):
            self.iai_note(self.iai_watch)
        self.iai_on = False
        # 这一只在主段里死了: R2 留给下一只
        self.tf_gate(f'{tag}R2前', self.TF_R2_WAIT)
        g = self.fire_r2(tag, self.OP_R2_HOLD if opener else self.LP_R2_HOLD)
        iai_note = (f'居合按了 {self.iai_k} 次(枯霜门 {"/".join(self.iai_kus) or "-"}): '
                    f'{" ".join(self.iai_log)}')
        if g is None:
            if self.summary is not None:
                self.summary.incomplete_reason = 'R2 did not enter animation'
            self.logger.warning(f'{tag}: R2 没放出来 — {iai_note}')
            self.r2_back_at = time.time()
        else:
            self.hy_form = 'base'
            self.r2_back_at = self.wait_hud_back(f'{tag}R2演出', g, self.R2_ANIM_CAP, self.R2_MIN_GONE, confirm=2)
            self.logger.info(f'{tag}: {iai_note}')
        # R2 打死了这一只: 等下一只刷出来再开下一圈; 等过就让下一圈从调进来那一刻起算
        if self.tf_gate(f'{tag}收尾', self.TF_ROUND_WAIT) > 0:
            self.r2_back_at = -99.0
        self.logger.info(f'{tag} round timeline (最晚 {self.worst_late:.2f}s): {self.macro_timeline(marks)}')
        self.timeline_logged = True
        if self.DEAD_FALLBACK_MAX:
            self.consecutive_sw_fails = 0

    def macro_enter(self, entry_char):
        if self.teammate('Lucilla') is None or self.teammate('Suisui') is None:
            return None
        self.select_profile()
        previous = getattr(self.task, 'skip_combat_check', False)
        self.task.skip_combat_check = True
        self.mark_busy(True)
        self.cur = entry_char or self.on_field_char() or self
        for char in self.task.chars:
            if char is not None:
                char.check_f_on_switch = False
        self.use_si = self.game_foreground()
        if not self.use_si:
            self.logger.warning('hls: 游戏窗口不在前台, 按键退回 PostMessage(左键按着跨切人会失效)')
        self.held = {}
        self.sw_target = None
        self.shift = 0.0
        self.macro_start()
        self.timeline_logged = False
        self.hud_seen_at = time.time()
        self.hud_watch = True
        self.tf_reset()
        self.warm_templates()
        self.tf_on = True
        return previous

    def macro_exit(self, previous):
        # 按住的键跨了好几个方法, 中途抛异常的话会一直按着。这里是唯一保证松手的地方
        self.release_all()
        self.iai_on = False
        self.sw_target = None
        if not self.timeline_logged and self.macro_marks:
            self.logger.info(f'hls timeline (没跑完): {self.macro_timeline()}')
            self.timeline_logged = True
        self.hud_watch = False
        self.tf_on = False
        self.tf_waiting = False
        self.task.skip_combat_check = previous
        self.mark_busy(False)

    def perform_opener(self, entry_char=None):
        """启动轴: 穗穗在场按下左键起算。返回时 R2 演完、绯雪在场。"""
        previous = self.macro_enter(entry_char)
        if previous is None:
            return False
        broken_reason = None
        try:
            self.begin_summary('opener')
            self.logger.info(f'hls opener entry: {self.cur.name}')
            self.loop_count = 0
            self.hy_form = 'base'
            if self.cur is not self.teammate('Suisui'):
                self.sw_press('Suisui', 'op')
                self.need_field('op')
                # 表上 0.654s 就切回绯雪: 起算点往后挪, 让那一下落在绯雪的切人冷却之后
                self.macro_wait(max(0.15, self.SW_COOLDOWN + 0.05 - self.OP_PRE[1][0]))
            self.run_round(True, time.time(), 'op')
            self.logger.info(f'hls opener total {time.time() - self.macro_t0:.2f}s')
        except MacroBroken as e:
            broken_reason = str(e)
            self.logger.warning(f'hls opener broke ({e}) — timeline: {self.macro_timeline()}')
            self.timeline_logged = True
        except BaseException as exc:
            broken_reason = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            self.finish_round(previous, broken_reason)
        return True

    def perform_loop(self, entry_char=None):
        """循环轴一圈: 绯雪在场(上一圈 R2 演完)起算。"""
        previous = self.macro_enter(entry_char)
        if previous is None:
            return False
        broken_reason = None
        try:
            self.loop_count += 1
            self.begin_summary(f'loop#{self.loop_count}')
            tag = f'L{self.loop_count}'
            fresh = time.time() - self.r2_back_at < self.LP_ANCHOR_FRESH
            if self.cur is not self:
                self.sw_press('Hiyuki', tag)
                self.need_field(tag)
                fresh = False
            if self.hy_form == 'yq':
                self.hy_finish_form(tag)
                fresh = False
            if self.tf_gate(f'{tag}圈首', self.TF_ROUND_WAIT) > 0:
                fresh = False
            # 断过就从现在起算: 锚点往前推到"现在正好该按下左键"
            anchor = self.r2_back_at if fresh else time.time() - self.LP_PRE[0][0]
            self.run_round(False, anchor, tag)
            self.logger.info(f'hls loop #{self.loop_count} {time.time() - self.macro_t0:.2f}s')
        except MacroBroken as e:
            broken_reason = str(e)
            self.logger.warning(f'hls loop broke ({e}) — timeline: {self.macro_timeline()}')
            self.timeline_logged = True
            if self.DEAD_FALLBACK_MAX:
                if broken_reason.startswith('切 ') and ' 没切过去' in broken_reason:
                    self.consecutive_sw_fails += 1
                    if self.consecutive_sw_fails >= self.DEAD_FALLBACK_MAX:
                        self.logger.warning(
                            'hls: consecutive switch failures (teammate likely down), yielding to native fallback')
                        return False
                else:
                    self.consecutive_sw_fails = 0
        except BaseException as exc:
            broken_reason = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            self.finish_round(previous, broken_reason)
        return True

    # ==================== 框架接口 ====================

    def drive(self, entry):
        """三个人的 do_perform 都走这里。entry = 框架这次调的是谁(= 场上是谁)。"""
        # 【HUD 不在就什么都不做】: 关卡结束/结算/过场时框架还会接着调进来
        if not self.wait_hud_up(cap=self.DRIVE_HUD_CAP, tag='drive'):
            if time.time() - self.drive_log_at > 10:
                self.drive_log_at = time.time()
                self.logger.info('hls: 队伍 HUD 不在(结算/过场/窗口没了?), 宏不动')
            return None
        blocked = self.opener_blocked_by()
        if blocked is None:
            # 标记要在跑之前落: 中途抛异常(脱战/任务被停)也不能让启动轴重跑
            self.opener_armed = False
            self.last_opener = time.time()
            return self.perform_opener(entry)
        self.logger.info(f'hls: opener not pending ({blocked}), running the loop')
        return self.perform_loop(entry)
