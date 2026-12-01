"""Custom team runtime for the video text axis, revision 6.12.19-zhezhi-a3-calibration."""
import json
import re
import time
from pathlib import Path
from src.char.Carlotta import Carlotta as NativeCarlotta
from src.char.BaseChar import BaseChar, SwitchPriority
from src.Labels import Labels
from src.task.BaseCombatTask import NotInCombatException
from .axis import Axis, AxisFault, UltEvidence, FinaleReturn
from .hud import read_ammo, read_forte

DIAG_SWITCH_STATE = False
SAMPLE_DETECTORS = False
RELOCK_ON_SWITCH = False  # measured: re-locking on every switch lowers the red-switch rate
APPROACH_BEFORE_BURST = False  # No fixed movement inserted into the reference sequence.
# A1/A2/A3 scale continuous normal-input duration by one/two/three.
# They do not detect combo stages or confirm a completed attack chain.
NORMAL_ATTACK_INPUT_SECONDS = {'ShoreKeeper': 1.2, 'Zhezhi': 2.0, 'Carlotta': 1.3}
R_TOPUP_SECONDS = 8.0
ZHEZHI_EA_NORMAL_SECONDS = .3
ZHEZHI_EA_TOTAL_SECONDS = 2.3
INITIAL_AMMO_SETTLE_SECONDS = .35
CONCERTO_TOPUP_SECONDS = 8.0
MAX_FAILURE_SHOTS = 4
MAX_MILESTONE_SHOTS = 2


class AxisDriver:
    ATTRIBUTE = '_kzs_text_axis'

    def __init__(self, task):
        self.task = task
        self.axis = Axis(getattr(task, '_kzs_rotation_limit', None),
                        startup_only=bool(getattr(task, '_kzs_startup_only', False)))
        self.events = []
        self.target = None
        self.token = tuple(id(c) for c in task.chars if c)
        self.calibration = getattr(task, '_kzs_calibration', False) is True
        budget_key = str(getattr(task, '_kzs_artifacts', None))
        if getattr(task, '_kzs_shot_budget_key', None) != budget_key:
            task._kzs_shot_budget_key = budget_key
            task._kzs_failure_shot_categories = set()
            task._kzs_milestone_shot_categories = set()
        self._failure_shot_categories = task._kzs_failure_shot_categories
        self._milestone_shot_categories = task._kzs_milestone_shot_categories

    @classmethod
    def for_task(cls, task):
        drive = getattr(task, cls.ATTRIBUTE, None)
        token = tuple(id(c) for c in task.chars if c)
        # A faulted axis can never advance again; restarting the challenge must
        # build a fresh one instead of resuming the dead cycle.
        if drive is None or drive.token != token or drive.axis.faulted:
            drive = cls(task)
            setattr(task, cls.ATTRIBUTE, drive)
        return drive

    def char(self, name):
        return next(c for c in self.task.chars if c and c.name == name)

    def event(self, event, **data):
        if 'stage' not in data:
            try:
                data['stage'] = self.axis.stage.name
            except Exception:
                pass
        row = dict(event=event, timestamp=time.time(), **data)
        self.events.append(row)
        root = getattr(self.task, '_kzs_artifacts', None)
        if root:
            with (Path(root)/'axis-events.jsonl').open('a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False)+'\n')

    @staticmethod
    def failure_category(message):
        text = str(message).casefold()
        if 'zhezhi e in ea' in text:
            return 'ea-input'
        if 'ea enhanced state' in text:
            return 'ea-conversion'
        if 'entry animation' in text:
            return 'liberation-entry'
        if 'full r' in text or 'ammo' in text:
            return 'full-liberation'
        if 'white-arrow' in text or 'short swap' in text:
            return 'short-swap'
        if 'concerto' in text or 'outro' in text:
            return 'concerto-handoff'
        return text.split(':', 1)[0][:48] or 'other'

    def shot(self, label, key=False, category=None, kind='milestone', frame=None):
        # Keep raw event evidence complete while limiting expensive PNG capture.
        # Verbose mode is an explicit override for a focused diagnostic run.
        verbose = bool(getattr(self.task, '_kzs_shots', False))
        if not key and not verbose:
            return False
        if key and not verbose:
            category = str(category or label)
            if kind == 'failure':
                seen = self._failure_shot_categories
                budget = MAX_FAILURE_SHOTS
            else:
                seen = self._milestone_shot_categories
                budget = MAX_MILESTONE_SHOTS
            if category in seen:
                self.event('screenshot-skipped', label=label, category=category,
                           reason='representative already captured')
                return False
            if len(seen) >= budget:
                self.event('screenshot-skipped', label=label, category=category,
                           reason='screenshot budget exhausted')
                return False
        root = getattr(self.task, '_kzs_artifacts', None)
        if root:
            import cv2
            path = Path(root)/(str(time.time_ns())+'-'+label+'.png')
            if not cv2.imwrite(str(path), self.task.frame if frame is None else frame):
                self.event('screenshot-failed', label=label, category=category)
                return False
            if key and not verbose:
                seen.add(category)
            self.event('screenshot', label=label, image=str(path))
            return True
        return False

    def release(self):
        self.task.mouse_up()

    def cooldown(self, name):
        """Normalize only impossible negative OCR cache values, not elapsed CD.

        The framework may parse an OCR leading dash as a minus sign. Its raw
        cache is distinct from get_cd(), whose elapsed result may validly be
        negative after cooldown expires.
        """
        getter = self.task.get_cd
        value = float(getter(name) or 0)
        actor = self.current_actor()
        caches = getattr(self.task, 'cds', None)
        cached = caches.get(actor.index) if actor is not None and isinstance(caches, dict) else None
        raw = cached.get(name) if isinstance(cached, dict) else None
        if isinstance(raw, (int, float)) and raw < 0:
            cached[name] = -raw
            corrected = float(getter(name) or 0)
            self.event('cooldown-ocr-sign-corrected', role=actor.name, skill=name,
                       raw=raw, before=value, after=corrected, cache_time=cached.get('time'))
            return corrected
        return value

    def resume_combat(self, timeout=12):
        """Wait out the gap after the boss dies and the next wave spawns.

        Every sleep goes through here: the framework raises
        NotInCombatException the moment the target disappears, which used to
        fault the whole axis mid-rotation.
        """
        deadline = time.monotonic()+timeout
        while time.monotonic() < deadline:
            try:
                if self.task.in_combat():
                    # Combat-end hooks may clear the shared driver between
                    # waves; a resumed action still owns this same axis.
                    self.token = tuple(id(c) for c in self.task.chars if c)
                    setattr(self.task, self.ATTRIBUTE, self)
                    self.event('combat-resumed', waited=round(time.monotonic()-(deadline-timeout), 2))
                    return True
            except Exception:
                pass
            self.task.next_frame()
            time.sleep(.2)
        return False

    def sample(self):
        """Record the readiness detectors and Carlotta's E cooldown.

        The E cooldown is what her enhanced heavy is supposed to shave, so the
        curve around a heavy says whether that heavy was the enhanced one.
        """
        if not (SAMPLE_DETECTORS or getattr(self.task, '_kzs_diagnostics', False)):
            return
        now = time.monotonic()
        actor = self.current_actor()
        if actor is None:
            return
        # Cooldown reads are expensive, so they get their own slower throttle.
        if now - getattr(self, '_last_cd_sample', 0.0) >= .4:
            self._last_cd_sample = now
            try:
                self.event('cd-sample', role=actor.name,
                           cd=round(float(self.cooldown('resonance') or 0), 1))
            except Exception:
                pass
        if now - getattr(self, '_last_sample', 0.0) < .15:
            return
        self._last_sample = now
        try:
            self.event('sample', role=actor.name,
                       con=round(float(self.task.get_current_con() or 0), 3),
                       forte=bool(actor.is_mouse_forte_full()),
                       blue=(bool(actor.resonance_blue())
                             if callable(getattr(actor, 'resonance_blue', None)) else None))
        except Exception:
            pass

    def sleep(self, seconds):
        try:
            self.task.sleep(seconds)
            self.task.next_frame()
        except NotInCombatException:
            if not self.resume_combat():
                raise
        self.sample()

    def wait_for(self, predicate, timeout, poll=.06):
        """Bounded wait for a detector; never pads the axis with extra actions."""
        deadline = time.monotonic()+timeout
        while True:
            if predicate():
                return True
            if time.monotonic() >= deadline:
                return False
            self.sleep(poll)

    def require(self, condition, message, strict=False):
        if not condition:
            self.shot('failure', key=True,
                      category=self.failure_category(message), kind='failure')
            # Calibration mode turns evidence checks into log lines, which also
            # silently disabled the concerto gates. Structural rules must hold
            # even while calibrating, so they pass strict=True.
            if self.calibration and not strict:
                self.event('unverified-action', reason=message)
                return False
            raise AxisFault(message)
        return True

    def select(self, name):
        target = self.char(name)
        self.target = name
        deadline = time.monotonic()+6
        last = -1
        animation_seen = False
        while time.monotonic() < deadline:
            hud, index, _ = self.task.in_team()
            if not hud and last >= 0:
                animation_seen = True
            if hud and index == target.index:
                for c in self.task.chars:
                    if c:
                        c.is_current_char = c.index == index
                # A CD result from the outgoing character must not survive the
                # role-flag change within the same captured scene.
                self.task.reset_scene()
                self.target = None
                return animation_seen
            if time.monotonic()-last >= .3:
                self.task.send_key(target.index+1)
                last = time.monotonic()
            self.task.next_frame()
        raise AxisFault('Switch not observed: '+name)

    def current_actor(self):
        """The character actually on the field right now."""
        try:
            for char in self.task.chars:
                if char and getattr(char, 'is_current_char', False):
                    return char
        except Exception:
            pass
        return None

    def ensure_control(self, timeout=0.9):
        """Confirm the freshly switched character is actually taking input.

        A short swap returns control a few hundred ms after the icon changes,
        and everything sent in that window is discarded -- measured: the first
        3A of the startup landed nothing (concerto 0.00) while the same string
        2.3s later scored 0.22. Probe until a hit visibly registers.
        """
        actor = self.current_actor()
        if actor is None:
            return False
        base = float(self.task.get_current_con() or 0)
        if base >= .90:
            # Already full: no hit can raise it, so a probe would only burn time.
            return True
        started = time.monotonic()
        while time.monotonic()-started < timeout:
            actor.normal_attack()
            self.sleep(.22)
            if float(self.task.get_current_con() or 0) > base + 0.004:
                self.event('control-confirmed', seconds=round(time.monotonic()-started, 2))
                return True
        self.event('control-unconfirmed', seconds=round(time.monotonic()-started, 2))
        return False

    def fill_shorekeeper_concerto(self, actor):
        """At her prescribed outro boundary, confirm full or add locked normals."""
        started = time.monotonic()
        deadline = started + CONCERTO_TOPUP_SECONDS
        before = None
        value = 0.0
        stable = 0
        attacks = 0
        locked = False
        reason = 'timeout'
        try:
            self.task.next_frame()
            while True:
                hud, slot, _ = self.task.in_team()
                if not hud or slot != actor.index:
                    reason = 'active-character-not-confirmed'
                    return False
                value = float(self.task.get_current_con() or 0)
                if before is None:
                    before = value
                # The framework reserves 0.99 for a ring it cannot confirm full.
                stable = stable + 1 if value >= 1.0 else 0
                if stable >= 2:
                    reason = 'full'
                    return True
                if time.monotonic() >= deadline:
                    return False
                if value < 1.0:
                    if not locked:
                        locked_before = bool(self.task.has_target())
                        if not locked_before:
                            self.task.middle_click(after_sleep=0)
                            self.task.sleep(.15)
                            self.task.next_frame()
                        locked = bool(self.task.has_target())
                        self.event('shorekeeper-concerto-target-lock',
                                   locked_before=locked_before, locked_after=locked,
                                   middle_click_sent=not locked_before)
                        if not locked:
                            reason = 'target-not-locked'
                            return False
                        # Reconfirm current actor and resource after locking.
                        continue
                    actor.normal_attack()
                    attacks += 1
                self.task.sleep(min(.06 if value >= 1.0 else .28,
                                    max(0, deadline-time.monotonic())))
                self.task.next_frame()
        except NotInCombatException:
            reason = 'combat-ended'
            raise
        finally:
            self.event('shorekeeper-concerto-topup', role=actor.name,
                       before=before, after=value, normal_inputs=attacks,
                       full_confirmed=stable >= 2, full_frames=stable, reason=reason,
                       seconds=round(time.monotonic()-started, 2))

    def topup_zhezhi_outro(self, actor):
        """One currently available E at the outro boundary; never add normals."""
        self.task.next_frame()
        hud, slot, _ = self.task.in_team()
        self.require(hud and slot == actor.index,
                     'Zhezhi outro top-up active character not confirmed', strict=True)
        before = float(self.task.get_current_con() or 0)
        if before >= 1.0:
            return before
        cooldown = self.cooldown('resonance')
        blue = bool(actor.resonance_blue())
        ready = blue or (cooldown <= .3 and bool(actor.resonance_available()))
        if ready:
            actor.send_resonance_key(down_time=.06)
            self.sleep(.22)
        after = float(self.task.get_current_con() or 0)
        self.event('zhezhi-outro-E-topup', before=before, after=after,
                   E_inputs=int(ready), normal_inputs=0, blue_before=blue,
                   cooldown_before=cooldown,
                   reason='E-input-sent' if ready else 'E-unavailable',
                   full_confirmed=after >= 1.0)
        return after

    def handoff(self, name, outro):
        con = float(self.task.get_current_con() or 0)
        actor = self.current_actor()
        shore_outro = outro and actor is not None and actor.name == 'ShoreKeeper'
        def is_ready():
            value = float(self.task.get_current_con() or 0)
            return value >= 1.0
        full = is_ready()
        if shore_outro:
            full = self.fill_shorekeeper_concerto(actor)
            con = float(self.task.get_current_con() or 0)
        elif outro and not full and actor is not None and actor.name == 'Zhezhi':
            con = self.topup_zhezhi_outro(actor)
            full = is_ready()
        if outro and not shore_outro and not full and con >= .8:
            # The burst's last hit may still be resolving. Wait for the bar to
            # actually fill; padding with normals would break the reference axis.
            if self.wait_for(is_ready, .8):
                full = True
                con = float(self.task.get_current_con() or 0)
        if outro:
            # A timed-out Shorekeeper top-up cannot silently cut away and lose
            # the very outro this recovery is intended to guarantee.
            self.require(full, 'Required outro has incomplete concerto: '+str(con),
                         strict=shore_outro)
        else:
            self.require(not full, 'White-arrow short swap would consume an outro')
        self.shot('handoff-'+name)
        animation_waited = self.select(name)
        target = self.char(name)
        target.has_intro = full
        # Both waits protect the same incoming control window. The native
        # 0.9s intro protection already contains the 0.35s control settle; adding
        # them serially extended every unobserved intro to 1.25s.
        settle = .35
        if full and not animation_waited:
            settle = max(settle, target.intro_motion_freeze_duration)
        started_settle = time.monotonic()
        self.sleep(settle)
        self.event('handoff-settle', to=name, full=full,
                   animation_observed=animation_waited, requested_seconds=settle,
                   actual_seconds=round(time.monotonic()-started_settle, 3))
        if RELOCK_ON_SWITCH:
            # Failure frames show the new character swinging metres away from the
            # boss. Middle click is the framework's own "acquire target" input,
            # so re-lock on every handoff instead of trusting the old facing.
            try:
                self.task.middle_click()
            except Exception:
                pass
        self.event('handoff', to=name, requested_outro=outro, actual_outro=full, concerto=con)
        if DIAG_SWITCH_STATE or getattr(self.task, '_kzs_diagnostics', False):
            # The HUD only shows the on-field character's skills, so this is the
            # one moment her liberation readiness is readable.
            try:
                self.event('switch-state', to=name,
                           con=round(float(self.task.get_current_con() or 0), 2),
                           lib=bool(target.liberation_available()))
            except Exception:
                pass

    def f_break_prompt_visible(self):
        """Detect the boss-break prompt; reject the unrelated pickup-F prompt."""
        # f_break_full is the top harmony gauge, not the centered F key.
        box = self.task.box_of_screen(.2, .2, .75, .8, hcenter=True, vcenter=True)
        found = self.task.find_one('f_break', box=box, target_height=720)
        return bool(found and not self.task.is_pick_f())

    def try_break(self, actor):
        """Tap F only after two fresh safe-point detections; verify prompt removal."""
        prompt_frames = []
        for index in range(2):
            self.task.next_frame()
            prompt_frames.append(bool(self.f_break_prompt_visible()))
            if index == 0:
                time.sleep(.12)
        if not all(prompt_frames):
            self.event('f-break-check', role=actor.name,
                       prompt_frames=prompt_frames, input_sent=False)
            return False

        harmony_before = bool(self.task.find_one(Labels.f_break_full, threshold=.92))
        input_count = 0
        prompt_after = True
        for _ in range(3):
            self.task.send_key('f', after_sleep=.06)
            input_count += 1
            time.sleep(.3)
            self.task.next_frame()
            prompt_after = bool(self.f_break_prompt_visible())
            if not prompt_after:
                break
        # Let the finisher finish before reading the post-input UI or issuing EE.
        time.sleep(1.6)
        self.task.next_frame()
        settle_deadline = time.monotonic() + 2.4
        hud_after = bool(self.task.in_team()[0])
        while not hud_after and time.monotonic() < settle_deadline:
            time.sleep(.1)
            self.task.next_frame()
            hud_after = bool(self.task.in_team()[0])
        prompt_after = bool(self.f_break_prompt_visible())
        harmony_after = bool(self.task.find_one(Labels.f_break_full, threshold=.92))
        confirmed = hud_after and not prompt_after and harmony_before and not harmony_after
        self.event('f-break', role=actor.name, prompt_frames=prompt_frames,
                   input_count=input_count, prompt_after=prompt_after,
                   harmony_before=harmony_before, harmony_after=harmony_after,
                   hud_after=hud_after,
                   strictly_confirmed=confirmed)
        self.shot('f-break-after', key=True, category='f-break-after', kind='milestone')
        if not confirmed:
            self.event('unverified-action', reason='F-break consumption not confirmed by prompt/gauge/HUD')
        return confirmed

    def normal_hits(self, actor, count, interval=.28):
        """Send a counted A string without flooding clicks through the chain."""
        for _ in range(count):
            actor.normal_attack()
            self.sleep(interval)

    def normal_to_full(self, actor, timeout=2.8):
        deadline = time.monotonic()+timeout
        while not actor.is_mouse_forte_full() and time.monotonic() < deadline:
            actor.normal_attack()
            self.sleep(.28)
        self.require(bool(actor.is_mouse_forte_full()), actor.name+' forte did not fill')

    def top_up_liberation(self, actor, event_prefix='r-energy'):
        """At a prescribed R boundary, add locked normals until R is ready."""
        started = time.monotonic()
        deadline = started + R_TOPUP_SECONDS
        ready_before = None
        ready = False
        attacks = 0
        lock_checked = False
        reason = 'timeout'
        try:
            while True:
                hud, slot, _ = self.task.in_team()
                if not hud or slot != actor.index:
                    reason = 'active-character-not-confirmed'
                    break
                self.cooldown('liberation')  # Correct the raw cache before native availability uses it.
                ready = bool(actor.liberation_available())
                if ready_before is None:
                    ready_before = ready
                if ready:
                    reason = 'ready'
                    break
                if time.monotonic() >= deadline:
                    break
                # A dim R on cooldown is not evidence of missing energy.
                if not self.task.has_cd('liberation'):
                    if not lock_checked:
                        locked_before = bool(self.task.has_target())
                        locked_after = locked_before
                        if not locked_before:
                            self.task.middle_click(after_sleep=0)
                            self.task.sleep(.15)
                            self.task.next_frame()
                            locked_after = bool(self.task.has_target())
                        self.event(event_prefix + '-target-lock', role=actor.name,
                                   locked_before=locked_before,
                                   locked_after=locked_after,
                                   middle_click_sent=not locked_before)
                        lock_checked = True
                        if not locked_after:
                            reason = 'target-not-locked'
                            break
                        # Recheck HUD and R readiness on the refreshed frame.
                        continue
                    actor.normal_attack()
                    attacks += 1
                self.task.sleep(max(0, min(.28, deadline - time.monotonic())))
                self.task.next_frame()
        except NotInCombatException:
            reason = 'combat-ended'
            raise
        finally:
            self.event(event_prefix + '-topup', role=actor.name, ready_before=ready_before,
                       ready_after=ready, normal_inputs=attacks, reason=reason,
                       seconds=round(time.monotonic() - started, 2))
        return ready

    def heavy(self, actor):
        """Use one bounded hold; Carlotta releases after observed forte consumption."""
        if actor.name == 'Carlotta':
            self.wait_for(lambda: bool(actor.is_mouse_forte_full()), .9)
        forte_before = bool(actor.is_mouse_forte_full())
        try:
            stage_name = self.axis.stage.name
        except Exception:
            stage_name = None
        try:
            cd_before = round(float(self.cooldown('resonance') or 0), 1)
        except Exception:
            cd_before = None
        self.shot(actor.name+'-heavy-before')
        self.task.mouse_down()
        # Native heavy_click_forte waits for consumption, up to 2s. E entering
        # cooldown does not guarantee its recovery animation has finished.
        dynamic = actor.name in ('Carlotta', 'ShoreKeeper') and forte_before
        if dynamic:
            hold_seconds = 2.0 if actor.name == 'Carlotta' else 1.0
        else:
            hold_seconds = 1.5 if actor.name == 'Carlotta' else .6
        # Shorekeeper releases at the first fresh consumption frame to avoid
        # continuing the hold into her butterfly state. This is the same Z,
        # never a second heavy or a repeated attempt.
        consumption_frames = 2 if actor.name == 'Carlotta' else 1
        started_hold = time.monotonic()
        held = 0.0
        consumed_at = None
        missing_frames = 0
        try:
            while time.monotonic()-started_hold < hold_seconds:
                self.task.sleep(.06 if dynamic else .1)
                self.task.next_frame()
                if dynamic:
                    hud, slot, _ = self.task.in_team()
                    if hud and slot == actor.index and not actor.is_mouse_forte_full():
                        missing_frames += 1
                    else:
                        missing_frames = 0
                    if missing_frames >= consumption_frames:
                        consumed_at = round(time.monotonic()-started_hold, 2)
                        break
        finally:
            held = round(time.monotonic()-started_hold, 2)
            self.release()
        consumed = dynamic and consumed_at is not None
        self.sleep(.08 if consumed else .3)
        self.shot(actor.name+'-heavy-released')
        forte_after = bool(actor.is_mouse_forte_full())
        try:
            cd_after = round(float(self.cooldown('resonance') or 0), 1)
        except Exception:
            cd_after = None
        refund = (round(cd_before-cd_after-(time.monotonic()-started_hold), 2)
                  if cd_before is not None and cd_after is not None else None)
        # The reference queues R into the enhanced heavy. Only shorten its
        # release recovery after both resource consumption and the expected
        # cooldown refund have been seen; an uncertain read keeps the old wait.
        fast_release = (actor.name == 'Carlotta' and consumed and not forte_after
                        and refund is not None and refund >= 5.0)
        if consumed and not fast_release:
            self.sleep(.22)
        self.event('heavy-input', role=actor.name, stage=stage_name,
                   forte_before=forte_before, cd_before=cd_before,
                   forte_after=forte_after, consumed_at=consumed_at,
                   cd_after=cd_after, held=held,
                   extra_cd_reduction=refund, fast_release=fast_release,
                   post_release_seconds=.10 if fast_release else .45,
                   verified=False)
        if dynamic and consumed_at is None:
            self.require(False, '%s heavy forte consumption not observed within %.1fs hold'
                         % (actor.name, hold_seconds))
        # The refund lands during the hold, so a long settle after it is wasted
        # time; a short beat is enough to let the release frame play.
        self.sleep(.02 if fast_release else .15)

    def skill(self, actor, double=False, ready_timeout=2.0):
        before = float(self.cooldown('resonance') or 0)
        readiness_wait = 0.0
        if before > .3:
            cooldown_before_wait = before
            started_wait = time.monotonic()
            self.wait_for(lambda: float(self.cooldown('resonance') or 0) <= .3,
                          timeout=ready_timeout, poll=.08)
            readiness_wait = round(time.monotonic()-started_wait, 2)
            before = float(self.cooldown('resonance') or 0)
            self.event('skill-readiness-wait', role=actor.name,
                       cooldown_before=round(cooldown_before_wait, 2),
                       cooldown_after=round(before, 2), waited=readiness_wait,
                       ready=before <= .3)
        self.require(before <= .3, actor.name+' E still on cooldown')
        if double:
            cast = actor.click_resonance(send_click=False, time_out=2)
            self.require(bool(cast[0] if isinstance(cast, tuple) else cast), actor.name+' EE sequence did not start')
        else:
            actor.send_resonance_key(down_time=.06)
        self.sleep(.22)
        after = self.cooldown('resonance')
        self.require(after > .5, actor.name+' E input did not start cooldown')
        self.event('skill-input', role=actor.name, mode='native-EE' if double else 'E', cooldown=after,
                   evidence='cooldown; second stage checked by subsequent resource/action evidence')

    def ensure_target(self, timeout=12):
        """Wait for a live target before a burst.

        When the boss dies mid-rotation the ult would fire into nothing, so
        hold the press until the next wave is actually on the field.
        """
        if self.task.in_combat():
            return True
        waited = time.monotonic()
        deadline = waited+timeout
        while time.monotonic() < deadline:
            self.task.next_frame()
            if self.task.in_combat():
                self.event('target-back', waited=round(time.monotonic()-waited, 2))
                return True
            time.sleep(.2)
        return False

    def collect_entry_ammo(self, actor, action):
        """Read existing frames during one native entry attempt, without inputs.

        The observer starts only after a native R request and its HUD hide.
        Wrappers preserve return values/calls and are removed in every exit.
        """
        if getattr(self, '_entry_probe_active', False):
            raise AxisFault('Nested R entry observer')
        executor = getattr(self.task, 'executor', None)
        if executor is None or not callable(getattr(executor, 'nullable_frame', None)):
            return action(), []
        box = self.ult_counter_box()
        original_team = self.task.in_team
        original_send = actor.send_liberation_key
        saved = [(obj, name, name in obj.__dict__, obj.__dict__.get(name))
                 for obj, name in ((self.task, 'in_team'), (actor, 'send_liberation_key'))]
        sent = False
        hidden = False
        previous_frame = None
        samples = []
        errors = 0
        overhead = 0.0

        def observe_team(*args, **kwargs):
            nonlocal hidden, previous_frame, errors, overhead
            state = original_team(*args, **kwargs)
            if sent and not state[0]:
                hidden = True
            if sent and hidden:
                started = time.monotonic()
                try:
                    frame = executor.nullable_frame()
                    if frame is not None and frame is not previous_frame:
                        previous_frame = frame
                        reading = read_ammo(box.crop_frame(frame), details=True)
                        counter = reading['counter']
                        if counter is not None and (not samples or samples[-1]['counter'] != counter):
                            samples.append(dict(counter=counter, score=reading['score'],
                                                margin=reading['margin'], observed_at=time.time(),
                                                hud=bool(state[0]), source='native-entry-existing-frame'))
                except Exception:
                    errors += 1  # A diagnostic read cannot abort the native cast.
                overhead += time.monotonic()-started
            return state

        def observe_send(*args, **kwargs):
            nonlocal sent
            result = original_send(*args, **kwargs)
            sent = True  # Method returned; not a claim of physical input success.
            return result

        self._entry_probe_active = True
        try:
            self.task.in_team = observe_team
            actor.send_liberation_key = observe_send
            result = action()
        finally:
            for obj, name, existed, value in reversed(saved):
                if existed:
                    setattr(obj, name, value)
                else:
                    delattr(obj, name)
            self._entry_probe_active = False
        for sample in samples:
            self.event('R-entry-ammo', attempt_confirmed=bool(result), **sample)
        self.event('R-entry-observer', errors=errors, seconds=round(overhead, 4),
                   distinct_reads=len(samples), attempt_confirmed=bool(result))
        prefix = [sample['counter'] for sample in samples]
        return result, prefix if result and prefix and prefix[0] == 4 else []

    def liberation(self, actor, entry_ammo=False):
        self.ensure_target()
        started = time.monotonic()
        initial_cd = float(self.cooldown('liberation') or 0)
        if actor.name == 'ShoreKeeper':
            deadline = time.monotonic()+5
            while self.cooldown('liberation') > .2 and time.monotonic() < deadline:
                self.sleep(.1)
        cd_wait = time.monotonic()-started
        # Record readiness without inserting normals before the video's R.
        ready_before = bool(actor.liberation_available())
        ready_wait_started = time.monotonic()
        if not ready_before:
            self.wait_for(lambda: bool(actor.liberation_available()), timeout=.8, poll=.1)
        topup = round(time.monotonic()-ready_wait_started, 2) if not ready_before else 0.0
        ready_after = bool(actor.liberation_available())
        try:
            cooldown_ready = bool(actor.liberation_available(check_color=False))
        except Exception:
            cooldown_ready = None
        try:
            icon_white = round(float(actor.current_liberation()), 4)
        except Exception:
            icon_white = None
        self.event('r-readiness-state', role=actor.name, color_ready=ready_after,
                   cooldown_ready=cooldown_ready, icon_white=icon_white,
                   cooldown=round(float(self.cooldown('liberation') or 0), 2))
        self.event('r-topup', role=actor.name, before=ready_before,
                   after=ready_after, seconds=topup)
        self.shot(actor.name+'-R-before', key=False)
        # Bypass Carlotta's override: native BaseChar owns one entry cinematic.
        # 被 BOSS 打断时这一按会被吞掉（实测能量与 CD 都正常、入场却没出现），
        # 不做实时闪避就只能重按兜底。
        cast = False
        attempts = 0
        self._entry_ammo_prefix = []
        while attempts < 2 and not cast:
            attempts += 1
            cast_action = lambda: BaseChar.click_liberation(actor, send_click=False, click_f=False, wait_if_cd_ready=.6)
            if entry_ammo:
                cast, prefix = self.collect_entry_ammo(actor, cast_action)
                self._entry_ammo_prefix = prefix if cast else []
            else:
                cast = cast_action()
            if not cast and attempts < 2:
                # The HUD can show the R ring lit while liberation_available()
                # remains false. Retry the same prescribed input once after a
                # short settle instead of letting the stale readiness gate
                # suppress recovery; both attempts remain explicitly logged.
                self.sleep(.25)
        self.event('r-timing', role=actor.name, initial_cd=round(initial_cd, 2),
                   cd_wait=round(cd_wait, 2), press=round(time.monotonic()-started-cd_wait, 2),
                   topup=topup, attempts=attempts, confirmed=bool(cast))
        self.require(bool(cast), actor.name+' R entry animation not confirmed')
        self.event('R-entry', role=actor.name, confirmed=bool(cast), attempts=attempts)
        self.shot(actor.name+'-R-entry-after', key=False)
        return bool(cast)

    def ult_counter_box(self):
        # Read the counter badge independently of cooldown OCR (which can misread 4/3/2/1 as seconds).
        x = self.task._cd_ocr_relative_x
        box = self.task.box_of_screen(x(1771/1920), 923/1080, x(1798/1920), 946/1080,
                                      name='kzs_R_ammo')
        return box

    def ult_counter(self):
        self._last_ammo_read = read_ammo(self.ult_counter_box().crop_frame(self.task.frame), details=True)
        return self._last_ammo_read['counter']

    def zhezhi_forte(self):
        box = self.task.box_of_screen_scaled(5120, 2880, 2164, 2675, 2900, 2685,
                                              name='kzs_prepare_forte', hcenter=True)
        return read_forte(box.crop_frame(self.task.frame))

    def observe_existing_frames(self, action, observer):
        """Observe frames acquired inside a blocking call, without capturing.

        Restore the exact executor override even when input is cancelled. A
        diagnostic read failure cannot replace the action's return/exception.
        """
        executor = getattr(self.task, 'executor', None)
        if (executor is None or not callable(getattr(executor, 'next_frame', None))
                or not callable(getattr(executor, 'nullable_frame', None))):
            return action()
        original = executor.next_frame
        existed = 'next_frame' in executor.__dict__
        previous = executor.__dict__.get('next_frame')
        observing = False
        previous_frame = None
        errors = 0

        def next_frame(*args, **kwargs):
            nonlocal observing, previous_frame, errors
            result = original(*args, **kwargs)
            if not observing:
                observing = True
                try:
                    frame = executor.nullable_frame()
                    if frame is not None and frame is not previous_frame:
                        previous_frame = frame
                        observer(frame)
                except Exception:
                    errors += 1
                finally:
                    observing = False
            return result

        try:
            executor.next_frame = next_frame
            return action()
        finally:
            if existed:
                executor.next_frame = previous
            else:
                del executor.next_frame
            if errors:
                self.event('R-internal-observer-errors', count=errors)

    def complete_zhezhi_ea(self, actor):
        """Finish the same prescribed A before EEE, with a finite budget."""
        started = time.monotonic()
        deadline = started + ZHEZHI_EA_TOTAL_SECONDS
        actor.continues_normal_attack(ZHEZHI_EA_NORMAL_SECONDS)
        zero_since = None
        zero_frames = 0
        extra_normals = 0
        last_normal = -1.
        prior = None
        previous_frame = None
        consumption_confirmed = False
        blue = False
        forte = None
        reason = 'timeout'
        while True:
            self.task.next_frame()
            executor = getattr(self.task, 'executor', None)
            frame = (executor.nullable_frame() if executor is not None
                     and callable(getattr(executor, 'nullable_frame', None)) else None)
            fresh = frame is None or frame is not previous_frame
            previous_frame = frame
            hud, slot, _ = self.task.in_team()
            if hud and slot != actor.index:
                self.require(False, 'Zhezhi EA active character changed', strict=True)
            now = time.monotonic()
            if hud and slot == actor.index:
                forte = actor.judge_forte()
                blue = bool(actor.resonance_blue())
                state = (forte, blue)
                if state != prior:
                    self.event('ea-resource-state', forte=forte, blue=blue,
                               elapsed=round(now-started, 3))
                    prior = state
                if forte == 0 and blue:
                    if zero_since is None and fresh:
                        zero_since = now
                    if fresh:
                        zero_frames += 1
                    if zero_frames >= 2 and zero_since is not None and now-zero_since >= .12:
                        consumption_confirmed = True
                        reason = 'resource-consumed'
                        break
                else:
                    zero_since = None
                    zero_frames = 0
                if now >= deadline:
                    break
                if forte > 0 and now-last_normal >= .15:
                    actor.normal_attack()
                    extra_normals += 1
                    last_normal = now
            else:
                zero_since = None
                zero_frames = 0
            if time.monotonic() >= deadline:
                break
            self.task.sleep(min(.06, max(0, deadline-time.monotonic())))
        self.event('ea-resource-recovery', initial_normal_seconds=ZHEZHI_EA_NORMAL_SECONDS,
                   total_budget=ZHEZHI_EA_TOTAL_SECONDS, extra_normals=extra_normals,
                   forte_after=forte, blue=blue, zero_frames=zero_frames,
                   consumption_confirmed=consumption_confirmed, reason=reason,
                   seconds=round(time.monotonic()-started, 3))
        return blue, consumption_confirmed

    def full_liberation(self, actor):
        probe_started = time.monotonic()
        self._entry_ammo_prefix = []
        entered = self.liberation(actor, entry_ammo=True)
        if not entered:
            self.event('R-sequence-not-started', role=actor.name,
                       reason='R entry was not confirmed; shell input sequence skipped')
            self.require(False, 'Carlotta R entry not confirmed; shell inputs skipped')
            return False
        evidence = UltEvidence()
        for counter in self._entry_ammo_prefix:
            evidence.observe(counter, 0, False)
            self.event('R-ammo-observed', remaining=counter, source='confirmed-entry-prefix')
        deadline = time.monotonic()+11
        prior = None
        prior_state = None
        polls = 0
        wave_resumes = 0
        # The finale can start before the three readable no-ammo samples have
        # armed the end candidate. Keep its observation across both phases;
        # only the ordered four shells may arm this observer, never the entry.
        finale_return = FinaleReturn(getattr(actor, 'index', None))
        internal_state = None
        internal_hidden_since = None
        internal_hidden_frame = None
        finale_frame = None
        finale_ready = False
        initial_settle_started = time.monotonic()
        initial_settle_deadline = initial_settle_started + INITIAL_AMMO_SETTLE_SECONDS
        initial_fire_started = bool(evidence.observed)
        initial_uncertain_frame = None

        def observe_finale(counter, hud, slot, frame=None):
            nonlocal finale_frame, finale_ready
            if frame is None:
                executor = getattr(self.task, 'executor', None)
                if executor is not None and callable(getattr(executor, 'nullable_frame', None)):
                    frame = executor.nullable_frame()
            # Internal and outer observers can read the same cached image.
            # Such a read cannot supply another stable return frame.
            if frame is not None and frame is finale_frame:
                return finale_ready
            finale_frame = frame
            finale_ready = finale_return.observe(counter, hud, slot, time.monotonic())
            return finale_ready

        def observe_internal(frame):
            nonlocal internal_state, internal_hidden_since, internal_hidden_frame
            if evidence.observed != [4, 3, 2, 1]:
                return
            hud, slot, _ = self.task.in_team()
            reading = read_ammo(self.ult_counter_box().crop_frame(frame), details=True)
            counter = reading['counter']
            state = (bool(hud), slot, counter)
            now = time.monotonic()
            observe_finale(counter, bool(hud), slot, frame)
            if state != internal_state:
                self.event('R-internal-state-change', hud=bool(hud), slot=slot,
                           counter=counter, elapsed=round(now-probe_started, 3),
                           score=reading['score'], margin=reading['margin'])
                internal_state = state
            if not hud and counter is None:
                if internal_hidden_since is None:
                    internal_hidden_since = now
                if internal_hidden_frame is None and now-internal_hidden_since >= .6:
                    internal_hidden_frame = frame.copy()
            else:
                internal_hidden_since = None

        def capture_tick():
            self.task.sleep(.06)
            self.task.next_frame()

        def tick(phase):
            nonlocal deadline, wave_resumes
            tick_started = time.monotonic()
            try:
                self.observe_existing_frames(capture_tick, observe_internal)
            except NotInCombatException:
                if wave_resumes >= 2:
                    raise
                gap_started = time.monotonic()
                if not self.resume_combat():
                    raise
                waited = time.monotonic()-gap_started
                deadline += waited
                wave_resumes += 1
                self.event('R-wave-resumed', phase=phase, waited=round(waited, 3),
                           resumes=wave_resumes, ammo=evidence.observed.copy())
                self.task.next_frame()
            finally:
                duration = time.monotonic()-tick_started
                if duration > .5:
                    self.event('R-slow-tick', phase=phase, seconds=round(duration, 3))

        def observe_state(phase):
            nonlocal prior_state, polls
            hud, slot, _ = self.task.in_team()
            counter = self.ult_counter()
            polls += 1
            state = (phase, counter, bool(hud), slot)
            if state != prior_state:
                reading = getattr(self, '_last_ammo_read', {})
                self.event('R-state-change', phase=phase, counter=counter,
                           hud=bool(hud), slot=slot, poll=polls,
                           elapsed=round(time.monotonic()-probe_started, 3),
                           score=reading.get('score'), margin=reading.get('margin'),
                           read_reason=reading.get('reason', 'not-recorded'))
                prior_state = state
            return bool(hud), slot, counter

        while time.monotonic() < deadline:
            # The ammo badge keeps its position while the team HUD hides during
            # the cinematic, so sample it every frame instead of gating on hud.
            hud, slot, counter = observe_state('ammo-loop')
            if not initial_fire_started:
                if counter is None and time.monotonic() < initial_settle_deadline:
                    # Do not shoot away an unreadable initial 4 while the HUD
                    # is still fading in. An already observed prefix needs no wait.
                    frame = getattr(self.task, 'frame', None)
                    if initial_uncertain_frame is None and frame is not None:
                        initial_uncertain_frame = frame.copy()
                    tick('initial-ammo-settle')
                    continue
                self.event('R-initial-ammo-settle', counter=counter,
                           seconds=round(time.monotonic()-initial_settle_started, 3),
                           budget=INITIAL_AMMO_SETTLE_SECONDS)
                if counter != 4 and initial_uncertain_frame is not None:
                    self.shot('R-initial-uncertain', key=True, kind='failure',
                              category='R-initial-ammo', frame=initial_uncertain_frame)
                initial_fire_started = True
            if counter is not None and counter != prior:
                self.event('R-ammo-observed', remaining=counter)
                prior = counter
            # UltEvidence uses the ammo sequence/HUD, not cooldown OCR. Avoid
            # blocking every shot on an unused OCR result.
            end_candidate = evidence.observe(counter, 0, hud)
            if evidence.observed == [4, 3, 2, 1]:
                observe_finale(counter, hud, slot)
            if end_candidate:
                self.event('R-end-candidate', elapsed=round(time.monotonic()-probe_started, 3),
                           ammo=evidence.observed, stable=evidence.stable,
                           hud=hud, slot=slot)
                # The counter only reaches 1 after the fourth shell, but the ult
                # has six segments in total (cast + four shells + the finale).
                # Returning here cut the finale off, so hold the window open.
                cast_held = 0
                guard_started = time.monotonic()
                guard_hud_hidden = False
                guard_hud = hud
                r_requests = 0
                first_r_elapsed = None
                use_r_trigger = evidence.observed == [4, 3, 2, 1]
                finale_confirmed = False
                normal_cooldown = None
                self.event('R-finale-guard-begin', loops=24,
                           cinematic_seen_before_guard=finale_return.cinematic_seen,
                           trigger='R-before-first-hide' if use_r_trigger else 'normal')
                while cast_held < 24:
                    # Native Carlotta re-attempts the liberation key. Limit this
                    # comparison to the ordered-shell candidate, ending R
                    # requests at the first observed cinematic; retain all other
                    # inputs and the existing bounded protection window.
                    if (use_r_trigger and guard_hud and not guard_hud_hidden
                            and not finale_return.cinematic_seen):
                        actor.send_liberation_key(interval=.12)
                        r_requests += 1
                        if first_r_elapsed is None:
                            first_r_elapsed = round(time.monotonic()-probe_started, 3)
                    else:
                        actor.click(interval=.12)
                    tick('finale-guard')
                    cast_held += 1
                    guard_hud, guard_slot, guard_counter = observe_state('finale-guard')
                    guard_hud_hidden = guard_hud_hidden or not guard_hud
                    returned = observe_finale(guard_counter, guard_hud, guard_slot)
                    if use_r_trigger and returned:
                        # A cooldown greater than the 1..4 ammunition digits
                        # independently supports return to the normal R form.
                        normal_cooldown = float(self.cooldown('liberation') or 0)
                        self.event('R-finale-return-check', cooldown=round(normal_cooldown, 3),
                                   hidden_seconds=round(finale_return.hidden_seconds, 3),
                                   stable_frames=finale_return.stable_frames)
                        if normal_cooldown > 5.0:
                            finale_confirmed = True
                            break
                self.event('R-finale-guard-end', loops=cast_held,
                           seconds=round(time.monotonic()-guard_started, 3),
                           hud_hidden_during_guard=guard_hud_hidden,
                           R_input_requests=r_requests, first_R_elapsed=first_r_elapsed,
                           finale_confirmed=finale_confirmed,
                           normal_cooldown=normal_cooldown,
                           exit_reason='confirmed-return' if finale_confirmed else 'full-protection-budget')
                if not finale_confirmed:
                    if internal_hidden_frame is not None:
                        self.shot('R-internal-hidden', key=True, kind='failure',
                                  category='R-observation-gap', frame=internal_hidden_frame)
                    self.require(False, 'Carlotta finale completion not independently confirmed after protection')
                self.shot('carlotta-R-ended', key=True,
                          category='carlotta-R-sequence-end', kind='milestone')
                self.event('R-sequence-ended', role=actor.name, ammo=evidence.observed,
                           finale_frames=cast_held, finale_confirmed=finale_confirmed,
                           evidence='ordered ammo + cinematic + stable same-character HUD + normal cooldown')
                return True
            actor.click(interval=.12)
            tick('ammo-loop')
        self.require(False, 'Carlotta full R end not confirmed; observed ammo '+str(evidence.observed))
        return False

    def echo(self, actor):
        if actor.name == 'Carlotta':
            self.sleep(.30)  # Let the trailing E2 hit before Q cancels its animation.
            if getattr(self, '_carlotta_break_pending', False):
                # Early finale return can precede the centered F prompt. Check
                # once at this later safe point after EE's existing hit settle.
                self._carlotta_break_pending = False
                self.try_break(actor)
            timeout = 2.0  # Native Carlotta outro uses the same bounded echo window.
        else:
            timeout = .8
        try:
            cooldown_before = float(self.cooldown('echo') or 0)
        except Exception:
            cooldown_before = None
        input_sent = bool(actor.click_echo(time_out=timeout))
        if not input_sent:
            self.event('echo-unconfirmed', role=actor.name, input_sent=False,
                       cooldown_before=cooldown_before, cooldown_after=None,
                       reason='Q input was not sent before the bounded wait expired')
            self.require(False, actor.name+' Q did not fire')
            return False

        confirmed = self.wait_for(
            lambda: float(self.cooldown('echo') or 0) > .5,
            timeout=.6,
        )
        try:
            cooldown_after = float(self.cooldown('echo') or 0)
        except Exception:
            cooldown_after = None
        if not confirmed:
            self.event('echo-unconfirmed', role=actor.name, input_sent=True,
                       cooldown_before=cooldown_before, cooldown_after=cooldown_after,
                       reason='Q cooldown transition was not observed')
            self.require(False, actor.name+' Q cooldown not observed')
            return False
        self.event('echo', role=actor.name, input_sent=True,
                   cooldown_before=cooldown_before, cooldown_after=cooldown_after,
                   cooldown_observed=True,
                   evidence='echo cooldown transition; animation still requires frame review')
        return True

    def approach(self, seconds=.5):
        """Close the gap to the target before a burst.

        Failure frames show the character swinging several metres short of the
        boss, so each burst starts with a short forward hold instead of trusting
        the position left by the previous stage.
        """
        try:
            self.task.send_key_down('w')
            self.sleep(seconds)
        finally:
            self.task.send_key_up('w')

    def execute(self, role, action):
        actor = self.char(role)
        self.event('action-begin', role=role, action=action)
        if APPROACH_BEFORE_BURST and action in ('EE', 'EA'):
            self.approach()
        if action == 'EE-after-R':
            # The guide places the paired E immediately after the full R.
            # Let the finale settle, then use the native handler for both E stages.
            self.sleep(.3)
            self.skill(actor, True, ready_timeout=9.0)
        elif action == 'EE' or action == '2E':
            self.skill(actor, True)
        elif action == 'E':
            self.skill(actor)
        elif action == 'A':
            self.normal_hits(actor, 1)
        elif action == 'A-bank':
            # Short bank on the white-arrow stage: one tap, and skip entirely when
            # her bar is already high, so the swap stays below a full outro.
            before = float(self.task.get_current_con() or 0)
            if before >= .90:
                self.event('bank-skipped', concerto=round(before, 2))
            else:
                actor.normal_attack()
                self.sleep(.35)
                self.event('bank-short', before=round(before, 2),
                           after=round(float(self.task.get_current_con() or 0), 2))
        elif action in ('A1', 'A2', 'A3'):
            # A1/A2/A3 are continuous normal-input duration multipliers, not
            # detected combo counts; each role has its own base duration.
            sets = int(action[1])
            duration = NORMAL_ATTACK_INPUT_SECONDS.get(role, 1.2) * sets
            con_before = float(self.task.get_current_con() or 0)
            forte_before = actor.judge_forte() if role == 'Zhezhi' else None
            if (role == 'Zhezhi' and action == 'A1'
                    and self.axis.stage.name == 's5-zhezhi-a1-eaeeerq'
                    and forte_before >= 3 and con_before >= .25
                    and actor.liberation_available()):
                # This startup A is still supplied, but a banked concerto and
                # two fresh full-resource/ready-R readings avoid a fixed 2s pad.
                frame_getter = getattr(getattr(self.task, 'executor', None), 'nullable_frame', None)
                frame_before = frame_getter() if callable(frame_getter) else None
                self.task.next_frame()
                frame_after = frame_getter() if callable(frame_getter) else None
                fresh = not callable(frame_getter) or (frame_after is not None and frame_after is not frame_before)
                hud, slot, _ = self.task.in_team()
                if hud and slot != actor.index:
                    self.require(False, 'Zhezhi startup A active character changed', strict=True)
                if (fresh and hud and slot == actor.index and actor.judge_forte() >= 3
                        and float(self.task.get_current_con() or 0) >= .25
                        and actor.liberation_available()):
                    self.event('startup-normal-shortened', original_seconds=duration,
                               seconds=.6, forte=forte_before, concerto=con_before,
                               liberation_ready=True)
                    duration = .6
            actor.continues_normal_attack(duration, interval=.1)
            self.task.next_frame()
            con_after = float(self.task.get_current_con() or 0)
            forte_after = actor.judge_forte() if role == 'Zhezhi' else None
            self.event('normal-string-input', role=role, action=action,
                       sets=sets, duration=round(duration, 2), verified=False)
            self.event('normal-string-resource-observation', role=role, action=action,
                       con_before=round(con_before, 3), con_after=round(con_after, 3),
                       delta=round(con_after-con_before, 3),
                       forte_before=forte_before, forte_after=forte_after,
                       verified=None if con_before >= .99 else con_after > con_before + .004)
            if (role == 'Zhezhi' and isinstance(forte_before, (int, float))
                    and isinstance(forte_after, (int, float))
                    and forte_before < 3 and forte_after <= forte_before
                    and con_before < .99 and con_after <= con_before + .004):
                self.shot('zhezhi-normal-no-resource', key=True,
                          category='zhezhi-normal-no-resource', kind='failure')
        elif action in ('2A', '4A'):
            self.normal_hits(actor, int(action[0]))
        elif action == 'DODGE':
            self.task.send_key(self.task.key_config.get('Dodge Key'))
            self.sleep(.20)
        elif action == 'JUMP':
            self.task.jump(after_sleep=.05)
            self.sleep(.15)
        elif action == 'DONGXI':
            # 守岸人的「洞悉」段：先按解放键（她的领域/解放），再补一发普攻收尾。
            self.liberation(actor)
            self.normal_hits(actor, 1)
        elif action == 'Q':
            self.echo(actor)
        elif action == 'R':
            self.liberation(actor)
        elif action == 'R-with-topup':
            prefix = {'Zhezhi': 'zhezhi-r', 'ShoreKeeper': 'shorekeeper-r'}.get(role, 'r-energy')
            if self.top_up_liberation(actor, event_prefix=prefix):
                self.liberation(actor)
            else:
                self.require(False, role + ' R not ready after bounded energy top-up; R skipped')
        elif action in ('full-R', 'full-R-with-topup'):
            self._carlotta_break_pending = False
            ready = action == 'full-R' or self.top_up_liberation(actor, event_prefix='loop-r')
            if not ready:
                self.require(False, 'Carlotta loop R not ready after bounded energy top-up; R skipped')
            elif self.full_liberation(actor):
                self._carlotta_break_pending = True
        elif action == 'Z':
            self.heavy(actor)
        elif action == 'A-to-full':
            self.normal_to_full(actor)
            self.try_break(actor)
        elif action == 'prepare-A':
            # This is where her mark is banked for the next EA. The guide's
            # "fill to about 1.5 bars" is the recovery floor, not the design
            # value: with only 1.5 the conversion often yields two marks and one
            # crane is lost whenever the shorekeeper intro does not land either.
            deadline = time.monotonic()+3.5
            while self.zhezhi_forte() < 3.0 and time.monotonic() < deadline:
                actor.normal_attack()
                self.sleep(.28)
            bars = self.zhezhi_forte()
            self.event('prepare-forte', bars=bars, target=3.0)
            self.require(bars >= 3.0, 'Zhezhi normal chain only filled %.2f/3 bars' % bars)
            self.try_break(actor)
        elif action == 'startup-build':
            # Reproduce (AEAZ)(AZ): three discrete normals into the heart
            # pattern, E-cancel, one A, enhanced heavy; then build to the next Z.
            self.normal_hits(actor, 3)
            self.skill(actor)
            self.normal_hits(actor, 1)
            self.heavy(actor)
            self.normal_to_full(actor, 3.8)
            self.heavy(actor)
        elif action == 'startup-concerto':
            deadline = time.monotonic()+3
            while not self.task.is_con_full() and time.monotonic() < deadline:
                actor.normal_attack()
                self.sleep(.28)
                if actor.is_mouse_forte_full():
                    self.heavy(actor)
            self.require(bool(self.task.is_con_full()), 'Startup concerto did not fill')
        elif action == 'startup-post-R-A':
            # The startup table explicitly ends QRA. Keep the post-liberation
            # normal input before any optional concerto-filling continuation.
            self.normal_hits(actor, 1)
        elif action == 'EA':
            # Preserve the supplied E -> A order. Resource uncertainty is
            # evidence for this calibration pass; do not add a speculative
            # pre-build string before E.
            bars_before = actor.judge_forte()
            cd_before = float(self.cooldown('resonance') or 0)
            cast = actor.click_resonance(time_out=.8)
            cast_started = bool(cast[0] if isinstance(cast, tuple) else cast)
            self.sleep(.1)
            cd_after = float(self.cooldown('resonance') or 0)
            # A hit can interrupt the E after the key was sent. Allow the
            # cooldown HUD a short settle window, then retry this same E once
            # only if its cooldown still has not started; never add a new axis
            # action or repeat the following A string.
            cast_attempts = 1
            if cd_after <= cd_before + .5:
                self.sleep(.25)
                cd_after = float(self.cooldown('resonance') or 0)
                if cd_after <= cd_before + .5:
                    retry = actor.click_resonance(time_out=.8)
                    retry_started = bool(retry[0] if isinstance(retry, tuple) else retry)
                    cast_started = cast_started or retry_started
                    cast_attempts += 1
                    self.sleep(.1)
                    cd_after = float(self.cooldown('resonance') or 0)
            self.event('ea-skill-input', bars_before=bars_before,
                       cast_started=cast_started, cooldown_before=cd_before,
                       cooldown_after=cd_after,
                       attempts=cast_attempts,
                       cooldown_observed=cd_after > cd_before + .5)
            if not cast_started or cd_after <= cd_before + .5:
                self.require(False, 'Zhezhi E in EA was not confirmed; forte=%s/3' % bars_before)
            # Start this same prescribed A briefly, then use the remaining
            # budget only when its resource conversion is still unconfirmed.
            converted, consumption_confirmed = self.complete_zhezhi_ea(actor)
            self.event('ea-convert', bars_before=bars_before, converted=converted,
                       normal_seconds=ZHEZHI_EA_NORMAL_SECONDS, forte_after=actor.judge_forte(),
                       consumption_confirmed=consumption_confirmed)
            if not converted:
                self.require(False, 'Zhezhi EA enhanced state was not observed')
            if not consumption_confirmed:
                self.require(False, 'Zhezhi EA resource consumption not confirmed before EEE')
            self.shot('zhezhi-EA-converted', key=False,
                      category='ea-conversion-success', kind='milestone')
        elif action == 'EEE':
            # The native Zhezhi interlock can stop EEE as soon as Carlotta is
            # ready, even while the enhanced-E indicator is still blue. Drain
            # that state here without the concerto handoff gate. Re-send every
            # 50ms so the next E can start as soon as its animation allows it.
            forte_before = actor.judge_forte()
            blue_before = bool(actor.resonance_blue())
            send_count = 0
            started = time.monotonic()
            deadline = started + 4.0
            last_send = None
            clear_frames = 0
            blue = blue_before
            while time.monotonic() < deadline:
                now = time.monotonic()
                if blue:
                    clear_frames = 0
                    if last_send is None or now - last_send >= .05:
                        actor.send_resonance_key()
                        send_count += 1
                        last_send = now
                else:
                    clear_frames += 1
                    if clear_frames >= 2:
                        break
                # Fresh frames and cancellable polling; a single missed blue
                # read must not truncate the three-crane sequence.
                self.task.sleep(.02)
                self.task.next_frame()
                blue = bool(actor.resonance_blue())
            duration = round(time.monotonic() - started, 2)
            blue_after = bool(actor.resonance_blue())
            forte_after = actor.judge_forte()
            # Consuming the last enhanced-E qualification is earlier than its
            # damage/energy settlement. Protect that hit before R or top-up A.
            self.sleep(.6)
            self.event('enhanced-E-state-ended', role=role, via='bounded-blue-drain',
                       input_sends=send_count, duration=duration,
                       repeat_interval=.05, settle_seconds=.6, clear_frames=clear_frames,
                       blue_before=blue_before, blue_after=blue_after,
                       forte_before=forte_before, forte_after=forte_after)
            if not blue_before or blue_after or clear_frames < 2:
                self.require(False, 'Zhezhi enhanced-E drain not confirmed within 4s bound')
            # Video order is EEE -> R -> Q. Log a shortfall at handoff instead
            # of hiding it with extra normals or an F execution here.
        else:
            raise AxisFault('Unknown action '+action)
        actor.has_intro = False
        # Concerto trace: recorded after every action so a shortfall can be
        # pinned to the segment that failed to generate it.
        try:
            con_after = round(float(self.task.get_current_con() or 0), 2)
        except Exception:
            con_after = None
        self.event('action-done', role=role, action=action, con=con_after)

    def run(self, actor=None):
        return self.axis.step(self)


class Carlotta(NativeCarlotta):
    def driver(self):
        return AxisDriver.for_task(self.task)

    def do_perform(self):
        return self.driver().run(self)

    def f_break(self, *args, **kwargs):
        return False

    def on_combat_end(self, chars):
        drive = getattr(self.task, AxisDriver.ATTRIBUTE, None)
        if drive:
            drive.release()
            delattr(self.task, AxisDriver.ATTRIBUTE)
        return BaseChar.on_combat_end(self, chars)
