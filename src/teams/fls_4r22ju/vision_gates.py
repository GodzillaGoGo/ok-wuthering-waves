"""居合、地空 E、处决和转火判据。"""

import time

import cv2
import numpy as np

from .macro_kit import si_mouse
from .templates_data import EAIR_MASK, EAIR_TPL_A, EAIR_TPL_G, IAI_DISK, IAI_TPL


class VisionGates:
    def break_prompt(self):
        """怪身上有处决提示(排除拾取 F)。读当前帧。不看顶部的谐度满: 那个比提示早好几秒。"""
        task = self.task
        try:
            hit = task.find_one('f_break', box=task.box_of_screen(*self.BREAK_BOX),
                                target_height=720, threshold=self.BREAK_CENTER_MIN)
            return bool(hit) and not task.is_pick_f()
        except Exception as e:
            self.logger.info(f'处决提示读失败 {e}')
            return False

    # ==================== 切人 ====================
    # ==================== 居合徽记 ====================

    def iai_reset(self):
        self.iai_on = False
        self.iai_c = -1                # 认定的徽记颗数(-1 = 还没读到过)
        self.iai_blue = False
        self.iai_last_raw = -1
        self.iai_hits = 0
        self.iai_watch = None
        self.iai_k = 0                 # 本段按了几次居合
        self.iai_log = []
        self.iai_kus = []
        self.kus_lit = False           # 枯霜就绪图标(淬寒 3 层)认定亮着
        self.kus_raw = None
        self.kus_hits = 0
        self.kus_reads = 0             # 有效读数次数(绯雪在场才读)
        self.kus_lit_by = 0            # 亮起时最近按的是第几次居合
        self.brk_seen_at = -99.0       # 主段里顺手看到处决提示的最近时刻
        self.brk_peek_at = 0.0
        self.cape_lit = False          # 闪避键是不是披风(最近一次读数)
        self.cape_at = 0.0
        self.air_state = None          # 认定的 'A' 空中 / 'G' 地面 / None 还没认出来
        self.air_raw = None
        self.air_hits = 0
        self.air_at = 0.0              # 最近一次读出空中/地面的时刻
        self.air_since = 0.0           # 认定空中的时刻
        self.air_up_at = 0.0           # 读数认定变成空中的时刻(按跳/E 不算)
        self.jump_at = 0.0             # 主段最近一次按跳
        self.land_at = 0.0             # 读数认定落地的时刻
        self.j_skip = False
        self.dodge_at = 0.0            # 表上最近一下闪避按下的时刻
        self.lmb_at = 0.0              # 表上最近一下左键按下的时刻

    def iai_read(self):
        """读两颗徽记。返回 (颗数, 最右边那颗蓝不蓝, 两颗的分数); 读不了返回 None。"""
        frame = self.task.frame
        if frame is None:
            return None
        h, w = frame.shape[:2]
        if h <= 0 or w <= 0:
            return None
        scale = h / 2160.0
        pad = self.IAI_R + self.IAI_S
        interp = cv2.INTER_AREA if scale > 0.67 else cv2.INTER_LINEAR
        scores = []
        blues = []
        for cx, cy in self.IAI_SLOTS:
            x1 = int(w / 2 + (cx - pad - 1920) * scale)
            y1 = int((cy - pad) * scale)
            x2 = int(w / 2 + (cx + pad - 1920) * scale)
            y2 = int((cy + pad) * scale)
            if x1 < 0 or y1 < 0 or x2 > w or y2 > h or x2 - x1 < 8:
                return None
            roi = np.ascontiguousarray(frame[y1:y2, x1:x2, :3])
            roi = cv2.resize(roi, (60, 60), interpolation=interp)
            res = cv2.matchTemplate(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY), IAI_TPL, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(res)
            disk = roi[loc[1] + 2:loc[1] + 42, loc[0] + 2:loc[0] + 42]
            sat = cv2.cvtColor(disk, cv2.COLOR_BGR2HSV)[..., 1][IAI_DISK]
            scores.append(float(mx))
            blues.append(float((sat > 120).mean()))
        present = [s >= self.IAI_PRESENT for s in scores]
        count = int(sum(present))
        right = 1 if present[1] else 0
        blue = bool(count) and blues[right] >= self.IAI_BLUE
        return count, blue, scores

    def iai_mark_box(self):
        """跑轴记录用的框(两颗徽记一起), 跟着分辨率缓存。"""
        frame = self.task.frame
        size = None if frame is None else frame.shape[:2]
        if self.iai_box is None or size != self.iai_box_size:
            pad = self.IAI_R + self.IAI_S
            (lx, ly), (rx, ry) = self.IAI_SLOTS
            try:
                self.iai_box = self.task.box_of_screen_scaled(3840, 2160, lx - pad, min(ly, ry) - pad,
                                                              rx + pad, max(ly, ry) + pad, hcenter=True)
            except Exception:
                self.iai_box = None
            self.iai_box_size = size
        return self.iai_box

    def air_read(self):
        """E 图标是空中样式还是地面样式。返回 'A' / 'G'; 判不出来或读不了返回 None。"""
        frame = self.task.frame
        if frame is None:
            return None
        h, w = frame.shape[:2]
        if h <= 0 or w <= 0:
            return None
        s = h / 2160.0
        (cx, cy), half = self.EAIR_CENTER, self.EAIR_HALF
        x1 = int(w / 2 + (cx - half - 1920) * s)
        x2 = int(w / 2 + (cx + half - 1920) * s)
        y1 = int((cy - half) * s)
        y2 = int((cy + half) * s)
        if x1 < 0 or y1 < 0 or x2 > w or y2 > h or x2 - x1 < 8:
            return None
        roi = cv2.cvtColor(np.ascontiguousarray(frame[y1:y2, x1:x2, :3]), cv2.COLOR_BGR2GRAY)
        roi = cv2.resize(roi, (56, 56), interpolation=cv2.INTER_AREA)
        sc = []
        for tpl in (EAIR_TPL_G, EAIR_TPL_A):
            res = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED, mask=EAIR_MASK)
            sc.append(float(np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0).max()))
        g, a = sc
        if a >= self.EAIR_MIN and a - g >= self.EAIR_MARGIN:
            return 'A'
        if g >= self.EAIR_MIN and g - a >= self.EAIR_MARGIN:
            return 'G'
        return None

    def eair_box(self):
        """跑轴记录用的框(E 图标)。"""
        (cx, cy), half = self.EAIR_CENTER, self.EAIR_HALF
        try:
            return self.task.box_of_screen_scaled(3840, 2160, cx - half, cy - half, cx + half, cy + half, hcenter=True)
        except Exception:
            return None

    def in_air(self):
        return self.air_state == 'A' and time.time() - self.air_at <= self.EAIR_FRESH

    def tpl_score(self, name):
        """框架模板在当前帧的分数(框是模板自带的)。读不了返回 None。"""
        try:
            hit = self.task.find_one(name, threshold=0.3)
        except Exception:
            return None
        return float(hit.confidence) if hit else 0.0

    def iai_update(self, on_field, now):
        """绯雪在场的每一帧: 读闪避键披风 + 枯霜就绪图标(判据) + 两颗徽记(日志)。"""
        if not on_field:
            return
        cape = self.tpl_score(self.CAPE_TPL)
        if cape is not None:
            self.cape_lit = cape >= self.CAPE_LIT
            self.cape_at = now
        score = self.tpl_score(self.KUS_TPL)
        if score is not None:
            lit = score >= self.KUS_LIT
            self.kus_reads += 1
            if lit == self.kus_raw:
                self.kus_hits += 1
            else:
                self.kus_raw = lit
                self.kus_hits = 1
            if self.kus_hits >= self.KUS_CONFIRM and lit != self.kus_lit:
                self.kus_lit = lit
                if lit:
                    self.kus_lit_by = self.iai_k
                    since = now - self.iai_watch['t'] if self.iai_watch else -1
                    note = f'枯霜亮(居{self.iai_k}后{since:.2f},{score:.2f})'
                else:
                    note = '枯霜灭'
                self.macro_marks.append(f'{note}@{now - self.macro_t0:.2f}')
                self.axis_mark('枯霜就绪', round(score, 2))
        air = self.air_read()
        if air is not None:
            if air == self.air_raw:
                self.air_hits += 1
            else:
                self.air_raw = air
                self.air_hits = 1
            self.air_at = now
            if self.air_hits >= self.EAIR_CONFIRM and air != self.air_state:
                self.air_state = air
                if air == 'A':
                    self.air_since = now
                    self.air_up_at = now
                else:
                    self.land_at = now
                self.axis_mark('空中' if air == 'A' else '地面', 1, self.eair_box())
                self.record_gate('eair', state=air, at_s=round(now - self.macro_t0, 3))
        rd = self.iai_read()
        if rd is None:
            return
        c, blue, _ = rd
        if c == self.iai_last_raw:
            self.iai_hits += 1
        else:
            self.iai_last_raw = c
            self.iai_hits = 1
        if self.iai_hits >= self.IAI_CONFIRM:
            self.iai_blue = blue
            if c != self.iai_c:
                self.iai_c = c
                self.axis_mark('居合徽记', c, self.iai_mark_box())
        w = self.iai_watch
        if w is not None and not w.get('done') and now - w['t'] >= self.IAI_WATCH:
            self.iai_note(w)

    def iai_begin(self, tag):
        w = self.iai_watch
        if w is not None and not w.get('done'):
            self.iai_note(w)
        self.iai_k += 1
        self.iai_watch = {'k': self.iai_k, 't': time.time(), 'pre': self.iai_c, 'blue': self.iai_blue, 'tag': tag}
        self.axis_mark('居合', self.iai_k, self.iai_mark_box())

    def iai_da_gate(self, tag):
        """表上 'iaiw' 那刀居合: 离进架势的闪避不到 IAI_DA_MIN 就等够再按。返回等了多久(整段顺延)。"""
        wait = self.dodge_at + self.IAI_DA_MIN - time.time()
        if wait <= 0.0:
            return 0.0
        self.idle_until(time.time() + wait)
        self.macro_mark(f'{tag}居合等架势+{wait:.2f}')
        self.axis_mark('居合等架势', round(wait, 2))
        return wait

    def iai_note(self, w):
        """记一笔: 第几次居合, 按下前后徽记几颗(蓝/淡)。不判出没出。"""
        w['done'] = True
        note = f'居{w["k"]}徽{w["pre"]}{"" if w["blue"] else "淡"}->{self.iai_c}'
        self.iai_log.append(note)
        self.macro_marks.append(f'{note}@{w["t"] - self.macro_t0:.2f}')
        if self.summary is not None:
            self.summary.iai(w, self.iai_c, self.iai_blue, time.time())

    def dodge_gate(self, tag):
        """进架势的那下闪避: 闪避键是披风才进得了架势。到点时最近的读数亮着就照表按(不多等);
        不亮就边读边等, 过 DGATE_A_AFTER 还不亮补一下普攻(落华下落里被吞就隔 DGATE_A_EVERY 再补), 亮了再按,
        最多 DGATE_CAP。没徽记(寒意不到 100)披风亮不了, 不等。人在空中先等落地(ground_gate)。返回等了多久(整段顺延)。"""
        landed = self.ground_gate(tag)
        now = time.time()
        if self.cape_lit and now - self.cape_at <= self.DGATE_FRESH:
            return landed
        if self.iai_c == 0:
            self.macro_mark(f'{tag}闪避门:没徽记')
            return landed
        start = now
        lit = False
        taps = 0
        next_tap = start + self.DGATE_A_AFTER
        while time.time() - start < self.DGATE_CAP:
            self.poll()
            if self.cape_lit and self.cape_at >= start:
                lit = True
                break
            # 左键被表按着(居合/枯霜按住中)时不补, 免得松掉
            if self.DGATE_A and time.time() >= next_tap and 'LMB' not in self.held:
                self.tap_now('LMB', self.DGATE_A_HOLD)
                taps += 1
                next_tap = time.time() + self.DGATE_A_EVERY
        waited = time.time() - start
        self.macro_mark(f'{tag}闪避门:{"亮" if lit else "没亮"}{f",补A{taps}" if taps else ""}+{waited:.2f}')
        self.axis_mark('闪避门', round(waited, 2))
        self.record_gate('cape', segment=tag, ready=lit, extra_attacks=taps, wait_s=waited)
        return landed + waited

    def ground_gate(self, tag):
        """人在空中(E 图标是落华样式)就等落地再闪, 最多 GROUND_CAP; 在地上或读不出来不等。返回等了多久。
        落地只要一帧地面读数就放行(不等连 2 帧): 00:39 第 2 刀后那下闪避(32.87)就贴着落地(32.9)按的。"""
        if not (self.GROUND_GATE and self.in_air()):
            return 0.0
        start = time.time()
        # 在空中已经超过正常跳跃的时长 = 站在怪身上(没冻住的宝箱), 等不到落地
        until = min(start + self.GROUND_CAP, self.air_since + self.AIR_LAND_MAX)
        if until <= start:
            self.macro_mark(f'{tag}等落地:空中{start - self.air_since:.2f}s不等')
            return 0.0
        landed = False
        while time.time() < until:
            self.poll()
            if self.air_raw == 'G' and self.air_at >= start:
                landed = True
                break
        waited = time.time() - start
        self.macro_mark(f'{tag}等落地:{"落了" if landed else "没落"}+{waited:.2f}')
        self.axis_mark('等落地', round(waited, 2))
        self.record_gate('ground', segment=tag, landed=landed, wait_s=waited)
        return waited

    def land_catchup(self, early, due, tag):
        """表上 'Dl': 前面顺延了, 从手打那一刻(early)起边读边等, 跳起来后读到过空中、现在认定落地、闪避键是披风 -> 马上按,
        顺延追回来; 到 due 还没齐就照原样走(后面的 dgate 等落地/披风)。返回新的 shift。"""
        self.idle_until(early)
        while True:
            now = time.time()
            if now >= due:
                return due - early
            if (self.air_up_at > self.jump_at > 0.0 and self.air_state == 'G' and now - self.air_at <= self.EAIR_FRESH
                    and self.cape_lit and now - self.cape_at <= self.DGATE_FRESH):
                back = due - now
                self.macro_mark(f'{tag}落地追回{back:.2f}')
                self.axis_mark('落地追回', round(back, 2))
                return now - early
            self.poll()

    def land_hit_wait(self, early, due, tag):
        """表上 'Dh': 跳起来、按着左键落地之后那下进架势的闪避, 等落地那一下打出来(给寒意)再按。
        按点 = 认定落地 + DL_HIT_GAP, 不早于手打那一刻(early): 比 due 早 = 前面的顺延追回来, 比 due 晚(落地晚了)也等。
        这一跳没按(跳被跳过)、到点还没读到空中, 或读到空中后到 due + DL_HIT_WAIT 还没认定落地, 就照表走。
        等到按点才返回(后面的 dgate 在按点看披风)。返回新的 shift。"""
        jump = self.jump_at
        if not (jump > 0.0 and jump >= early - self.DL_HIT_JUMP):
            return due - early
        while True:
            now = time.time()
            up = self.air_up_at > jump
            if up and self.land_at > self.air_up_at:
                at = max(self.land_at + self.DL_HIT_GAP, early)
                d = at - due
                self.macro_mark(f'{tag}落地后闪({"追回" if d < 0 else "多等"}{abs(d):.2f})')
                self.axis_mark('落地后闪', round(d, 2))
                self.idle_until(at)
                return max(at, time.time()) - early
            if now >= (due + self.DL_HIT_WAIT if up else due):
                self.macro_mark(f'{tag}落地后闪:{"没认到落地" if up else "没读到空中"}')
                return now - early
            self.poll()

    def jump_floor(self, early, due, gap, tag):
        """表上 'Jc3'(居 1 后那下跳): 按点 = max(手打那一刻, 进架势那下闪避 + gap), 比表晚就往后推(还没出手就跳会把居合顶掉),
        比表早就追回。返回新的顺延。"""
        at = max(early, self.dodge_at + gap)
        if at > due + 0.005:
            self.macro_mark(f'{tag}跳等出手+{at - due:.2f}')
            self.axis_mark('跳等出手', round(at - due, 2))
        elif at < due - 0.005:
            self.macro_mark(f'{tag}跳追回{due - at:.2f}')
            self.axis_mark('跳追回', round(due - at, 2))
        return at - early

    def jump_catchup(self, early, due, gap, tag):
        """表上 'Jc'(居合后那下跳): 前面顺延了就往前追, 按点 = max(手打那一刻, 进架势那下闪避 + gap)。返回新的顺延。"""
        at = max(early, self.dodge_at + gap)
        if at >= due:
            return due - early
        self.macro_mark(f'{tag}跳追回{due - at:.2f}')
        self.axis_mark('跳追回', round(due - at, 2))
        return at - early

    def kus_gate(self, tag):
        """枯霜之前淬寒要满 3 层(枯霜就绪图标亮)。到点亮着就按; 不亮再等 KUS_GRACE;
        还不亮、而且这段读得到(明确没满)、还有徽记, 才补 闪避->居合。返回花掉的时间(整段顺延)。"""
        start = time.time()
        reads0 = self.kus_reads
        while not self.kus_lit and time.time() - start < self.KUS_GRACE:
            self.poll()
        rescued = 0
        while (not self.kus_lit and self.KUS_RESCUE and rescued < self.KUS_RESCUE_MAX
               and self.kus_reads - reads0 >= self.KUS_GRACE_READS):
            if self.iai_c == 0:
                self.macro_mark(f'{tag}补居合:没徽记(寒意不够)')
                break
            self.dodge_gate(f'{tag}补')
            self.tap_now('RMB', self.KUS_D_HOLD)
            self.idle_until(time.time() + self.KUS_D_TO_A - self.KUS_D_HOLD)
            self.iai_begin(f'{tag}补')
            a_at = time.time()
            self.tap_now('LMB', self.KUS_A_HOLD)
            rescued += 1
            reads0 = self.kus_reads
            while not self.kus_lit and time.time() < a_at + self.KUS_A_TO_NEXT:
                self.poll()
            # 补完亮了: 跟手打一样隔 0.83s 再按枯霜(居合出手动作没收完就按会被吞)
            self.idle_until(a_at + self.KUS_A_TO_NEXT)
        wait = time.time() - start
        if self.kus_lit:
            state = f'亮(居{self.kus_lit_by})'
        elif self.kus_reads == reads0:
            state = '读不到'
        else:
            state = '没亮'
        self.macro_mark(f'{tag}枯霜门:{state}{f",补{rescued}" if rescued else ""}(+{wait:.2f})')
        if not self.kus_lit:
            self.logger.info(f'{tag}: 枯霜前就绪图标{state}(补了 {rescued} 刀), 照按 — {" ".join(self.iai_log)}')
        self.record_gate('kus', segment=tag, ready=self.kus_lit, extra_iai=rescued, wait_s=wait)
        self.iai_kus.append(f'{state}{f"补{rescued}" if rescued else ""}')
        return wait

    def brk(self, due, tag, mode=None):
        """到点有处决提示就按 F; 这一帧没读到但 BREAK_RECENT 内看到过也按; 都没有就再看 F_LATE 秒。
        表上写了 'seen' 的那格到点前刚看到过就直接按, 不先读这一帧; 写了 'A' 的那格到点读一次就定, 没有就连点普攻(brk_spam)。
        返回晚按了多少(整段顺延)。"""
        end = due + (self.LP_F_LATE if mode == 'A' else self.F_LATE)
        quick = mode == 'seen' and self.BRK_SEEN_QUICK
        while True:
            if quick and time.time() - self.brk_seen_at <= self.BREAK_RECENT:
                seen = False
            else:
                self.poll()
                seen = self.break_prompt()
            quick = False
            now = time.time()
            if seen or now - self.brk_seen_at <= self.BREAK_RECENT:
                late = max(0.0, now - due)
                self.task.send_key('f', down_time=self.F_HOLD)
                self.task.can_break = False
                how = '' if seen else f',{now - self.brk_seen_at:.2f}s前看到过'
                self.brk_seen_at = -99.0
                self.macro_mark(f'{tag}处决(+{late:.2f}{how})')
                self.axis_mark('处决', round(late, 2))
                self.record_gate('execution', segment=tag, mode=mode, prompt='current' if seen else 'recent',
                                 input_sent=True, shift_s=late)
                return late
            if now >= end:
                break
        self.macro_mark(f'{tag}处决跳过(没提示)')
        self.record_gate('execution', segment=tag, mode=mode, prompt='absent', input_sent=False)
        if mode == 'A' and self.BRK_SPAM > 0:
            return self.brk_spam(due, tag)
        return 0.0

    def brk_spam(self, due, tag):
        """处决跳过: 处决那段时间连点普攻 BRK_SPAM 秒, 不站着。返回超出 BRK_SPAM_FIT 的那截(整段顺延)。"""
        start = time.time()
        end = start + self.BRK_SPAM
        n = 0
        while time.time() + self.KEY_TAP <= end:
            at = time.time()
            self.tap_now('LMB', self.KEY_TAP)
            self.lmb_at = at
            n += 1
            self.idle_until(min(at + self.BRK_SPAM_EVERY, end))
        over = max(0.0, time.time() - due - self.BRK_SPAM_FIT)
        self.macro_mark(f'{tag}处决跳过连点A(x{n},{time.time() - start:.2f}s,顺延{over:.2f})')
        self.axis_mark('处决跳过连点A', n)
        self.record_gate('execution_spam', segment=tag, attacks=n, shift_s=over)
        return over

    # ==================== 转火 ====================

    def tf_reset(self):
        self.tf_on = False
        self.tf_read_at = 0.0
        self.tf_reads = 0
        self.tf_absent = 0             # 连续读不到怪的次数
        self.tf_absent_at = 0.0        # 这一串读不到的第一次
        self.tf_seen = 0               # 连续读到怪的次数
        self.tf_locked = None          # 最近一次锁定图标: True 锁着 / False 没锁 / None 两个图标都没读到
        self.tf_unlocked = 0           # 连续"有怪没锁"的次数
        self.tf_mmb_at = -99.0
        self.tf_mmb_fail = 0           # 按了中键还没锁上的次数
        self.tf_waiting = False        # 等新怪时中键归 tf_gate 管

    def target_locked(self):
        """锁定图标: True 锁着 / False 没锁 / None 都没读到。照 CombatCheck.has_target() 的前三个读框,
        去掉它最后那个兜底分支(会 sleep(1) 再连按两次 ESC, 不能在宏里调)。"""
        t = self.task
        try:
            has_name, no_name = t.get_target_names()
            for box in (t.get_box_by_name(has_name).scale(1.1), t.get_box_by_name('box_target_enemy_long'),
                        t.get_box_by_name('target_box_long2')):
                best = t.find_best_match_in_box(box, [has_name, no_name], threshold=0.6)
                if best:
                    return best.name == has_name
        except Exception:
            return None
        return None

    def enemy_seen(self):
        """Boss 破盾图标 / 血条。读不了当有怪(宁可不等)。"""
        t = self.task
        try:
            if t.find_one('boss_break_shield') or t.find_one('boss_break_lock'):
                return True
            return bool(t.has_health_bar())
        except Exception:
            return True

    def warm_templates(self):
        """框架模板第一次用到才从磁盘加载(每个 ~70ms, 10-30 23:36 启动轴中途就卡过一次)。进宏先把这条轴要读的都过一遍,
        免得卡在按键上。换分辨率框架会清空, 跟着重来。"""
        try:
            size = tuple(self.task.frame.shape[:2])
        except Exception:
            return
        if self.warmed == size:
            return
        self.warmed = size
        t0 = time.time()
        self.target_locked()
        self.enemy_seen()
        for name in (self.CAPE_TPL, self.KUS_TPL, 'f_break'):
            self.tpl_score(name)
        self.logger.info(f'hls: 模板预热 {(time.time() - t0) * 1000:.0f}ms')

    def tf_gone(self):
        return self.tf_absent >= self.TF_GONE_CONFIRM and self.tf_read_at - self.tf_absent_at >= self.TF_GONE_SPAN

    def tf_update(self, now):
        """读一次有没有怪(只在队伍 HUD 在场时调)。有怪、锁定图标明确是没锁 -> 按中键锁上。"""
        locked = self.target_locked()
        present = locked is True or self.enemy_seen()
        gone_before = self.tf_gone()
        self.tf_read_at = now
        self.tf_reads += 1
        self.tf_locked = locked
        if present:
            if gone_before:
                self.macro_mark(f'有怪了(空了{now - self.tf_absent_at:.1f}s)')
                self.axis_mark('转火', '有怪')
                self.record_gate('target', state='present', absent_s=now - self.tf_absent_at)
            self.tf_absent = 0
            self.tf_seen += 1
        else:
            if self.tf_absent == 0:
                self.tf_absent_at = now
            self.tf_absent += 1
            self.tf_seen = 0
            if not gone_before and self.tf_gone():
                self.macro_mark('没怪了')
                self.axis_mark('转火', '没怪')
                self.record_gate('target', state='absent')
        if locked is True:
            if self.tf_mmb_fail:
                self.macro_mark(f'锁上了(中键x{self.tf_mmb_fail})')
            self.tf_unlocked = 0
            self.tf_mmb_fail = 0
        elif present and locked is False and not self.tf_waiting:
            self.tf_unlocked += 1
            gap = self.TF_LOCK_SLOW if self.tf_mmb_fail >= self.TF_LOCK_GIVEUP else self.TF_LOCK_GAP
            if self.TF_KEEP_LOCK and self.tf_unlocked >= self.TF_LOCK_CONFIRM and now - self.tf_mmb_at >= gap:
                self.click_middle()
                self.tf_mmb_fail += 1
                self.tf_unlocked = 0
                if self.tf_mmb_fail <= self.TF_LOCK_GIVEUP:
                    self.macro_mark('中键锁怪')
                    self.record_gate('target_lock', attempt=self.tf_mmb_fail)
        else:
            self.tf_unlocked = 0
        return present

    def click_middle(self):
        """中键 = 锁定目标。走 SendInput: PostMessage 版会投 WM_ACTIVATE, 把按着的左键打断。"""
        if self.use_si and si_mouse('middle', False):
            time.sleep(0.03)
            if not si_mouse('middle', True):
                self.logger.warning('SendInput 中键松开没发出去')
        else:
            try:
                self.task.middle_click()
            except Exception:
                pass
        self.tf_mmb_at = time.time()

    def tf_gate(self, tag, cap):
        """场上没怪就等新怪(按中键找), 最多 cap 秒。真等了才返回等了多久; 有怪/HUD 不在/读不了返回 0。"""
        if not (self.TF_ON and self.tf_on):
            return 0.0
        start = time.time()
        if self.tf_absent == 0 and self.tf_seen > 0 and start - self.tf_read_at <= self.TF_READ_GAP + 0.1:
            return 0.0
        # 先确认: 读到怪就走, 连读不到够数够久才等
        while not self.tf_gone():
            if time.time() - start > self.TF_CONFIRM_CAP:
                return 0.0
            n = self.tf_reads
            self.poll(tf_gap=self.TF_CONFIRM_GAP)
            if self.tf_reads != n and self.tf_absent == 0:
                return 0.0
        self.macro_mark(f'{tag}没怪,等新怪')
        self.tf_waiting = True
        clicks = 0
        click_at = -99.0
        how = None
        try:
            while time.time() - start < cap:
                now = time.time()
                # 只在刚读过、锁定图标明确是没锁时按(图标读不到时按下去可能把锁解掉)
                if (self.tf_locked is False and now - self.tf_read_at <= 0.2
                        and self.tf_read_at - click_at >= 0.15 and now - click_at >= self.TF_WAVE_CLICK):
                    self.click_middle()
                    clicks += 1
                    click_at = time.time()
                self.poll(tf_gap=self.TF_CONFIRM_GAP)
                if self.tf_locked is True:
                    how = '锁上'
                    break
                if self.tf_seen >= self.TF_SEEN_CONFIRM:
                    how = '看到'
                    break
        finally:
            self.tf_waiting = False
        waited = time.time() - start
        self.macro_mark(f'{tag}等新怪:{how or "没来"}+{waited:.2f}(中键x{clicks})')
        self.axis_mark('等新怪', round(waited, 2))
        self.record_gate('target_wait', segment=tag, result=how or 'timeout', wait_s=waited, clicks=clicks)
        return waited

    # ==================== 大招 ====================
