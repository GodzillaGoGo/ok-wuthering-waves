import time

from src.char.Aemeath import Aemeath as NativeAemeath

from .common import AlmAbort, AlmMixin, Timeline, alm_in_team
from .profiles import profile_config
from .telemetry import record_stage


class Aemeath(AlmMixin, NativeAemeath):
    """愛琳莫（依 11-20 軸圖重寫）裡的愛彌斯。

    循環軸 愛彌斯（不變奏）：人形普攻1—4 → 切琳奈
    變奏愛彌斯 爆發：
        人形普攻2—4 → 處決 → 聲骸 → 一段大招 →（啟動軸才有：機兵強化重擊）→ 機兵強化技能
        → 人形普攻2—4 → 人形強化技能 → 機兵強化重擊 → 二段大招 → 技能變身機兵
        → 機兵普攻2—3 → 技能：啟明之音 → 變奏莫寧

    共鳴率帳（上限 4，滿 4 + 同步率滿 200 才解鎖二段大招）：
        一段大招 +1，變奏入場 15 秒內放再 +1；機兵強化技能 +1；人形強化技能 +1 = 4
        → 變奏沒吃到會少 1 格，二段大招放不出（R2 前會補一輪，見 cast_r2）
    """

    # ---- 可調常數 ----
    AEM_A14_TIME = 1.6          # 循環軸 人形普攻1—4
    AEM_INTRO_A_TIME = 1.3      # 爆發開頭 人形普攻2—4（變奏入場本身算第 1 段）
    AEM_F_RETRY_WINDOW = 0.8    # 開頭沒處決到時，人形強化技能前再試的時間
    AEM_F_WINDOW = 0.6          # 處決：提示可能晚一點亮，在這段時間內反覆嘗試
    AEM_R1_WAIT = 3.0           # 一段大招冷卻還沒好：邊 A 邊等的上限
    AEM_LIB_FIRE_CAP = 1.5      # 連按大招直到演出開始（HUD 消失）的上限
    AEM_LIB_ANIM_BACK = 6.0     # 大招演出結束（HUD 回來）的上限
    AEM_HEAVY_LIT_WAIT = 1.2    # 啟動軸一段大招後的機兵強化重擊：等重擊高亮的上限
    AEM_HEAVY_RELEASE_CAP = 2.0 # 按住到高亮滅（重擊打出）的上限
    AEM_EE_LIT_WAIT = 3.0       # 強化技能：邊 A 邊等圖示亮的上限（要打過 A4 且同步率 ≥100）
    AEM_EE_SEND_CAP = 1.5       # 連按強化技能直到圖示滅的上限
    AEM_EE_ANIM_HIDE = 0.8      # 強化技能演出：等 HUD 藏起來的上限
    AEM_EE_ANIM_BACK = 4.0      # 強化技能演出：等 HUD 回來的上限
    AEM_EE_RETRY_LIT_WAIT = 2.0 # 機兵強化技能沒演出時，等圖示再亮的上限
    AEM_HUMAN_EE_LIT_WAIT = 7.0 # 人形強化技能：邊 A 邊等強化圖示亮的上限（正常約 2 秒；沒亮就不按，見 burst）
    AEM_A24_MIN = 1.0           # 機兵強化技能後的 人形普攻2—4 最短連點時長
    AEM_HEAVY_HOLD_MAX = 5.5    # 人形強化技能 → 機兵強化重擊：一路按住的上限
    AEM_HEAVY_MIN_HOLD = 2.0    # 這之前的「亮過又滅」不算（演出剛結束 HUD 會亂跳）
    AEM_HEAVY_POLL = 0.12
    AEM_SNAP_AFTER_EE = 2.6     # 診斷：強化技能放出後多久截資源列（演出結束後、重擊高亮前）
    # 重擊高亮的期限。11-20 實測成功輪 2.96～3.06 秒亮，給 0.6 秒餘量；過了還沒亮就放開
    AEM_HEAVY_LIT_DEADLINE = 3.6
    AEM_R2_GATE = 1.5           # 重擊後等二段大招「真的亮」的上限
    # 二段大招沒解鎖時補幾輪（A → 強化技能 → 重擊）。1 -> 2：11-20 22:55 實測少 2 顆星（截圖），
    # 補 1 輪只到 3 顆、整發 R2 放掉；R2 是主要傷害，多花約 4 秒也划算
    AEM_R2_RECOVER = 2
    AEM_R2_RECOVER_LIT_WAIT = 6.0
    AEM_MECH_E_TAIL = 0.6       # 二段大招演出結束後再補按技能（變身機兵）多久
    AEM_MECH_A_TIME = 1.0       # 機兵普攻2—3
    AEM_QIMING_TIME = 0.4       # 技能：啟明之音 連按時長
    AEM_CON_WAIT = 2.0          # 等協奏滿的上限（滿了莫寧才有變奏）

    def do_perform(self):
        if not alm_in_team(self.task):
            return super().do_perform()
        phase = self.alm_begin()
        if phase is None:
            return
        with record_stage(self, phase) as stage:
            tl = stage['tl'] = Timeline(self, f'愛彌斯 {phase}')
            tl.mark(f'intro={bool(self.has_intro)}')
            try:
                if phase == 'LP_AEM_A':
                    n = self.alm_spam_a(self._cfg('aem_a14_time', self.AEM_A14_TIME))
                    tl.mark(f'A1-4(x{n})')
                    next_phase = 'LP_LIN'
                else:
                    self.burst(tl, opener=(phase == 'OP_AEM'))
                    next_phase = 'LP_MOR'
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

    # ---------------- 爆發 ----------------
    def burst(self, tl, opener):
        # 【4C 斷點續打】上一場 Boss 死在爆發中途 → 已做的不重做、只補收尾：
        #   R2 已解鎖（圖示亮）→ 直接放 R2；R1 已放過（二段圖示在）→ 從機兵強化技能接。
        # 只在續打的第一段看：平常輪次 R1 前二段圖示可能還殘留，不能拿來判斷
        start_at = 'top'
        self._aem_burst_n = getattr(self, '_aem_burst_n', 0) + 1     # 診斷截圖分組用
        self._aem_f_done = True     # 續打時沒做開頭處決，不補試
        if getattr(self.task, '_alm_resumed', False):
            if self.r2_unlocked():
                start_at = 'r2'
            elif self.lib2_available():
                start_at = 'after_r1'
            tl.mark(f'resume({start_at})')
        fired = True
        if start_at == 'top':
            # 人形普攻2—4
            n = self.alm_spam_a(self._cfg('aem_intro_a_time', self.AEM_INTRO_A_TIME))
            tl.mark(f'A2-4(x{n})')
            # 處決
            if profile_config(self.task)['aem_f_break']:
                f = self.alm_poll(lambda: bool(self.task.f_break()), self.AEM_F_WINDOW,
                                  action=self.click, interval=0.1)
                tl.mark(f'F({"ok" if f else "none"})')
                self._aem_f_done = bool(f)
            else:
                tl.mark('F(disabled)')
            # 聲骸
            self.click_echo(time_out=0)
            tl.mark('echo')
            # 一段大招
            r1 = self.cast_lib('R1', wait_ready=self.AEM_R1_WAIT)
            # 【逐步星數診斷】使用者 11-20 選擇追根本原因：每個加星步驟後截資源列，
            # 失敗輪看是哪一步沒加到星（R1 後應 2 顆、機兵強化技能後 3 顆、人形強化技能後 4 顆）
            self.alm_snap(f'B{self._aem_burst_n}_1_R1', hud=True)
            if r1:
                self.alm_buff_report('R1 演出結束')
            tl.mark(f'R1({"ok" if r1 else "FAIL"})')
            # 啟動軸：一段大招後的機兵強化重擊
            if opener:
                h = self.heavy_if_lit()
                tl.mark(f'mechHeavy({"ok" if h else "none"})')
        if start_at in ('top', 'after_r1'):
            # 機兵強化技能
            e1 = self.cast_enhanced_e()
            self.alm_snap(f'B{self._aem_burst_n}_2_mechEE', hud=True)
            tl.mark(f'mechEE({"ok" if e1 else "FAIL"},anim{getattr(self, "_aem_ee_anim", 0):.2f}s)')
            # 人形普攻2—4 → 人形強化技能 → 機兵強化重擊
            self.alm_spam_a(self._cfg('aem_a24_min', self.AEM_A24_MIN))
            # 【處決補試】11-20 統計：首輪愛彌斯沒處決（F(none)）3 次全部強化重擊打不出、要補救；
            # 有處決的輪次幾乎都成功。首輪開頭時 Boss 失衡條常還沒滿，打到這裡多半就滿了 → 再試一次
            if not getattr(self, '_aem_f_done', True):
                f2 = self.alm_poll(lambda: bool(self.task.f_break()), self.AEM_F_RETRY_WINDOW,
                                   action=self.click, interval=0.1)
                tl.mark(f'F_retry({"ok" if f2 else "none"})')
                self._aem_f_done = bool(f2)
            # 【沒亮不按】11-20 23:3x 截圖證實：失敗輪按下前的 E 是「白色奔跑人形、沒有橘圈」的普通技能
            # （EE_lit(False) 等滿 3 秒照樣按），普通技能有演出但不加星 → 少一顆星。強化技能要 A4＋同步率≥100，
            # 機兵強化技能剛扣掉 100，打不太中時 3 秒補不回來。改成邊 A 邊等到 AEM_HUMAN_EE_LIT_WAIT，沒亮就不按
            t_lit = time.time()
            lit = self.alm_poll(self.enhance_e_available, self.AEM_HUMAN_EE_LIT_WAIT,
                                action=self.click, interval=0.1)
            tl.mark(f'A2-4,EE_lit({lit},{time.time() - t_lit:.1f}s)')
            if lit:
                sent, fired = self.enhanced_e_into_heavy(snap_tag=f'B{self._aem_burst_n}_3_humanEE')
            else:
                sent, fired = False, False     # 不放普通技能；交給 cast_r2 的補救（會再等圖示亮）
            tl.mark(f'humanEE({sent}),heavy({fired})')
            # 【診斷】強化重擊有沒有出都截一張：比對共鳴率（4 格）／同步率，找出補救輪缺的是哪一格
            self.alm_snap(f'B{self._aem_burst_n}_4_' + ('heavy_ok' if fired else 'heavy_MISS'))
        # 二段大招。重擊沒打出（高亮沒亮）就已知沒解鎖，不必再等 R2 圖示，直接補救
        r2 = self.cast_r2(tl, known_locked=not fired)
        # 技能變身機兵：二段大招演出中就連按技能，演出一結束直接變身
        if r2:
            n = self.spam_e_through_anim()
            tl.mark(f'mechE(x{n})')
        else:
            self.alm_spam(self.send_resonance_key, 0.3)
            tl.mark('mechE(noR2)')
        # 機兵普攻2—3
        n = self.alm_spam_a(self._cfg('aem_mech_a_time', self.AEM_MECH_A_TIME))
        tl.mark(f'mechA2-3(x{n})')
        # 技能：啟明之音
        self.alm_spam(self.send_resonance_key, self._cfg('aem_qiming_time', self.AEM_QIMING_TIME))
        tl.mark('qiming')
        full, samples = self.alm_wait_con(self.AEM_CON_WAIT)
        # 【協奏滿才切人】正常等待沒滿 → 持續補到滿（上限 CON_HARD_CAP）
        self.alm_con_before_handoff(tl, full, samples, '莫寧')

    # ---------------- 動作 ----------------
    def cast_lib(self, tag, wait_ready=0.0):
        """連按大招直到演出開始（HUD 消失），再等演出結束（HUD 回來）。"""
        if wait_ready > 0 and not self.liberation_available():
            self.alm_poll(self.liberation_available, wait_ready, action=self.click, interval=0.1)
        if not self.task.use_liberation:
            return False
        fired = self.alm_poll(lambda: not self.alm_hud(), self.AEM_LIB_FIRE_CAP,
                              action=self.send_liberation_key, interval=0.05)
        if not fired:
            self.logger.info(f'[愛彌斯] {tag} 連按 {self.AEM_LIB_FIRE_CAP}s 沒放出')
            return False
        self.record_liberation_use()
        t0 = time.time()
        self.alm_poll(self.alm_hud, self.AEM_LIB_ANIM_BACK)
        self.add_freeze_duration(t0, time.time() - t0)
        return True

    def heavy_if_lit(self):
        """重擊高亮有亮就按住到它滅（重擊打出）。"""
        if not self.alm_poll(lambda: bool(self.has_long_action()), self.AEM_HEAVY_LIT_WAIT):
            return False
        self.alm_mouse_down()
        try:
            done = self.alm_poll(lambda: not self.has_long_action(), self.AEM_HEAVY_RELEASE_CAP)
        finally:
            self.alm_mouse_up()
        self.sleep(0.01, check_combat=False)
        return done

    def send_ee_until_dark(self):
        """連按技能直到強化技能圖示滅（發出去 ≠ 放出來，要確認）。"""
        return self.alm_poll(lambda: not self.enhance_e_available(), self.AEM_EE_SEND_CAP,
                             action=self.send_resonance_key, interval=0.1)

    def cast_enhanced_e(self):
        """邊 A 邊等強化技能亮 → 放出 → 等演出結束。"""
        if not self.alm_poll(self.enhance_e_available, self.AEM_EE_LIT_WAIT,
                             action=self.click, interval=0.1):
            return False
        for attempt in range(2):
            if attempt > 0:
                # 圖示滅了卻沒有演出：多半沒真的放出來（只是讀屏閃一下），再等它亮、重放一次。
                # 這發漏掉就少 1 格共鳴率，後面強化重擊不會出，得花 7 秒補救
                self.logger.info('[愛彌斯] 強化技能圖示滅了但沒有演出，重放一次')
                if not self.alm_poll(self.enhance_e_available, self.AEM_EE_RETRY_LIT_WAIT,
                                     action=self.click, interval=0.1):
                    return False
            # 【診斷】按下前截整張畫面：看技能圖示是不是強化版、同步率條到哪（11-20 23:2x 實測強化技能
            # 放出有演出卻沒加星，懷疑同步率不到 100 放成普通技能）
            self.alm_snap(f'B{getattr(self, "_aem_burst_n", 0)}_2pre_mechEE')
            if not self.send_ee_until_dark():
                return False
            # 【診斷】記下演出長度：強化技能約 2.4s；短很多 = 可能只放出普通技能（同步率不到 100），
            # 那一格共鳴率就沒拿到，後面強化重擊會打不出（11-20 06:02 失敗輪都是補一發強化技能就成功）
            t_anim = time.time()
            hid, _ = self.alm_wait_anim(self.AEM_EE_ANIM_HIDE, self.AEM_EE_ANIM_BACK)
            self._aem_ee_anim = time.time() - t_anim
            if hid:
                return True
        return False

    def enhanced_e_into_heavy(self, spam_r=False, snap_tag=None):
        """強化技能 → 一路按住攻擊鍵穿過演出 → 重擊高亮「亮過又滅」= 重擊打出。

        回傳 (強化技能放出, 重擊打出)。
        spam_r：按住期間是否連按大招（預設否：沒解鎖時連按可能把冷卻剛好轉好的一段大招放掉）。
        """
        if snap_tag:
            self.alm_snap(snap_tag.replace('_3_', '_3pre_').replace('_EE', '_EEpre') if '_3_' in snap_tag
                          else snap_tag + 'pre')
        sent = self.send_ee_until_dark()
        snapped = False
        samples = []
        seen_lit = False
        # 【先看到暗、才承認亮】11-20 03:23 實測：高亮從第 0.05 秒就是亮的（前一個狀態殘留），
        # 1.28 秒滅掉後被誤判成「重擊打出」，實際沒出，又多花一輪補救。
        # 強化重擊真正的高亮在演出後約 3 秒才亮，之前一定先是暗的
        seen_dark = False
        fired = False
        verify_anim = self._cfg('aem_human_ee_verify_anim', False)
        anim_hide = self._cfg('aem_human_ee_anim_hide', 0.85)
        seen_hud_hide = False
        retried_ee = False
        self.alm_mouse_down()
        start = time.time()
        pause0 = self.alm_wave_paused()
        try:
            while self.alm_elapsed(start, pause0) < self.AEM_HEAVY_HOLD_MAX:
                self.task.next_frame()
                if verify_anim and not self.alm_hud():
                    seen_hud_hide = True
                lit = bool(self.has_long_action())
                held = self.alm_elapsed(start, pause0)
                if (verify_anim and not seen_hud_hide and not retried_ee and held >= anim_hide
                        and self.enhance_e_available()):
                    retried_ee = True
                    self.alm_mouse_up()
                    self.logger.info('[愛彌斯] 人形強化技能未進演出，當場重放一次')
                    sent = self.send_ee_until_dark()
                    seen_dark = False
                    seen_lit = False
                    start = time.time()
                    pause0 = self.alm_wave_paused()
                    self.alm_mouse_down()
                    continue
                if len(samples) < 20:
                    samples.append(f'{held:.2f}:{int(lit)}')
                # 【逐步星數診斷】強化技能演出（約 2.4s）結束後、重擊高亮（約 3.0s）之前截資源列
                if snap_tag and not snapped and held >= self.AEM_SNAP_AFTER_EE:
                    snapped = True
                    self.alm_snap(snap_tag, hud=True)
                if not lit:
                    seen_dark = True
                if lit and not seen_dark:
                    pass  # 殘留的亮，不算
                elif lit:
                    seen_lit = True
                elif seen_lit and held >= self.AEM_HEAVY_MIN_HOLD:
                    fired = True
                    break
                elif not seen_lit and held >= self.AEM_HEAVY_LIT_DEADLINE:
                    # 正常 3.0 秒左右就亮；過了期限還沒亮 = 共鳴率沒滿、強化重擊不會出，
                    # 再按下去只是白打（11-20 02:58 那輪白按滿 5.5 秒）
                    break
                if spam_r:
                    self.send_liberation_key()
                self.alm_sleep(self.AEM_HEAVY_POLL)
        finally:
            self.alm_mouse_up()
        self.sleep(0.01, check_combat=False)
        self.logger.info(f'[愛彌斯] 強化技能→重擊 sent={sent} fired={fired} '
                         f'高亮[{" ".join(samples)}]')
        return sent, fired

    def r2_unlocked(self):
        """二段大招真的能放：圖示形狀是二段（aemeath_lib2）且是亮色。
        只看形狀不夠：一段大招後二段圖示就一直在，沒解鎖時是暗的。"""
        return bool(self.lib2_available()) and bool(self.liberation_available())

    def cast_r2(self, tl, known_locked=False):
        for attempt in range(self.AEM_R2_RECOVER + 1):
            if attempt == 0 and known_locked:
                tl.mark('R2_LOCKED(heavy_miss)')
                continue
            if attempt > 0:
                # 補一輪：A 到強化技能亮 → 強化技能（共鳴率 +1）→ 重擊（同步率 +200）
                tl.mark(f'R2_recover{attempt}')
                if not self.alm_poll(self.enhance_e_available, self.AEM_R2_RECOVER_LIT_WAIT,
                                     action=self.click, interval=0.1):
                    tl.mark('recover_EE_never_lit')
                    break
                _, rec_fired = self.enhanced_e_into_heavy(snap_tag=f'B{self._aem_burst_n}_R{attempt}_EE')
                tl.mark(f'recover_heavy({rec_fired})')
                if not rec_fired:
                    # 補救的重擊也沒出 → 一樣沒解鎖，不按大招（避免誤放一段大招）
                    tl.mark('R2_LOCKED')
                    continue
            # 一律先確認二段大招真的亮了才按，避免把冷卻剛好轉好的一段大招放掉
            if self.alm_poll(self.r2_unlocked, self.AEM_R2_GATE):
                fired = self.alm_poll(lambda: not self.alm_hud(), self.AEM_LIB_FIRE_CAP,
                                      action=self.send_liberation_key, interval=0.05)
                tl.mark(f'R2({"ok" if fired else "FAIL"})')
                if fired:
                    self.alm_buff_report('R2 放出')
                if fired:
                    self.record_liberation_use()
                return fired
            tl.mark('R2_LOCKED')
            self.logger.info('[愛彌斯] 二段大招沒解鎖（共鳴率或同步率不足），不按大招')
        return False

    def spam_e_through_anim(self):
        """二段大招演出期間連按技能，演出結束後再補一小段，讓她一能動就變身機兵。"""
        t0 = time.time()
        n = 0
        while not self.alm_hud() and time.time() - t0 < 8.0:
            self.send_resonance_key()
            n += 1
            self.task.next_frame()
            self.alm_sleep(0.1)
        self.add_freeze_duration(t0, time.time() - t0)
        n += self.alm_spam(self.send_resonance_key, self._cfg('aem_mech_e_tail', self.AEM_MECH_E_TAIL))
        return n
