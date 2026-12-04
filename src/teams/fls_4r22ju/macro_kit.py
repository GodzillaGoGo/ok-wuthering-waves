"""物理按键、切人和锚点调度。"""

import ctypes
import threading
import time

try:
    from ok.device.interaction_methods.keys import vk_key_dict
except Exception:
    vk_key_dict = {}

# ==================== 物理 F 键监视 ====================
# 跟 Hsin__Rover__Suisui/Hsin.py 里那份逐字相同。
F_VK = 0x46              # 'F'
F_POLL_INTERVAL = 0.05   # 一次按键按住的时间远大于这个, 不会漏采
F_LOG_DEBOUNCE = 1.0     # 按住不放时别刷日志
F_TASK_NAME = 'FStartCombatTask'


def f_settings(task):
    """读界面上的(开关, F 之后等待秒数)。没装那张卡片就返回默认值(开, 0 秒)。"""
    executor = getattr(task, 'executor', None)
    for group in ('trigger_tasks', 'onetime_tasks'):
        for other in getattr(executor, group, None) or ():
            if type(other).__name__ == F_TASK_NAME:
                try:
                    return bool(other.enabled), float(getattr(other, 'f_start_delay', 0) or 0)
                except Exception:
                    return True, 0.0
    return True, 0.0


# ==================== 自动战斗开关监视 ====================
# 【玩家手动开关自动战斗, 必须从启动轴重跑】。手动停任务不走 combat_end(), opener_armed 会跨局留在
# False, 而角色对象常被粘性复用、reset_state() 不跑。只有独立线程能观察到 enabled 的 True->False->True。
ENABLE_POLL_INTERVAL = 0.2


def start_enable_watch(task, logger=None):
    """盯 task.enabled 的 False->True 跳变, 把时刻记到 task._ww_task_restarted_at。每个 task 只启一次。"""
    if getattr(task, '_ww_enable_watch_started', False):
        return
    task._ww_enable_watch_started = True
    if not hasattr(task, '_ww_task_restarted_at'):
        task._ww_task_restarted_at = -1

    def watch():
        was_on = None
        while True:
            try:
                now_on = bool(getattr(task, 'enabled', False))
                if was_on is False and now_on:
                    task._ww_task_restarted_at = time.time()
                    if logger:
                        logger.info('auto combat re-enabled -> opener re-armed')
                was_on = now_on
                time.sleep(ENABLE_POLL_INTERVAL)
            except Exception:
                return

    threading.Thread(target=watch, name='tool_enable_watch', daemon=True).start()


def start_f_watch(task, logger=None):
    """把【物理】F 键按下的墙钟时间记到 task._f_last_press。每个 task 只启一次。"""
    if getattr(task, '_f_watch_started', False):
        return
    task._f_watch_started = True
    if not hasattr(task, '_f_last_press'):
        # -1 = 从没按过, 跟 last_opener 的"没跑过"对齐(给 0 的话开局第一次判定恒成立)
        task._f_last_press = -1

    def watch():
        try:
            user32 = ctypes.windll.user32
            user32.GetAsyncKeyState.restype = ctypes.c_short
        except Exception as e:
            task._f_watch_started = False
            if logger:
                logger.error(f'f watch: GetAsyncKeyState unavailable ({e}), '
                             f'the "press F to re-arm the opener" shortcut stays off')
            return
        last_log = 0
        was_down = False
        while True:
            try:
                down = bool(user32.GetAsyncKeyState(F_VK) & 0x8000)
                if down and not was_down and f_settings(task)[0]:
                    now = time.time()
                    # 宏正在跑 = 正在战斗, 这下 F 是玩家手动处决, 不是重开副本
                    if (getattr(task, '_three_fire_macro_busy', False)
                            or getattr(task, '_ww_macro_busy', False)):
                        if logger and now - last_log >= F_LOG_DEBOUNCE:
                            last_log = now
                            logger.info('physical F pressed while the macro is running '
                                        '(manual execution) - opener NOT re-armed')
                        was_down = down
                        time.sleep(F_POLL_INTERVAL)
                        continue
                    task._f_last_press = now
                    task._f_pressed_at = now
                    if logger and now - last_log >= F_LOG_DEBOUNCE:
                        last_log = now
                        logger.info('physical F pressed, opener re-armed')
                was_down = down
                time.sleep(F_POLL_INTERVAL)
            except Exception:
                return

    threading.Thread(target=watch, name='tool_f_watch', daemon=True).start()


# ==================== SendInput(键盘 + 左右键) ====================
# 【整条轴的按键都走 SendInput】: 手打记录里左键是一路按着跨好几次切人的, 换上来的人接着打 ——
# PostMessage 的按住做不到(切人那一下的 WM_ACTIVATE 会把它打断, 新角色也不认旧消息里的按住)。
# 只在游戏窗口在前台时走; 不在前台退回 PostMessage(按住跨切人会失效, 日志里会警告)。
# 【每次现取 ctypes.windll.user32.SendInput】: 跑轴记录插件会把它换成带记录的版本, 缓存住就记不到。
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_SCANCODE = 0x0008
_MOUSE_FLAGS = {'left': (0x0002, 0x0004), 'right': (0x0008, 0x0010), 'middle': (0x0020, 0x0040)}


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', ctypes.c_ushort), ('wScan', ctypes.c_ushort), ('dwFlags', ctypes.c_ulong),
                ('time', ctypes.c_ulong), ('dwExtraInfo', ctypes.c_size_t)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', ctypes.c_long), ('dy', ctypes.c_long), ('mouseData', ctypes.c_ulong),
                ('dwFlags', ctypes.c_ulong), ('time', ctypes.c_ulong), ('dwExtraInfo', ctypes.c_size_t)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [('uMsg', ctypes.c_ulong), ('wParamH', ctypes.c_ushort), ('wParamL', ctypes.c_ushort)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [('ki', _KEYBDINPUT), ('mi', _MOUSEINPUT), ('hi', _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [('type', ctypes.c_ulong), ('u', _INPUTUNION)]


def _send_input(inp):
    try:
        return ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) == 1
    except Exception:
        return False


def si_mouse(button, up):
    """系统级鼠标键按下/抬起(button = 'left' / 'right' / 'middle')。返回是否发出去了。"""
    try:
        inp = _INPUT(type=_INPUT_MOUSE)
        inp.u.mi = _MOUSEINPUT(0, 0, 0, _MOUSE_FLAGS[button][1 if up else 0], 0, 0)
        return _send_input(inp)
    except Exception:
        return False


def si_key(vk, up):
    """系统级键盘按下/抬起(带扫描码)。返回是否发出去了。"""
    try:
        scan = int(ctypes.windll.user32.MapVirtualKeyW(vk, 0))
    except Exception:
        scan = 0
    try:
        inp = _INPUT(type=_INPUT_KEYBOARD)
        flags = (_KEYEVENTF_SCANCODE if scan else 0) | (_KEYEVENTF_KEYUP if up else 0)
        inp.u.ki = _KEYBDINPUT(vk, scan, flags, 0, 0)
        return _send_input(inp)
    except Exception:
        return False


class MacroBroken(Exception):
    """某一步切人没成功 / 大招没放出来 / HUD 长时间不在, 后面的按键会落在错的人身上 —— 整圈放弃, 交回框架。"""



class MacroKit:
    # ==================== 时间轴 / 看门狗 ====================

    def macro_wait(self, sec):
        """精确等待, 【不读屏】。切成 0.1 秒一片, 片间检查任务是否被停用。"""
        if sec <= 0:
            self.task.executor.check_enabled(check_pause=False)
            return
        end = time.time() + sec
        while True:
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(0.1, left))
            self.task.executor.check_enabled(check_pause=False)

    def macro_start(self):
        self.macro_t0 = time.time()
        self.macro_marks = []

    def macro_mark(self, name):
        self.macro_marks.append(f'{name}@{time.time() - self.macro_t0:.2f}')
        if self.hud_watch and time.time() - self.hud_seen_at > self.HUD_LOST_ABORT:
            self.hud_watch = False
            raise MacroBroken(f'队伍 HUD {time.time() - self.hud_seen_at:.1f}s 没出现(关卡结束/过场/窗口没了?)')

    def record_gate(self, name, **evidence):
        if self.summary is not None:
            self.summary.gate(name, **evidence)

    def macro_timeline(self, since=0):
        return ' '.join(self.macro_marks[since:])

    def axis_mark(self, name, value=None, box=None):
        """给跑轴记录插件打点(没装插件就什么都不做)。"""
        mark = getattr(self.task, 'axis_mark', None)
        if mark:
            try:
                mark(name, value, box)
            except Exception:
                pass

    def mark_busy(self, busy):
        """F 键监视线程靠它区分"战斗中手动处决"和"重开副本"。"""
        self.task._ww_macro_busy = busy
        self.task._three_fire_macro_busy = busy

    def game_foreground(self):
        try:
            return bool(self.task.executor.interaction.hwnd_window.is_foreground())
        except Exception:
            return False

    # ==================== 按键 ====================

    def key_name(self, k):
        if k == 'E':
            return self.get_resonance_key()
        if k == 'Q':
            return self.get_echo_key()
        if k == 'R':
            return self.get_liberation_key()
        if k == 'J':
            try:
                return self.task.key_config.get('Jump Key', 'space') or 'space'
            except Exception:
                return 'space'
        return str(k)

    def vk_of(self, key):
        key = str(key)
        vk = self.vk_cache.get(key)
        if vk is not None:
            return vk
        vk = 0
        try:
            vk = int(self.task.executor.interaction.get_key_by_str(key)) & 0xff
        except Exception:
            code = vk_key_dict.get(key.upper())
            if code:
                vk = int(code)
            elif len(key) == 1:
                try:
                    vk = int(ctypes.windll.user32.VkKeyScanW(ord(key))) & 0xff
                except Exception:
                    vk = 0
        self.vk_cache[key] = vk
        return vk

    def press(self, k, up):
        """k = 'LMB' / 'RMB' / 'E' / 'Q' / 'R' / 'J' / 数字键。按下记进 held, 松开走按下时那条路。"""
        if up:
            way = self.held.pop(k, None)
            if way is None:
                return
        else:
            way = 'si' if self.use_si else 'pm'
        if k in ('LMB', 'RMB'):
            button = 'left' if k == 'LMB' else 'right'
            sent = way == 'si' and si_mouse(button, up)
            if not sent:
                if way == 'si' and up:
                    self.logger.warning(f'SendInput {k} 松开没发出去 — 如果鼠标卡住, 手动点一下')
                way = 'pm'
                if up:
                    self.task.mouse_up(key=button)
                else:
                    self.task.mouse_down(key=button)
        else:
            key = self.key_name(k)
            vk = self.vk_of(key)
            sent = way == 'si' and vk and si_key(vk, up)
            if not sent:
                way = 'pm'
                if up:
                    self.task.send_key_up(key)
                else:
                    self.task.send_key_down(key)
        if not up:
            self.held[k] = way

    def tap_now(self, k, hold):
        """点一下, 【真的按住 hold 秒】(不读屏)。"""
        self.press(k, False)
        try:
            self.macro_wait(hold)
        finally:
            self.press(k, True)

    def release_all(self):
        for k in list(self.held):
            try:
                self.press(k, True)
            except Exception:
                self.held.pop(k, None)

    def click(self, *args, **kwargs):
        """本队里 self.click() 改成按住 KEY_TAP(BaseChar.click 强制 10ms, 等于没点)。不在本队走原版。"""
        if not self.is_in_hls:
            return super().click(*args, **kwargs)
        self.tap_now('LMB', self.KEY_TAP)

    # ==================== 读屏 ====================

    def poll(self, budget=None, tf_gap=None):
        """读一帧: 认 HUD(看门狗)、没认到的切人、居合徽记。返回队伍 HUD 在不在。
        有没有怪(转火): 给了 tf_gap 就按这个间隔读; 只给 budget(离下一个按键还有几秒)时够远才顺手读; 都没给不读。"""
        t_in = time.time()
        gap = self.poll_at + self.POLL_MIN_INTERVAL - time.time()
        if gap > 0:
            time.sleep(gap)
        self.poll_at = time.time()
        self.task.next_frame()
        try:
            in_team, index, count = self.task.in_team()
        except Exception:
            in_team, index, count = False, -1, 0
        now = time.time()
        if in_team:
            self.hud_seen_at = now
        elif self.hud_watch and now - self.hud_seen_at > self.HUD_LOST_ABORT:
            self.hud_watch = False
            raise MacroBroken(f'队伍 HUD {now - self.hud_seen_at:.1f}s 没出现(关卡结束/过场/窗口没了?)')
        if self.sw_target is not None:
            self.sw_check(in_team, index, count, now)
        if self.iai_on:
            self.iai_update(bool(in_team) and index == self.index, now)
        if in_team and self.tf_on and self.TF_ON:
            now = time.time()
            if tf_gap is not None:
                due = now - self.tf_read_at >= tf_gap
            else:
                due = (budget is not None and now - self.tf_read_at >= self.TF_READ_GAP
                       and budget - (now - t_in) >= self.TF_BUDGET)
            if due:
                self.tf_update(now)
        # 绯雪主段: 离下一个按键够远就顺手看处决提示, 到点那一帧被挡住时靠它
        if (in_team and self.iai_on and budget is not None
                and time.time() - self.brk_peek_at >= self.BREAK_PEEK_GAP
                and budget - (time.time() - t_in) >= self.BREAK_PEEK_BUDGET):
            self.brk_peek_at = time.time()
            if self.break_prompt():
                self.brk_seen_at = time.time()
        return bool(in_team)

    def idle_until(self, due):
        """等到 due。离下一个按键还早就顺手读屏, 贴近了就只睡。"""
        while True:
            left = due - time.time()
            if left <= 0:
                return
            if left >= self.READ_MIN_GAP:
                self.poll(budget=left)
                continue
            time.sleep(left)
            return

    def wait_hud_up(self, cap=None, tag='HUD'):
        """等队伍 HUD 【现在】在场。"""
        cap = self.HUD_UP_CAP if cap is None else cap
        start = time.time()
        while time.time() - start < cap:
            if self.poll():
                return True
        self.macro_mark(f'{tag}一直不在({cap:.1f}s)')
        return False

    def wait_hud_gone(self, tag, until):
        """等 HUD 连续消失(演出开始)。返回第一帧消失的时刻, 到 until 都没消失返回 None。"""
        gone = 0
        gone_at = None
        while time.time() < until:
            if not self.poll():
                gone += 1
                if gone_at is None:
                    gone_at = time.time()
                if gone >= self.LIB_GONE_CONFIRM:
                    self.macro_mark(f'{tag}(进演出)')
                    return gone_at
            else:
                gone = 0
                gone_at = None
        self.macro_mark(f'{tag}(没进演出)')
        return None

    def wait_hud_back(self, tag, gone_at, cap, min_gone, confirm=1):
        """演出(从 gone_at 开始)结束、HUD 回来。返回第一帧回来的时刻。min_gone 之前的"回来"不认(演出中途会闪)。"""
        start = time.time()
        hits = 0
        first = None
        while time.time() - start < cap:
            on = self.poll()
            now = time.time()
            if not on or now - gone_at < min_gone:
                hits = 0
                first = None
                continue
            hits += 1
            if first is None:
                first = now
            if hits >= confirm:
                self.add_freeze_duration(gone_at, first - gone_at)
                if self.summary is not None:
                    self.summary.freezes.append((gone_at, first))
                self.macro_mark(f'{tag}({first - gone_at:.2f}s)')
                return first
        self.macro_mark(f'{tag}超时({cap:.1f}s)')
        self.record_gate('hud_return', segment=tag, confirmed=False, timeout_s=cap)
        return time.time()


    def sw_press(self, name, tag=''):
        """按数字键切到 name, 不等; 认人在 poll() 里。"""
        self.sw_blind = False
        target = self.teammate(name)
        if target is None:
            raise MacroBroken(f'{tag}: 队伍里没有 {name}')
        if self.sw_target is None and self.cur is target:
            self.macro_mark(f'{tag}>{name[:3]}(已在场)')
            return
        if self.sw_target is not None and self.sw_target is not target:
            self.need_field(tag)
            if self.cur is target:
                return
        self.sw_source = self.cur if self.cur is not None else self
        self.sw_target = target
        self.sw_untrusted = 0
        now = time.time()
        cool = self.SW_COOLDOWN - (now - self.sw_out_at.get(name, -99.0))
        if cool > 0:
            # 冷却里按了会被吞: 先不按, 冷却一过由 sw_check 按第一下
            self.sw_at = now + cool
            self.sw_last = self.sw_at - self.SW_RESEND
            self.sw_n = 0
            self.macro_mark(f'{tag}>{name[:3]}等冷却{cool:.2f}')
            return
        self.sw_at = self.sw_last = now
        self.sw_n = 1
        self.tap_now(str(target.index + 1), self.SW_TAP)

    def sw_check(self, in_team, index, count, now):
        target = self.sw_target
        team_size = len([c for c in self.task.chars if c is not None])
        hit = in_team and index == target.index
        trusted = in_team and count >= team_size
        self.sw_untrusted = self.sw_untrusted + 1 if (hit and not trusted) else 0
        if hit and (trusted or self.sw_untrusted >= self.UNTRUSTED_CONFIRM):
            self.sw_target = None
            self.handoff(self.sw_source, target)
            self.macro_mark(f'>{target.name[:3]}({now - self.sw_at:.2f}{f",x{self.sw_n}" if self.sw_n > 1 else ""})')
            return
        if now - self.sw_at > self.SW_CAP:
            self.sw_target = None
            raise MacroBroken(f'切 {target.name} {self.SW_CAP:.1f}s 没切过去(按了 {self.sw_n} 次)')
        if self.sw_blind and in_team:
            # 演出里按的那下没被收(HUD 回来场上还是原来的人): 马上重按, 不等 SW_RESEND
            self.sw_blind = False
            self.sw_last = now
            self.sw_n += 1
            self.tap_now(str(target.index + 1), self.SW_TAP)
            return
        if now - self.sw_last >= self.SW_RESEND:
            self.sw_last = now
            self.sw_n += 1
            self.tap_now(str(target.index + 1), self.SW_TAP)

    def need_field(self, tag=''):
        """按了数字键还没认到人就一直读到认到(或 SW_CAP 放弃)。"""
        while self.sw_target is not None:
            self.poll()

    def handoff(self, from_char, to_char):
        """复刻 switch_next_char() 尾部那套交接记账。不补的话 get_current_char() 返回 None, 主循环当场崩。"""
        self.task.in_liberation = False
        if from_char is not None and from_char is not to_char:
            from_char.switch_out(con_full=False)
            self.sw_out_at[from_char.name] = time.time()
        to_char.is_current_char = True
        to_char.has_intro = False
        to_char.has_sub_dps_intro = False
        to_char.last_switch_in_time = time.time()
        self.cur = to_char

    def on_field_char(self, time_out=1.5):
        """现在场上是谁 —— 只在拿不到入口角色时才用(开局 HUD 渐入时 in_team() 会说谎, 要 count 达标)。"""
        expected = len([c for c in self.task.chars if c is not None])
        end = time.time() + time_out
        while True:
            self.task.next_frame()
            in_team, index, count = self.task.in_team()
            if in_team:
                self.hud_seen_at = time.time()
            if in_team and count >= expected:
                for char in self.task.chars:
                    if char is not None and char.index == index:
                        return char
                return None
            if time.time() >= end:
                return None
            self.macro_wait(0.03)

    # ==================== 宏表回放 ====================

    def op_main_rows(self):
        """启动轴主段宏表: 架势里的居合比手打早 OP_IAI_LEAD 按; OP_IAI7 关掉就不按第 7 刀那下 A。"""
        rows = []
        for t, op, arg in self.OP_MAIN:
            if op in ('iai', 'iaiw'):
                t = round(t - self.OP_IAI_LEAD, 3)
            elif op == 'A' and t == self.OP_IAI7_AT and not self.OP_IAI7:
                continue
            rows.append((t, op, arg))
        return tuple(rows)

    def expand(self, rows):
        """宏表 -> 按时间排好的 (t, 次序, 事件, 参数)。点按拆成按下/松开两个事件, 跟后面的事件可以交叠。"""
        ev = []
        for t, op, arg in rows:
            if op in ('A', 'D', 'Di', 'Dl', 'Dh', 'J', 'Jc', 'Jc3', 'E', 'Q', 'iai', 'iaiw', 'kus'):
                key = {'A': 'LMB', 'iai': 'LMB', 'iaiw': 'LMB', 'kus': 'LMB', 'D': 'RMB', 'Di': 'RMB', 'Dl': 'RMB',
                       'Dh': 'RMB', 'Jc': 'J', 'Jc3': 'J'}.get(op, op)
                if op == 'iaiw':
                    ev.append((t, 0, 'iaigate', None))
                    ev.append((t, 0, 'iai', None))
                elif op in ('iai', 'kus'):
                    ev.append((t, 0, op, None))
                elif op == 'Jc':
                    ev.append((t, 0, 'jcatch', self.IAI_J_MIN))
                elif op == 'Jc3':
                    ev.append((t, 0, 'jfloor', self.IAI_J_MIN_3A))
                elif op in ('Di', 'Dl', 'Dh'):
                    if op == 'Dl':
                        ev.append((t, 0, 'dland', None))
                    elif op == 'Dh':
                        ev.append((t, 0, 'dhit', None))
                    ev.append((t, 0, 'dgate', None))
                ev.append((t, 1, 'down', key))
                ev.append((t + arg, 2, 'up', key))
            elif op == 'Ad':
                ev.append((t, 1, 'down', 'LMB'))
            elif op == 'Au':
                ev.append((t, 1, 'up', 'LMB'))
            elif op == 'Ed':
                ev.append((t, 1, 'down', 'E'))
            elif op == 'Eu':
                ev.append((t, 1, 'up', 'E'))
            elif op == 'sw':
                ev.append((t, 1, 'sw', arg))
            elif op == 'F?':
                ev.append((t, 1, 'brk', arg))
            else:
                raise ValueError(f'unknown macro op {op}')
        ev.sort(key=lambda e: (e[0], e[1]))
        return ev

    def play(self, rows, anchor, tag):
        """按 anchor + t + shift 的时刻回放一张宏表。"""
        for t, _, kind, arg in self.expand(rows):
            due = anchor + t + self.shift
            if kind == 'dland':
                if not self.DL_CATCHUP:
                    self.shift = self.land_hit_wait(anchor + t, due, tag)
                elif self.shift > 0.0:
                    self.shift = self.land_catchup(anchor + t, due, tag)
                continue
            if kind == 'dhit':
                self.shift = self.land_hit_wait(anchor + t, due, tag)
                continue
            if kind == 'jcatch':
                if self.shift > 0.0:
                    self.shift = self.jump_catchup(anchor + t, due, arg, tag)
                continue
            if kind == 'jfloor':
                self.shift = self.jump_floor(anchor + t, due, arg, tag)
                continue
            self.idle_until(due)
            if kind != 'up' and self.sw_target is not None and (
                    (kind == 'down' and arg in ('E', 'Q', 'R')) or time.time() - self.sw_at >= self.SW_BLOCK_AFTER):
                # 技能键 / 切人拖久了: 先等认到人, 晚了多少后面整段顺延多少
                self.need_field(tag)
                self.shift += max(0.0, time.time() - due)
                due = anchor + t + self.shift
            late = time.time() - due
            if kind in ('down', 'sw', 'brk') and late > self.LATE_WARN:
                self.worst_late = max(self.worst_late, late)
                self.macro_mark(f'{tag}{arg or kind}晚{late:.2f}')
            if kind == 'down':
                if arg == 'J' and self.JUMP_AIR_SKIP and self.iai_on and self.in_air():
                    self.j_skip = True
                    self.macro_mark(f'{tag}空中不跳')
                    self.axis_mark('空中不跳')
                    self.record_gate('air_jump_skipped', segment=tag)
                    continue
                if arg in ('E', 'J') and self.iai_on:
                    # 跳 / 空中 E(落华往下砸)之后多久落地从这一下重新算
                    self.air_since = time.time()
                    if arg == 'J':
                        self.jump_at = self.air_since
                self.press(arg, False)
                if arg == 'RMB':
                    self.dodge_at = time.time()
                elif arg == 'LMB':
                    self.lmb_at = time.time()
            elif kind == 'up':
                if arg == 'J' and self.j_skip:
                    self.j_skip = False
                    continue
                self.press(arg, True)
            elif kind == 'sw':
                self.sw_press(arg, tag)
            elif kind == 'dgate':
                self.shift += self.dodge_gate(tag)
            elif kind == 'iaigate':
                self.shift += self.iai_da_gate(tag)
            elif kind == 'iai':
                self.iai_begin(tag)
            elif kind == 'kus':
                self.shift += self.kus_gate(tag)
            elif kind == 'brk':
                self.shift += self.brk(due, tag, arg)

