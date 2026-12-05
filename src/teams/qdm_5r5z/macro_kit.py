"""Native background input primitives and the physical F watcher."""

import ctypes
import threading
import time

from .macro_tables import (
    DENIA_NAMES as DENIA_NAMES,
    QINGXIAO_NAMES as QINGXIAO_NAMES,
    MORNYE_NAMES as MORNYE_NAMES,
    F_LOG_DEBOUNCE, F_POLL_INTERVAL, F_TASK_NAME, F_VK, MacroTables,
)


def f_settings(task):
    """读界面上的(开关, F 之后等待秒数)。

    【没装那张卡片就返回默认值(开, 0 秒)】—— 把队伍导给别人时对方没有 ok_tasks/
    里的那个任务, 功能照常, 只是他那边没有界面可调。
    """
    executor = getattr(task, 'executor', None)
    for group in ('trigger_tasks', 'onetime_tasks'):
        for other in getattr(executor, group, None) or ():
            if type(other).__name__ == F_TASK_NAME:
                try:
                    return bool(other.enabled), float(getattr(other, 'f_start_delay', 0) or 0)
                except Exception:
                    return True, 0.0
    return True, 0.0


def start_f_watch(task, logger=None):
    """把【物理】F 键按下的墙钟时间记到 task._f_last_press。每个 task 只启一次。

    线程是 daemon, 跟着进程退出, 不用管回收。
    """
    if getattr(task, '_yqs2_benchmark', False) or getattr(task, '_f_watch_started', False):
        return
    task._f_watch_started = True
    if not hasattr(task, '_f_last_press'):
        # 【初值取 -1 而不是 0】: 读取方是 `if f_press > self.last_opener`, 而
        # last_opener 的"没跑过"也是 -1。给 0 的话开局第一次判定就恒成立(0 > -1),
        # 会连 use_liberation 那道检查一起跳过 —— 两边都用 -1 表示"从没发生过"才对得上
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
                    # 【上升沿才算一次按下】。原来是"只要按着就每轮记一次",
                    # 对 _f_last_press(取最新时刻)无所谓, 但下面 _f_pressed_at 是
                    # 给框架消费的, 按住不放时反复刷新会让它永远"刚刚才按"
                    now = time.time()
                    task._f_last_press = now
                    # 【这里是本线程和框架的唯一交接点】(2026-08-19):
                    # 框架 CombatCheck.note_f_key() 原本自己调 GetAsyncKeyState,
                    # 判据是【低位】—— 那一位的语义是"距上次调用之间被按过",
                    # 【读一次就清, 而且整个进程共享】。本线程 20 毫秒轮询一次,
                    # 每次调用都会把低位清掉, 框架那边就永远读到 0 ——
                    # 结果是 watcher 一直在打日志, 而"按 F 直接进战斗"从来不触发。
                    # 现在改成【一个读者】: 本线程读键, 顺手把框架要的时间戳也写了,
                    # 框架不再自己读(见 CombatCheck.note_f_key 里的 watcher 分支)。
                    # 采样率还比框架高(0.05 vs 战斗判定那一轮), 反而更灵敏
                    task._f_pressed_at = now
                    if logger and now - last_log >= F_LOG_DEBOUNCE:
                        last_log = now
                        logger.info('physical F pressed, opener re-armed')
                was_down = down
                time.sleep(F_POLL_INTERVAL)
            except Exception:
                return          # 进程收尾时 ctypes/解释器可能已经拆掉了, 安静退出

    threading.Thread(target=watch, name='tool_f_watch', daemon=True).start()



class MacroKit(MacroTables):
    def macro_wait(self, sec):
        """精确等待, 【不点击】。

        不走 executor.sleep —— 它每 0.4 秒无条件插一次 next_frame 截图, 插入位置
        不可控, 而这条轴的容错在 ±0.1 秒级。切成 0.1 秒一片, 片间检查任务是否被停用。
        """
        deadline = getattr(self.task, '_yqs2_deadline', None)
        if sec <= 0:
            self.task.executor.check_enabled(check_pause=False)
        end = time.time() + sec
        while True:
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError('QDM benchmark combat deadline exceeded')
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(0.1, left))
            self.task.executor.check_enabled(check_pause=False)

    def macro_gap(self, sec, tag=None):
        """间隙。【持续普攻打开时自动变成连点】—— 这就是"我没说停就一直A"。"""
        if sec <= 0:
            return 0
        if not self.poking:
            self.macro_wait(sec)
            return 0
        return self.macro_spam(sec, self.A_INTERVAL, tag=tag or 'gapA')

    def macro_start(self):
        self.macro_t0 = time.time()
        self.macro_marks = []

    def macro_mark(self, name):
        self.macro_marks.append(f'{name}@{time.time() - self.macro_t0:.2f}')

    def macro_timeline(self, since=0):
        return ' '.join(self.macro_marks[since:])

    def macro_spam(self, window, interval=None, tag='A', sample=None, sample_every=2,
                   max_clicks=None):
        """连点一个窗口。

        打出几段由 window 决定, 不由单次点击的时机决定 —— 动画期间的点击会被丢掉,
        连点保证总有一下落在动画刚结束的瞬间。时间轴上记首尾和点了几下, 对着录像
        能反推一段动画多长: 窗口里打出 n 段, 一段就约等于 window/n。
        """
        interval = self.A_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        # 次数上限: 光靠时间兜底的话, interval 被调成 0 或者机器卡一下就会瞬间
        # 灌进去几千次点击
        cap = int(window / max(interval, 0.01)) + 2
        # 【可以再封一层】: 用在【空中】那几格 —— 多余的点击会变成下落攻击,
        # 落地会打断/改变后面的动作。封顶【不缩短窗口】, 所以不花时间
        max_clicks = cap if max_clicks is None else min(cap, max_clicks)
        self.macro_mark(f'{tag}_start')
        self.spam_samples = []
        while time.time() - start < window and n < max_clicks:
            self.click()
            n += 1
            if sample is not None and n % sample_every == 0:
                self.spam_samples.append(f'{time.time() - start:.2f}:{1 if sample() else 0}')
            # 最后一段等待按剩余时间裁剪, 别整个 interval 等下去 —— 那是白送的延迟
            remaining = window - (time.time() - start)
            if remaining <= 0:
                break
            self.macro_wait(min(interval, remaining))
        self.macro_mark(f'{tag}_end(x{n})')
        return n

    def macro_spam_live(self, window, interval=None, tag='A', cap=None):
        """连点一个窗口, 但【HUD 不在的那几秒不计入窗口】。

        用在"前面刚盲发过 F"的格子(用户 2026-09-08: "还是慢了, 我感觉是被F动画
        吞了")。盲发的 F 什么时候真触发击破是【不确定的】—— 提示晚亮零点几秒,
        击破就落在这一格中间, 全局时停 + HUD 消失, 那几下点击全被丢掉。
        【所以加窗口治不了】: 加多少都可能正好被吞掉那一段。

        这里改成数"活时间": HUD 在场才累加、才点击; 击破/演出期间原地等,
        等它过去接着补满 window。这样不管击破在哪一刻发生, 打出来的段数都一样。

        Args:
            cap: 墙钟上限, 防止 HUD 一直读不到时卡死。默认 window 的三倍。
        """
        interval = self.A_INTERVAL if interval is None else interval
        cap = window * 3 if cap is None else cap
        start = time.time()
        last = start
        live = 0.0
        frozen = 0.0
        n = 0
        next_click = 0.0
        while live < window and time.time() - start < cap:
            self.task.next_frame()
            try:
                on_hud = bool(self.task.in_team()[0])
            except Exception:
                on_hud = True
            now = time.time()
            if on_hud:
                live += now - last
                if now >= next_click:
                    self.click()
                    n += 1
                    next_click = now + interval
            else:
                frozen += now - last
            last = now
            self.macro_wait(0.02)
        if frozen > 0:
            self.add_freeze_duration(start, frozen)
        self.macro_mark(f'{tag}(x{n},live{live:.2f},'
                        f'{"froze%.2f," % frozen if frozen > 0 else ""}'
                        f'{time.time() - start:.2f}s)')
        return n

    def segment_window(self, seg, n=1, lead=None):
        """n 段普攻要给多长的连点窗口。见 spam_segments 的说明。

        Args:
            lead: 覆盖 A_LEAD。【只给个别格子用】—— 某一格要"更早切人"就调它,
                不要去动全局的 A_LEAD(那会把二十来格一起改慢/改快)。
        """
        return max(0.0, (n - 1) * seg) + (self.A_LEAD if lead is None else lead)

    def spam_segments(self, seg, n=1, tag='A', lead=None, interval=None, max_clicks=None):
        """打出 n 段普攻。【调用点写的是段数, 不是秒数】。

        窗口 = (n-1) * 一段 + A_LEAD:
          - 前 n-1 段各要等自己的动画走完, 所以按段长累加;
          - 最后一段只要【递出去】就行 —— 它的动画会在切人之后继续演(合轴),
            所以不给它留时长, 只留 A_LEAD 保证有一下落在能出招的第一帧。

        【为什么还是连点, 不是点 n 下】: 动画期间的点击是被丢掉的、不排队,
        离散点击 + 固定间隔猜错一次那一段就没了。连点打出几段只由窗口长度决定,
        多出来的点击落在动画里, 丢掉不花钱。
        """
        return self.macro_spam(self.segment_window(seg, n, lead),
                               self.A_INTERVAL if interval is None else interval,
                               tag=f'{tag}[{n}seg]', max_clicks=max_clicks)

    def macro_key(self, key, settle=0.0, tag=None):
        self.task.send_key(key)
        self.macro_mark(tag or str(key))
        self.macro_gap(settle)

    def spam_key(self, send, window, interval=None, tag='key', poke=None, presses=None,
                 click_interval=None, stop_when=None):
        """在一个窗口里反复发同一个技能键, 用来盖住动画那一段。

        动画期间的按键是被丢掉的、不排队, 所以单发必丢 —— 这个形状在爱琳莫那条轴上
        踩到过六次, 症状统一是"那一步慢了"(要等整个动画演完才有第二次机会)。

        【必须在这个角色自己的回合里跑完, 不要跟切人并行】: 切人期间发出去的键会被
        游戏带过换人边界落在新角色身上。点击可以并行(quick_switch 的 click_during),
        技能键不行。唯一的例外是 switch_into_lib()。

        Args:
            poke: 发键期间要不要照常点普攻。默认跟随全局的持续普攻开关。
            click_interval: 点普攻的间隔, 默认 A_INTERVAL。给 A_INTERVAL_FAST
                就是"技能键按自己的节奏、普攻按加密节奏", 两条流互不影响。
            stop_when: 每发一次键之后调一次, 返回 True 就停。用在【多按一下会
                烧掉后面要用的充能】的地方 —— 一旦读到技能已经不可用就立刻收手。
                【会读屏, 别配太密的 interval】。
            presses: 只发这么多次, 均匀铺在窗口里。用在"连续点按两次E"那种
                【次数本身有意义】的地方 —— 连发会把两发挤成一发。
                【给了 presses 就由它说了算, window 只用来推间隔】: 否则
                window=0(要求两发贴着发)会在第一发之后就把循环停掉, 变成单发。
        """
        interval = self.KEY_INTERVAL if interval is None else interval
        poke = self.poking if poke is None else poke
        click_interval = self.A_INTERVAL if click_interval is None else click_interval
        if presses is not None and presses > 0:
            interval = max(interval, window / presses)
        start = time.time()
        n = 0
        clicks = 0
        next_click = 0.0
        while True:
            send()
            n += 1
            if stop_when is not None and stop_when():
                break
            if presses is not None:
                if n >= presses:
                    break
                left = interval
            else:
                left = window - (time.time() - start)
                if left <= 0:
                    break
            step_end = time.time() + min(interval, left)
            # 发键的节奏和点击的节奏各走各的 —— 挂在一起的话点击会被技能键的
            # 间隔卡住(爱琳莫那边 R 被 E2_POLL 卡住就是这个)
            while True:
                now = time.time()
                if now >= step_end:
                    break
                if poke and now >= next_click:
                    self.click()
                    clicks += 1
                    next_click = now + click_interval
                self.macro_wait(min(0.02, step_end - time.time()))
        # 【点击数也要打进去】: x{n} 只数了技能键, 看不出这段时间有没有在持续普攻。
        # 用户 2026-08-16 问过一次"E的期间也要一直普攻" —— 实际一直在点,
        # 只是日志里看不见。A x0 就是真的没点(poke=False 的那几格)
        self.macro_mark(f'{tag}(x{n},A x{clicks})')
        return n

    def resonance_gone(self, char):
        """这个角色的 E 是不是已经不可用了(放出去了 / 进了 CD)。

        【读屏】(task.available -> has_cd), 只给 spam_key 的 stop_when 用,
        别放进热路径。冷启动那段发机甲 E 的循环用的是同一个判据。
        """
        try:
            self.task.next_frame()
            return not char.resonance_available()
        except Exception:
            return False

    def resend_until_fired(self, char, cd_name, key, time_out, interval=None, tag='E'):
        """反复发同一个技能键, 直到它真的放出去了(进了 CD)。

        【发出去】和【放出来】是两回事: 动画期间的按键会被丢掉, 而日志上只看得到
        "键发过了"。进了 CD 立刻停, 不会多按掉后面还要用的那一发。
        """
        interval = self.KEY_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        max_presses = int(time_out / max(interval, 0.01)) + 2
        while time.time() - start < time_out and n < max_presses:
            if self.task.get_cd(cd_name) > 0:
                char.record_resonance_use()
                self.macro_mark(f'{tag}_ok(x{n})')
                return True
            self.task.send_key(key)
            n += 1
            self.macro_gap(interval)
        self.macro_mark(f'{tag}_timeout(x{n})')
        self.logger.warning(f'{tag} never entered cd after {n} presses '
                            f'({time_out:.1f}s), swallowed by an animation?')
        return False

    def macro_hold_attack(self, hold, settle=0.0, tag='hold'):
        self.task.mouse_down()
        self.holding_attack = True
        self.macro_mark(f'{tag}_down')
        try:
            self.macro_wait(hold)
        finally:
            self.release_attack()
        self.macro_mark(f'{tag}_up')
        self.macro_gap(settle)

    def release_attack(self):
        if self.holding_attack:
            self.task.mouse_up()
            self.holding_attack = False

    def quick_switch(self, target, click=False, click_during=None, settle=None, time_out=None,
                     read_con=False, assume_con=False, click_interval=None,
                     click_first=False):
        """按数字键直切给指定角色。

        不走 switch_next_char(): 那个要先跑 _choose_switch_target 选人, 顺序是框架
        说了算; 而且它每次发数字键都跟一次左键, 想不要那下 A 就没法不要。

        Args:
            click: 到场之后补一下普攻(复刻框架 BaseCombatTask.py:644 的行为)。
                这条轴上一般不用 —— 持续普攻本身就在点, 再补就是多推一段连段。
            click_during: 等换人生效的这段时间里继续点。默认跟随持续普攻开关。
                这就是用户说的"狂点普攻切人": 换人不是瞬间的, 这几下落在上一个
                角色身上, 正好把他最后那一段打出来。
            read_con: 按键之前读一次协奏, 决定要不要按"带变奏"记账。
                【不便宜】(能量环连通域分析), 只有真的要变奏的那两三处才传 True。
            assume_con: 不读屏, 直接按满协奏记。用在【刚放完大招】之后 ——
                那时协奏必满, 而演出期间能量环读数不可信。

        Returns: 是否真的切过去了。
        """
        if target is None:
            return False
        if target is self.cur:
            # 目标已经在场。【这里必须早退】: 不早退的话到场判据立刻成立,
            # 整步 50 毫秒走完, 后面那些"给他的"按键其实发在了别人身上
            self.macro_mark(f'>{target.name[:3]}(already)')
            return True
        entry = time.time()
        time_out = self.SWITCH_TIME_OUT if time_out is None else time_out
        settle = self.SWITCH_SETTLE if settle is None else settle
        click_during = self.poking if click_during is None else click_during
        click_interval = self.A_INTERVAL if click_interval is None else click_interval
        source = self.cur if self.cur is not None else self
        # 【第一个数字键要抢在读协奏之前发】: 读协奏是能量环的连通域分析, 少则
        # 二三十毫秒、睡完之后的第一次读屏能到 0.86 秒 —— 夹在"上一个动作"和
        # "数字键"之间就是白白的延迟。切人本身要 0.06~0.11 才落地, 来得及读完
        slot = target.index + 1
        # 【记下第一个数字键的时刻】: 有几格是靠它当锚点的。
        # 用户逐帧量的都是"从切人到 A 出手", 而窗口默认从【检测到到场】算起 ——
        # 中间隔着切人生效 + 读屏确认, 两者差好几十毫秒
        self.switch_press_at = time.time()
        # 【先点几下再发第一个数字键】(click_first = 点几下)。用在"边打A边不停切人"
        # 的格子上: 游戏在角色动作期间会拒绝切人 —— 这正是那种写法不会掐掉 A 的原因。
        # 但如果这一刻场上角色【刚到场、还没起手】, 切人键就没有东西挡着, 会当场生效,
        # 她一下都不打就走。
        # 【一下不够】(用户 2026-08-16: "这里千咲又没A出来了"): 那一下要是没被接受
        # 就白给了。所以改成可以指定点几下 —— 每多一下只把切人键推迟一个
        # click_interval(0.06), 但多一次撞上"能出招的那一帧"的机会
        for i in range(int(click_first)):
            self.click()
            if i + 1 < int(click_first):
                self.macro_wait(click_interval)
        self.task.send_key(slot, down_time=self.SWITCH_KEY_DOWN_TIME)
        if assume_con:
            con_full = True
        elif read_con:
            con_full = bool(source.is_con_full())
        else:
            con_full = False
        con_cost = time.time() - entry

        start = time.time()
        last = start   # 第一个数字键已经在上面发过了
        next_click = 0.0
        trace = [] if self.TRACE_SWITCH else None
        team_size = len([c for c in self.task.chars if c is not None])
        untrusted_hits = 0
        clicks = 0
        while time.time() - start < time_out:
            now = time.time()
            if now - last >= self.SWITCH_KEY_INTERVAL:
                self.task.send_key(slot, down_time=self.SWITCH_KEY_DOWN_TIME)
                last = now
            # 点击的节奏跟切人键解耦: 切人键 0.03 秒一发, 点击照旧 A_INTERVAL,
            # 否则这段时间会以 0.03 的密度灌点击, 远低于安全下限
            if click_during and now >= next_click:
                self.click()
                clicks += 1
                next_click = now + click_interval
            self.task.next_frame()
            in_team, index, count = self.task.in_team()
            # 【count 不达标的 index 打折扣, 但不能一票否决】: in_team() 在只找到
            # 一个槽位文本时照样返回 True 和一个 index(那是渲染顺序的产物);
            # 但一票否决会造成假失败 —— 有槽位被特效盖住时 count 就是不达标,
            # 切人明明成功了也判不出来, 卡满超时, 整条轴从这里崩
            hit = in_team and index == target.index
            trusted = in_team and count >= team_size
            untrusted_hits = untrusted_hits + 1 if (hit and not trusted) else 0
            if trace is not None:
                trace.append(f'{time.time() - start:.2f}:'
                             f'{(index if trusted else f"?{index}") if in_team else "x"}')
            if hit and (trusted or untrusted_hits >= self.UNTRUSTED_CONFIRM):
                self.handoff(source, target, con_full)
                self.macro_mark(f'>{target.name[:3]}{"^" if con_full else ""}'
                                f'({time.time() - entry:.2f}|con{con_cost:.2f}|A x{clicks})')
                if trace:
                    self.logger.info(f'switch trace -> {target.name}: {" ".join(trace)}')
                if click:
                    self.click()
                    self.macro_mark(f'{target.name[:3]}A')
                self.macro_gap(settle)
                return True
        # 【失败时更要打 trace】:
        #   一直是旧角色的 index  -> 游戏真的在拒绝切人(上一个动作还没演完)
        #   带 ? 的都是目标 index -> 切过去了, 是 count 判据把它挡住了
        #   全是 x               -> HUD 整个不在(演出/时停里)
        self.logger.warning(f'switch to {target.name} slot {slot} timed out '
                            f'after {time_out:.1f}s (stuck in an animation?)'
                            + (f' trace: {" ".join(trace)}' if trace else ''))
        self.macro_mark(f'>{target.name[:3]}FAIL')
        return False

    def handoff(self, from_char, to_char, con_full):
        """复刻 switch_next_char() 尾部那套交接记账 (BaseCombatTask.py:663-672)。

        直接按数字键绕开了框架逻辑, 不补的话没人的 is_current_char 是 True,
        get_current_char() 返回 None, AutoCombatTask 主循环当场崩。
        """
        self.task.in_liberation = False
        from_char.switch_out(con_full=con_full)
        to_char.is_current_char = True
        to_char.has_intro = con_full
        to_char.has_sub_dps_intro = con_full and from_char.is_sub_dps
        to_char.last_switch_in_time = time.time()
        if con_full:
            now = time.time()
            self.task.add_freeze_duration(now, to_char.intro_motion_freeze_duration, -100)
            from_char.last_outro_time = now
        self.cur = to_char

    def switch_cd_left(self, char):
        """某个角色的换人 CD 还剩多久 —— 【只算不等】。

        【不读屏】: 头像上那个小数字是 OCR, 不便宜也不稳; 而 last_switch_time 是
        我们自己在 handoff -> switch_out 里落的笔, 免费且精确(框架自己判换人 CD
        用的也是它, BaseCombatTask.py:451)。
        """
        last = getattr(char, 'last_switch_time', -1)
        if last is None or last < 0:
            return 0.0
        return max(0.0, self.SWITCH_CD - (time.time() - last))

    def wait_switch_ready(self, char, tag='swCD', lead=0.0):
        """等某个角色的换人 CD 转好。

        用户在启动轴上明写: "要等千咲切人CD转好后立刻E1切千咲"。

        Args:
            lead: 【提前这么多就返回】, 把剩下这段留给调用方拿去跟切人并行。
                用在"等CD -> 发技能 -> 切人"这种串行链上 —— quick_switch 本来
                就会按 SWITCH_KEY_INTERVAL 一直重发数字键, 所以让它压着 CD 尾巴
                开始按, 游戏 CD 一到那一帧就生效, 而不是"CD到了才开始按、再花
                0.13 秒确认到场"。
                【实测值】(2026-08-19 日志, 连续两轮一致): 这一格切千耗时 0.13,
                整条链 denA12结束@14.36 -> 等CD 0.44 -> denE1@14.81 -> 千到场@14.94。
                lead 就是从那 0.13 里省出来的。
        Returns: 实际等了多久。
        """
        left = self.switch_cd_left(char)
        wait = left - lead
        if wait <= 0:
            self.macro_mark(f'{tag}(0.00|left{left:.2f})')
            return 0.0
        self.macro_gap(wait, tag=tag)
        self.macro_mark(f'{tag}({wait:.2f}|lead{left - wait:.2f})')
        return wait

    def switch_out_while_key(self, target, source, key_send, click=True,
                             read_con=False, time_out=None, tag=None):
        """一边切人, 一边给【离场角色】补技能键 —— 键只在 HUD 还读得到他时才发。

        用户 2026-08-19: "E和切人同时进行, 同时持续攻击"。

        【为什么要那道门】: 切人期间发出去的技能键会被游戏【带过换人边界, 落在新上场
        的角色身上】—— 真同时发的话那发 E 很可能变成达妮娅放的, 白烧她一层充能,
        而且小爱没变成机甲。这条在 达E1 那格已经烧过一次(所以那里改成了单发)。
        所以判据是【HUD 还显示离场角色在场 = 这一发还会落在他身上】, 一从 HUD 上
        消失就立刻停发。

        跟 switch_into_lib 是同一个机制、相反的方向: 那边要 R 落在【新】角色身上,
        所以【等】离场角色消失才开始发; 这边要 E 落在【老】角色身上, 所以他一消失
        就【停】。

        点击不受这道门约束 —— 点击落错人无所谓(顶多多推一段连段)。
        """
        if target is None:
            return False
        if target is self.cur:
            self.macro_mark(f'>{target.name[:3]}(already)')
            return True
        entry = time.time()
        time_out = self.SWITCH_TIME_OUT if time_out is None else time_out
        src = source if source is not None else (self.cur or self)
        slot = target.index + 1
        self.switch_press_at = entry
        # 【第一个数字键要抢在读协奏之前发】(quick_switch 里早就是这么做的, 这个新方法
        # 漏了 —— 用户 2026-08-19 报"小爱E切达还是快0.2s")。
        # 读协奏是能量环的连通域分析: 帧是热的时候二三十毫秒, 但【睡完之后的第一次
        # 读屏要等一张新截图, 实测能到 0.86 秒】。夹在"上一个动作"和"数字键"之间
        # 就是纯延迟, 而切人本身要 0.06~0.11 才落地, 完全来得及在换人之前读完
        self.task.send_key(slot, down_time=self.SWITCH_KEY_DOWN_TIME)
        con_full = bool(src.is_con_full()) if read_con else False
        team_size = len([c for c in self.task.chars if c is not None])
        n_key = n_click = 0
        untrusted_hits = 0
        arrived = False
        next_click = 0.0
        while time.time() - entry < time_out:
            now = time.time()
            self.task.send_key(slot, down_time=self.SWITCH_KEY_DOWN_TIME)
            self.task.next_frame()
            in_team, index, count = self.task.in_team()
            # 只要 HUD 还认为离场角色在场, 这一发技能键就还落在他身上
            if in_team and index == src.index:
                key_send()
                n_key += 1
            if click and now >= next_click:
                self.click()
                n_click += 1
                next_click = now + self.A_INTERVAL
            hit = in_team and index == target.index
            trusted = in_team and count >= team_size
            untrusted_hits = untrusted_hits + 1 if (hit and not trusted) else 0
            if hit and (trusted or untrusted_hits >= self.UNTRUSTED_CONFIRM):
                arrived = True
                break
        label = tag or f'>{target.name[:3]}+key'
        if arrived:
            self.handoff(src, target, con_full)
            self.macro_mark(f'{label}{"^" if con_full else ""}'
                            f'({time.time() - entry:.2f}|key x{n_key},A x{n_click})')
        else:
            self.logger.warning(f'switch_out_while_key: {target.name} never came in '
                                f'({n_key} keys, {n_click} clicks)')
            self.macro_mark(f'{label}FAIL(x{n_key})')
        return arrived

    def switch_into_lib(self, target, lag_presses=1, tag='R'):
        """一边疯狂切人一边预输入大招键 —— 【本文件里唯一允许技能键跨切人边界的地方】。

        用户 2026-08-16: "疯狂切达的同时就开始预输入R, 但是R的输入要比切人慢一拍,
        这样就不会误触小爱的R"。

        【为什么要这么写】: 切人期间发出去的键会被游戏带过换人边界落在新角色身上 ——
        平时这是灾难(白烧一个 CD), 这里正是要的机制: 演出/切人的那零点几秒里
        R 已经递进去了, 达妮娅一落地就出手, 省掉"等她到场再发 R"的一整段。

        【为什么要慢一拍】: 第一发 R 要是在切人键之前发出去, 场上还是爱弥斯 ——
        那就是她的大招, 整条轴当场作废。所以先发 lag_presses 次数字键, 再开始
        跟着发 R。这是这个方法唯一的安全边界, 别把 lag 调成 0。
        """
        if target is None:
            return False
        if target is self.cur:
            self.macro_mark(f'>{target.name[:3]}(already)')
            return True
        entry = time.time()
        source = self.cur if self.cur is not None else self
        slot = target.index + 1
        team_size = len([c for c in self.task.chars if c is not None])
        n_key = 0
        n_lib = 0
        untrusted_hits = 0
        arrived = False
        last = 0.0
        # 【R 的放行门】: 只要队伍 HUD 还【明确显示离场角色在场】, 就一发 R 都不发。
        # 原来是按【按键次数】lag(lag_presses=1), 而后来 SWITCH_KEY_INTERVAL 被改成 0
        # (每轮都发切人键), 于是“一拍”变成了几毫秒 —— 爱弥斯还在场上就开始
        # 收到 R, 误开她的大招(用户 2026-08-17: "爱切达还是经常容易误开爱的R1")。
        # 换成看状态就不会随发键密度漂: HUD 还读到她 = 绝对不发。
        # 另加一道时间下界, 防的是“HUD 读不到/读错”时马上就发
        r_open = False
        while time.time() - entry < self.SWITCH_TIME_OUT:
            now = time.time()
            if now - last >= self.SWITCH_KEY_INTERVAL:
                self.task.send_key(slot, down_time=self.SWITCH_KEY_DOWN_TIME)
                n_key += 1
                if r_open and now - entry >= self.R_PREINPUT_MIN_LAG:
                    target.send_liberation_key()
                    n_lib += 1
                last = now
            self.task.next_frame()
            in_team, index, count = self.task.in_team()
            # 离场角色已经不在 HUD 上了 -> 切人基本已经坐实, 可以开始预输入 R
            if not (in_team and index == source.index):
                r_open = True
            hit = in_team and index == target.index
            trusted = in_team and count >= team_size
            untrusted_hits = untrusted_hits + 1 if (hit and not trusted) else 0
            if hit and (trusted or untrusted_hits >= self.UNTRUSTED_CONFIRM):
                arrived = True
                break
        if arrived:
            self.handoff(source, target, False)
            self.macro_mark(f'>{target.name[:3]}+R({time.time() - entry:.2f}|'
                            f'key x{n_key},R x{n_lib})')
            if n_lib == 0:
                # 一发 R 都没递进去: 预输入没生效, 后面那句 fire_lib 会补上,
                # 只是慢一点。比误开爱弥斯的 R1 强得多
                self.logger.info('switch_into_lib: R never sent before arrival '
                                 '(HUD still showed the outgoing char) — R will be sent after')
        else:
            self.logger.warning(f'switch_into_lib: {target.name} never came in '
                                f'({n_key} keys, {n_lib} R)')
            self.macro_mark(f'>{target.name[:3]}+RFAIL(x{n_key})')
        return arrived

    def fire_lib(self, char, tag='R', window=None):
        """把大招发出去。判据是【队伍 HUD 掉下去 = 演出开始】。

        不用 click_liberation(): 它一路阻塞到演出结束才返回, 而这条轴上好几处要在
        演出【期间】继续做事(预输入普攻 / 连发 E / 疯狂切人)。

        【发键之前不读屏确认可放】: 那次读屏是纯延迟, 夹在"上一个动作"和"R键"之间;
        而且它并不能替我们做决定 —— 读到不可用我们照样要发(读数会抖, "没放出来"
        的代价远大于"多按一下")。可用性只在失败分支里读一次, 用来分辨
        "能量不够" 和 "键被动画吞了"。

        【窗口给短】: 正常一两发就进去了。给长的话万一 HUD 判据失灵, 这里会一直
        按 R —— 把后面轮到的那一发大招白按掉。宁可这一次没放出来, 也不要乱放。
        """
        window = self.LIB_FIRE_WINDOW if window is None else window
        start = time.time()
        # 【记下按 R 的时刻】: 后面几格拿它当锚点, 不拿"HUD 回来"。
        # 按键时刻是我们自己发的、精确; HUD 要读屏, 每轮抖几十毫秒。
        # 用户 2026-08-16 逐帧: 达按 R -> A 抬手 = 7s22~12s01 = 4.65 秒,
        # 同一格 HUD 消失 4.18 秒 —— 【HUD 回来之后她还要 0.47 秒才能出招】
        self.lib_press_at = start
        n = 0
        while time.time() - start < window:
            # 【先发键再读屏】(用户 2026-08-16: "QR的还是慢了一点点")。
            # 原来是"读一帧 -> 判HUD -> 才发R", 于是【每次放大招前都白读一次屏】——
            # 实机 denQ@4.49 -> denR1_fired@4.59, 那 0.10 秒全是这次读屏。
            # 而第一轮那次判断本来就没意义: 刚按完 Q, 不可能已经在演出里。
            # 多发的那一下不会有副作用 —— 演出期间的按键被丢掉、不排队
            char.send_liberation_key()
            n += 1
            # 【发键的节奏和读屏的节奏各走各的】(同 spam_key 里那条):
            # 读屏要 0.04, 挂在一起就等于把重试周期翻倍, 而 R 被接受的时刻
            # 只跟【按键什么时候落下】有关
            if n % self.LIB_READ_EVERY == 0:
                self.task.next_frame()
                if not self.task.in_team()[0]:
                    char.record_liberation_use()
                    self.macro_mark(f'{tag}_fired(x{n})')
                    return True
            self.sleep(self.LIB_KEY_INTERVAL, check_combat=False)
        # 最后再确认一次: 键刚发出去、演出还差一帧才开始的情况很常见
        self.task.next_frame()
        if not self.task.in_team()[0]:
            char.record_liberation_use()
            self.macro_mark(f'{tag}_fired(x{n})')
            return True
        self.macro_mark(f'{tag}_NOFIRE(x{n})')
        # 失败了才去读一次能量环: lit=False 是"能量不够/大招还没转好",
        # lit=True 是"键被上一个动作的动画吞了" —— 两种要改的地方完全不同
        try:
            lit = bool(char.liberation_available())
        except Exception:
            lit = 'err'
        self.logger.warning(f'{tag}: {char.name} liberation never started an animation '
                            f'after {n} presses (icon lit={lit})')
        return False

    def fire_lib_through_anim(self, char, tag='R', lead_in=0.0, spam=None,
                              poke_after_hud=False):
        """在一段【已经在演出中】的动画尾巴上把大招键连发出去。【不判定它出没出手】。

        用在清宵的天钧荡煞之后。这一格前后翻过三次车, 三条结论都记在这:

        1. 【不能用 fire_lib】: 它的判据是"HUD 掉下去 = 演出开始", 而进来的时候
           HUD 本来就是掉的(天钧荡煞隐藏 HUD 180F = 3.00 秒, 帧表 r1208) ——
           第一次读屏就假成立, 一发都没进去却记成放出去了。
        2. 【不能从头连发】(用户 2026-09-07: "R按快了"): 帧表 r1206 天钧荡煞的
           中断优先级是 6, r1242 大招-前置是 10 —— **大招能打断天钧荡煞**。
           所以这一格跟别处不同, 演出期间的按键【不是全被丢弃】, 中途会真被响应,
           把后半段伤害打断。连发的起点要用 lead_in 压到动画后段。
        3. 【也不能靠"HUD 回来过再掉下去"判出手】(用户: "R结束后愣了一会才动"):
           天钧荡煞的演出和大招的演出是【连着的】, HUD 从掉到掉中间根本不回来,
           那个判据永远不成立 —— 实机 qingR_NOFIRE(x119,8.02s), 白白愣了 8 秒。

        所以现在的形状最简单: lead_in 秒只等不发, 然后连发 spam 秒, 然后【就返回】,
        把"什么时候能做下一件事"整个交给调用方的 poke_until_hud_back ——
          · R 出手了 -> HUD 因为大招还掉着 -> 它等到演出结束, 对;
          · R 没出手 -> HUD 早回来了 -> 它 0.35 秒就返回, 也对。
        两种情况都不需要我们分辨, 也就没有超时可吃。

        Args:
            poke_after_hud: 【HUD 回来之后, 边等 R 的 CD 边点普攻】
                (用户 2026-09-08: "循环轴1 清宵处决完 R cd 没好会有一段时间愣着,
                 加上A吧, 多偷点伤害")。实机 qingR_NOFIRE 那几轮是连发满 3.5 秒
                一下不打的, 那就是他看到的"愣着"。
                【必须等 HUD 回来了才点】: HUD 还掉着 = 天钧荡煞的演出没走完,
                这时候的点击跟 R 一样会被响应, 把后半段伤害切掉(上面第 2 条)。
                HUD 一回来演出就结束了, 这之后纯粹是在等 CD, 点击白赚。
                【普攻挡不住 R】: 帧表 r1242 大招-前置 中断优先级=10, 普攻=2,
                所以 CD 一好 R 照样能把普攻打断出手 —— 老注释里"给了普攻 R 就要
                再等一个动作"那句只对天钧荡煞的演出期成立。
                【点击和 R 不共帧】: 该点的那一拍就【只点不发 R】, 下一拍再发 R,
                两个键各占各的帧(F 被 R 顶掉那次的教训, 见 spam_attack_and_f)。
        """
        spam = self.S_QING_R_SPAM if spam is None else spam
        start = time.time()
        n = 0
        if lead_in > 0:
            # 【这一段只等不发】: 演出期间点普攻同样会被响应, 所以也不点
            self.macro_wait(lead_in)
        # 【判定加回来了】(用户 2026-09-07: "清宵的R还是没按出来, R的持续时间
        # 再单独长一些")。窗口拉长之后, 没有判定就意味着 R 早出手了也照样把整段
        # 发完 —— 白占后面 3A 的时间。
        # 【判据: HUD 回来过之后【再】掉下去】。进来这一刻天钧荡煞可能还剩一点没演完
        # (它 3.00 秒, 而前面两段加起来 2.90), 那时 HUD 还是掉着的 —— 直接用
        # "HUD 掉了"会当场假成功。所以先等它回来一次, 之后再掉才算大招的演出。
        back_seen = False
        n_a = 0
        next_click = 0.0
        while self.time_elapsed_accounting_for_freeze(start) < lead_in + spam:
            now = time.time()
            if poke_after_hud and back_seen and now >= next_click:
                # 这一拍只点普攻, R 让给下一拍
                self.click()
                n_a += 1
                next_click = now + self.A_INTERVAL
                self.sleep(self.LIB_KEY_INTERVAL, check_combat=False)
                continue
            char.send_liberation_key()
            n += 1
            if n % self.LIB_READ_EVERY == 0:
                self.task.next_frame()
                try:
                    on_hud = bool(self.task.in_team()[0])
                except Exception:
                    on_hud = True
                if on_hud:
                    back_seen = True
                elif back_seen:
                    char.record_liberation_use()
                    self.add_freeze_duration(start, time.time() - start)
                    self.macro_mark(f'{tag}_fired(x{n}'
                                    f'{f",A x{n_a}" if n_a else ""},'
                                    f'{time.time() - start:.2f}s)')
                    return True
            self.sleep(self.LIB_KEY_INTERVAL, check_combat=False)
        # 记账: 落在 CD 上是空操作, 不花钱; 真没放出去的话下面那行日志会说
        char.record_liberation_use()
        self.macro_mark(f'{tag}_NOFIRE(x{n}{f",A x{n_a}" if n_a else ""},'
                        f'back{int(back_seen)},'
                        f'{time.time() - start:.2f}s)')
        try:
            lit = bool(char.liberation_available())
        except Exception:
            lit = 'err'
        self.logger.warning(f'{tag}: 连发 {n} 次没等到大招的演出 (icon lit={lit}, '
                            f'HUD 回来过={back_seen}) — lit=False 就是能量不够; '
                            f'back=0 说明整段 HUD 一直掉着(前一发重击还没演完)')
        return False

    def spam_key_through_lib(self, send, tag='key', time_out=None, tail=None, poke=None):
        """演出期间一直发某个技能键, 发到【演出真的结束】(HUD 回来)再补一小段。

        【为什么不能按固定时长】(爱琳莫那条轴上标定出来的): 大招哪一刻出手是浮动的 ——
        早出手时演出早结束, 固定窗口的尾巴白发; 晚出手时演出还没完窗口就停了,
        那些键一发都没进去(症状是"R完不接E")。盯 HUD 就没有这个问题。
        【tail 不能省】: HUD 回来那一刻角色多半还在收招里, 那几下照样被吞。

        【"HUD 回来"要先确认它消失过】: 上一句 fire_lib 是"HUD 一掉下去就返回"的,
        进到这里时画面正在渐变, 读一帧很可能读回 True —— 那就会在演出刚开头
        就判成"演出结束了"。所以要么先看到它真的消失过, 要么连着 NO_ANIM_GRACE
        秒都读到在场(说明这一次压根没有演出, 多半是大招没放出来)。

        Returns: 演出有没有正常结束(False 说明跑满了上限, 后面多半也不对)。
        """
        time_out = self.LIB_ANIM_TIME_OUT if time_out is None else time_out
        tail = self.LIB_ANIM_TAIL if tail is None else tail
        poke = self.poking if poke is None else poke
        start = time.time()
        n = 0
        gone_seen = False
        back_at = None
        next_click = 0.0
        while time.time() - start < time_out:
            send()
            n += 1
            now = time.time()
            if poke and now >= next_click:
                self.click()
                next_click = now + self.A_INTERVAL
            self.task.next_frame()
            on_hud = self.task.in_team()[0]
            if not on_hud:
                gone_seen = True
                back_at = None
            elif back_at is None:
                if gone_seen or time.time() - start >= self.HUD_NO_ANIM_GRACE:
                    back_at = time.time()
            elif time.time() - back_at >= tail:
                break
            # 【必须 check_combat=False】: 演出期间读不到目标, 默认的 sleep 会跑
            # 战斗判定并抛异常, 整个连发在第一轮就被打断、接着判脱战
            self.sleep(self.KEY_INTERVAL, check_combat=False)
        self.add_freeze_duration(start, time.time() - start)
        self.macro_mark(f'{tag}(x{n},{"ok" if back_at else "timeout"},'
                        f'{"anim" if gone_seen else "NOANIM"},{time.time() - start:.2f}s)')
        return back_at is not None

    def poke_until(self, deadline, tag='poke', interval=None, max_clicks=None,
                   quiet_tail=0.0):
        """一直点普攻到某个【绝对时刻】为止, 顺路记录 HUD 什么时候回来。

        【锚点是按键时刻, 不是 HUD】(用户 2026-08-16 逐帧标定):
        达妮娅按 R 到 A 抬手是 4.65 秒, 同一格 HUD 消失 4.18 秒 ——
        【HUD 回来之后她还要约 0.47 秒才能出招】。两个锚点差的是常量,
        但按键时刻是我们自己发出去的、精确到毫秒, 而 HUD 要靠 in_team() 读屏,
        每轮抖动几十毫秒 —— 所以锚在按键上。

        HUD 回来的时刻照样记进日志(hud=...), 用来盯那个 0.47 稳不稳:
        它要是每轮都在变, 说明演出长度本身有抖动, 那就得改回 HUD 锚点。
        """
        interval = self.A_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        hud_at = None
        gone_seen = False
        next_click = 0.0
        while True:
            now = time.time()
            if now >= deadline:
                break
            # 【安静尾巴】: 截止前的最后这一段不再点。
            # 目的是让最后一下点击有时间被消费掉, 而不是贴着切人键又起一个
            # 新动作把切人堵住(那个现象实测过)。
            # 【比 max_clicks 好】: 封顶次数会把“后面才能出招”的机会一并堵掉 ——
            # 千咲 A2 那格就是这么死的: 25 轮里 23 轮的 >Den 只有 0.07,
            # 说明根本没有动作挡着切人, 也就是 A2 压根没起手
            if (now >= next_click and now < deadline - quiet_tail
                    and (max_clicks is None or n < max_clicks)):
                self.click()
                n += 1
                next_click = now + interval
            self.task.next_frame()
            if not self.task.in_team()[0]:
                gone_seen = True
            elif gone_seen and hud_at is None:
                hud_at = time.time() - start
            self.macro_wait(0.01)
        # 这一段是大招演出, 计入 freeze, 否则框架会把它算成"这个角色磨蹭了几秒"
        self.add_freeze_duration(start, time.time() - start)
        self.macro_mark(f'{tag}(x{n},{time.time() - start:.2f}s,'
                        f'hud{"%.2f" % hud_at if hud_at is not None else "-"})')
        return hud_at

    def poke_until_hud_back(self, tag='anim', time_out=None, tail=None):
        """演出期间一直点普攻, 等队伍 HUD 回来(演出结束)再往下走。

        【为什么点】: 演出结束的第一帧就要有输入落进去, 而演出期间的点击是被丢掉的、
        不排队 —— 连点免疫被吞, 单发要么埋在演出里要么等太久。
        【为什么还要 tail】: HUD 回来那一刻角色多半还在收招里, 那几下照样被吞。

        用户在启动轴上明写了这一格: "达妮娅动画期间一直点普攻触发不了, 所以需要等
        一点点时间等出手再切, 或者说你识别到了HUD就可以切了"。

        【"HUD 回来"要先确认它消失过】: 同 spam_key_through_lib —— 进来的这一刻
        画面还在渐变, 读一帧很可能读回 True, 那就是"演出刚开头就判成结束"。
        """
        time_out = self.LIB_ANIM_TIME_OUT if time_out is None else time_out
        tail = self.LIB_ANIM_TAIL if tail is None else tail
        start = time.time()
        n = 0
        gone_seen = False
        back = False
        next_click = 0.0
        while time.time() - start < time_out:
            now = time.time()
            if now >= next_click:
                self.click()
                n += 1
                next_click = now + self.A_INTERVAL
            self.task.next_frame()
            if not self.task.in_team()[0]:
                gone_seen = True
            elif gone_seen or time.time() - start >= self.HUD_NO_ANIM_GRACE:
                back = True
                break
            self.macro_wait(0.01)
        # 演出这一段计入 freeze, 否则框架的各种 time_elapsed_accounting_for_freeze
        # 会把它算成"这个角色磨蹭了 5 秒"
        self.add_freeze_duration(start, time.time() - start)
        self.macro_mark(f'{tag}({"ok" if back else "timeout"},'
                        f'{"anim" if gone_seen else "NOANIM"},x{n},'
                        f'{time.time() - start:.2f}s)')
        if tail > 0:
            self.macro_spam(tail, self.A_INTERVAL, tag=f'{tag}Tail')
        return back

    def wait_con_for_intro(self, char, next_name, poke=True, poke_after=0.0,
                           time_out=None, stall_give_up=None):
        """等协奏结算到满再交棒 —— 满协奏离场, 下一个人才有变奏入场。

        伤害打中和协奏涨上去之间有延迟, 打完立刻切就没有变奏。
        【协奏必须打中才涨】(回路条是递出去就涨, 两条规则不同的能量, 别混)。
        所以这里等不到, 往上游找哪笔伤害打空了, 而不是加大这个超时。

        Args:
            poke: 等的期间补不补普攻。默认补 —— 干站着等在画面上就是"愣了一会才切人",
                补普攻既填空白又能把协奏推快一点。【角色在空中时必须传 False】,
                那时的点击会变成下落攻击。
        """
        start = time.time()
        samples = []
        full = False
        stalled_at = None
        stalled_since = start
        next_click = 0.0
        time_out = self.CON_WAIT_TIME_OUT if time_out is None else time_out
        stall_give_up = (self.CON_STALL_GIVE_UP if stall_give_up is None
                         else stall_give_up)
        while time.time() - start < time_out:
            con = char.get_current_con()
            if len(samples) < self.CON_SAMPLE_MAX:
                samples.append(f'{time.time() - start:.2f}:{con:.2f}')
            if con >= self.CON_ENOUGH:
                full = True
                break
            # 【读数一动不动就别等满超时了】: 真不涨的时候多等的那一秒纯亏。
            # 阈值不能太小 —— 协奏会在 0.99 上卡一下再跳满
            if stalled_at is None or abs(con - stalled_at) > 0.005:
                stalled_at = con
                stalled_since = time.time()
            elif time.time() - stalled_since >= stall_give_up:
                self.macro_mark(f'con(stalled@{con:.2f})')
                self.logger.info(f'{char.name} con stuck at {con:.2f} for '
                                 f'{self.CON_STALL_GIVE_UP:.1f}s, {next_name} gets no intro')
                return False
            now = time.time()
            if poke and now - start >= poke_after and now >= next_click:
                self.click()
                next_click = now + self.A_INTERVAL
            self.macro_wait(self.CON_POLL_INTERVAL)
        self.macro_mark(f'con({"full" if full else "timeout"})')
        # 轨迹是判断"上一下打没打中"的唯一手段:
        #   一跳到顶(相邻两个采样 0.8 -> 1.00) = 打中了, 这段等待是伤害飞行时间
        #   一路慢爬 = 那一下打空了, 协奏是补刀的普攻蹭上去的 —— 位置问题, 不是时机问题
        self.logger.info(
            f'{char.name} con {" ".join(samples)} '
            f'{"(full, handing over)" if full else f"(never filled, {next_name} gets no intro)"}')
        return bool(full)

    def on_field_char(self, time_out=None):
        """现在场上是谁 —— 【只在拿不到入口角色时才用】, 因为它开局会说谎。

        in_team() 的判据是"哪个槽位的名字文本【找不到】, 谁就在场"(BaseWWTask.py:930)。
        战斗刚开始时队伍 HUD 还在渐入, 三个槽位的文本不是同时出现的 —— 这时它只找到
        一个文本, 但 exist_count == 1 那个分支【照样返回 True 和一个 index】,
        而那个 index 只是渲染顺序的产物。可信判据是 count >= 队伍人数。
        """
        time_out = self.FIELD_SETTLE_TIME_OUT if time_out is None else time_out
        expected = len([c for c in self.task.chars if c is not None])
        end = time.time() + time_out
        while True:
            self.task.next_frame()   # in_team() 读的是缓存帧, 不刷就是反复读同一张图
            in_team, index, count = self.task.in_team()
            if in_team and count >= expected:
                for char in self.task.chars:
                    if char is not None and char.index == index:
                        return char
                return None
            if time.time() >= end:
                self.logger.warning(f'team HUD never settled in {time_out:.1f}s '
                                    f'(in_team={in_team} index={index} count={count} '
                                    f'expected={expected}), cannot tell who is on field')
                return None
            self.macro_wait(0.03)

    def hold_into_switch(self, target, hold, tag='hold'):
        """切人的同时按住攻击键, 到场之后再按住 hold 秒。

        【按下沿必须提到切人之前】: 按住 = 先普攻、续按才变重击, 所以
          - 切完再按住 -> 新角色多出一下平A;
          - 按完立刻切 -> 上一个角色来不及吃掉这个按下沿, 新角色带着"按住"状态上场,
            同样多一下平A。
        爱琳莫那条轴上两处都栽过, 定下来的做法是"按下 -> 留一点点被离场角色消化 -> 切"。

        【一次 mouse_down 就一直有效, 包括跨过切人】—— 但期间【绝对不要】再补按:
        mouse_down 内部会投 WM_ACTIVATE, 窗口收到就把已经按住的状态打断。
        """
        self.task.mouse_down()
        self.holding_attack = True
        self.macro_mark(f'{tag}_down')
        try:
            self.macro_wait(self.PRECHARGE_TO_SWITCH)
            self.quick_switch(target, click_during=False)
            # 用户给的 2.2 秒是【从切到千咲开始】算的, 所以计时起点在这里
            self.macro_wait(hold)
        finally:
            self.release_attack()
        self.macro_mark(f'{tag}_up')

    def f_prompt_now(self):
        """自己查一次屏幕中央的处决提示 —— 【绕开框架那 1 秒的频率限制】。

        `CombatCheck.check_f_break()` 有两路判据:
          - 顶部 `f_break_full`(threshold=0.92): 每次调用都查;
          - 屏幕中央 `f_break` + `not is_pick_f()`: 【外面裹着
            `time.time() - last_break_check_time > 1`】。
        而 f_break_persist 是 0.1 秒问一次, 于是中央那一路【十次里有九次被整个跳过】。
        更糟的是宏跑的时候 task.skip_combat_check 是开着的, 战斗判定线程也不在
        刷新 can_break —— 两条腿一起瘸, 表现就是"处决从来不放"。

        这里把被跳过的那一路自己补上, 判据跟框架逐字一致(中央找到 f_break, 且不是
        拾取提示 —— F 同时是拾取/交互键, is_pick_f 就是为了区分这个)。
        """
        try:
            box = self.task.box_of_screen(0.2, 0.2, 0.75, 0.8, hcenter=True, vcenter=True)
            if self.task.find_one('f_break', box=box, target_height=720):
                return not self.task.is_pick_f()
        except Exception:
            pass
        return False

    def spam_f(self, window, tag='Fspam', interval=None):
        """【盲发 F, 盖住一整段演出】—— 不读屏、不判断。

        用户 2026-08-22: "第二个重击放动画的时候就开始F, 跟爱弥斯那里逻辑一样,
        确保动画结束第一时间接F再接R"。

        为什么要盲发: 演出期间的按键是【被丢掉的、不排队】, 所以"等演出结束再按"
        必然慢一拍(还要先读一次屏才知道结束了)。连发覆盖整段, 演出结束的第一个
        合法帧就有一发落进去 —— 这是爱弥斯那条轴上验过的形状。
        【没有处决可打时按 F 不触发别的东西】, 所以盲发是安全的。

        发完之后照例再走一遍 f_break_persist: 那个才是"提示真的亮了就连按到打完"。
        """
        interval = self.F_SPAM_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        while time.time() - start < window:
            self.task.send_key('f')
            n += 1
            self.macro_wait(interval)
        self.macro_mark(f'{tag}(x{n},{time.time() - start:.2f}s)')
        return n

    def spam_attack_and_f(self, window, interval=None, tag='AF', lib_char=None):
        """一边点普攻一边按 F。

        【为什么要一直点】(用户 2026-09-07: "得继续攻击, 可能就是因为不攻击导致
        索敌没有了, 所以循环轴那里我们一直给F加窗口也没有F")。
        这一格之前是 macro_wait 的【纯等待】—— 一下都不点, 角色丢了索敌,
        处决提示自然不出现。所以窗口从 0.4 一路加到 1.2 都没用: 治的是错的病。

        【F 是盲发的】: 这里不读屏、不判提示 —— 提示要靠"一直在打"才会出现,
        而读屏本身要花时间。打不到也不亏, 没有处决可打时按 F 不触发别的东西。

        Args:
            lib_char: 传了就【连大招键一起发】(用户 2026-09-07: "R没放出来,
                因为cd还差0.1s, 处决和R要一起连发")。大招差一点点转好时, 单独
                等处决打完再发 R 就错过了那一帧 —— 两个键一起铺, 谁先转好谁先出。

        【F 和 R 必须错开帧, 不能同一轮里挨着发】(用户 2026-09-08: "循环轴1里
        清宵第二个重击接F接R 没有接F了")。加 lib_char 之前用户验过"F处决可以了",
        加完之后 F 就不出了 —— 犯的是这条轴上栽过两次的老毛病:
        【两个键挤在同一帧, 游戏只认后按的那个】(达妮娅 E 被 R 顶掉那次, 见
        O_DEN_E_TO_R / L_DEN_E_TO_R)。原来一轮里 click -> f -> R 背靠背发出去,
        中间连一次 macro_wait 都没有, R 稳稳把 F 盖掉。
        改成【一拍 click+f, 下一拍 R】, 各占各的帧; 拍长取 interval/2,
        所以两个键的密度跟改之前的单键密度一样, 窗口的起止时刻也没变
        (那是 R 的首发时刻, 单独调过很多轮, 不能动)。
        """
        interval = self.F_SPAM_INTERVAL if interval is None else interval
        step = interval / 2.0 if lib_char is not None else interval
        start = time.time()
        nf = nr = 0
        while self.time_elapsed_accounting_for_freeze(start) < window:
            self.click()
            self.task.send_key('f')
            nf += 1
            self.macro_wait(step)
            if lib_char is not None:
                if self.time_elapsed_accounting_for_freeze(start) >= window:
                    break
                lib_char.send_liberation_key()
                nr += 1
                self.macro_wait(step)
        self.macro_mark(f'{tag}(F x{nf}{f"+R x{nr}" if lib_char else ""},'
                        f'{time.time() - start:.2f}s)')
        return nf

    def f_break_window(self, window, giveup=None, tag='F', check_every=2, interval=None):
        """盲发 F 盖住演出的【同时】盯着提示: 亮了就打完, 到 giveup 还没见到就直接走。

        用户 2026-08-22: "有时候那个时候有处决你放处决了, 当然处决没事, 但是有一次
        没处决你也慢了好久才放R"。

        原来这一段是【两段串起来的】: 先无条件盲发 spam_f(1.61秒), 再 f_break_persist
        (又 1.08 秒) —— 实机 qingZ2@46.15 -> qingR_fired@49.10 = 【2.95 秒】,
        而那一轮根本没有处决可打, 两段全是白等。
        合成一段之后: 有处决 -> 照打(那点时间值); 没处决 -> giveup 到了就走,
        不再把没有的东西等满。

        【盲发和检测各走各的节奏】: 发键每轮都发(动画期间的按键被丢掉, 只能靠密度),
        读屏每 check_every 轮才做一次(f_prompt_now 是一次中央找图, 不便宜)。
        """
        giveup = self.F_GIVEUP if giveup is None else giveup
        interval = self.F_SPAM_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        seen = False
        # 【分清"提示没读到"和"读到了却按不出去"】(2026-09-07 加, 用户要查
        # "明明可以处决了但是没有显示F"):
        #   own   = 我们自己在屏幕中央找到提示的次数(最可信的一路)
        #   stale = 进这一轮时框架的 task.can_break 就已经是 True
        #   probe = 一共查了几次(own/stale 都是 0 时用它确认"确实查过")
        own = stale = probe = 0
        while self.time_elapsed_accounting_for_freeze(start) < window:
            n += 1
            if n % check_every == 0:
                probe += 1
                pre_can = bool(getattr(self.task, 'can_break', False))
                hit = self.f_prompt_now()
                if hit:
                    own += 1
                if pre_can:
                    stale += 1
                if hit or pre_can:
                    seen = True
                    self.task.can_break = True
                    if self.f_break():
                        self.macro_mark(f'{tag}_ok(x{n},own{own},stale{stale},'
                                        f'{time.time() - start:.2f}s)')
                        return True
            self.task.send_key('f')
            if not seen and self.time_elapsed_accounting_for_freeze(start) >= giveup:
                # 【没有处决可打就别等满】: 这一段每多一秒, R 就晚一秒
                self.macro_mark(f'{tag}_skip(x{n},probe{probe},'
                                f'{time.time() - start:.2f}s)')
                return False
            self.macro_wait(interval)
        self.macro_mark(f'{tag}_none(x{n},probe{probe},own{own},stale{stale},'
                        f'{time.time() - start:.2f}s)')
        if own or stale:
            self.logger.warning(
                f'{tag}: 提示读到了 {own + stale} 次(own{own}/stale{stale}), '
                f'但 f_break() 一次都没打出去 —— 那是框架那一侧的问题, 不是窗口不够')
        return False

    def f_break_persist(self, window=None, tag='F', quiet_first=0.0):
        """在一个窗口内反复尝试处决, 而不是只赌调用那一瞬间。

        【框架的 f_break() 只在"提示当下就亮着"时才动作】(CombatCheck.f_break:
        `if self.can_break or self.check_f_break():` 不成立就直接返回 None) ——
        提示晚出来哪怕 0.1 秒, 这一次调用就整个跳过。这是"处决经常不放"的根因。
        提示一亮 f_break() 自己会连按到打完(它内部阻塞至少 0.5 秒), 所以这里
        只负责【一直问到它亮】。

        【别在切人附近调】: 击破动画带全局时停、队伍 HUD 会消失, 切人循环读到
        not in_team 会直接判脱战。轴上处决的位置都离切人有一格距离, 而且三个角色的
        check_f_on_switch 在宏开跑时就全关了(否则框架还会在切人时自己按一次)。
        """
        window = self.F_WINDOW if window is None else window
        start = time.time()
        n = 0
        own = 0
        # 【quiet_first: 开头这么久只查提示、不点普攻】
        # (用户 2026-09-07: "接处决慢了, A动作出去了才接")。
        # 症状: 进来第一轮提示还没亮(击破槽是靠上一发大招的伤害打满的, 提示比
        # 演出结束晚一点), f_break() 返回 False -> 立刻 click() 打了一下 A ->
        # 0.1 秒后才查第二次, 处决就接在那一下 A 后面了。
        # 【别给太长】: 不点会丢索敌, 提示反而更不容易出现
        while self.time_elapsed_accounting_for_freeze(start) < window:
            # 【记一下这一发是谁判出来的】(用户 2026-08-21: "莫宁也还是没处决到" ——
            # 日志明明是 morF_ok, 所以要分清是【真提示】还是【假阳性/残留标志】):
            #   stale = 进这一轮时 task.can_break 就已经是 True 了。它可能是战斗判定
            #           线程置的, 也可能是上一次没被清掉的残留 —— 后者会让 f_break()
            #           空按半秒, 画面上什么都不会发生, 但日志照样记 _ok;
            #   own   = 我们自己在屏幕中央找到了提示(最可信);
            #   fw    = 前两个都不是, 那就是框架顶部那个 f_break_full 匹配上的。
            pre_can = bool(getattr(self.task, 'can_break', False))
            # 【先自己查一遍中央提示】: 框架那一路被 1 秒频率限制挡掉了九成,
            # 查到就把 can_break 置上, 下一句 f_break() 会直接走"已经能击破"的分支。
            # 置的是框架自己的字段, f_break() 打完会把它清回 False
            own_hit = self.f_prompt_now()
            if own_hit:
                own += 1
                self.task.can_break = True
            if self.f_break():
                why = 'stale' if pre_can else ('own' if own_hit else 'fw')
                self.macro_mark(f'{tag}_ok({why},x{n},own{own},'
                                f'{time.time() - start:.2f}s)')
                return True
            # 等提示的这段也别站着 —— 处决打不打得出来跟这几下无关, 但空白很显眼
            if self.time_elapsed_accounting_for_freeze(start) >= quiet_first:
                self.click()
                n += 1
            self.sleep(self.F_RETRY_INTERVAL, check_combat=False)
        self.macro_mark(f'{tag}_none(x{n})')
        self.logger.info(f'{tag}: no break prompt in {window:.1f}s ({n} tries, '
                         f'own detector hit {own} times) -- 这一轮本来就没有处决可打')
        return False

    def wait_forte_full(self, char, tag='forte', cap=None, poke=True, interval=None):
        """边打边等【回路条满】。到上限也往下走, 不把轴卡死。

        用户 2026-08-21: "达妮娅要在变奏动画后A一下, 回路条满了再开R1"。

        判据用 `is_forte_full()`(共鸣回路那条的白色占比), 不是 `is_mouse_forte_full()`
        —— 后者是给【重击角色】用的找图判据(莫宁走那条)。日志里两路都采样,
        读不到的那一轮能直接看出是判据挑错了还是条真没满。
        【读数滞后动作约 0.7~0.8 秒】, 所以读到满的时候实际早就满了。
        """
        cap = self.FORTE_WAIT_CAP if cap is None else cap
        interval = self.A_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        full = False
        trace = []
        last_sample = 0.0
        next_click = 0.0
        while self.time_elapsed_accounting_for_freeze(start) < cap:
            self.task.next_frame()
            try:
                full = bool(char.is_forte_full())
            except Exception:
                full = False
            now = time.time()
            if now - last_sample >= self.FORTE_SAMPLE:
                last_sample = now
                try:
                    mforte = bool(char.is_mouse_forte_full())
                except Exception:
                    mforte = False
                trace.append(f'{now - start:.1f}:f={int(full)}mf={int(mforte)}')
            if full:
                break
            if poke and now >= next_click:
                self.click()
                n += 1
                next_click = now + interval
        self.macro_mark(f'{tag}({"full" if full else "CAP"},A x{n},'
                        f'{time.time() - start:.2f}s)')
        if not full:
            self.logger.info(f'{tag}: forte never read full in {cap:.1f}s ({n} clicks) '
                             f'trace: {" ".join(trace)}')
        return full

    def wait_qing_forte(self, qing, tag='qingForte', floor=None, cap=None,
                        confirm=None, interval=None):
        """清宵 E2 之后: 边点普攻边等【回路条满 / 强化攻击图标亮】, 亮了才往下走去按 F。

        用户 2026-09-08: "循环轴2里清宵 EEF 还是没等到伤害落地再 F,
        F 的时间还要拖后一点, 或者可以识别到了强化攻击亮起再 F"。

        为什么循环轴才需要它: 启动轴 E2 之后还有一段 a4(1.15s)天然把这段时间填掉了,
        循环轴没有 a4, E2 一发完就撞上 F。而 E1-行罚 的琴心是【第60F(1.00 秒)】才结算的
        (帧表 r1232), 铺 E2 的窗口只有 0.55 —— 按固定时间怎么加都是在赌。

        判据【两路一起收, 谁先亮算谁】, 因为清宵这一格没有实机样本:
          - is_forte_full()       = 共鸣回路那条本身的白色占比
          - is_mouse_forte_full() = 回路条右边那个图标(强化重击预备好了)
            清宵这一路是读得到的 —— 日志里有 `qingHoldZ1(forte)@1.80`。
        两路都记进 trace, 下一轮一看就知道是哪条判据在干活、还是两条都没读到。

        三道闸的分工:
          floor   —— 这么久之内读到亮也不认。防的是"读到的是 E2 之前就还剩着的那点亮";
          confirm —— 连着这么多帧才认。防的是单帧误匹配(清宵上一轮正是栽在 3 帧上);
          cap     —— 到点没亮照走。处决提示有时限, 死等会把 F 和后面的长按一起赔掉。
        """
        floor = self.S_QING_E2_TO_F if floor is None else floor
        cap = self.S_QING_E2_F_CAP if cap is None else cap
        confirm = self.S_QING_E2_CONFIRM if confirm is None else confirm
        interval = self.A_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        streak = 0
        why = 'CAP'
        trace = []
        last_sample = 0.0
        next_click = 0.0
        while True:
            elapsed = self.time_elapsed_accounting_for_freeze(start)
            if elapsed >= cap:
                break
            self.task.next_frame()
            try:
                bar = bool(qing.is_forte_full())
            except Exception:
                bar = False
            try:
                icon = bool(qing.is_mouse_forte_full())
            except Exception:
                icon = False
            now = time.time()
            if now - last_sample >= self.FORTE_SAMPLE:
                last_sample = now
                trace.append(f'{elapsed:.1f}:f={int(bar)}mf={int(icon)}')
            if bar or icon:
                streak += 1
                # 【下限之前不认】: 这一段是"等 E2 出伤", 提前读到的那点亮不是它给的
                if streak >= confirm and elapsed >= floor:
                    why = 'bar' if bar else 'icon'
                    break
            else:
                streak = 0
            if now >= next_click:
                self.click()
                n += 1
                next_click = now + interval
        self.macro_mark(f'{tag}({why},A x{n},'
                        f'{time.time() - start:.2f}s)')
        self.logger.info(f'{tag}: {why} after {time.time() - start:.2f}s '
                         f'({n} clicks) trace: {" ".join(trace)}')
        return why != 'CAP'

    def attack_until_lib(self, char, window, tag='waitR', interval=None):
        """边打边盯大招能量环, 【一亮就立刻返回】。

        用户 2026-08-22: "达妮娅在循环轴里有次R亮了没及时按"。

        大招重试的间隙原来是 macro_spam(固定窗口) —— 打满了才回去看一眼能量。
        于是能量在这一段【刚打完第一下就攒够】的轮次, 要一直等到窗口跑完
        (而这个窗口后来还跟着 E 的连发一起变长了)才发得出 R。
        改成边打边看: 亮了当场退出去发 R, 没亮就把窗口打满 —— 打的这几下本来就是
        在攒能量, 不是干等。

        【读能量环不便宜】但比"白等一秒"便宜多了; 一轮点击一次读屏, 跟得上。
        """
        interval = self.A_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        lit = False
        next_click = 0.0
        while self.time_elapsed_accounting_for_freeze(start) < window:
            now = time.time()
            if now >= next_click:
                self.click()
                n += 1
                next_click = now + interval
            self.task.next_frame()
            try:
                if char.liberation_available():
                    lit = True
                    break
            except Exception:
                pass
            self.macro_wait(0.01)
        self.macro_mark(f'{tag}({"lit" if lit else "cap"},A x{n},'
                        f'{time.time() - start:.2f}s)')
        return lit

    def wait_con_at_least(self, char, level, tag='con', cap=None, interval=None, poke=True):
        """边打边等协奏圈涨到 level 以上(0~1)。到上限也往下走, 不把轴卡死。

        跟 wait_con_for_intro 的区别: 那个是"等满(CON_ENOUGH=1.0)才交棒", 这个是
        【等到某个门槛才做下一个动作】—— 用户 2026-08-21: "达妮娅有时候被打断,
        能不能确保协奏圈超过75%才开R2Q切人"。

        【为什么是门槛不是满】: R2 和 Q 自己还会把圈推上去一截, 所以起手时到 75%
        就够她离场时是满的。等满再开 R2 反而是把这一截白等掉。

        【读协奏不便宜】(能量环连通域分析), 所以轮询间隔别调太小。
        【等的期间必须继续打】: 圈是靠打中涨的, 干站着等只会等到超时。
        """
        cap = self.CON_WAIT_TIME_OUT if cap is None else cap
        interval = self.CON_POLL_INTERVAL if interval is None else interval
        start = time.time()
        n = 0
        con = 0.0
        hit = False
        samples = []
        next_click = 0.0
        while self.time_elapsed_accounting_for_freeze(start) < cap:
            try:
                con = float(char.get_current_con())
            except Exception:
                con = 0.0
            if len(samples) < self.CON_SAMPLE_MAX:
                samples.append(f'{time.time() - start:.2f}:{con:.2f}')
            if con >= level:
                hit = True
                break
            now = time.time()
            if poke and now >= next_click:
                self.click()
                n += 1
                next_click = now + self.A_INTERVAL
            self.macro_wait(interval)
        self.macro_mark(f'{tag}({con:.2f},{"ok" if hit else "CAP"},A x{n},'
                        f'{time.time() - start:.2f}s)')
        if not hit:
            self.logger.info(f'{tag}: con only reached {con:.2f} (< {level:.2f}) in '
                             f'{cap:.1f}s — {" ".join(samples)}')
        return hit

    def wait_hud_back(self, tag='anim', time_out=None, tail=0.0):
        """等演出结束(队伍 HUD 回来), 【期间一下都不点】。

        跟 poke_until_hud_back 的唯一差别就是不点普攻 —— 【角色在空中时必须用这个】:
        那时候的点击会变成下落攻击, 一下就把她砸回地面, 后面整段空中戏就没了。

        【"HUD 回来"要先确认它消失过】: 进来的这一刻画面可能还在渐变, 读一帧很可能
        读回 True, 那就是"演出刚开头就判成结束"。
        """
        time_out = self.LIB_ANIM_TIME_OUT if time_out is None else time_out
        start = time.time()
        gone_seen = False
        back = False
        while time.time() - start < time_out:
            self.task.next_frame()
            if not self.task.in_team()[0]:
                gone_seen = True
            elif gone_seen or time.time() - start >= self.HUD_NO_ANIM_GRACE:
                back = True
                break
            self.macro_wait(0.01)
        self.add_freeze_duration(start, time.time() - start)
        self.macro_mark(f'{tag}({"ok" if back else "timeout"},'
                        f'{"anim" if gone_seen else "NOANIM"},{time.time() - start:.2f}s)')
        self.macro_wait(tail)
        return back
