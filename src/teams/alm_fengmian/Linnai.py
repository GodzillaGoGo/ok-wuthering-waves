import time

from src.char.Linnai import Linnai as NativeLinnai

from .common import AlmAbort, AlmMixin, Timeline, alm_in_team
from .profiles import profile_config
from .telemetry import record_stage


class Linnai(AlmMixin, NativeLinnai):
    """愛琳莫（依 11-20 軸圖重寫）裡的琳奈。

    啟動軸 變奏琳奈：大招 → 技能 → 三級蓄力 → 聲骸 → 重擊出手 → 跳躍×3 → 普攻下砸 → 變奏愛彌斯
    循環軸 變奏琳奈：技能 → 切愛彌斯（不變奏）
    循環軸 琳奈    ：大招 → 三級蓄力 → 聲骸 → 重擊出手 → 跳躍×3 → 普攻下砸 → 變奏愛彌斯
    """

    # ---- 可調常數 ----
    LIN_INTRO_E_CAP = 1.8       # 循環軸變奏琳奈：連按技能直到進冷卻的上限（入場中單按會被吃掉）
    LIN_E_SETTLE = 0.35         # 技能放出後到切人的緩衝（太早切會把技能動作取消）
    LIN_R_WAIT = 1.0            # 大招：邊 A 邊等可放的上限（變奏入場動畫中可能讀不到）
    # 【處決打斷 Boss 飛行】(使用者 11-20：Boss 飛的時候剛好能處決，把飛行打斷，琳奈才能好好攢能量)。
    # 處決只有一次：琳奈用掉，愛彌斯爆發開頭（人形普攻2—4 → 處決）通常就沒得用。
    #   'probe' ：琳奈在場期間每 LIN_F_PROBE 秒看一次處決提示，一亮就處決（預設；按住蓄力時不看）
    #   'rescue'：只在打不到 Boss 時才處決 —— 回路條攢不滿、進不了加速、協奏補不滿（會晚好幾秒）
    #   'always'：琳奈每次上場（大招前）有處決提示就先處決
    #   'off'   ：琳奈不處決，全部留給愛彌斯
    # 11-20 使用者決定：琳奈不自動處決（處決留給愛彌斯），Boss 飛走時由使用者手動按 F 介入
    LIN_F_MODE = 'off'
    LIN_F_PROBE = 0.4
    LIN_F_ANIM_CAP = 2.5        # 處決後等 HUD 回來的上限（處決動作約 1.67s）
    LIN_F_SETTLE = 0.3          # HUD 回來後再等這麼久才接後面流程
    LIN_R_RETRY = 2             # 大招按了沒反應（入場動畫中）時重試次數
    LIN_E_TIME = 0.4            # 啟動軸大招後的技能：連按時長
    LIN_FORTE_WAIT = 2.0        # 蓄力前：邊 A 邊等回路條滿的上限
    # 蓄力最短按住時間。11-20 04:14 實測：放完技能後回路條被誤讀成滿，按 0.03 秒就判「用掉」放開，
    # 三級蓄力沒成立、後面跳了 8 下才補到協奏。正常的三級蓄力要 1.7～1.8 秒
    LIN_CHARGE_MIN = 1.2
    LIN_CHARGE_CAP = 5.0        # 按住蓄力直到回路條被消耗（重擊出手）的上限
    LIN_ECHO_AT = 1.5           # 蓄力開始後多久按聲骸（三級蓄力約 1.9 秒）
    LIN_HEAVY_HIT_WAIT = 0.4    # 重擊出手到開始判定加速狀態
    LIN_JUMP_CAP = 3.0          # 跳躍：跳到回路條消耗掉為止的上限
    LIN_JUMP_INTERVAL = 0.3
    LIN_PLUNGE_TIME = 0.4       # 普攻下砸：連點時長
    LIN_CON_FIRST = 1.5         # 普攻下砸後先等協奏這麼久，沒滿就放技能補
    LIN_CON_WAIT = 4.0          # 等協奏滿的總上限（滿了愛彌斯才有變奏）
    LIN_CON_NEAR = 0.85         # 逾時時讀數已達這個 = 差一點，再多等 LIN_CON_EXTRA
    LIN_CON_EXTRA = 2.0

    def do_perform(self):
        if not alm_in_team(self.task):
            return super().do_perform()
        phase = self.alm_begin()
        if phase is None:
            return
        with record_stage(self, phase) as stage:
            tl = stage['tl'] = Timeline(self, f'琳奈 {phase}')
            self._alm_tl = tl
            tl.mark(f'intro={bool(self.has_intro)}')
            try:
                if phase == 'LP_LIN_E':
                    # 11-20 02:53 實測：入場中連按 0.99 秒就切走，技能沒放出來（或被切人取消），
                    # 下一段琳奈回路條是空的 → 蓄不了三級蓄力 → 協奏不滿 → 愛彌斯沒變奏。
                    # 改成連按到技能進入冷卻（= 真的放出來），再留一點時間讓動作起來才切
                    ok = self.alm_poll(lambda: not self.resonance_available(), self.LIN_INTRO_E_CAP,
                                       action=self.send_resonance_key, interval=0.08)
                    tl.mark(f'E({"cd" if ok else "NOT_cast"})')
                    self.alm_sleep(self._cfg('lin_e_settle', self.LIN_E_SETTLE))
                    tl.mark(f'forte_after_E={bool(self.is_mouse_forte_full())}')
                    next_phase = 'LP_AEM_A'
                else:
                    self.full_combo(tl, with_e=(phase == 'OP_LIN'))
                    next_phase = 'OP_AEM' if phase == 'OP_LIN' else 'LP_AEM'
            except AlmAbort as e:
                stage['aborted'] = True
                stage['error'] = f'{type(e).__name__}: {e}'
                return self.alm_on_abort(tl, e)
            except Exception:
                tl.abort()
                raise
            self.alm_switch(tl, next_phase)

    def on_combat_end(self, chars):
        try:
            self.release_attack()
        finally:
            return super().on_combat_end(chars)

    def full_combo(self, tl, with_e):
        # 大招。11-20 02:52 實測：變奏入場動畫中按大招「clicked liberation but no effect」，
        # 啟動軸琳奈的大招整個沒放。沒放出且還能放就重試
        if profile_config(self.task).get('lin_f_mode', self.LIN_F_MODE) == 'always':
            self.lin_try_f(tl, 'start')
        r = False
        for _ in range(self.LIN_R_RETRY + 1):
            self.alm_poll(self.liberation_available, self.LIN_R_WAIT, action=self.click, interval=0.1)
            t_r = time.time()
            r = self.click_liberation(click_f=False)
            if r:
                self.alm_buff_mark('lin_R', t_r)
            if r or not self.liberation_available():
                break
            self.alm_sleep(0.25)
        tl.mark(f'R({"ok" if r else "no"})')
        # 技能（只有啟動軸有）
        if with_e:
            self.alm_spam(self.send_resonance_key, self.LIN_E_TIME)
            tl.mark('E')
        # 三級蓄力 → 聲骸 → 重擊出手
        # 11-20 02:41 實測改法：不再固定按 1.9 秒。改照框架原生：回路條（滑鼠圖示）滿了才蓄，
        # 按住到回路條被消耗（= 重擊出手）才放開；蓄力途中按聲骸
        forte = self.alm_poll(self.forte_full_stable, self.LIN_FORTE_WAIT,
                              action=self.click, interval=0.1)
        if not forte and self.lin_try_f(tl, 'forte'):
            forte = self.alm_poll(self.forte_full_stable, self.LIN_FORTE_WAIT,
                                  action=self.click, interval=0.1)
        if not forte and self.resonance_available():
            # 保底：回路條沒滿（前面的技能沒放成）且技能可用 → 補放技能再等一次，
            # 不然沒有三級蓄力，後面整串（加速、跳躍、協奏、愛彌斯變奏）全斷
            self.alm_poll(lambda: not self.resonance_available(), 1.0,
                          action=self.send_resonance_key, interval=0.08)
            tl.mark('E_fallback')
            forte = self.alm_poll(self.forte_full_stable, self.LIN_FORTE_WAIT,
                                  action=self.click, interval=0.1)
        tl.mark(f'forte({"full" if forte else "TIMEOUT"})')
        if not forte:
            self.logger.info('[琳奈] 回路條沒滿，三級蓄力不會成立')
        self.alm_mouse_down()
        echo_sent = False
        start = time.time()
        released = False
        try:
            while time.time() - start < self.LIN_CHARGE_CAP:
                self.task.next_frame()
                if (not self.is_mouse_forte_full()
                        and time.time() - start >= self.LIN_CHARGE_MIN):
                    released = True
                    break
                if not echo_sent and time.time() - start >= self.LIN_ECHO_AT:
                    self.send_echo_key()
                    echo_sent = True
                    tl.mark('echo')
                self.alm_sleep(0.05)
        finally:
            self.alm_mouse_up()
        tl.mark(f'heavy({"drained" if released else "CAP"},{time.time() - start:.2f}s)')
        if not echo_sent:
            self.send_echo_key()
            tl.mark('echo_after')
        self.alm_sleep(self._cfg('lin_heavy_hit_wait', self.LIN_HEAVY_HIT_WAIT))
        # 跳躍×3：必須先進入加速狀態才跳，否則就是原地空跳（11-20 實測）。
        # 判定沿用框架原生 wait_for_accelerate_ready（看目標狀態圖示）
        accel = self.wait_for_accelerate_ready()
        if not accel and self.lin_try_f(tl, 'accel'):
            accel = self.wait_for_accelerate_ready()
        if accel:
            tl.mark('accel')
            self.task.wait_until(lambda: self.is_color_full() or self.task.is_con_full(),
                                 post_action=self.click, time_out=1)
            # 跳到回路條消耗掉為止（原生做法），最多 LIN_JUMP_CAP 秒
            n = 0
            jstart = time.time()
            while time.time() - jstart < self.LIN_JUMP_CAP and self.is_forte_full():
                self.task.jump()
                n += 1
                self.alm_sleep(self.LIN_JUMP_INTERVAL)
            tl.mark(f'jump(x{n})')
            # 普攻下砸
            self.alm_spam_a(self._cfg('lin_plunge_time', self.LIN_PLUNGE_TIME))
            tl.mark('plunge')
        else:
            tl.mark('accel_NOT_ready(no_jump)')
        # 補放大招。11-20 04:17 實測：輪到琳奈時能量沒滿（R(no)），整輪少了琳奈大招的 24% 增傷。
        # 蓄力、跳躍打完能量多半就夠了，在交棒前再試一次（buff 開始得晚，反而更蓋得到愛彌斯的 R2）
        if not r and self.liberation_available():
            t_r = time.time()
            if self.click_liberation(click_f=False):
                self.alm_buff_mark('lin_R', t_r)
                tl.mark('R_late(ok)')
            else:
                tl.mark('R_late(no)')
        # 補協奏。11-20 03:49 實測：普攻下砸後補普攻協奏不漲（0.84 卡住），框架切人時才讀到
        # 0.97 → 差一點、愛彌斯沒變奏。框架原生琳奈在這裡是用技能（踢）補協奏，照做：
        #   先等 LIN_CON_FIRST；沒滿且技能可用 → 放技能；再等到 LIN_CON_WAIT；
        #   最後讀數已 ≥ LIN_CON_NEAR（差一點）就再多等 LIN_CON_EXTRA
        full, samples = self.alm_wait_con(self.LIN_CON_FIRST)
        if not full and self.resonance_available():
            self.alm_poll(lambda: not self.resonance_available(), 1.0,
                          action=self.send_resonance_key, interval=0.08)
            tl.mark('E_con')
            full, samples = self.alm_wait_con(self.LIN_CON_WAIT - self.LIN_CON_FIRST)
        elif not full:
            full, samples = self.alm_wait_con(self.LIN_CON_WAIT - self.LIN_CON_FIRST)
        if not full and self.task.get_current_con() >= self.LIN_CON_NEAR:
            tl.mark('con_near')
            full, samples = self.alm_wait_con(self.LIN_CON_EXTRA)
        # 【協奏滿才切人】正常等待沒滿 → 持續補到滿（上限 CON_HARD_CAP）
        self.alm_con_before_handoff(tl, full, samples, '愛彌斯')

    def forte_full_stable(self):
        """回路條連兩次（間隔約一幀）讀到滿才算滿。
        11-20 04:14 實測：放完技能那一瞬間會誤讀成滿，接著按下去 0.03 秒就判「用掉」。"""
        if not self.is_mouse_forte_full():
            return False
        self.sleep(0.06, check_combat=False)
        self.task.next_frame()
        return bool(self.is_mouse_forte_full())

    def alm_probe(self):
        """保底檢查的掛鉤（每 GUARD_EVERY 秒、非按住攻擊時）：probe 模式下有處決提示就立刻處決。"""
        if profile_config(self.task).get('lin_f_mode', self.LIN_F_MODE) != 'probe' or getattr(self, '_lin_in_f', False):
            return
        if not getattr(self, 'is_current_char', True):
            return
        # 「變奏琳奈只放技能」那段不處決：11-20 04:50 實測處決動畫擋掉了技能（E(NOT_cast)），
        # 而且處決提示在這時用掉，愛彌斯爆發就 F(none)
        if getattr(self.task, '_alm_phase', None) == 'LP_LIN_E':
            return
        now = time.time()
        if now - getattr(self, '_lin_f_probe_at', 0.0) < self.LIN_F_PROBE:
            return
        self._lin_f_probe_at = now
        self.lin_try_f(None, 'probe')

    def lin_try_f(self, tl, tag):
        """有處決提示就處決（框架 f_break：提示亮著才會按、會按到處決打完）。回傳有沒有處決。
        'rescue' / 'always' 模式才會動作。"""
        if profile_config(self.task).get('lin_f_mode', self.LIN_F_MODE) == 'off' or getattr(self, '_lin_in_f', False):
            return False
        self._lin_in_f = True       # 防重入：處決後的等待也會跑保底檢查（會再呼叫 alm_probe）
        try:
            return self._lin_try_f(tl, tag)
        finally:
            self._lin_in_f = False

    def _lin_try_f(self, tl, tag):
        try:
            done = bool(self.task.f_break())
        except Exception as e:
            self.logger.info(f'[琳奈] 處決失敗（{e!r}）')
            return False
        if done:
            # 處決有小動畫：框架的 f_break 在提示消失時就返回，動畫可能還沒演完。
            # 先等 HUD 回來、再留一點緩衝，後面的「等回路條／等加速／補協奏」才不會被動畫吃掉
            t0 = time.time()
            self.alm_poll(self.alm_hud, self.LIN_F_ANIM_CAP, guard=False)
            self.alm_sleep(self.LIN_F_SETTLE)
            self.add_freeze_duration(t0, time.time() - t0)
            t = tl or getattr(self, '_alm_tl', None)
            if t is not None:
                t.mark(f'F_{tag}')
            self.logger.info(f'[琳奈] 處決（{tag}）：打斷 Boss 行動')
        return done

    def alm_fill_extra(self):
        """補協奏迴圈的掛鉤：協奏補不滿多半是打不到 Boss（在飛），有處決就處決。"""
        if profile_config(self.task).get('lin_f_mode', self.LIN_F_MODE) in ('rescue', 'always', 'probe'):
            self.lin_try_f(getattr(self, '_alm_tl', None), 'con')
