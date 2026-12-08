"""Shared phase routing, input and safeguards from 奉眠 v1.0.0."""

import time
from pathlib import Path
import os
import sys
import threading

import cv2
import numpy as np

from ok.device.interaction_methods.post_message import PostMessageInteraction
from src.char.BaseChar import SwitchPriority

from .profiles import profile_config

# 階段 → 這個階段該由誰在場
PHASE_OWNER = {
    'OP_MOR': 'Mornye',     # 啟動軸：莫寧 地面普攻×3 → … → 聲骸
    'OP_LIN': 'Linnai',     # 啟動軸：變奏琳奈 大招 → 技能 → 三級蓄力 → … → 普攻下砸
    'OP_AEM': 'Aemeath',    # 啟動軸：變奏愛彌斯 爆發（一段大招後多一發機兵強化重擊）
    'LP_MOR': 'Mornye',     # 循環軸：變奏莫寧 空中普攻×3 → … → 聲骸
    'LP_LIN_E': 'Linnai',   # 循環軸：變奏琳奈 只放技能
    'LP_AEM_A': 'Aemeath',  # 循環軸：愛彌斯 人形普攻1—4
    'LP_LIN': 'Linnai',     # 循環軸：琳奈 大招 → 三級蓄力 → … → 普攻下砸
    'LP_AEM': 'Aemeath',    # 循環軸：變奏愛彌斯 爆發
}
ALM_TEAM = {'Mornye', 'Linnai', 'Aemeath'}

# ---- 新的一場 ----
# 換了一場戰鬥（combat_start 變了）且距上次動作超過這麼久 → 算新的一場。
# 只看 combat_start 不夠：大招演出期間框架偶爾誤判脫戰再進戰，那不是新的一場
NEW_FIGHT_GAP = 8.0
OPEN_ENEMY_WAIT = 3.0       # 新的一場：等怪／Boss 血條出現的上限（出場演出中打不到，協奏不會漲）

# ---- 保底：收手與重鎖（照心鎖卜與 CLAUDE.md「鎖定與收手」）----
GUARD_EVERY = 0.25          # 每這麼久讀一次畫面
HUD_LOST_ABORT = 8.0        # 隊伍 HUD 連續這麼久不見 = 過場／結算（4C 收手；一般模式改等下一隻）
NO_ENEMY_ABORT_4C = 1.0     # 4C：Boss 血條連續讀不到這麼久（且連 2 次）= Boss 死了，收手
# 一般模式（矩陣／深塔／雙 Boss）：讀不到怪這麼久就暫停段落、等下一隻（不是收手）。
# 5.0 -> 1.5：11-20 22:25 實測換 Boss 不到 5 秒就完成，段落沒暫停，愛彌斯整段爆發打在出場中的
# 新 Boss 上（截圖：同步率只到一半、4 顆星沒亮）→ R2 解鎖不了
NO_ENEMY_ABORT = 1.5
NO_ENEMY_READS = 2
WAVE_RESUME_SETTLE = 1.5    # 下一隻出現後再等這麼久才接著打（出場演出期間打不到、同步率／協奏不會漲）
WAVE_WAIT_CAP = 20.0        # 一般模式：沒怪／過場時暫停段落、等下一隻出現的上限（雙 Boss、換波）
LOCK_LOST_ABORT = 4.0       # 有血條但連續這麼久鎖不到 = 收手，交回框架
RELOCK_CONFIRM = 0.3        # 中鍵是開關：按一次後等這麼久再讀，仍沒鎖定才准再按（禁止盲按連發）

# ---- 保底：切人 ----
PAUSE_GAP = 10.0            # 段落中兩次保底檢查相隔超過這麼久 = 任務被暫停過（最長的無檢查區段是
                            # 框架的 click_liberation 約 5～7s）→ 整段放棄，下一次從頭判斷
SWITCH_CONFIRM = 1.0       # 切人後確認目標真的在場的上限
SWITCH_RETRIES = 2          # 沒切上去：等 HUD 回來再切，最多重試幾次（被擊飛／硬直時遊戲不放人）

# ---- 保底：協奏看頭像光圈 ----
# 協奏滿（切人能變奏）那一幀，另外兩人的頭像外圈會出現細白環。框架的協奏環讀數
# 偶爾讀成 >100% 被當成沒滿（11-20 log：percent greater than 1, set to 0.99），光圈不受影響
GLOW_BOTH = 0.15
GLOW_ONE = 0.35
GLOW_SOLO = 0.60
GLOW_CONFIRM = 2            # 連著這麼多幀有光圈才算
# 光圈之外，協奏讀數也要到這個才算滿。11-20 22:44 實測：Boss 亂飛時特效讓光圈誤判，琳奈「補滿」就交棒，
# 框架切人時讀到協奏 0.0 → 愛彌斯沒變奏 → 截圖共鳴率只有 3 顆星、R2 解鎖不了
GLOW_CON_MIN = 0.9
# 協奏讀數要連續這麼多次（每次間隔約 0.12 秒）讀到滿才算。11-20 23:25 實測：莫寧空中重擊前協奏就讀到 1.00
# （平常此時 0.72～0.80，是特效蓋到協奏環的誤讀），程式當成已滿、大招後 0.04 秒就交棒（使用者：快滿就切人）
FULL_CONFIRM = 2
# 【協奏滿才切人】正常流程打完還沒滿時，持續補協奏的上限（Boss 飛走時要等它回來，給寬一點）
CON_HARD_CAP = 15.0

# ---- 保底：4C 斷點續打 ----
# ---- BUFF 計時（只記 log，不影響出招）----
# (記錄鍵, 持續秒數, 說明)。數值來自網路技能說明，未經遊戲內核對
BUFFS = (
    ('Mornye_outro', 30.0, '莫寧延奏 全隊全傷害加深25%'),
    ('lin_R', 30.0, '琳奈大招 全隊增傷24%'),
    ('Linnai_outro', 14.0, '琳奈延奏 全傷加深15%＋解放加深25%'),
    ('mor_R', 25.0, '莫寧大招 高諧振場'),
)
SNAP_ENABLED = False                     # 診斷截圖開關（11-20 使用者：這版即可，關閉截圖）
SNAP_KEEP = 80
SAME_PHASE_FAIL_MAX = 3     # 同一段連續中斷這麼多次（不算 Boss 死）就改從循環軸開頭打


class AlmAbort(Exception):
    """保底收手（沒怪、鎖不到、HUD 不見）。由 do_perform 接住，不丟給框架。"""


class AlmBossGone(AlmAbort):
    """Boss 血條確認消失。"""


def alm_in_team(task):
    """三人都在隊才走這套軸，否則全部交回框架原生邏輯。"""
    names = {getattr(c, 'name', None) for c in getattr(task, 'chars', []) if c}
    return ALM_TEAM <= names


def alm_is_4c(task):
    """刷聲骸（FarmEcho 會在 task 上留這兩個屬性）= 4C 模式。"""
    return hasattr(task, '_restart_done_time') or hasattr(task, '_farm_start_time')


def start_enable_watch(task):
    """盯 task.enabled 的 False→True（自動戰鬥關了又開），記到 task._ww_task_restarted_at。
    手動關開自動戰鬥不一定會丟例外，角色物件也可能沿用，只有獨立執行緒看得到這個跳變。
    （跟心鎖卜／原作者用同一個屬性名，每個 task 只啟一次）"""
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
                was_on = now_on
                time.sleep(0.2)
            except Exception:
                return

    threading.Thread(target=watch, name='alm_enable_watch', daemon=True).start()


def alm_phase(task, logger=None):
    """判斷新的一場並回傳目前階段。新的一場 =
         自動戰鬥關開過（一律從啟動軸）、刷聲骸任務重新開始（從啟動軸）、
         或距上次動作超過 NEW_FIGHT_GAP（一般從啟動軸；4C 斷點續打）。
    不看 combat_start：大招演出中框架偶爾誤判脫戰再進戰，那不是新的一場。"""
    gap = time.time() - getattr(task, '_alm_last_active', 0)
    restarted = getattr(task, '_ww_task_restarted_at', -1)
    toggled = restarted > getattr(task, '_alm_seen_restart', -1)
    if toggled:
        task._alm_seen_restart = restarted
    run = getattr(task, '_farm_start_time', None)
    new_run = run is not None and run != getattr(task, '_alm_run', None)
    if toggled or new_run or (gap > NEW_FIGHT_GAP and not getattr(task, '_alm_fresh', False)):
        task._alm_run = run
        task._alm_fresh = True          # 新的一場：先等怪出現再動手
        task._alm_guard_on = False
        if (alm_is_4c(task) and not new_run and not toggled
                and getattr(task, '_alm_phase', None) in PHASE_OWNER):
            task._alm_resumed = True    # 續打的第一段：愛彌斯據此只補收尾
            why = f'4C 斷點續打，從 {task._alm_phase} 接著打'
        else:
            task._alm_resumed = False
            task._alm_phase = 'OP_MOR'
            task._alm_fail = 0
            why = '從啟動軸開始' + ('（自動戰鬥關開過）' if toggled else
                                    '（刷聲骸重新開始）' if new_run else '')
        if logger is not None:
            logger.info(f'[愛琳莫] 新的一場（距上次動作 {gap:.1f}s）：{why}')
    if getattr(task, '_alm_phase', None) not in PHASE_OWNER:
        task._alm_phase = 'OP_MOR'
    return task._alm_phase


def alm_reset(task, logger=None):
    """段落中途被打斷 → 下一次從啟動軸莫寧起手（4C 例外，見 alm_on_abort）。
    11-20 03:22 實測：停任務時那段的例外把「上次活動時間」刷新了，重開後 3 秒內再進戰
    被當成同一場，接著從琳奈那段打，沒有莫寧起手。"""
    task._alm_phase = 'OP_MOR'
    task._alm_last_active = 0
    task._alm_fail = 0
    if logger is not None:
        logger.info('[愛琳莫] 段落中斷，下次從啟動軸（莫寧）起手')


def alm_set_phase(task, phase, logger=None):
    if phase != getattr(task, '_alm_phase', None):
        task._alm_fail = 0
    task._alm_resumed = False
    task._alm_phase = phase
    task._alm_last_active = time.time()
    if logger is not None:
        logger.info(f'[愛琳莫] 下一階段 {phase}（{PHASE_OWNER[phase]}）')


class Timeline:
    """每段輸出一行時間軸 log：動作@秒數，供實測校準。"""

    def __init__(self, char, title):
        self.char = char
        self.title = title
        self.t0 = time.time()
        self.marks = []
        self.switch_retries = 0

    def mark(self, s):
        self.marks.append(f'{s}@{time.time() - self.t0:.2f}')
        if s not in ('EXC', 'ABORT'):
            self.char.task._alm_last_active = time.time()

    def abort(self):
        """段落被框架的例外打斷（脫戰、停任務）：記下、印出、重置成啟動軸。"""
        self.mark('EXC')
        self.dump()
        if alm_is_4c(self.char.task):
            self.char.logger.info('[愛琳莫] 4C：段落被打斷，保留斷點')
        else:
            alm_reset(self.char.task, self.char.logger)

    def dump(self):
        self.char.logger.info(f'[{self.title}] {" ".join(self.marks)} '
                              f'（共 {time.time() - self.t0:.2f}s）')


class AlmMixin:
    """三個角色共用的小工具與保底。全部用 next_frame + sleep(check_combat=False)，
    演出期間（讀不到目標）不會被框架的戰鬥判定打斷；改由 alm_guard 自己判斷收手。"""

    def _cfg(self, key, default):
        return profile_config(self.task).get(key, default)

    # ---------------- 基本輪詢 ----------------
    def alm_wave_paused(self):
        return float(getattr(self.task, '_alm_wave_paused_s', 0.0))

    def alm_elapsed(self, start, pause0):
        if self._cfg('wave_pause_clock', False):
            return max(0.0, (time.time() - start) - (self.alm_wave_paused() - pause0))
        return time.time() - start

    def alm_poll(self, cond, time_out, action=None, interval=0.05, guard=True):
        """每幀檢查 cond，期間每 interval 執行一次 action。成立回 True，逾時回 False。"""
        start = time.time()
        pause0 = self.alm_wave_paused()
        while self.alm_elapsed(start, pause0) < time_out:
            self.task.next_frame()
            if guard:
                self.alm_guard()
            if cond():
                return True
            if action is not None:
                action()
            self.sleep(interval, check_combat=False)
        return False

    def alm_sleep(self, sec):
        """睡 sec 秒，期間照樣跑保底檢查。"""
        end = time.time() + sec
        while True:
            left = end - time.time()
            if left <= 0:
                return
            self.sleep(min(0.05, left), check_combat=False)
            self.alm_guard()

    def alm_spam_a(self, duration, interval=0.1):
        start = time.time()
        pause0 = self.alm_wave_paused()
        n = 0
        while self.alm_elapsed(start, pause0) < duration:
            self.click()
            n += 1
            self.alm_sleep(interval)
        return n

    def alm_spam(self, send, duration, interval=0.1):
        start = time.time()
        pause0 = self.alm_wave_paused()
        n = 0
        while self.alm_elapsed(start, pause0) < duration:
            send()
            n += 1
            self.alm_sleep(interval)
        return n

    def alm_hud(self):
        return bool(self.task.in_team()[0])

    def alm_field_index(self):
        in_team, index, _ = self.task.in_team()
        return index if in_team else None

    def alm_wait_anim(self, hide_wait, back_wait):
        """等演出把 HUD 藏起來、再等它回來，並計入 freeze。回傳 (藏了, 回來了)。"""
        t0 = time.time()
        hid = self.alm_poll(lambda: not self.alm_hud(), hide_wait)
        back = self.alm_poll(self.alm_hud, back_wait) if hid else True
        if hid:
            self.add_freeze_duration(t0, time.time() - t0)
        return hid, back

    def alm_mouse_down(self):
        self.task._alm_holding = True     # 按住期間不按中鍵（會打斷按住）
        self.task.mouse_down()

    def alm_mouse_up(self):
        self.task.mouse_up()
        self.task._alm_holding = False

    def release_attack(self):
        try:
            self.alm_mouse_up()
        except Exception as e:
            self.logger.warning(f'[愛琳莫] 放開攻擊鍵失敗（{e!r}）')

    def alm_hold(self, seconds):
        """按住攻擊鍵固定秒數（重擊/蓄力）。放 finally：中途拋例外也一定會放開。"""
        self.alm_mouse_down()
        try:
            self.alm_sleep(seconds)
        finally:
            self.alm_mouse_up()
        self.sleep(0.01, check_combat=False)

    # ---------------- 保底：怪、鎖定、HUD ----------------
    def alm_target_visible(self):
        """鎖定標記在不在（照 CombatCheck.has_target 的讀框，去掉會按 ESC 的兜底分支）。"""
        t = self.task
        try:
            has_name, no_name = t.get_target_names()
            scale = 1.2 if t.is_browser() else 1.1
            for box in (t.get_box_by_name(has_name).scale(scale), t.get_box_by_name('box_target_enemy_long'),
                        t.get_box_by_name('target_box_long2')):
                best = t.find_best_match_in_box(box, [has_name, no_name], threshold=0.6)
                if best:
                    return best.name == has_name
        except Exception as e:
            if not getattr(t, '_alm_tv_warned', False):
                t._alm_tv_warned = True
                self.logger.warning(f'[愛琳莫] 讀不了鎖定框（{e!r}），當成有鎖定')
            return True
        return False

    def alm_enemy_bar(self):
        t = self.task
        for fn in ('has_health_bar', 'is_boss'):
            try:
                if getattr(t, fn)():
                    return True
            except Exception:
                pass
        return False

    def alm_relock(self, g, now):
        """按一下中鍵。按住攻擊期間不按；上一次按完 RELOCK_CONFIRM 秒內不按（等讀屏確認）。"""
        if getattr(self.task, '_alm_holding', False):
            return
        if g.get('relock_at') and now - g['relock_at'] < RELOCK_CONFIRM:
            return
        g['relock_at'] = now
        g['relock_n'] = g.get('relock_n', 0) + 1
        try:
            self.task.middle_click()
        except Exception as e:
            self.logger.info(f'[愛琳莫] 中鍵失敗（{e}）')

    def alm_guard(self, force=False):
        """段落進行中每 GUARD_EVERY 秒檢查一次：
          HUD 不在（演出／入場／時停）            → 讀不到，計時歸零；但連續 HUD_LOST_ABORT 秒不在 → 收手
          有血條 + 鎖定                          → 正常
          有血條、沒鎖定                         → 中鍵一次，等 RELOCK_CONFIRM 再讀；LOCK_LOST_ABORT 鎖不到 → 收手
          沒血條（且沒鎖定）                     → 連 NO_ENEMY_READS 次且滿 NO_ENEMY_ABORT 秒 → 收手
        收手 = 丟 AlmAbort，do_perform 接住、放開按鍵、照 4C／一般規則處理斷點。"""
        t = self.task
        if not getattr(t, '_alm_guard_on', False):
            return
        g = t.__dict__.setdefault('_alm_g', {})
        now = time.time()
        # 【暫停偵測】11-20 03:26 實測：愛彌斯爆發中任務被暫停 12 分鐘，繼續後從暫停處接著打
        # （畫面上變成愛彌斯起手）。暫停不丟例外，只能看兩次檢查的間隔
        tick = g.get('tick')
        g['tick'] = now
        if tick is not None and now - tick > PAUSE_GAP:
            raise AlmAbort(f'段落中停了 {now - tick:.0f}s（任務暫停過？），這段作廢')
        if not force and now - g.get('at', 0) < GUARD_EVERY:
            return
        g['at'] = now
        probe = getattr(self, 'alm_probe', None)
        if probe is not None and not getattr(t, '_alm_holding', False):
            probe()
        g.setdefault('hud_seen', now)
        if not self.alm_hud():
            g['unlocked'] = None
            g['nobar'] = None
            g['nobar_n'] = 0
            if now - g['hud_seen'] > HUD_LOST_ABORT:
                g['hud_seen'] = now
                reason = f'隊伍 HUD {HUD_LOST_ABORT:.0f}s 沒出現（過場／換 Boss／結算？）'
                if alm_is_4c(t):
                    raise AlmAbort(reason)
                self.alm_wait_next_wave(reason, hud_lost=True)
            return
        g['hud_seen'] = now
        locked = self.alm_target_visible()
        bar = locked or self.alm_enemy_bar()
        if not bar:
            g['unlocked'] = None
            if g.get('nobar') is None:
                g['nobar'] = now
                g['nobar_n'] = 0
            g['nobar_n'] += 1
            limit = NO_ENEMY_ABORT_4C if alm_is_4c(t) else self._cfg('no_enemy_abort', NO_ENEMY_ABORT)
            if g['nobar_n'] >= NO_ENEMY_READS and now - g['nobar'] >= limit:
                dur = now - g['nobar']
                g['nobar'] = None
                reason = f'{dur:.1f}s 讀不到怪／Boss 血條'
                if alm_is_4c(t):
                    raise AlmBossGone(reason)
                self.alm_wait_next_wave(reason)
            return
        g['nobar'] = None
        g['nobar_n'] = 0
        if locked:
            if g.get('unlocked') is not None and g.get('relock_n'):
                self.logger.info(f'[愛琳莫] 重新鎖定（中鍵 x{g["relock_n"]}，{now - g["unlocked"]:.2f}s）')
            g['unlocked'] = None
            g['relock_n'] = 0
            g['relock_at'] = 0
            return
        if g.get('unlocked') is None:
            g['unlocked'] = now
            g['relock_n'] = 0
            g['relock_at'] = 0
        self.alm_relock(g, now)
        if now - g['unlocked'] >= LOCK_LOST_ABORT:
            g['unlocked'] = None
            raise AlmAbort(f'有血條但 {LOCK_LOST_ABORT:.0f}s 鎖不到（中鍵 x{g.get("relock_n", 0)}）')

    def alm_wait_next_wave(self, reason, hud_lost=False):
        """一般模式（非 4C）：Boss 死了／換波／換 Boss 的過場 → 段落先停著，等下一隻出現再從原處接著打。
        11-20 03:57 實測：第一隻 Boss 死、第二隻出場過場讓 HUD 消失 8 秒，原本直接收手重來，
        愛彌斯那段爆發整個丟掉。等到上限還沒出現才收手（真的打完了）。"""
        cap = self._cfg('wave_wait_hud_cap', WAVE_WAIT_CAP) if hud_lost else WAVE_WAIT_CAP
        settle = self._cfg('wave_resume_settle', WAVE_RESUME_SETTLE)
        t = self.task
        g = t.__dict__.setdefault('_alm_g', {})
        try:
            self.alm_mouse_up()
        except Exception:
            pass
        stage = getattr(self, '_alm_stage', None)
        if stage is not None:
            stage['wave_waits'] += 1
        self.logger.info(f'[愛琳莫] {reason}，暫停這段、等下一隻出現（最多 {cap:.0f}s）')
        start = time.time()
        while time.time() - start < cap:
            self.task.next_frame()
            if self.alm_hud() and (self.alm_enemy_bar() or self.alm_target_visible()):
                now = time.time()
                g.update(hud_seen=now, nobar=None, nobar_n=0, unlocked=None, tick=now, at=now)
                self.logger.info(f'[愛琳莫] 等了 {now - start:.1f}s 下一隻出現，'
                                 f'再等 {settle}s 出場演出後接著打')
                self.sleep(settle, check_combat=False)
                self.alm_relock_new_target()
                now = time.time()
                g.update(hud_seen=now, nobar=None, nobar_n=0, unlocked=None, tick=now, at=now)
                if self._cfg('wave_pause_clock', False):
                    t._alm_wave_paused_s = self.alm_wave_paused() + max(0.0, now - start)
                return
            self.sleep(0.2, check_combat=False)
        raise AlmBossGone(f'{reason}，{cap:.0f}s 都沒等到下一隻')

    def alm_relock_new_target(self):
        """換了下一隻：中鍵鎖定新目標（使用者 11-20：換 Boss 用滑鼠中鍵再次鎖定）。
        中鍵是開關：按一次、等 RELOCK_CONFIRM 讀屏，沒鎖到才再按，最多 3 次。"""
        for i in range(3):
            self.task.next_frame()
            if self.alm_target_visible():
                if i:
                    self.logger.info(f'[愛琳莫] 換目標後鎖定成功（中鍵 x{i}）')
                return True
            try:
                self.task.middle_click()
            except Exception as e:
                self.logger.info(f'[愛琳莫] 中鍵失敗（{e}）')
                return False
            self.sleep(RELOCK_CONFIRM, check_combat=False)
        self.task.next_frame()
        ok = self.alm_target_visible()
        self.logger.info(f'[愛琳莫] 換目標後中鍵 x3，{"鎖到了" if ok else "還是沒鎖到"}')
        return ok

    def alm_open_fight(self):
        """新的一場：等怪／Boss 出現（出場演出中打不到，協奏不會漲）。等到才開保底、回 True。"""
        t = self.task
        if not getattr(t, '_alm_fresh', False):
            t._alm_guard_on = True
            return True
        start = time.time()
        while time.time() - start < OPEN_ENEMY_WAIT:
            self.task.next_frame()
            if self.alm_hud() and (self.alm_enemy_bar() or self.alm_target_visible()):
                t._alm_fresh = False
                t._alm_guard_on = True
                t._alm_g = {}
                self.logger.info(f'[愛琳莫] 開場：{time.time() - start:.2f}s 讀到怪，開打')
                return True
            self.sleep(0.1, check_combat=False)
        self.logger.info(f'[愛琳莫] 開場：{OPEN_ENEMY_WAIT:.0f}s 讀不到怪，這一次先不動')
        return False

    def alm_on_abort(self, tl, e):
        """保底收手後的善後：放開按鍵、記 log、決定斷點。"""
        try:
            self.alm_mouse_up()
        except Exception:
            pass
        t = self.task
        phase = getattr(t, '_alm_phase', 'OP_MOR')
        tl.mark('ABORT')
        tl.dump()
        self.logger.info(f'[愛琳莫] 收手：{e}')
        t._alm_guard_on = False
        t._alm_fresh = True
        if not alm_is_4c(t):
            alm_reset(t, self.logger)
            return
        if isinstance(e, AlmBossGone):
            t._alm_fail = 0
            self.logger.info(f'[愛琳莫] 4C：Boss 死了，下一場從 {phase} 接著打')
            try:
                t.reset_to_false(reason='愛琳莫：Boss 血條確認消失')
            except Exception as ex:
                self.logger.info(f'[愛琳莫] 通知框架戰鬥結束失敗（{ex!r}），交給框架判斷')
            return
        t._alm_fail = getattr(t, '_alm_fail', 0) + 1
        if t._alm_fail >= SAME_PHASE_FAIL_MAX:
            self.logger.info(f'[愛琳莫] 4C：{phase} 連續中斷 {t._alm_fail} 次，改從循環軸開頭打')
            t._alm_phase = 'LP_MOR'
            t._alm_fail = 0
        else:
            self.logger.info(f'[愛琳莫] 4C：{phase} 中斷第 {t._alm_fail} 次，下次從這段重打')

    # ---------------- 保底：協奏看頭像光圈 ----------------
    def alm_glow_slot(self, frame, slot):
        """隊伍欄第 slot 格頭像外的細白環 → 上半圈角度佔比（0~1）。照心鎖卜 glow_slot。"""
        H, W = frame.shape[:2]
        s = H / 2160
        cx = W - (3840 - 3586.5) * s
        cy = (500 + 264 * slot) * s
        R = int(round(125 * s)) + 3
        xa, ya = int(cx) - R, int(cy) - R
        if xa < 0 or ya < 0 or xa + 2 * R + 1 > W or ya + 2 * R + 1 > H:
            return 0.0
        crop = frame[ya:ya + 2 * R + 1, xa:xa + 2 * R + 1, :3]
        white = np.ascontiguousarray(crop.min(axis=2)).astype(np.float32)
        polar = cv2.warpPolar(white, (R, 360), (cx - xa, cy - ya), R, cv2.WARP_POLAR_LINEAR)
        rows = polar[225:331]
        d = max(1, int(round(4.5 * s)))
        r = np.arange(int(80 * s), int(118 * s))
        ridge = rows[:, r] - np.maximum(rows[:, r - d], rows[:, r + d])
        k = ridge.argmax(axis=1)
        hit = ridge[np.arange(len(rows)), k] > 40
        if not hit.any():
            return 0.0
        hist = np.bincount(r[k][hit], minlength=int(r[-1]) + 2)
        win = max(2, int(round(4 * s)))
        return float(np.convolve(hist, np.ones(win), 'valid').max()) / len(rows)

    def alm_glow(self):
        """當前幀，另外兩格頭像有沒有協奏光圈。"""
        frame = getattr(self.task, 'frame', None)
        if frame is None:
            return False
        try:
            others = [self.alm_glow_slot(frame, i) for i in range(3) if i != self.index]
        except Exception as e:
            if not getattr(self.task, '_alm_glow_warned', False):
                self.task._alm_glow_warned = True
                self.logger.warning(f'[愛琳莫] 光圈讀取失敗（{e!r}），只用協奏讀數')
            return False
        lo, hi = min(others), max(others)
        return (lo >= GLOW_BOTH and hi >= GLOW_ONE) or hi >= GLOW_SOLO

    def alm_wait_con(self, time_out, poke=True):
        """等協奏滿（滿了下一位才有變奏）：頭像光圈連 GLOW_CONFIRM 幀，或框架讀數滿。
        poke=True 期間補普攻。回傳 (滿了, 說明字串)。"""
        start = time.time()
        pause0 = self.alm_wave_paused()
        full_confirm = FULL_CONFIRM
        glow_grace = 0.0
        if self.name == 'Linnai':
            full_confirm = self._cfg('lin_con_full_confirm', FULL_CONFIRM)
            glow_grace = self._cfg('lin_con_glow_grace', 0.0)
        samples = []
        glow_hits = 0
        full_hits = 0
        while self.alm_elapsed(start, pause0) < time_out:
            self.task.next_frame()
            self.alm_guard()
            glow_hits = glow_hits + 1 if self.alm_glow() else 0
            full_hits = full_hits + 1 if self.task.is_con_full() else 0
            if glow_hits >= GLOW_CONFIRM and self.task.get_current_con() >= GLOW_CON_MIN:
                self._alm_con_full = True
                return True, f'光圈 {time.time() - start:.2f}s'
            if full_hits >= full_confirm and (not glow_grace or self.alm_elapsed(start, pause0) >= glow_grace):
                self._alm_con_full = True
                return True, f'讀數 {time.time() - start:.2f}s'
            con = self.task.get_current_con()
            if len(samples) < 12:
                samples.append(f'{time.time() - start:.2f}:{con:.2f}')
            if poke:
                self.click()
            self.sleep(0.12, check_combat=False)
        self._alm_con_full = False
        return False, ' '.join(samples)

    def alm_fill_con(self, cap=None):
        """【通用保底：協奏滿才切人】正常流程打完協奏還沒滿 → 不交棒，持續補到滿。
        技能可用就放（補協奏最快），否則普攻。Boss 飛走打不到時就一直等它回來（沒怪／鎖不到
        由 alm_guard 處理：重鎖、等下一隻、真的打完才收手）。超過 CON_HARD_CAP 才放棄照樣交棒。
        11-20 04:25 實測：Boss 飛來飛去，琳奈回路條攢不滿 → 協奏 0.67 就交棒 → 愛彌斯沒變奏、R2 鎖住。"""
        cap = CON_HARD_CAP if cap is None else cap
        start = time.time()
        pause0 = self.alm_wave_paused()
        full_confirm = FULL_CONFIRM
        glow_grace = 0.0
        if self.name == 'Linnai':
            full_confirm = self._cfg('lin_con_full_confirm', FULL_CONFIRM)
            glow_grace = self._cfg('lin_con_glow_grace', 0.0)
        glow_hits = 0
        last_e = 0.0
        last_hook = 0.0
        full_hits = 0
        n_a = n_e = 0
        while time.time() - start < cap:
            self.task.next_frame()
            self.alm_guard()
            glow_hits = glow_hits + 1 if self.alm_glow() else 0
            full_hits = full_hits + 1 if self.task.is_con_full() else 0
            if ((glow_hits >= GLOW_CONFIRM and self.task.get_current_con() >= GLOW_CON_MIN)
                    or (full_hits >= full_confirm
                        and (not glow_grace or self.alm_elapsed(start, pause0) >= glow_grace))):
                self._alm_con_full = True
                return True, f'補滿 {time.time() - start:.1f}s A{n_a} E{n_e}'
            now = time.time()
            hook = getattr(self, 'alm_fill_extra', None)
            if hook is not None and now - last_hook >= 0.6:
                last_hook = now
                hook()
            if now - last_e >= 0.5 and self.resonance_available():
                self.send_resonance_key()
                last_e = now
                n_e += 1
            else:
                self.click()
                n_a += 1
            self.sleep(0.12, check_combat=False)
        self._alm_con_full = False
        return False, f'補 {cap:.0f}s 仍未滿 A{n_a} E{n_e} con{self.task.get_current_con():.2f}'

    def alm_con_before_handoff(self, tl, full, samples, who_next):
        """交棒前的共用收尾：正常等待沒滿就進 alm_fill_con，並記 log。回傳是否滿。"""
        if not full:
            tl.mark(f'con_wait(TIMEOUT)')
            full, samples = self.alm_fill_con()
        tl.mark(f'con({samples})')
        if not full:
            self.logger.info(f'[{self.name}] 協奏補不滿，{who_next}不會有變奏：{samples}')
        return full

    # ---------------- 保底：切人確認與重試 ----------------
    def alm_snap(self, tag, hud=False):
        """【診斷截圖】把當下畫面存到 診斷目錄。只留最新 SNAP_KEEP 張。
        hud=True：只截血條上方的資源列（共鳴率星星／同步率），檔案小、存得快，不拖慢出招。"""
        if not SNAP_ENABLED:
            return
        try:
            self.task.next_frame()
            frame = getattr(self.task, 'frame', None)
            if frame is None:
                return
            if hud:
                H, W = frame.shape[:2]
                s = H / 900
                cx = W / 2
                frame = frame[int(745 * s):int(895 * s), int(cx - 240 * s):int(cx + 240 * s)]
            snap_dir = (os.getenv('OKWW_ALM_SNAP_DIR')
                        or Path(getattr(self.task, 'artifact_directory', None) or '.') / 'alm_shots')
            os.makedirs(snap_dir, exist_ok=True)
            ext = '.png' if hud else '.jpg'     # 整張畫面存 JPG，檔案小很多
            name = time.strftime('%m%d_%H%M%S') + f'_{int(time.time() * 1000) % 1000:03d}_{tag}{ext}'
            ok, buf = cv2.imencode(ext, frame, [cv2.IMWRITE_JPEG_QUALITY, 88] if ext == '.jpg' else [])
            if ok:
                with open(os.path.join(snap_dir, name), 'wb') as f:
                    f.write(buf.tobytes())
                self.logger.info(f'[愛琳莫] 診斷截圖 {name}')
            shots = sorted(x for x in os.listdir(snap_dir) if x.endswith(('.png', '.jpg')))
            for old in shots[:-SNAP_KEEP]:
                os.remove(os.path.join(snap_dir, old))
        except Exception as e:
            self.logger.info(f'[愛琳莫] 診斷截圖失敗（{e!r}）')

    def alm_buff_mark(self, key, at=None):
        """記下 buff 開始的時刻（給 alm_buff_report 算剩餘）。"""
        self.task.__dict__.setdefault('_alm_buf', {})[key] = time.time() if at is None else at

    def alm_buff_report(self, tag):
        """印出此刻各 buff 還剩多少：實際經過（牆鐘）與扣掉演出凍結後的經過。
        遊戲在大招等演出時會時停；buff 是否跟著停計時未確認，所以兩種都印。"""
        b = getattr(self.task, '_alm_buf', {})
        now = time.time()
        parts = []
        for key, dur, name in BUFFS:
            t0 = b.get(key)
            if t0 is None:
                parts.append(f'{name}：沒記到')
                continue
            wall = now - t0
            game = self.time_elapsed_accounting_for_freeze(t0)
            ok_wall = '✓' if wall <= dur else '✗'
            ok_game = '✓' if game <= dur else '✗'
            parts.append(f'{name}：剩 {dur - wall:+.1f}s{ok_wall}（扣演出 {dur - game:+.1f}s{ok_game}）')
        self.logger.info(f'[BUFF] {tag}｜' + '｜'.join(parts))
        stage = getattr(self, '_alm_stage', None)
        if stage is not None:
            stage['buff_reports'].append({'tag': tag, 'details': parts})

    def alm_switch(self, tl, next_phase):
        # 協奏滿交棒 = 觸發延奏，記下延奏 buff 的開始時刻
        if getattr(self, '_alm_con_full', False):
            self.alm_buff_mark(f'{self.name}_outro')
        self._alm_con_full = False
        alm_set_phase(self.task, next_phase, self.logger)
        owner = PHASE_OWNER[next_phase]
        target = next((c for c in self.task.chars if c is not None and c.name == owner), None)
        tl.mark(f'>{owner[:3]}')
        tl.dump()
        self.switch_next_char()
        if target is None or target is self:
            return
        for i in range(SWITCH_RETRIES):
            if self.alm_poll(lambda: self.alm_field_index() == target.index, SWITCH_CONFIRM, guard=False):
                return
            tl.switch_retries += 1
            self.logger.info(f'[愛琳莫] 切 {owner} 沒成功，等 HUD 回來重切 #{i + 1}')
            self.alm_poll(self.alm_hud, 2.0, guard=False)
            self.switch_next_char()

    def alm_wrong_owner(self, phase):
        self.logger.info(f'[愛琳莫] 階段 {phase} 該由 {PHASE_OWNER[phase]} 在場，{self.name} 交棒')
        self.switch_next_char()

    def alm_code_stale(self):
        """已載入的角色程式是不是比硬碟上的舊。框架載入自訂角色時，模組名稱結尾是檔案的 mtime_ns；
        跟現在的檔案 mtime 不同 = 檔案被更新過但還沒重新載入。"""
        try:
            mod = sys.modules.get(type(self).__module__)
            path = getattr(mod, '__file__', None)
            loaded = type(self).__module__.rsplit('_', 1)[-1]
            if not path or not loaded.isdigit():
                return False
            return str(os.stat(path).st_mtime_ns) != loaded
        except Exception:
            return False

    def alm_reload_if_stale(self):
        """【新版自動生效】11-20 05:3x 實測：裝了新版但同一場戰鬥一直延續（暫停再繼續不會重新進戰鬥），
        框架只在進戰鬥時載入角色程式，連兩版都沒生效。段落開頭發現檔案較新就請框架重新載入角色。"""
        t = self.task
        now = time.time()
        if now - getattr(t, '_alm_reload_check_at', 0) < 5.0:
            return False
        t._alm_reload_check_at = now
        stale = [c.name for c in t.chars if c is not None and hasattr(c, 'alm_code_stale') and c.alm_code_stale()]
        if not stale:
            return False
        self.logger.info(f'[愛琳莫] 偵測到新版角色程式（{", ".join(stale)}），重新載入')
        try:
            t.load_chars()
        except Exception as e:
            self.logger.warning(f'[愛琳莫] 重新載入失敗（{e!r}），下次進戰鬥才會生效')
            return False
        return True

    def alm_begin(self):
        """do_perform 開頭共用：判斷階段、是否輪到自己、新的一場先等怪。
        回傳 phase；不該動手時回 None（已處理交棒）。"""
        if alm_in_team(self.task) and not isinstance(self.task.executor.interaction, PostMessageInteraction):
            raise RuntimeError('ALM requires the PostMessage interaction backend')
        if self.alm_reload_if_stale():
            return None     # 角色物件已換成新版，這次先不動，框架下一輪會用新物件呼叫
        self.check_f_on_switch = False
        start_enable_watch(self.task)
        # 段落之間（框架在切人）不算暫停：從這裡重新起算
        self.task.__dict__.setdefault('_alm_g', {})['tick'] = time.time()
        phase = alm_phase(self.task, self.logger)
        if PHASE_OWNER[phase] != self.name:
            self.alm_wrong_owner(phase)
            return None
        if not self.alm_open_fight():
            return None
        return phase

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        if not alm_in_team(self.task):
            return super().get_switch_priority(current_char, has_intro, target_low_con)
        owner = PHASE_OWNER[alm_phase(self.task)]
        return SwitchPriority.MUST if owner == self.name else SwitchPriority.NO
