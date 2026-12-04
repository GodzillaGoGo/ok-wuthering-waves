"""Fresh-frame gates for the three routed characters."""

import math
import os
import time

import cv2
import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.Labels import Labels

from .templates_data import CHI_GLYPHS, YY_GLYPHS, decode_glyphs, glyph_vec


class VisionGates:
    def wait_con_at_least(self, char, level, tag='con', cap=None, interval=None, poke=True,
                          on_poll=None):
        """边打边等协奏圈涨到 level 以上(0~1)。到上限也往下走, 不把轴卡死。

        跟 wait_con_for_intro 的区别: 那个是"等满才交棒"(门槛是 CON_ENOUGH=0.99,
        【那个值是"环还没闭合"的哨兵, 不是真满】—— 要真满就把 level 传 1.0), 这个是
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
            if on_poll is not None:
                on_poll()
            self.macro_wait(interval)
        self.macro_mark(f'{tag}({con:.2f},{"ok" if hit else "CAP"},A x{n},'
                        f'{time.time() - start:.2f}s)')
        if not hit:
            self.logger.info(f'{tag}: con only reached {con:.2f} (< {level:.2f}) in '
                             f'{cap:.1f}s — {" ".join(samples)}')
        self.summary.gate('concerto', actor=char.name, full=hit, value=con, clicks=n,
                          elapsed_s=round(time.time() - start, 3), early=False)
        return hit

    def try_f_break(self, tag):
        """处决提示亮着就按 F, 按完等 HUD 回来。返回按了没有。

        【为什么不能直接 task.f_break()】: 它的门是 `can_break or check_f_break()`, 而
        check_f_break 里【屏幕中央那一路找图有 1 秒频率限制】; 宏跑的时候 skip_combat_check=True,
        战斗判定线程也不刷新 can_break —— 两条腿一起瘸, 症状是"处决从来不放"。
        所以这里自己补中央那一路, 命中就把 can_break 置上, 再让 f_break() 走它的短路分支。
        【is_pick_f 那道门不能省】: F 同时是拾取/交互键。
        """
        if not self.F_BREAK:
            return False
        task = self.task
        for _ in range(2):
            task.next_frame()
            try:
                ready = self.f_prompt()
            except Exception as exc:
                self.summary.action('F', 'unknown', reason=type(exc).__name__)
                return False
            if not ready:
                self.summary.action('F', 'skipped', reason='no_execution_prompt')
                return False
        start = time.time()
        presses = 0
        while presses < self.F_BREAK_PRESSES:
            task.send_key('f', down_time=0.05)
            self.summary.action('F', 'sent', self.input_backend(), consumption='unknown', presses=presses + 1)
            presses += 1
            self.macro_wait(0.10)
            task.next_frame()
            try:
                if not self.f_prompt():
                    break
            except Exception:
                break
        task.can_break = False
        self.macro_wait(max(0.0, start + self.YU_BREAK_ANIM - time.time()))
        task.next_frame()
        if not task.in_team()[0]:
            # 演出还在(HUD 不在), 等它回来 —— 后面那几格都要读 HUD
            self.wait_hud_back(tag=f'{tag}处决anim', time_out=self.F_BREAK_ANIM)
        self.macro_mark(f'{tag}处决(F x{presses},{time.time() - start:.2f}s)')
        return True

    def f_prompt(self):
        """屏幕中间有处决提示(不是拾取/交互的 F)。"""
        task = self.task
        hit = task.find_one('f_break', box=task.box_of_screen(0.2, 0.2, 0.75, 0.8,
                                                               hcenter=True, vcenter=True),
                            target_height=720)
        return bool(hit) and not task.is_pick_f()

    def peek_con_full(self, holder):
        """读一次 holder 的协奏满没满(真满 1.0, 不是 0.99 那个哨兵值)。只读不点。

        先把 BaseChar 的缓存打掉、再刷一帧, 理由跟 run_macro 里协奏闸那段一样。
        """
        holder.current_con = 0
        self.task.next_frame()
        try:
            return float(holder.get_current_con()) >= self.CON_FULL_LEVEL
        except Exception:
            return False

    def yy_ex_read(self):
        """同 yy_ex_ready, 顺带返回读数 (结果, 环, 环外, "^^")。环外/"^^" 没算到的是 -1。"""
        try:
            box = self.task.get_box_by_name('box_resonance')
            frame = self.task.frame
            cx, cy, bh = box.x + box.width / 2, box.y + box.height / 2, box.height
            fh, fw = frame.shape[:2]
            ang = [i * 2 * math.pi / 48 for i in range(48)]

            def cover(k):
                n = 0
                for a in ang:
                    x = int(round(cx + k * bh * math.cos(a)))
                    y = int(round(cy + k * bh * math.sin(a)))
                    if not (0 <= x < fw and 0 <= y < fh):
                        continue
                    b, g, r = (int(v) for v in frame[y, x][:3])
                    # 【放宽过一次】: 实机 2560x1440 上那圈暗红环按 r-g>=30/r>=b/r>=60 只覆盖 0.56
                    # (录屏里 0.77), 放宽到下面这组后 0.94; 录屏 18 个样本 + 236 帧普通段仍零误判
                    if r - g >= 25 and r + 15 >= b and r >= 50:
                        n += 1
                return n / len(ang)

            ring = max(cover(k) for k in self.YY_EX_RING_K)
            if ring < self.YY_EX_RING_MIN:
                return False, ring, -1.0, -1.0
            out = max(cover(k) for k in self.YY_EX_OUT_K)
            if out <= self.YY_EX_OUT_MAX:
                return True, ring, out, -1.0
            # 背景整片染红: 看 "^^"(图案右下角那两道白色折角)
            x0, x1 = int(cx + 0.10 * bh), int(cx + 0.42 * bh)
            y0, y1 = int(cy + 0.12 * bh), int(cy + 0.48 * bh)
            patch = frame[y0:y1, x0:x1, :3]
            if patch.size == 0:
                return False, ring, out, -1.0
            chev = float((patch.min(axis=2) >= 190).mean())
            return (ring >= self.YY_EX_RING_MIN_FLOOD and chev >= self.YY_EX_CHEV_MIN), ring, out, chev
        except Exception as e:
            self.logger.info(f'yy_ex_ready probe failed ({e})')
            return None, -1.0, -1.0, -1.0

    def yy_ex_snapshot(self, kind):
        """把 E 图标(连外面那圈环)和流响条存成一张小 png, 排查用。开关 YY_EX_SNAPSHOT。"""
        if not self.YY_EX_SNAPSHOT:
            return
        try:
            frame = self.task.frame
            box = self.task.get_box_by_name('box_resonance')
            fh, fw = frame.shape[:2]
            cx, cy, h = int(box.x + box.width / 2), int(box.y + box.height / 2), int(box.height * 1.1)
            icon = frame[max(0, cy - h):cy + h, max(0, cx - h):cx + h, :3]
            bar = frame[int(fh * 0.875):int(fh * 0.93), int(fw * 0.41):int(fw * 0.58), :3]
            # 图标保持原尺寸(看得清那圈环), 流响条放大到同样高
            bar = cv2.resize(bar, (icon.shape[0] * bar.shape[1] // max(1, bar.shape[0]), icon.shape[0]))
            img = cv2.hconcat([icon, bar])
            folder = os.path.join('logs', 'yy_ex')
            os.makedirs(folder, exist_ok=True)
            name = f'{time.strftime("%H%M%S")}_{int(time.time() * 1000) % 1000:03d}_{kind}.png'
            ok, buf = cv2.imencode('.png', img)
            if ok:
                buf.tofile(os.path.join(folder, name))
                self.logger.info(f'yy_ex snapshot saved: {folder}/{name}')
        except Exception as e:
            self.logger.info(f'yy_ex snapshot failed ({e})')

    def yy_ex_after_check(self, tag):
        """按完 E 之后读一次图标并存图(排查用)。强化E 按出去了: 环灭、流响回满。只记录不补按。"""
        self.task.next_frame()
        ready, ring, out, chev = self.yy_ex_read()
        self.yy_ex_snapshot('after')
        if ready:
            self.macro_mark(f'{tag}按后环还亮')
            self.logger.warning(f'{tag}: 按完 E 0.2s 图标还是强化态(环{ring:.2f}/环外{out:.2f}) — '
                                f'这一下 E 多半没按出去, 剑式可能没切(后面苍/羽会错位)')
        else:
            self.macro_mark(f'{tag}按后环灭')

    def yy_form(self):
        """秧秧现在是哪个剑式: 读 E 图标中间的图案(见 YY_FORM_CHECK)。返回 (苍/羽/None, 分差)。"""
        try:
            if not self.read_hud()[0]:
                return None, 0.0
            tv = getattr(self, '_yy_glyph_vecs', None)
            if tv is None:
                tv = self._yy_glyph_vecs = decode_glyphs(YY_GLYPHS, 8)
            box = self.task.get_box_by_name('box_resonance')
            frame = self.task.frame
            cx, cy = int(box.x + box.width / 2), int(box.y + box.height / 2)
            h = int(box.height * 1.1)
            icon = frame[max(0, cy - h):cy + h, max(0, cx - h):cx + h, :3]
            g = cv2.cvtColor(cv2.resize(icon, (96, 96), interpolation=cv2.INTER_AREA),
                             cv2.COLOR_BGR2GRAY).astype(np.float32)
            yy, xx = np.mgrid[:96, :96]
            g = g * (((xx - 48) ** 2 + (yy - 44) ** 2) <= 25 ** 2)
            v = glyph_vec(cv2.resize(g[18:70, 22:74], (16, 16), interpolation=cv2.INTER_AREA))
            score = [float(v @ t) for t in tv]
            cang, yu = max(score[:4]), max(score[4:])
            margin = abs(cang - yu)
            if max(cang, yu) < self.YY_FORM_MIN_SCORE or margin < self.YY_FORM_MARGIN:
                return None, margin
            return ('苍' if cang > yu else '羽'), margin
        except Exception as e:
            self.logger.info(f'yy_form probe failed ({e})')
            return None, 0.0

    def fix_yy_form(self, tag, target, char):
        """按完秧秧的 E 之后核对剑式, 不是 target 就补一次 E(见 YY_FORM_CHECK)。只在读得准时动手。"""
        if not (self.SAFETY and self.YY_FORM_CHECK):
            return
        pressed = time.time()
        fixes = wrong = 0
        seen = None
        while True:
            self.macro_wait(0.03)
            self.task.next_frame()
            form, margin = self.yy_form()
            now = time.time()
            if form == target:
                self.summary.gate('sword_form', target=target, observed=form, fixes=fixes)
                if fixes:
                    self.macro_mark(f'{tag}剑式补成{target}')
                return
            if form is not None:
                seen = form
                if now - pressed >= self.YY_FORM_WRONG_AFTER:
                    wrong += 1
            if wrong >= 2:
                if fixes >= self.YY_FORM_FIX:
                    self.summary.gate('sword_form', target=target, observed=form, fixes=fixes)
                    self.macro_mark(f'{tag}剑式还是{form}(不再补)')
                    self.logger.warning(f'{tag}: 补了 E 剑式还是{form}(该是{target}) —— 不再按, '
                                        f'这一轮后面的苍/羽会错位')
                    return
                self.yy_ex_snapshot('form')
                self.macro_mark(f'{tag}剑式是{form}→补E')
                self.logger.warning(f'{tag}: 按完 E 剑式还是{form}(该是{target}, 分差{margin:.2f}) '
                                    f'—— 这一下 E 没生效, 补一次')
                char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
                char.record_resonance_use()
                fixes += 1
                wrong = 0
                pressed = time.time()
                continue
            if now - pressed >= self.YY_FORM_WINDOW:
                self.summary.gate('sword_form', target=target, observed=seen, fixes=fixes)
                if seen is None:
                    self.macro_mark(f'{tag}剑式读不到')
                return

    def already_form(self, target):
        """按秧秧的普通 E 之前: 连着两次(隔 >= 0.03s)都读到已经是 target 剑式才算。读不准就当不是。"""
        if not (self.SAFETY and self.YY_FORM_CHECK):
            return False
        first = None
        for _ in range(4):
            self.task.next_frame()
            form, _margin = self.yy_form()
            if form != target:
                return False
            if first is None:
                first = time.time()
            elif time.time() - first >= 0.03:
                return True
            self.macro_wait(0.02)
        return False

    def after_form_check(self, entry, hold, gap):
        """E 那一格收尾: 宏表的时间还没用完就等完; 核对剑式用超了, 超出的记给紧跟的长按去扣。"""
        left = (hold + gap) - (time.time() - entry)
        if left > 0:
            self.macro_wait(left)
        else:
            self.hold_credit = min(0.5, -left)

    def liuxiang_level(self):
        """秧秧流响条还剩多少(0~1)。读不到返回 None。

        条是一格格粉色竖条从左往右排, 没满的部分是灰点; 取【从最左边连着的粉色】能延伸到哪。
        流响空了整条换成蓝羽毛 -> 0。截图上量过 300 多张: 强化E 亮的时候 95/99 读 0,
        按完强化E 回满读 0.99~1.00, 进 'AX' 那一格读 0.11~0.29 跟肉眼一致。
        """
        try:
            frame = self.task.frame
            fh, fw = frame.shape[:2]
            x0, x1 = int(fw * self.LX_BAR_X[0]), int(fw * self.LX_BAR_X[1])
            y0, y1 = int(fh * self.LX_BAR_Y[0]), int(fh * self.LX_BAR_Y[1])
            hsv = cv2.cvtColor(frame[y0:y1, x0:x1, :3], cv2.COLOR_BGR2HSV)
            pink = ((hsv[..., 0] >= 140) & (hsv[..., 0] <= 168)
                    & (hsv[..., 1] >= 80) & (hsv[..., 2] >= 150))
            cols = [i for i, v in enumerate(pink.mean(axis=0)) if v >= 0.15]
            width = x1 - x0
            if not cols or cols[0] > width * 0.05:
                return 0.0
            gap = max(2, int(width * 0.03))   # 竖条之间的空隙
            right = cols[0]
            for c in cols[1:]:
                if c - right > gap:
                    break
                right = c
            return (right + 1) / width
        except Exception as e:
            self.logger.info(f'liuxiang_level probe failed ({e})')
            return None

    def drain_liuxiang(self, tag):
        """'AX' 那一格: 流响还剩超过 YY_DRAIN_ABOVE 才点普攻打, 打到这条线就停。

        剩得不多就一下不点, 直接去长按。先等技能栏换过来(YY_EX_SETTLE), 不然读到的是上一个人的条。
        读不到(HUD 被盖住)就当没事, 照表走。
        """
        start = time.time()
        if self.profile == 'yanlan_tune' and self.switch_key_at > 0:
            self.macro_wait(max(0.03, 0.18 - (start - self.switch_key_at)))
        else:
            self.macro_wait(max(0.0, self.YY_EX_SETTLE - (start - self.switch_arrived_at)))
        first = level = None
        clicks = high = 0
        reason = "low"
        next_click = first_click = 0.0
        while True:
            self.task.next_frame()
            level = self.liuxiang_level() if self.read_hud()[0] else None
            if level is None:
                reason = "unavailable"
                # HUD 一时被特效盖住: 给 0.1 秒再读, 还读不到就照表走
                if time.time() - start < self.YY_EX_SETTLE + 0.10:
                    self.macro_wait(0.02)
                    continue
                break
            if first is None:
                first = level
            if level <= self.YY_DRAIN_ABOVE:
                reason = "low"
                break
            if self.yy_ex_read()[0]:
                # E 图标已经是强化态 = 流响空了(条上残留的是特效/没刷新)
                reason = "enhanced_e_ready"
                break
            # 【连着两帧都高才动手】: 特效盖在条上时会整条读成满(录屏上见过 0.28 -> 1.00 -> 0.28),
            # 读错成高就是白打一串普攻、连带千咲那格慢下来; 读错成低最多是这一轮照老样子不打
            high += 1
            if high < 2:
                self.macro_wait(0.02)
                continue
            if high == 2:
                self.yy_ex_snapshot('first')
            now = time.time()
            if now - start >= self.YY_DRAIN_CAP:
                reason = 'cap'
                self.yy_ex_snapshot('cap')
                break
            if clicks and now - first_click >= self.YY_DRAIN_NO_PROGRESS and level > first - 0.02:
                reason = 'no_progress'
                self.macro_mark(f'{tag}打不动')
                self.logger.info(f'{tag}: 点了 {now - first_click:.2f}s 流响 {first:.2f} -> {level:.2f} '
                                 f'没降, 多半打不到怪 —— 不点了')
                break
            if now >= next_click:
                if not clicks:
                    first_click = now
                self.click()
                clicks += 1
                next_click = now + self.YY_EX_FILL_INTERVAL
            self.macro_wait(0.02)
        self.summary.gate('liuxiang', before=first, after=level, clicks=clicks, reason=reason,
                          elapsed_s=round(time.time() - start, 3))
        if first is None:
            self.macro_mark(f'{tag}读不到(不打)')
        elif not clicks:
            seen = f'{first:.2f}' if level is None or level == first else f'{first:.2f}/{level:.2f}'
            self.macro_mark(f'{tag}{seen}(不打)')
        else:
            got = '' if level is None else f'{level:.2f}'
            self.macro_mark(f'{tag}{first:.2f}->{got}(A x{clicks},{time.time() - start:.2f}s)')

    def wait_yy_ex(self, tag, fill=None, mark_ok=False, gate='yy_ex'):
        """等秧秧的强化E 可用(= 流响打空): 先只读(刚切进来技能栏还没换过来), 没亮再边点普攻边读。

        fill: 点普攻的上限(秒), 默认 YY_EX_FILL; 0 = 只读不点(读 YY_EX_READ_ONLY 秒)。
        返回 (是否继续按强化 E, 点了几下)。读图出错照走，全程无 HUD 到限返回 False。
        """
        fill = self.YY_EX_FILL if fill is None else fill
        window = fill if fill > 0 else self.YY_EX_READ_ONLY
        start = time.time()
        settle = max(0.0, self.YY_EX_SETTLE - (start - self.switch_arrived_at))
        streak = clicks = 0
        next_click = 0.0
        trace = []
        last_trace = 0.0
        snapped = False
        saw_hud = False
        while True:
            # 【先读再点】: 已经亮着的话一下都不点, 直接去按 E(原来先点一下再读, 白打一下普攻)
            try:
                hud = self.capture_fresh_frame() and self.read_hud()[0]
                ready, ring, out, chev = self.yy_ex_read() if hud else (False, -1.0, -1.0, -1.0)
            except (FinishedException, TaskDisabledException, TimeoutError):
                raise
            except Exception:
                ready = None
                hud = False
            saw_hud |= bool(hud)
            if ready is None:
                self.summary.gate(gate, status='unknown', reason='read_error', ready=None, clicks=clicks,
                                  elapsed_s=round(time.time() - start, 3))
                return True, clicks
            if len(trace) < 40 and time.time() - last_trace >= 0.09:
                last_trace = time.time()
                trace.append(f'{last_trace - start:.2f}:{ring:.2f}/{out:.2f}/{chev:.2f}'
                             f'{"" if hud else "x"}')
            streak = streak + 1 if ready else 0
            if streak >= self.YY_EX_CONFIRM:
                if clicks:
                    self.macro_mark(f'{tag}打空流响({time.time() - start:.2f}s,A x{clicks})')
                    self.logger.info(f'{tag}: 环/环外/^^ trace — {" ".join(trace)}')
                else:
                    self.macro_mark(f'{tag}读数{ring:.2f}/{out:.2f}/{chev:.2f}')
                if mark_ok and not clicks:
                    self.macro_mark(f'{tag}(已空)')
                self.yy_ex_snapshot('ok')
                self.summary.gate(gate, status='verified', ready=True, clicks=clicks,
                                  elapsed_s=round(time.time() - start, 3))
                return True, clicks
            now = time.time()
            elapsed = now - start
            if not ready and not snapped and hud and elapsed >= settle:
                snapped = True
                self.yy_ex_snapshot('first')
            if elapsed >= settle + window:
                break
            if fill > 0 and elapsed >= settle and not ready and now >= next_click:
                self.click()
                clicks += 1
                next_click = now + self.YY_EX_FILL_INTERVAL
            self.macro_wait(0.02)
        self.yy_ex_snapshot('cap')
        self.macro_mark(f'{tag}没亮(CAP,A x{clicks})')
        if fill > 0:
            self.logger.info(f'{tag}: {fill:.1f}s 点了 {clicks} 下普攻流响还没打空(多半没打中) — '
                             f'照往下走, 这一轮多半少 1 点苍翎; 环/环外/^^ trace — {" ".join(trace)}')
        else:
            self.logger.info(f'{tag}: 流响没打空, 这时点普攻打出来的是羽强化A(不扣流响还会吃掉第二个羽), '
                             f'不点; 环/环外/^^ trace — {" ".join(trace)}')
        self.summary.gate(gate, status='skipped' if saw_hud else 'unknown',
                          reason='unlit' if saw_hud else 'no_hud', ready=False if saw_hud else None,
                          clicks=clicks, elapsed_s=round(time.time() - start, 3))
        return False, clicks

    def send_e_once(self, tag, char=None):
        """发一次 E(按住 M_E_KEY_DOWN)。

        【秧秧的 E 绝对不能连发】: 剑式切换每按一次换一个形态, 连发两下等于换回去了。
        千咲那边也用它: 强化E 多按一下会真的放出解弦之眼, 吃掉 CD。
        """
        char = self if char is None else char
        char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
        char.record_resonance_use()
        self.macro_mark(tag)

    def chi_e_stable_lit(self, window):
        """只读不点: window 秒内千咲 E 图标能不能稳定亮够 CHI_E_LIT_HOLD。返回 (亮没亮, 最后读数)。"""
        start = time.time()
        lit_since = None
        w = -1.0
        while True:
            self.task.next_frame()
            w = self.e_icon_white() if self.read_hud()[0] else -1.0
            now = time.time()
            if not self.chi_e_lit(w):
                lit_since = None
            elif lit_since is None:
                lit_since = now
            if lit_since is not None and now - lit_since >= self.CHI_E_LIT_HOLD:
                return True, w
            if now - start >= window:
                return False, w
            self.macro_wait(0.02)

    def chi_e_glyph(self):
        """千咲 E 图标的图案: 'gear'(齿轨轮回, 强化E 还在) / 'e1'(解弦之眼, 亮或冷却) / None(读不准)。"""
        try:
            tv = getattr(self, '_chi_glyph_vecs', None)
            if tv is None:
                tv = self._chi_glyph_vecs = decode_glyphs(CHI_GLYPHS, 6)
            box = self.task.get_box_by_name('box_resonance')
            frame = self.task.frame
            cx, cy = int(box.x + box.width / 2), int(box.y + box.height / 2)
            h = int(box.height * 1.1)
            icon = frame[max(0, cy - h):cy + h, max(0, cx - h):cx + h, :3]
            g = cv2.cvtColor(cv2.resize(icon, (96, 96), interpolation=cv2.INTER_AREA),
                             cv2.COLOR_BGR2GRAY).astype(np.float32)
            yy, xx = np.mgrid[:96, :96]
            g = g * (((xx - 48) ** 2 + (yy - 44) ** 2) <= 25 ** 2)
            v = glyph_vec(cv2.resize(g[18:70, 22:74], (16, 16), interpolation=cv2.INTER_AREA))
            score = [float(v @ t) for t in tv]
            gear, e1 = max(score[:2]), max(score[2:])
            if max(gear, e1) < 0.6:
                return None
            if gear - e1 >= self.CHI_GLYPH_MARGIN:
                return 'gear'
            if e1 - gear >= self.CHI_GLYPH_MARGIN:
                return 'e1'
            return None
        except Exception as e:
            self.logger.info(f'chi_e_glyph probe failed ({e})')
            return None

    def chi_con_e2(self, char):
        """千咲等协奏的时候每 0.2s 看一眼 E 图标, 变回齿轨轮回就按一次(见 CHI_CON_E2)。"""
        now = time.time()
        if self._chi_e2_done or now < self._chi_e2_next:
            return
        self._chi_e2_next = now + 0.20
        self.task.next_frame()
        if not self.read_hud()[0] or self.chi_e_glyph() != 'gear':
            return
        self.macro_wait(0.03)
        self.task.next_frame()
        if self.chi_e_glyph() != 'gear':
            return
        self._chi_e2_done = True
        char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
        char.record_resonance_use()
        self.macro_mark(f'{char.name[:2]}等协奏时补强化E')
        self.logger.info(f'{char.name}: 等协奏时 E 图标变回齿轨轮回 —— 按一次进电锯, 靠锯环·终结打满协奏')

    def chi_saw_state(self):
        """千咲回场、电锯长按之前: 连着两次读到同一种 E 图案才算, 最多读 CHI_SAW_CHECK_CAP。"""
        start = time.time()
        prev = None
        while time.time() - start < self.CHI_SAW_CHECK_CAP:
            self.task.next_frame()
            g = self.chi_e_glyph() if self.read_hud()[0] else None
            if g is not None and g == prev:
                return g
            prev = g
            self.macro_wait(0.015)
        return None

    def chi_e_quick_lit(self, window):
        """大招 HUD 刚回来那几帧认强化E(理由和判据见 CHI_E_QUICK): 锚点读数在
        [阈值, CHI_E_QUICK_FIRST_MAX], 隔 >= 0.03s 的读数在 [锚点 - CHI_E_QUICK_DROP, CHI_E_QUICK_MAX]
        就算亮。只读不点。返回 (亮没亮, 最后读数)。
        """
        start = time.time()
        anchor = None        # (读数, 时刻)
        w = -1.0
        tuned = self.profile == 'yanlan_tune'
        while time.time() - start < window + (0.05 if tuned and anchor is not None else 0.0):
            self.task.next_frame()
            w = self.e_icon_white() if self.read_hud()[0] else -1.0
            now = time.time()
            elapsed = now - start
            held = anchor is not None and anchor[0] - self.CHI_E_QUICK_DROP <= w <= self.CHI_E_QUICK_MAX
            # 宽限期只复核原锚点，过了原窗口就不再认新锚点。
            if tuned and elapsed >= window and (not held or elapsed >= window + 0.05):
                break
            if held and now - anchor[1] >= 0.03:
                return True, w
            if not held:
                first = self.CHI_E_LIT_THRESHOLD <= w <= self.CHI_E_QUICK_FIRST_MAX
                anchor = (w, now) if first else None
            if tuned:
                limit = window + (0.05 if anchor is not None else 0.0)
                self.macro_wait(min(0.01, max(0.0, limit - elapsed)))
            else:
                self.macro_wait(0.01)
        return False, w

    def chi_e_lit(self, w):
        """千咲 E 图标的白像素占比算不算"强化E 亮了": 在 [阈值, 上限] 之间; 超过上限是闪白。"""
        return self.CHI_E_LIT_THRESHOLD <= w <= self.CHI_E_LIT_MAX

    def e_icon_white(self):
        """E 技能图标框里的白像素占比。读不到时返回 -1, 不让它把轴卡住。"""
        try:
            box = self.task.get_box_by_name(self.CHI_E_LIT_BOX)
            return self.task.calculate_color_percentage(self.CHI_E_LIT_COLOR, box)
        except Exception as e:
            self.logger.info(f'e icon probe failed ({e})')
            return -1.0

    def fill_liberation(self, char, tag, cap=None):
        """大招图标不亮(能量没满)就接着点普攻攒, 亮了立刻停手。返回攒够没有。

        【大招是能量门控不是 CD 门控】—— 判据是 liberation_available()(读图标),
        不是 has_cd('liberation')(那读的是 CD 数字, 大招没有数字)。
        上限到了照放不误: fire_r 连发两轮都不出手最多是这一轮少一个大招, 不该把宏卡死。
        """
        cap = self.LIB_FILL if cap is None else cap
        if cap <= 0:
            return True
        start = time.time()
        n = 0
        next_click = 0.0
        while time.time() - start < cap:
            # 【先点再读】, 理由见 wait_forte3 里那段
            now = time.time()
            if now >= next_click:
                self.click()
                n += 1
                next_click = now + self.LIB_FILL_INTERVAL
            self.task.next_frame()
            try:
                if self.read_hud()[0] and char.liberation_available():
                    if n:
                        self.macro_mark(f'{tag}({time.time() - start:.2f}s,A x{n})')
                    return True
            except Exception:
                pass
            self.macro_wait(0.02)
        self.macro_mark(f'{tag}(CAP,A x{n})')
        self.logger.info(f'{tag}: 大招能量 {cap:.1f}s 没攒满(点了 {n} 下 A) — 照按')
        return False

    def confirm_saw_mode(self, char, tag):
        """发完强化E 回头确认进没进电锯: 齿轨轮回放出去 -> 强化态被消耗 -> E 图标暗下去。

        还亮着 = 那一下被收招/硬直吞了, 补按(见 CHI_E_CONFIRM 上面那段: 千咲补按是安全的)。
        【判据不是百分百可靠】: 进电锯之后 E 换成解弦之眼, 它不在 CD 上的话图标照样亮 ——
        所以补按次数卡死在 CHI_E_RETRIES, 别指望靠它按到"确认成功"。
        """
        if not self.CHI_E_CONFIRM:
            return True
        for attempt in range(self.CHI_E_RETRIES + 1):
            self.macro_wait(self.CHI_E_CONFIRM_WAIT)
            self.task.next_frame()
            w = self.e_icon_white()
            if 0 <= w < self.CHI_E_LIT_THRESHOLD:
                self.macro_mark(f'{tag}进电锯(白{w:.3f})')
                return True
            if attempt < self.CHI_E_RETRIES:
                self.logger.info(f'{tag}: 发完 E 图标还亮着(白{w:.3f}) — 多半被收招吞了, 补按')
                self.send_e_once(f'{tag}强化E补', char)
        self.macro_mark(f'{tag}电锯没确认')
        self.logger.warning(f'{tag}: 强化E 发完图标一直亮 — 可能没进电锯(后面那串长按会'
                            f'退化成普通普攻), 也可能只是解弦之眼不在CD照样亮')
        return False

    def fill_saw_resonance(self, char, tag, cap=None):
        """千咲: E 图标不亮(= 锯环残响没满)就接着点普攻攒, 亮了立刻停手。

        常态攻击命中会回残响, 所以【干等没用, 必须动手】。上限 CHI_FILL_SAW 到了照往下走:
        这一轮少一次电锯, 好过把整条宏卡在这一格。
        """
        cap = self.CHI_FILL_SAW if cap is None else cap
        if cap <= 0:
            return True
        start = time.time()
        n = 0
        lit_since = None
        next_click = 0.0
        trace = []
        next_trace = 0.0
        while time.time() - start < cap:
            # 【先点再读】, 理由见 wait_forte3 里那段
            now0 = time.time()
            if now0 >= next_click:
                self.click()
                n += 1
                next_click = now0 + self.CHI_FILL_INTERVAL
            self.task.next_frame()
            w = -1.0
            if self.read_hud()[0]:
                w = self.e_icon_white()
                # 稳定亮够 CHI_E_LIT_HOLD 才算(闪白见 CHI_E_LIT_MAX)
                if not self.chi_e_lit(w):
                    lit_since = None
                elif lit_since is None:
                    lit_since = time.time()
                if lit_since is not None and time.time() - lit_since >= self.CHI_E_LIT_HOLD:
                    if n:
                        self.macro_mark(f'{tag}攒残响({time.time() - start:.2f}s,A x{n})')
                    return True
            now = time.time()
            # 【只读不改流程】: 实机出现"肉眼看着亮了但没开"时, 靠这条 trace 判断
            # 到底是没亮、还是读数没过 CHI_E_LIT_THRESHOLD
            if self.CHI_FILL_TRACE and now - start >= next_trace and len(trace) < 30:
                next_trace = (now - start) + 0.25
                trace.append(f'{now - start:.2f}:{w:.3f}')
            self.macro_wait(0.02)
        self.macro_mark(f'{tag}攒残响(CAP,A x{n})')
        self.logger.info(f'{tag}: 锯环残响 {cap:.1f}s 没攒满(点了 {n} 下 A) — '
                         f'后面 A~ 那一格还会补一发 E; 白像素 trace: {" ".join(trace)}')
        return False

    def cast_enhanced_e(self, char, tag, cap=None):
        """等 E 图标亮(= 回路能量满、强化态就绪)再按。返回读到亮没有。

        【到点没亮也照按一次】: 按了不亏 —— 落在普通E 上也是在攒回路, 而"不按"是白白
        放掉一次机会。没亮时把 trace 打进日志, 实机调阈值就靠它。
        """
        cap = self.CHI_E_LIT_MAX_WAIT if cap is None else cap
        start = time.time()
        streak = 0
        lit = False
        trace = []
        while time.time() - start < cap:
            if self.capture_fresh_frame() and self.read_hud()[0]:
                w = self.e_icon_white()
                if len(trace) < 24:
                    trace.append(f'{time.time() - start:.2f}:{w:.3f}')
                streak = streak + 1 if self.chi_e_lit(w) else 0
                if streak >= self.CHI_E_LIT_CONFIRM:
                    lit = True
                    break
            elif self.profile == 'yanlan_tune':
                streak = 0
            self.macro_wait(self.CHI_E_LIT_POLL)
        if not lit:
            # 等不到亮也照按一次: 落在普通E 上也是在攒残响, 不按是白丢一次机会
            char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
            char.record_resonance_use()
            self.macro_mark(f'{tag}强化E(没亮,{time.time() - start:.2f}s)')
            self.logger.info(f'{tag}: E 图标没读到亮(残响没满?), 照按一次 — '
                             f'trace {" ".join(trace)}')
            return False
        if not self.CHI_E_CONFIRM:
            char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
            char.record_resonance_use()
            self.macro_mark(f'{tag}强化E(不确认)')
            return True
        # 【连发到图标暗为止】, 不是"按一次然后回头确认"。
        # 齿轨轮回放出去 -> 强化态被消耗 -> 图标暗; 还亮着就是那一下被收招/硬直吞了,
        # 而演出期间的按键是被丢弃的、不排队 —— 单发必丢, 只有连发盖得住
        char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
        char.record_resonance_use()
        if self.CHI_E_FIRE_WINDOW <= 0:
            # 单发。【不回头确认也不重按】—— 重按是"改状态"那一类, 见类文档"保底的边界"
            self.macro_mark(f'{tag}强化E(亮,{time.time() - start:.2f}s)')
            return True
        fire_start = time.time()
        n = 1
        while time.time() - fire_start < self.CHI_E_FIRE_WINDOW:
            char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
            char.record_resonance_use()
            n += 1
            self.macro_wait(self.CHI_E_FIRE_INTERVAL)
            self.task.next_frame()
            w = self.e_icon_white()
            if 0 <= w < self.CHI_E_LIT_THRESHOLD:
                self.macro_mark(f'{tag}进电锯(x{n},{time.time() - start:.2f}s)')
                return True
        self.macro_mark(f'{tag}强化E没确认(x{n})')
        self.logger.warning(f'{tag}: 强化E 连发 {n} 次图标一直亮着 — 没进电锯模式, '
                            f'后面那串长按会退化成普通普攻')
        return False

    def sui_e1_lit(self):
        """穗穗的强化E(醒春潮)就绪没有 —— 读的是 E 图标那张强化态模板。"""
        return bool(self.task.find_one(Labels.suisui_e1, threshold=self.SUI_E1_THRESHOLD))

    def fill_sui_e1(self, char, tag):
        """强化E 图标不亮(= 回路没满)就接着点普攻攒, 亮了立刻停手。返回亮了没有。"""
        if self.SUI_E1_FILL <= 0:
            self.task.next_frame()
            return self.sui_e1_lit()
        start = time.time()
        n = 0
        next_click = 0.0
        while time.time() - start < self.SUI_E1_FILL:
            self.task.next_frame()
            if self.sui_e1_lit():
                if n:
                    self.macro_mark(f'{tag}攒回路({time.time() - start:.2f}s,A x{n})')
                return True
            now = time.time()
            if now >= next_click:
                self.click()
                n += 1
                next_click = now + self.SUI_E1_FILL_INTERVAL
            self.macro_wait(0.02)
        self.macro_mark(f'{tag}攒回路(CAP,A x{n})')
        self.logger.warning(f'{tag}: 回路 {self.SUI_E1_FILL:.1f}s 没攒满(点了 {n} 下 A) — '
                            f'强化E 这一轮开不出来')
        return False

    def cast_sui_e1(self, char, tag):
        """按到 suisui_e1 这张图消失 —— 消失才等于强化E(醒春潮)真的放出去了。

        【为什么要连按】: 这一格紧跟在切人后面, 入场动画会把单发吞掉(跟 fire_r 一个道理)。
        【连按在这里是安全的】: 图标一消失就停手, 多按的那几下落不到第二次 E 上。
        """
        start = time.time()
        n = 0
        while time.time() - start < self.SUI_E1_CAST_CAP:
            char.send_resonance_key(down_time=self.M_E_KEY_DOWN)
            n += 1
            self.macro_wait(self.SUI_E1_KEY_INTERVAL)
            self.task.next_frame()
            if not self.sui_e1_lit():
                self.macro_mark(f'{tag}强化E出手(x{n},{time.time() - start:.2f}s)')
                return True
        self.macro_mark(f'{tag}强化E没出手(x{n},CAP)')
        self.logger.warning(f'{tag}: 按了 {n} 下 suisui_e1 还亮着 — 这几下多半被吞了'
                            f'(入场动画/硬直?), 这一轮穗穗进不了濯雨时')
        return False

    def forte3_full(self):
        """穗穗的三段回路(芳菲信 600)满没满。

        【这几帧连着读完, 中间不做别的】—— 靠外层循环去凑命中次数会白白多等一轮。
        HUD 被演出盖住时读不到, 返回 False 落在"还没满"这一侧, 方向是安全的
        (顶多多点几下普攻, 不会误判成满就去放大招)。
        """
        for i in range(self.FORTE3_CONFIRM):
            if not self.task.find_one(Labels.suisui_forte3, threshold=self.FORTE3_THRESHOLD):
                return False
            if i + 1 < self.FORTE3_CONFIRM and not self.capture_fresh_frame():
                return False
        return True

    def wait_forte3(self, tag):
        """穗穗大招前的保底: 三段回路没满就接着点普攻, 满了立刻停手。返回满了没有。

        上限 FORTE3_WAIT 到了【照放不误】: 少一档伤害, 好过把整轮宏卡死在这一格。
        """
        if not self.FORTE3_GATE:
            return True
        start = time.time()
        n = 0
        next_click = 0.0
        while time.time() - start < self.FORTE3_WAIT:
            # 【先点再读】(2026-09-22 用户: "穗穗最后回路没满要补的时候, 经常卡顿一下才A")。
            # forte3_full() 要连读 FORTE3_CONFIRM 帧, 一帧 next_frame 就几十毫秒 ——
            # 把读屏放在点击前面, 进这一格的第一下 A 就被硬生生压后, 手感上就是"卡一下"。
            # 判据晚一轮(0.02s)成立没有任何代价, 第一下 A 晚 60ms 是看得出来的
            now = time.time()
            if now >= next_click:
                self.click()
                n += 1
                next_click = now + self.A_INTERVAL
            if self.forte3_full():
                waited = time.time() - start
                self.summary.gate('suisui_forte3', full=True, elapsed_s=round(waited, 3))
                self.macro_mark(f'{tag}满({waited:.2f}s,A x{n})')
                if n <= 1 and waited < self.FORTE3_SUSPECT:
                    # 【一下没点就"满"了, 十有八九是误判】。穗穗有两个形态两条【不同】的
                    # 资源条: 浣尘时显示【水云息】, 濯雨时才是【芳菲信】; 而 suisui_forte3
                    # 匹配的是芳菲信满档那张图 —— 她要是没进濯雨时(E 被吞, 醒春潮没放出来),
                    # 读的就是水云息那条条, 会误命中。
                    # 实机对照: 启动轮 满(1.44s,A x11) / (1.88s,A x14), 循环轮 满(0.03s,A x0)
                    self.logger.info(
                        f'{tag}: {waited:.2f}s 一下没点就读到"回路满"(循环轮常见: 前面上场已经攒满); '
                        f'要是这一轮秧秧没吃到烟岚, 再怀疑穗穗没进濯雨时、读到的是水云息那条')
                return True
            self.macro_wait(0.02)
        elapsed = round(time.time() - start, 3)
        evidence = {}
        if not any(event.get('cap_observation') for round_data in self.summary.rounds
                   for event in round_data['gates']):
            evidence['cap_observation'] = self.observe_forte3_cap()
        self.summary.gate('suisui_forte3', full=False, reason='cap', elapsed_s=elapsed, clicks=n, **evidence)
        self.macro_mark(f'{tag}没满(CAP,A x{n})')
        self.logger.warning(f'{tag}: 三段回路 {self.FORTE3_WAIT:.1f}s 没攒满(点了 {n} 下 A), '
                            f'照放 —— 表里给穗穗的 A 不够, 或者那几下被打断了')
        return False

    def observe_forte3_cap(self):
        observation = {'frame_ts': self.frame_stamp(), 'hud_count': None, 'observed_actor': None,
                       'suisui_e1': self.cap_template_state(Labels.suisui_e1, self.SUI_E1_THRESHOLD),
                       'forte3': self.cap_template_state(Labels.suisui_forte3, self.FORTE3_THRESHOLD)}
        try:
            hud = self.read_hud()
            actor = self.hud_actor(hud, trusted=True)
            observation.update(hud_count=hud[2], observed_actor=actor.name if actor else None)
        except Exception:
            observation['reason'] = 'read_error'
            return observation
        if actor is None or actor.name != 'Suisui':
            observation['reason'] = 'no_hud' if not hud[0] else 'slot_unconfirmed'
        return observation

    def cap_template_state(self, label, threshold):
        try:
            box = self.task.find_one(label, threshold=threshold)
            score = getattr(box, 'confidence', None)
            return dict(matched=bool(box), threshold=threshold, confidence=float(score) if score is not None else None)
        except Exception:
            return dict(matched=None, threshold=threshold, confidence=None, reason='read_error')

    def echo_cd_now(self, char):
        try:
            if self.capture_fresh_frame() and self.hud_actor(self.read_hud(), trusted=True) is char:
                has_cd = getattr(self.task, 'has_cd', None)
                return bool(has_cd('echo', char.index)) if has_cd is not None else not char.echo_available()
        except (FinishedException, TaskDisabledException, TimeoutError):
            raise
        except Exception as exc:
            self.logger.info(f'echo CD unavailable ({exc})')
        return None

    def check_echo_used(self, char):
        cd = self.echo_cd_now(char)
        action = self.summary.data['actions']['Q']
        confirmed = action.get('before_q_cd') is False and (action.get('before_r_cd') is True or cd is True)
        self.summary.action('Q', 'verified' if confirmed else action['status'], after_r_cd=cd)
        if cd is False and not confirmed and action['status'] != 'verified':
            self.macro_mark('Q没进CD')
