import time

from src.char.Mornye import Mornye as NativeMornye

from .common import AlmAbort, AlmMixin, Timeline, alm_in_team
from .telemetry import record_stage


class Mornye(AlmMixin, NativeMornye):
    """愛琳莫（依 11-20 軸圖重寫）裡的莫寧。

    啟動軸：地面普攻×3 → 重擊升空 → 空中普攻×3 → 技能 → 空中重擊 → 大招 → 聲骸 → 變奏琳奈
    循環軸：（變奏入場在空中）空中普攻×3 → 技能 → 空中重擊 → 大招 → 聲骸 → 變奏琳奈
    """

    # ---- 可調常數（實測後依時間軸 log 調整）----
    MOR_GROUND_A_MIN = 0.8      # 地面普攻×3：至少連點這麼久
    MOR_GROUND_A_CAP = 3.0      # 之後邊 A 邊等回路條滿（才能重擊升空）的上限
    MOR_RISE_HOLD_CAP = 1.5     # 重擊升空：按住直到回路條被用掉（= 重擊出手）的上限
    # 放開後等判定在空中的上限。1.2 -> 2.0：11-20 實測重擊到判定在空中要 1.86s，
    # 1.2（+按住 0.6 = 1.8）差一點就判失敗、又多按一次重擊，畫面上卡了 1.4s
    MOR_RISE_AIR_WAIT = 2.0
    MOR_RISE_LATE_WAIT = 1.5    # 重擊有出（回路條用掉）但還沒判定在空中：不點、再等這麼久
    MOR_RISE_SETTLE = 0.1       # 判定在空中後到打空中普攻的緩衝（升空途中點 A 會變下落攻擊）
    MOR_INTRO_AIR_WAIT = 1.2    # 變奏入場：等她進入空中狀態的上限
    # 空中普攻×3 的連點時長。0.9 -> 2.0：11-20 05:20 實測循環輪空中重擊出不來（協奏只 +0.03），
    # 三段空中普攻沒打完、回路條沒滿。原作者時間軸是連點約 1.97 秒（x15）才放技能
    MOR_AIR_A_TIME = 2.0
    MOR_AIR_A_INTERVAL = 0.13
    MOR_E_CAP = 1.0             # 技能：連按到進冷卻的上限（單按常被前一個動作吃掉）
    MOR_E_TO_HEAVY = 0.35       # 技能放出後到按重擊的間隔（技能動作演完，期間不點；原作者實測 0.35）
    # 空中重擊：一直按住直到協奏跳起來（= 打中）的上限。2.5 -> 3.2：11-20 05:53 實測空中重擊是蓄力型、
    # 約 2 秒才出手（偵測到打中在 1.99s）；2.5 太貼近，重擊剛出手還沒打中就放開接大招、被大招蓋掉
    # 3.2 -> 2.6：11-20 05:57 實測拿到協奏的都在 2.02～2.05s；沒拿到的按到 3.2s 也只 +0.03（重擊有出但沒打中，
    # 使用者：重擊是為了拿協奏，放大招蓋掉沒關係）→ 多按沒用，缺的協奏交給交棒前的補協奏
    MOR_AIR_HOLD_CAP = 2.6
    MOR_AIR_HIT_MIN = 1.5       # 按住這麼久之前的協奏上升不算重擊打中
    MOR_AIR_HOLD_FULLCON = 1.6  # 協奏本來就滿、讀不出打中時的固定按住時長
    # 放開後等重擊打中（協奏讀數跳起來）的上限，打中就立刻接大招。
    # 0.6 -> 0.9：協奏讀數有延遲，太短會把已打中的判成沒中、又多按一次重擊
    MOR_AIR_HIT_WAIT = 0.9
    # 協奏漲超過這個才算重擊打中。11-20 05:46 實測：按住期間重擊有出（使用者確認），協奏只漲 +0.13～0.16，
    # 「重擊 +2 格」的說法有誤；0.35 永遠達不到 → 每次都按滿 2.5 秒才放，白等 1～1.5 秒。改回 0.10
    MOR_HIT_CON_STEP = 0.10
    MOR_CON_FULL_READ = 0.97    # 讀數到這個也算打中（本來就快滿時，+2 格會封頂）
    # 聲骸後等協奏滿的上限（滿了琳奈才有變奏）。2.0 -> 3.5：11-20 實測卡 0.72 等滿 2 秒，
    # 多給一點時間補普攻；卡死不漲的話照樣交棒，log 會印取樣
    # 3.5 -> 5.0：11-20 02:53 循環輪卡 0.72 等滿 3.5 秒，切人時框架再讀一次就滿了（差一點點）
    # 5.0 -> 1.0：11-20 06:08 實測空中普攻 MISS 時協奏差一點，乾等 5 秒才開始補（補 0.9 秒就滿）。
    # 現在空中重擊能穩定打中，大招後協奏通常 0.05 秒就滿；沒滿就直接進補協奏（普攻＋技能），不乾等
    MOR_CON_WAIT = 1.0

    def do_perform(self):
        if not alm_in_team(self.task):
            return super().do_perform()
        # 處決交給愛彌斯（alm_begin 會關掉切人時框架自動連按 F）
        phase = self.alm_begin()
        if phase is None:
            return
        with record_stage(self, phase) as stage:
            tl = stage['tl'] = Timeline(self, f'莫寧 {phase}')
            try:
                if phase == 'OP_MOR':
                    self.ground_rise(tl)
                else:
                    # 循環軸是變奏入場，入場本身就在空中
                    if self.alm_poll(self.on_air, self.MOR_INTRO_AIR_WAIT):
                        tl.mark('intro_air')
                    else:
                        tl.mark('intro_NOT_air')
                        self.ground_rise(tl)
                self.air_combo(tl)
            except AlmAbort as e:
                stage['aborted'] = True
                stage['error'] = f'{type(e).__name__}: {e}'
                return self.alm_on_abort(tl, e)
            except Exception:
                tl.abort()
                raise
            self.alm_switch(tl, 'OP_LIN' if phase == 'OP_MOR' else 'LP_LIN_E')

    def on_combat_end(self, chars):
        try:
            self.release_attack()
        finally:
            return super().on_combat_end(chars)

    def ground_rise(self, tl):
        # 地面普攻×3
        tl.mark('groundA')
        self.alm_spam_a(self.MOR_GROUND_A_MIN)
        full = self.alm_poll(self.is_mouse_forte_full, self.MOR_GROUND_A_CAP,
                             action=self.click, interval=0.1)
        tl.mark(f'forte({"full" if full else "TIMEOUT"})')
        # 重擊升空。11-20 02:41 實測：一路按住 1.2 秒都讀不到在空中（rise(FAIL)）。
        # 改回框架原生做法：短按重擊後放開，再等她進入空中（離地 22F、進觀測模式 48F）
        for attempt in range(2):
            # 11-20 04:02 實測：按 0.6 秒放開後回路條仍是滿的（重擊根本沒出），打到弱點頓幀時更明顯。
            # 改成按住到回路條被重擊用掉才放開（同琳奈的蓄力判法），上限 MOR_RISE_HOLD_CAP
            self.alm_mouse_down()
            try:
                drained = self.alm_poll(lambda: not self.is_mouse_forte_full(),
                                        self._cfg('mor_rise_hold_cap', self.MOR_RISE_HOLD_CAP))
            finally:
                self.alm_mouse_up()
            tl.mark(f'heavy{attempt + 1}({"drained" if drained else "CAP"})')
            air = self.alm_poll(self.on_air, self.MOR_RISE_AIR_WAIT)
            tl.mark(f'rise{attempt + 1}({"ok" if air else "FAIL"})')
            if air:
                break
            # 回路條已被重擊用掉 = 重擊有出、只是升空被延遲（11-20 03:54 實測：打到 Boss 弱點的頓幀，
            # 等 2 秒仍判失敗、又 A 又重擊把順序打亂）。這時一下都不點，再等一會
            if not self.is_mouse_forte_full():
                air = self.alm_poll(self.on_air, self.MOR_RISE_LATE_WAIT)
                tl.mark(f'rise{attempt + 1}_late({"ok" if air else "FAIL"})')
                if air:
                    break
            # 沒飛起來：多半回路條其實沒滿，A 到滿再試一次
            self.alm_poll(self.is_mouse_forte_full, 1.5, action=self.click, interval=0.1)
        self.alm_sleep(self.MOR_RISE_SETTLE)

    def air_combo(self, tl):
        # 空中普攻×3
        n = self.alm_spam_a(self._cfg('mor_air_a_time', self.MOR_AIR_A_TIME), self.MOR_AIR_A_INTERVAL)
        tl.mark(f'airA(x{n})')
        # 技能：按到進冷卻（= 真的放出來）
        e_ok = self.alm_poll(lambda: not self.resonance_available(), self.MOR_E_CAP,
                             action=self.send_resonance_key, interval=0.08)
        tl.mark(f'E({"cd" if e_ok else "NOT_cast"})')
        # 空中重擊 → 打中後立刻大招（大招用來打斷重擊後搖）。
        # 11-20 04:50 使用者觀察：重擊沒打出來就放大招，協奏要等大招後才補（多 3～4 秒，buff 全部往後推）
        # 11-20 05:13 實測：空中讀回路條完全不準（每輪 forte(TIMEOUT)），白等 2 秒、後 1 秒還在點空中普攻，
        # 循環輪的空中連段被打完／落地，重擊就沒出來（使用者：啟動有重擊，循環沒看見）。
        # 改成不讀回路條，改看協奏有沒有跳（= 重擊打中）
        # 11-20 05:33 實測：技能後 0.35 秒就按的第一下重擊多半沒中、晚 1.5～2 秒的第二下多半中
        # → 按太早，技能動作沒演完、按鍵被吃掉。原作者 3.1.0 是放完技能「一直按住 2 秒」。
        # 改成：技能後短暫間隔就按住不放，協奏一跳（= 重擊打中）立刻放開接大招；上限 MOR_AIR_HOLD_CAP。
        # 協奏本來就滿（讀不出跳動）時固定按 MOR_AIR_HOLD_FULLCON
        self.alm_sleep(self.MOR_E_TO_HEAVY)
        con0 = self.task.get_current_con()
        target = min(con0 + self.MOR_HIT_CON_STEP, self.MOR_CON_FULL_READ)
        can_detect = con0 < self.MOR_CON_FULL_READ - 0.1
        cap = self._cfg('mor_air_hold_cap', self.MOR_AIR_HOLD_CAP) if can_detect else self.MOR_AIR_HOLD_FULLCON
        start = time.time()
        hit = False
        self.alm_mouse_down()
        try:
            while time.time() - start < cap:
                self.task.next_frame()
                # 按住未滿 MOR_AIR_HIT_MIN 秒的協奏上升不算：重擊約 2 秒才出手，之前漲的是普攻協奏晚到
                # （11-20 06:18 實測 0.53s 就判打中、提早放開，重擊根本沒出）
                if (can_detect and time.time() - start >= self.MOR_AIR_HIT_MIN
                        and (self.task.get_current_con() >= target or self.task.is_con_full())):
                    hit = True
                    break
                self.alm_sleep(0.04)
        finally:
            self.alm_mouse_up()
        tl.mark(f'airHeavy({"hit" if hit else ("full_con" if not can_detect else "nohit")},'
                f'{time.time() - start:.2f}s,con{con0:.2f}->{self.task.get_current_con():.2f})')
        # 大招（click_f=False：處決留給愛彌斯）
        t_r = time.time()
        r = self.click_liberation(click_f=False)
        if r:
            self.alm_buff_mark('mor_R', t_r)
        tl.mark(f'R({"ok" if r else "no"})')
        # 聲骸
        self.click_echo(time_out=0)
        tl.mark('echo')
        full, samples = self.alm_wait_con(self._cfg('mor_con_wait', self.MOR_CON_WAIT))
        # 【協奏滿才切人】正常等待沒滿 → 持續補到滿（上限 CON_HARD_CAP）
        self.alm_con_before_handoff(tl, full, samples, '琳奈')

    def mor_forte_stable(self):
        """回路條連兩次讀到滿才算（放技能那一瞬間會誤讀）。"""
        if not self.is_mouse_forte_full():
            return False
        self.sleep(0.06, check_combat=False)
        self.task.next_frame()
        return bool(self.is_mouse_forte_full())

    def mor_hold_heavy(self):
        """按住重擊：至少 MOR_AIR_HEAVY_MIN 秒，之後按到回路條用掉（上限 MOR_AIR_HEAVY_CAP）。回傳按住秒數。"""
        start = time.time()
        self.alm_mouse_down()
        try:
            while time.time() - start < self.MOR_AIR_HEAVY_CAP:
                self.task.next_frame()
                if time.time() - start >= self.MOR_AIR_HEAVY_MIN and not self.is_mouse_forte_full():
                    break
                self.alm_sleep(0.03)
        finally:
            self.alm_mouse_up()
        self.sleep(0.02, check_combat=False)
        return time.time() - start
