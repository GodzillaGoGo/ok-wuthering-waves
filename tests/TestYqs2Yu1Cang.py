"""Offline simulated HUD, input edge, and installation tests for the 2羽1苍 variant."""

import base64
from contextlib import ExitStack
from hashlib import sha256
from itertools import permutations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from src.Labels import Labels
from src.char.BaseChar import SwitchPriority
from src.char.CharFactory import char_dict
from src.task.BaseCombatTask import BaseCombatTask
from src.teams import loader
from src.teams.yqs_2yu1cang import macro_kit, rotation, templates_data, vision_gates
from src.teams.yqs_2yu1cang.Chisa import Chisa
from src.teams.yqs_2yu1cang.Suisui import Suisui
from src.teams.yqs_2yu1cang.YangYangSp import NativeYangYangSp, YangYangSp
from src.teams.yqs_2yu1cang.telemetry import RoundSummary, atomic_json
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src/teams/yqs_2yu1cang'
ROLES = (Suisui, Chisa, YangYangSp)


class Clock:
    def __init__(self):
        self.now = 100.0

    def time(self):
        self.now += 0.000001
        return self.now

    monotonic = time

    def sleep(self, seconds):
        self.now += max(0.00001, seconds)


class SimTask:
    _yqs2_benchmark = True
    use_liberation = True
    skip_combat_check = False
    key_config = {'Jump Key': 'space'}

    def __init__(self, clock, roles=ROLES):
        self.char_config = {}
        self.clock = clock
        self.slot = 0
        self.executor = SimpleNamespace(check_enabled=Mock(), _last_frame_time=0,
                                        interaction=type('PostMessageInteraction', (), {})())
        self.events = []
        self.chars = [role(self, i) for i, role in enumerate(roles)]
        self.chars[0].is_current_char = True
        self.hidden_until = 0
        self._yqs2_profile = 'baseline'

    def next_frame(self):
        self.clock.sleep(0.012)
        self.executor._last_frame_time = self.clock.now
        return True

    def in_team(self):
        return self.clock.now >= self.hidden_until, self.slot, 3

    def send_key(self, key, down_time=0, **kwargs):
        self.events.append((self.slot, key))
        if isinstance(key, int):
            self.slot = key - 1
        if key == 'r' and self.clock.now >= self.hidden_until:
            self.hidden_until = self.clock.now + 0.22
        self.clock.sleep(down_time)

    def mouse_down(self):
        self.events.append((self.slot, 'down'))

    def mouse_up(self):
        self.events.append((self.slot, 'up'))

    def time_elapsed_accounting_for_freeze(self, start, intro=False):
        return self.clock.now - start

    def add_freeze_duration(self, *args):
        pass

    def sleep(self, seconds):
        self.clock.sleep(seconds)

    def get_current_con(self):
        return 1.0

    def get_liberation_key(self):
        return 'r'

    def get_echo_key(self):
        return 'q'

    def get_resonance_key(self):
        return 'e'

    def available(self, *args, **kwargs):
        return True

    def find_one(self, label, **kwargs):
        return label != 'f_break'

    def box_of_screen(self, *args, **kwargs):
        return None


class TestRotation(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for mod in (rotation, macro_kit, vision_gates):
            self.stack.enter_context(patch.object(mod, 'time', self.clock))
        self.stack.enter_context(patch.dict(os.environ, OKWW_YQS2_PROFILE='baseline', OKWW_YQS2_SUMMARY_PATH=''))
        self.task = SimTask(self.clock)
        self.sui, self.chi, self.yy = self.task.chars
        self.yy.cur = self.yy
        self.yy.summary = RoundSummary(self.task, 'opener', 'baseline')
        self.yy.feathers = 0
        self.yy.logger = Mock()

    def test_frozen_rows_and_all_template_bytes(self):
        for table, count, ms, fingerprint in [
            (self.yy.OPENER_MACRO, 59, 40220, 'caa2e57d05a65f93cefab8953a6899ad1c6283e82256434d29476621a53ac2a1'),
            (self.yy.LOOP_MACRO, 55, 38495, '3265dd0901dfdf1524e6b53b32ac576fa6eb69086c3024372bffc32bc01df314'),
        ]:
            self.assertEqual((len(table), sum(h + g for _, h, g, _ in table)), (count, ms))
            self.assertEqual(sha256(json.dumps(table, ensure_ascii=False).encode()).hexdigest(), fingerprint)
            self.assertEqual([r[0] for r in table[-9:]], ['EY0', 'AYC', 'Q', 'RY', 'E羽', 'AY', 'AY', 'AY', 'F?'])
        for glyphs, count, digest in [
            (templates_data.YY_GLYPHS, 8, '42792d413e4e48bf818022d701d272a2f9114e80deea1a3ec996d574296421dd'),
            (templates_data.CHI_GLYPHS, 6, '492f75870ef9e2ed56bb383a5f08ce51f6182ab3a720019e959e000e6a0e0dc3'),
        ]:
            self.assertEqual(sha256(base64.b64decode(''.join(glyphs))).hexdigest(), digest)
            self.assertEqual(len(templates_data.decode_glyphs(glyphs, count)), count)

    def test_profiles_are_per_instance_and_task_wins(self):
        with patch.dict(os.environ, OKWW_YQS2_PROFILE='yanlan_tune'):
            del self.task._yqs2_profile
            self.yy.select_profile()
            self.assertEqual((self.yy.OPENER_CANG_TRIM, self.yy.YY_CANG_TRIM,
                              self.yy.YY_DRAIN_ABOVE, self.yy.YY_DRAIN_NO_PROGRESS),
                             (0.1, 0.1, 0.012, 0.65))
            self.task._yqs2_profile = 'baseline'
            other = YangYangSp(self.task, 2)
            self.assertEqual((other.OPENER_CANG_TRIM, other.YY_DRAIN_ABOVE, other.YY_DRAIN_NO_PROGRESS),
                             (0.1, 0.03, 1.0))
            self.assertEqual(self.yy.YY_DRAIN_ABOVE, 0.012)
        self.task.executor._last_frame_time = 3
        self.task.in_team = Mock(wraps=self.task.in_team)
        self.yy.read_hud()
        self.yy.read_hud()
        self.task.executor._last_frame_time += 1
        self.yy.read_hud()
        self.assertEqual(self.task.in_team.call_count, 2)
        self.yy.select_profile()
        self.assertEqual((self.yy.YY_DRAIN_ABOVE, self.yy.YY_DRAIN_NO_PROGRESS), (0.03, 1.0))

    def test_yanlan_tune_profile_default_and_shipped_request(self):
        del self.task._yqs2_profile
        with patch.dict(os.environ):
            os.environ.pop('OKWW_YQS2_PROFILE', None)
            self.yy.select_profile()
            self.assertEqual(self.yy.profile, 'yanlan_tune')
            os.environ['OKWW_YQS2_PROFILE'] = 'yanlan_tune'
            self.task._yqs2_profile = 'baseline'
            self.yy.select_profile()
            self.assertEqual(self.yy.profile, 'baseline')
        request = ROOT.parent / 'plans' / 'bench_request.json'
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(request)):
            self.assertEqual(bench.load_request()['profile'], 'yanlan_tune')

    def test_quick_switch_uses_original_hud_rules(self):
        yy, t = self.yy, self.task
        partial = (True, self.chi.index, 2)
        full = (True, self.chi.index, 3)
        cases = [(full,), (partial, partial, partial),
                 (partial, partial, (False, -1, 1), partial, partial, partial)]
        for samples in cases:
            with self.subTest(samples=samples):
                yy.cur = yy
                yy.macro_desync = 1
                with patch.object(t, 'in_team', side_effect=samples) as hud, patch.object(yy, 'macro_switch') as macro:
                    self.assertTrue(yy.quick_switch(self.chi))
                macro.assert_not_called()
                self.assertEqual(hud.call_count, len(samples))
                self.assertIs(yy.cur, self.chi)
                self.assertTrue(yy.switch_confirmed)
                self.assertEqual(yy.macro_desync, 1)

    def test_quick_switch_timeout_budget_and_entry_evidence(self):
        yy, t = self.yy, self.task
        t.in_team = Mock(return_value=(True, yy.index, 3))
        start = self.clock.now
        self.assertFalse(yy.quick_switch(self.chi))
        self.assertGreaterEqual(self.clock.now - start, 2.5 + yy.SWITCH_KEY_DOWN_TIME)
        self.assertLess(self.clock.now - start, 2.58 + yy.SWITCH_KEY_DOWN_TIME)
        self.assertEqual(yy.macro_desync, 0)
        self.assertIs(yy.cur, yy)
        event, = yy.summary.data['desync_events']
        self.assertEqual((event['phase'], event['row'], event['observed_actor']), ('entry', None, 'YangYangSp'))
        self.assertEqual(event['resends'], len(t.events) - 1)
        self.assertIsNone(yy.summary.data['first_failed_row'])

    def test_tuned_macro_switch_requires_independent_successful_frames(self):
        yy, t = self.yy, self.task
        t._yqs2_profile = 'yanlan_tune'
        yy.select_profile()
        capture = t.next_frame

        def fail_capture():
            capture()
            return None

        frames = (capture, lambda: True, capture, fail_capture, capture, capture)
        with patch.object(t, 'next_frame', side_effect=(step() for step in frames)) as read:
            with patch.object(t, 'in_team', wraps=t.in_team) as hud:
                self.assertTrue(yy.macro_switch(self.chi, 0.05, False, 0.05))
        self.assertTrue(yy.switch_confirmed)
        self.assertEqual(read.call_count, 6)
        self.assertEqual(hud.call_count, 4)

    def test_macro_switch_accepts_single_full_hud_only_in_tuned_window(self):
        yy, t = self.yy, self.task
        for profile, tight, count, capture_attempts, hud_reads in [
            ('yanlan_tune', True, 3, 2, 1),
            ('yanlan_tune', True, 2, 5, 3),
            ('yanlan_tune', False, 3, 5, 3),
            ('baseline', True, 3, 5, 3),
        ]:
            with self.subTest(profile=profile, tight=tight, count=count):
                t._yqs2_profile = profile
                yy.select_profile()
                yy.cur, yy.tight = yy, tight
                capture = t.next_frame
                frames = (lambda: True, capture, lambda: True, capture, capture)
                start = self.clock.now
                with patch.object(t, 'next_frame', side_effect=(step() for step in frames)) as read:
                    with patch.object(t, 'in_team', return_value=(True, self.chi.index, count)) as hud:
                        self.assertTrue(yy.macro_switch(self.chi, 0.05, False, 0.20))
                self.assertTrue(yy.switch_confirmed)
                self.assertIs(yy.cur, self.chi)
                self.assertEqual(hud.call_count, hud_reads)
                self.assertEqual(read.call_count, capture_attempts)
                self.assertAlmostEqual(self.clock.now - start, 0.25, places=3)

    def test_frozen_loop_rows_14_through_22_replay(self):
        for missed in (False, True):
            with self.subTest(missed=missed), tempfile.TemporaryDirectory() as tmp:
                t = SimTask(self.clock, (YangYangSp, Suisui, Chisa))
                yy, sui, _ = t.chars
                yy.logger = Mock()
                yy.yy_form = lambda: ('苍', 0.3)
                t._yqs2_summary_path = Path(tmp) / 'summary.json'
                send = t.send_key
                observed = []
                suisui_e_sent = False

                def send_key(key, down_time=0, **kwargs):
                    nonlocal suisui_e_sent
                    observed.append((self.clock.now, t.slot, key))
                    if t.slot == sui.index and key == 'e':
                        suisui_e_sent = True
                    if missed and suisui_e_sent and t.slot == sui.index and key in (1, 3):
                        t.events.append((t.slot, key))
                        self.clock.sleep(down_time)
                    else:
                        send(key, down_time=down_time, **kwargs)

                t.send_key = send_key
                with patch.object(yy, 'LOOP_MACRO', yy.LOOP_MACRO[:22]), patch.object(
                        sui, 'resonance_available', side_effect=(True, False)) as e_ready:
                    self.assertEqual(yy.perform_loop(yy), not missed)
                    self.assertEqual(e_ready.call_count, 2)
                self.assertTrue(any('SuE_ok(x1,' in mark for mark in yy.macro_marks))
                e_time, = [at for at, slot, key in observed if key == 'e' and slot == sui.index]
                next_switch = next(at for at, slot, key in observed if at > e_time and slot == sui.index and key == 3)
                self.assertGreaterEqual(next_switch - e_time, 0.625 + 0.650 + 0.300 - 0.025)
                switches = [(slot, key) for at, slot, key in observed if at > e_time and isinstance(key, int)]
                self.assertEqual((switches[0][1], switches[-1][1]), (3, 1))
                data, = json.loads(t._yqs2_summary_path.read_text(encoding='utf8'))['rounds']
                self.assertEqual(data['interrupted'], missed)
                self.assertEqual(data['last_completed_row'], 21 if missed else 22)
                self.assertEqual(data['first_failed_row'], 18 if missed else None)
                self.assertEqual(data['abort_row'], 22 if missed else None)
                if missed:
                    self.assertEqual(yy.macro_desync, 2)
                    self.assertIs(yy.cur, sui)
                    e_index = t.events.index((sui.index, 'e'))
                    chi_index = t.events.index((sui.index, 3), e_index + 1)
                    yy_index = t.events.index((sui.index, 1), chi_index + 1)
                    self.assertEqual(t.events[chi_index:yy_index].count((sui.index, 'down')), 3)
                    self.assertEqual(len(data['desync_events']), 2)
                    for event, row, slot in zip(data['desync_events'], (18, 22), (3, 1)):
                        self.assertEqual(event, dict(phase='macro', row=row, from_slot=2, to_slot=slot,
                                                     resends=sum(key == slot for _, key in switches) - 1,
                                                     frame_ts=event['frame_ts'], hud_count=3, observed_actor='Suisui'))
                        self.assertIsInstance(event['frame_ts'], float)
                        self.assertGreater(event['resends'], 0)
                else:
                    self.assertEqual(switches, [(1, 3), (2, 1)])
                    self.assertEqual(data['desync_events'], [])

    def test_aborted_round_only_falls_back_for_yangyang(self):
        yy, t = self.yy, self.task
        for method, opener_block in [('run_opener_from', None), ('perform_loop', 'already ran')]:
            for actor, hud in ((self.sui, True), (yy, True), (self.sui, False)):
                with self.subTest(method=method, actor=actor.name, hud=hud):
                    yy.cur = self.sui
                    yy.pending_fast_recovery = True
                    yy.is_current_char = True
                    self.sui.is_current_char = False
                    with patch.object(yy, 'opener_blocked_by', return_value=opener_block), patch.object(
                            yy, method, return_value=False), patch.object(
                            t, 'in_team', return_value=(hud, actor.index, 3)) as read, patch.object(
                            NativeYangYangSp, 'do_perform', return_value='native') as native:
                        self.assertEqual(yy.do_perform(), 'native' if actor is yy else None)
                        self.assertEqual(native.call_count, int(actor is yy))
                        read.assert_called_once()
                    self.assertEqual([c for c in t.chars if c.is_current_char], [actor])
                    self.assertEqual(yy.pending_fast_recovery, actor is not yy)

    def test_handoff_uses_slots_and_consecutive_frames(self):
        for roles in permutations(ROLES):
            with self.subTest(roles=roles):
                t = SimTask(self.clock, roles)
                yy = next(c for c in t.chars if isinstance(c, YangYangSp))
                for dest in t.chars:
                    source = t.chars[(dest.index + 1) % 3]
                    yy.cur = source
                    # A transient match interrupted by the source resets the streak.
                    t.in_team = Mock(side_effect=[(True, i, 3) for i in
                                        (dest.index, source.index, source.index, dest.index, dest.index)])
                    t.events.clear()
                    yy.macro_switch(dest, 0.01, True, 0)
                    self.assertIs(yy.cur, dest)
                    self.assertTrue(dest.has_intro)
                    self.assertEqual(t.in_team.call_count, 5)
                    self.assertGreaterEqual(len(t.events), 2)
                    self.assertTrue(all(k == dest.index + 1 for _, k in t.events))

    def test_two_missed_switches_return_false_for_both_entry_points(self):
        for opener in (True, False):
            t = self.task
            entry = self.sui if opener else self.yy
            t.in_team = Mock(return_value=(True, entry.index, 3))
            table = (('>CHI', 10, 0, ''), ('>CHI', 10, 0, ''), ('Q', 50, 0, ''))
            with patch.object(self.yy, 'OPENER_MACRO' if opener else 'LOOP_MACRO', table):
                perform = self.yy.perform_opener if opener else self.yy.perform_loop
                self.assertFalse(perform(entry))
            self.assertEqual(self.yy.macro_desync, 2)
            self.assertTrue(self.yy.pending_fast_recovery)
            self.assertTrue(self.yy.summary.data['interrupted'])
            self.assertEqual(self.yy.summary.data['last_completed_row'], 1)
            self.assertFalse(t._ww_macro_busy)
            self.assertFalse(t.skip_combat_check)
            self.assertNotIn('q', [k for _, k in t.events])

    def test_fast_recovery_clears_on_macro_entry_reset_and_combat_end(self):
        yy = self.yy
        self.assertFalse(yy.pending_fast_recovery)
        yy.pending_fast_recovery = True

        def play_rows(*args):
            self.assertFalse(yy.pending_fast_recovery)
            return True

        with patch.object(yy, 'play_rows', side_effect=play_rows):
            self.assertTrue(yy.run_macro((), 'loop'))
        self.assertFalse(yy.pending_fast_recovery)

        yy.pending_fast_recovery = True
        yy.reset_state()
        self.assertFalse(yy.pending_fast_recovery)
        yy.pending_fast_recovery = True
        yy.on_combat_end(self.task.chars)
        self.assertFalse(yy.pending_fast_recovery)

    def test_fast_recovery_consumes_once_and_framework_selects_yangyang(self):
        yy = self.yy
        yy.opener_armed = False
        yy.last_opener = self.clock.time()
        dispatch = BaseCombatTask.__new__(BaseCombatTask)
        dispatch.chars = self.task.chars

        for actor, other in ((self.sui, self.chi), (self.chi, self.sui)):
            with self.subTest(actor=actor.name):
                yy.pending_fast_recovery = True
                self.assertEqual(yy.get_switch_priority(), SwitchPriority.MUST)
                for teammate in (self.sui, self.chi):
                    self.assertEqual(teammate.get_switch_priority(has_intro=True), SwitchPriority.NO)

                def select_target():
                    self.assertFalse(yy.pending_fast_recovery)
                    # The framework can choose again when concerto becomes full mid-switch.
                    for has_intro in (False, True):
                        self.assertIs(dispatch._choose_switch_target(actor, has_intro), yy)
                    return 'handoff'

                with patch.object(actor, 'switch_next_char', side_effect=select_target) as switch, patch.object(
                        type(actor).__bases__[0], 'do_perform', return_value='native') as native, patch.object(
                        type(other).__bases__[0], 'get_switch_priority', return_value=SwitchPriority.MUST):
                    self.assertEqual(actor.do_perform(), 'handoff')
                    native.assert_not_called()
                    self.assertEqual(yy.get_switch_priority(), SwitchPriority.HIGH)
                    self.assertEqual(other.get_switch_priority(has_intro=True), SwitchPriority.MUST)
                    self.assertEqual(actor.do_perform(), 'native')
                    native.assert_called_once()
                    switch.assert_called_once_with()

    def test_fast_recovery_switch_error_clears_priority_without_retry(self):
        yy = self.yy
        yy.opener_armed = False
        yy.last_opener = self.clock.time()
        yy.pending_fast_recovery = True
        with patch.object(self.sui, 'switch_next_char', side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.sui.do_perform()
        self.assertFalse(yy.pending_fast_recovery)
        self.assertEqual(yy.get_switch_priority(), SwitchPriority.HIGH)

    def test_suisui_opener_desync_recovers_from_observed_actor(self):
        yy = self.yy
        for actor in (self.sui, self.chi, yy):
            with self.subTest(actor=actor.name):
                yy.opener_armed = True
                yy.last_opener = -1
                self.task.slot = actor.index

                def abort_opener(entry):
                    self.assertIs(entry, self.sui)
                    yy.opener_armed = False
                    yy.last_opener = self.clock.time()
                    yy.pending_fast_recovery = True
                    return False

                with patch.object(yy, 'run_opener_from', side_effect=abort_opener), patch.object(
                        self.sui, 'switch_next_char', return_value='handoff') as switch, patch.object(
                        Suisui.__bases__[0], 'do_perform') as native:
                    self.assertEqual(self.sui.do_perform(), 'handoff' if actor is self.sui else None)
                    self.assertEqual(switch.call_count, int(actor is self.sui))
                    native.assert_not_called()
                self.assertEqual([c for c in self.task.chars if c.is_current_char], [actor])
                self.assertEqual(yy.pending_fast_recovery, actor is self.chi)

    def test_both_entries_and_physical_f_during_opener(self):
        yy = self.yy
        for first in (self.sui, yy):
            yy.opener_armed = True
            yy.last_opener = -1
            def inside(table, tag):
                self.assertFalse(macro_kit.AxisWatch.physical_press(self.task, self.clock.now))
                self.assertFalse(yy.run_opener_from(self.sui))
                self.sui.do_perform()
                yy.do_perform()
                return True
            with patch.object(yy, 'run_macro', side_effect=inside) as run, patch.object(yy, 'perform_loop', return_value=True) as loop:
                first.do_perform()
                yy.do_perform()
                run.assert_called_once()
                loop.assert_called_once()
            self.assertFalse(yy.opener_pending())
        self.clock.sleep(1)
        self.assertTrue(macro_kit.AxisWatch.physical_press(self.task, self.clock.now))
        self.assertTrue(yy.opener_pending())

    def test_native_fallback_for_all_roles(self):
        for char in self.task.chars[:]:
            self.task.chars = [char]
            with patch.object(type(char).__bases__[-1], 'do_perform', return_value='native') as native:
                self.assertEqual(char.do_perform(), 'native')
                native.assert_called_once()

    def test_exception_releases_same_backend_and_restores_state(self):
        for direct in (False, True):
            with self.subTest(direct=direct), tempfile.TemporaryDirectory() as tmp:
                self.task._yqs2_summary_path = Path(tmp) / 'summary.json'
                self.task.skip_combat_check = True
                old_flags = [c.check_f_on_switch for c in self.task.chars]
                self.task.events.clear()
                def abort(*args):
                    self.yy.attack_down(direct)
                    raise RuntimeError('interrupted')
                with patch.object(macro_kit, 'send_input_left', return_value=True) as si, patch.object(self.yy, 'run_macro', side_effect=abort):
                    with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                        self.yy.perform_opener(self.sui)
                    if direct:
                        self.assertEqual(si.call_args_list, [call(False), call(True)])
                    else:
                        self.assertEqual([k for _, k in self.task.events], ['down', 'up'])
                self.assertFalse(self.task._ww_macro_busy)
                self.assertTrue(self.task.skip_combat_check)
                self.assertEqual(old_flags, [c.check_f_on_switch for c in self.task.chars])
                row = json.loads(self.task._yqs2_summary_path.read_text(encoding='utf8'))['rounds'][0]
                self.assertTrue(row['interrupted'])
                self.assertEqual(row['last_completed_row'], 0)

    def test_sword_form_gates_bound_the_single_retry(self):
        for observed, fixes in [('苍', 0), ('羽', 1), (None, 0)]:
            self.yy.yy_form = Mock(return_value=(observed, 0.1 if observed else 0.01))
            self.assertEqual(self.yy.already_form('苍'), observed == '苍')
            with patch.object(self.yy, 'send_resonance_key') as key:
                self.yy.fix_yy_form('EY0', '苍', self.yy)
                self.assertEqual(key.call_count, fixes)
            self.assertEqual(self.yy.summary.data['gates'][-1]['observed'], observed)

    def test_drain_low_false_high_decline_stall_and_cap(self):
        for levels, reason, clicks in [
            ([0.02], 'low', False), ([0.5, 0.01], 'low', False),
            ([0.5, 0.4, 0.2, 0.01], 'low', True), ([0.4], 'no_progress', True),
            ([0.5, 0.4], 'cap', True),
        ]:
            with self.subTest(levels=levels):
                values = iter(levels)
                self.yy.liuxiang_level = lambda: next(values, levels[-1])
                self.yy.yy_ex_read = lambda: (False, 0, 0, 0)
                self.yy.drain_liuxiang('AX')
                event = self.yy.summary.data['gates'][-1]
                self.assertEqual((event['reason'], bool(event['clicks'])), (reason, clicks))
                self.assertEqual((event['before'], event['after']), (levels[0], levels[-1]))
                self.assertLessEqual(event['elapsed_s'], self.yy.YY_DRAIN_CAP + 0.1)

    def test_drain_uses_tuned_key_settle_and_reduces_residual_liuxiang(self):
        yy = self.yy
        for profile, key_age, levels, settle, clicks in [
            ('yanlan_tune', 0.18, [0.018, 0.018, 0.00], 0.03, 1),
            ('yanlan_tune', 0.18, [0.00], 0.03, 0),
            ('yanlan_tune', 0.18, [0.018, 0.00], 0.03, 0),
            ('yanlan_tune', 0.10, [0.00], 0.08, 0),
            ('yanlan_tune', None, [0.00], 0.15, 0),
            ('baseline', 0.18, [0.018], 0.15, 0),
        ]:
            with self.subTest(profile=profile, key_age=key_age, levels=levels):
                self.task._yqs2_profile = profile
                yy.select_profile()
                yy.switch_arrived_at = self.clock.now
                yy.switch_key_at = self.clock.now - key_age if key_age is not None else 0.0
                with (
                    patch.object(yy, 'liuxiang_level', side_effect=levels) as level,
                    patch.object(yy, 'yy_ex_read', return_value=(False, 0, 0, 0)),
                    patch.object(yy, 'macro_wait', wraps=yy.macro_wait) as wait,
                    patch.object(yy, 'click') as click,
                ):
                    yy.drain_liuxiang('AX')
                self.assertAlmostEqual(wait.call_args_list[0].args[0], settle, places=4)
                self.assertEqual(level.call_count, len(levels))
                self.assertEqual(click.call_count, clicks)
                self.assertEqual(yy.summary.data['gates'][-1]['clicks'], clicks)

    def test_ey0_unknown_continues_and_unlit_preserves_q_r_and_feathers(self):
        yy = self.yy
        yy.yy_ex_read = lambda: (None, -1, -1, -1)
        with patch.object(yy, 'send_e_once') as key, patch.object(yy, 'fix_yy_form'):
            yy.macro_key('EY0', 0.05, 0.05)
            key.assert_called_once()
        self.assertEqual(yy.summary.data['gates'][-1]['status'], 'unknown')
        yy.yy_ex_read = lambda: (False, 0, -1, -1)
        with patch.object(yy, 'send_e_once') as key, patch.object(yy, 'click') as click, patch.object(yy, 'cast_yy_lib') as lib, patch.object(yy, 'hold_traced') as hold, patch.object(yy, 'already_form', return_value=True):
            for act, ms, gap, _ in yy.OPENER_MACRO[-9:-1]:
                yy.macro_key(act, ms / 1000, gap / 1000)
            key.assert_not_called()
            click.assert_not_called()
            lib.assert_called_once()
            self.assertEqual([args.args[-1] for args in hold.call_args_list], ['yu1', None, 'yu2'])
            self.assertIn('q', [k for _, k in self.task.events])
        self.assertEqual(yy.summary.data['actions']['cang']['status'], 'skipped')

    def test_yy_ex_no_hud_times_out_and_read_error_follows_table(self):
        yy, t = self.yy, self.task
        with patch.object(t, 'in_team', return_value=(False, -1, 1)), patch.object(yy, 'yy_ex_read') as read:
            start = self.clock.now
            self.assertEqual(yy.wait_yy_ex('unseen', fill=0), (False, 0))
            self.assertGreaterEqual(self.clock.now - start, yy.YY_EX_READ_ONLY)
            event = yy.summary.data['gates'][-1]
            self.assertEqual((event['status'], event['reason'], event['ready']), ('unknown', 'no_hud', None))
            with patch.object(yy, 'send_e_once') as key:
                yy.macro_key('EY0', 0.05, 0.05)
            self.assertTrue(yy.skip_cang)
            key.assert_not_called()
            read.assert_not_called()
        yy.skip_cang = False
        with patch.object(yy, 'yy_ex_read', side_effect=ValueError('bad image')), patch.object(
                yy, 'send_e_once') as key, patch.object(yy, 'fix_yy_form'):
            self.assertEqual(yy.wait_yy_ex('error', fill=0), (True, 0))
            yy.macro_key('EY0', 0.05, 0.05)
        key.assert_called_once()
        self.assertFalse(yy.skip_cang)
        event = yy.summary.data['gates'][-1]
        self.assertEqual((event['gate'], event['status'], event['reason']), ('EY0', 'unknown', 'read_error'))

    def test_yanlan_8031_replay_and_verified_intro_are_independent(self):
        for entry, leave, wall, hit in [(6.08, 6.62, 9.98, False), (7.13, 10.03, 13.41, False),
                                        (7.91, 11.33, 14.73, False), (7.68, 8.4, 11.81, False),
                                        (6.02, 6.20, 9.56, True)]:
            yy = self.yy
            yy.win_t0 = self.clock.now - wall
            yy.switch_key_at = self.clock.now
            yy.win_log = [('YY', 4.9, True), ('CHI', entry, True), ('YY', leave, True)]
            yy.summary.data['last_chisa_press_game_s'] = entry
            yy.switch_confirmed = yy.window_start_confirmed = True
            with patch.object(yy, 'time_elapsed_accounting_for_freeze', return_value=leave):
                yy.close_yanlan_window('test', True)
                window = yy.summary.data['yanlan']
                self.assertEqual(window['predicted_hit'], hit)
                self.assertEqual(window['xuanwu_actor_estimate'], 'CHI' if hit else 'YY')
                self.assertAlmostEqual(window['freeze_s'], wall - leave)
                self.assertEqual(window['buff_icon_status'], 'unknown')
                self.assertTrue(window['full_concerto_intro'])
                yy.switch_confirmed = False
                yy.win_log[-1] = ('YY', leave, False)
                yy.close_yanlan_window('unconfirmed', True)
                self.assertIsNone(yy.summary.data['yanlan']['predicted_hit'])
                self.assertFalse(yy.summary.data['yanlan']['full_concerto_intro'])

    def test_early_departure_and_concerto_sentinel(self):
        yy = self.yy
        yy.cur, yy.tight = self.chi, True
        yy.win_t0 = self.clock.now - 5.95
        yy.window_start_confirmed = True
        chars = {'YY': yy, 'CHI': self.chi}
        self.assertTrue(yy.play_rows((('>YY^', 50, 800, ''),), 'early', chars, 0))
        self.assertAlmostEqual(yy.switch_key_at - yy.win_t0, 6.15, places=2)
        self.task.get_current_con = lambda: 0.99
        self.chi.current_con = 1.0
        self.assertFalse(yy.peek_con_full(self.chi))
        self.assertFalse(yy.wait_con_at_least(self.chi, 1, cap=0.15))

    def test_chisa_quick_slow_flash_and_gear(self):
        yy = self.yy
        yy.tight, yy.cur = True, self.chi
        for white, path, ready in [(0.16, 'quick', True), (0.25, 'slow', True), (0.65, 'slow', False)]:
            with patch.object(yy, 'e_icon_white', return_value=white):
                yy.macro_key('E*', 0.05, 0)
                event = yy.summary.data['gates'][-1]
                self.assertEqual((event['path'], event['ready']), (path, ready))
        yy.chi_r_fired = True
        with patch.object(yy, 'chi_e_glyph', return_value='gear'), patch.object(self.chi, 'send_resonance_key') as key:
            yy.macro_key('A~', 1.1, 0)
            key.assert_called_once()

    def test_chisa_quick_lit_grace_requires_an_anchor_at_the_nominal_deadline(self):
        yy = self.yy
        for profile, anchor_at, lit, last_sample in [
            ('yanlan_tune', 0.105, True, 0.14),
            ('yanlan_tune', None, False, 0.12),
            ('yanlan_tune', 0.12, False, 0.12),
            ('baseline', 0.105, False, 0.12),
        ]:
            with self.subTest(profile=profile, anchor_at=anchor_at):
                self.task._yqs2_profile = profile
                yy.select_profile()
                elapsed = 0.0
                samples = iter((0.0, 0.02, 0.04, 0.06, 0.08, 0.105, 0.12, 0.14))
                sampled = []

                def next_frame():
                    nonlocal elapsed
                    elapsed = max(elapsed, next(samples))
                    sampled.append(elapsed)

                def wait(seconds):
                    nonlocal elapsed
                    elapsed = round(elapsed + seconds, 6)

                def white():
                    return 0.16 if anchor_at is not None and elapsed >= anchor_at else 0.0

                with ExitStack() as stack:
                    stack.enter_context(patch.object(vision_gates, 'time', SimpleNamespace(time=lambda: elapsed)))
                    stack.enter_context(patch.object(self.task, 'next_frame', side_effect=next_frame))
                    stack.enter_context(patch.object(yy, 'macro_wait', side_effect=wait))
                    stack.enter_context(patch.object(yy, 'read_hud', return_value=(True, self.chi.index, 3)))
                    stack.enter_context(patch.object(yy, 'e_icon_white', side_effect=white))
                    self.assertEqual(yy.chi_e_quick_lit(0.12)[0], lit)
                self.assertEqual(sampled[-1], last_sample)
                if profile == 'yanlan_tune':
                    self.assertEqual(elapsed, last_sample)

    def test_q_and_f_require_evidence(self):
        yy = self.yy
        self.task.slot = yy.index
        yy.is_current_char = True
        yy.macro_key('Q', 0.05, 0.05)
        yy.check_echo_used(yy)
        self.assertEqual(yy.summary.data['actions']['Q'], dict(status='sent', backend='PM', before_q_cd=None, after_r_cd=False))
        with patch.object(yy, 'f_prompt', side_effect=(True, True, False)):
            self.assertTrue(yy.try_f_break('tail'))
        self.assertEqual(yy.summary.data['actions']['F']['status'], 'sent')
        self.assertEqual(yy.summary.data['actions']['F']['consumption'], 'unknown')

    def test_echo_cd_reads_boolean_and_rejects_wrong_slot_or_missing_hud(self):
        yy, t = self.yy, self.task
        t.slot = yy.index
        t.has_cd = Mock(side_effect=(True, False, RuntimeError('no OCR')))
        with patch.object(yy, 'echo_available', return_value=None) as available:
            self.assertIs(yy.echo_cd_now(yy), True)
            self.assertIs(yy.echo_cd_now(yy), False)
            self.assertIsNone(yy.echo_cd_now(yy))
        available.assert_not_called()
        t.slot = self.chi.index
        self.assertIsNone(yy.echo_cd_now(yy))
        t.slot = yy.index
        t.hidden_until = self.clock.now + 1
        self.assertIsNone(yy.echo_cd_now(yy))
        self.assertEqual(t.has_cd.call_args_list, [call('echo', yy.index)] * 3)

    def test_q_keeps_pre_r_confirmation_and_baseline_adds_no_pre_r_reads(self):
        yy, t = self.yy, self.task
        t.slot = yy.index
        for before_q, after_r in [(False, None), (False, False), (True, True)]:
            with self.subTest(before_q=before_q, after_r=after_r):
                yy.summary = RoundSummary(t, 'opener', 'yanlan_tune')
                yy.profile = 'yanlan_tune'
                with patch.object(yy, 'echo_cd_now', side_effect=(before_q, True, after_r)) as read, patch.object(
                        yy, 'cast_yy_lib', side_effect=lambda char, hold, gap: yy.check_echo_used(char)):
                    yy.macro_key('Q', 0.05, 0.05)
                    yy.macro_key('RY', 0.05, 0.0)
                self.assertEqual(read.call_count, 3)
                self.assertEqual(yy.summary.data['actions']['Q'],
                                 dict(status='sent' if before_q else 'verified', backend='PM',
                                      before_q_cd=before_q, before_r_cd=True, after_r_cd=after_r))
        yy.profile = 'baseline'
        yy.summary = RoundSummary(t, 'opener', 'baseline')
        with patch.object(yy, 'echo_cd_now') as read, patch.object(yy, 'cast_yy_lib') as cast:
            yy.macro_key('Q', 0.05, 0.05)
            yy.macro_key('RY', 0.05, 0.0)
        read.assert_not_called()
        cast.assert_called_once_with(yy, 0.05, 0.0)
        self.assertNotIn('before_r_cd', yy.summary.data['actions']['Q'])

    def test_heavy_trace_template_hits_do_not_verify_the_action(self):
        yy = self.yy
        self.task.slot = yy.index
        with patch.object(yy, 'game_foreground', return_value=False), patch.object(
                yy, 'is_mouse_forte_full', side_effect=(True, False, RuntimeError('bad template'))):
            yy.hold_traced(0.83, 'heavy', 'yu1')
        action = yy.summary.data['actions']['yu1']
        self.assertEqual([lit for _, lit in action['forte_icon_trace']], [True, False, None])
        self.assertEqual((action['status'], action['released']), ('sent', True))
        self.assertEqual(action['forte_icon_unknown'],
                         [dict(elapsed_s=action['forte_icon_trace'][-1][0], reason='read_error',
                               hud_count=3, observed_actor='YangYangSp')])
        self.assertEqual(self.task.events, [(yy.index, 'down'), (yy.index, 'up')])

    def test_suisui_forte3_double_hit_and_first_cap_evidence(self):
        yy, t = self.yy, self.task
        t.slot = self.sui.index
        yy.cur = self.sui
        with patch.object(t, 'find_one', side_effect=(True, True)) as find:
            start = self.clock.now
            self.assertTrue(yy.wait_forte3('full'))
            self.assertGreaterEqual(self.clock.now - start, 0.012)
            self.assertEqual(find.call_args_list, [call(Labels.suisui_forte3, threshold=0.75)] * 2)
        self.assertTrue(yy.summary.data['gates'][-1]['full'])
        template_reads = 0

        def find_template(label, threshold):
            nonlocal template_reads
            if label == Labels.suisui_e1:
                return SimpleNamespace(confidence=0.86)
            self.assertEqual((label, threshold), (Labels.suisui_forte3, 0.75))
            template_reads += 1
            return template_reads == 1

        with patch.object(t, 'find_one', side_effect=find_template), patch.object(
                yy, 'fill_liberation', return_value=False), patch.object(yy, 'fire_r', return_value=False) as fire:
            start = self.clock.now
            yy.macro_key('R3', 0.05, 4.3)
            fire.assert_called_once()
            self.assertGreaterEqual(self.clock.now - start, 6.0)
            self.assertLess(self.clock.now - start, 6.1)
            event = yy.summary.data['gates'][-1]
            evidence = event['cap_observation']
            self.assertEqual((event['reason'], event['full'], evidence['observed_actor']), ('cap', False, 'Suisui'))
            self.assertEqual(evidence['suisui_e1']['confidence'], 0.86)
            self.assertIs(evidence['forte3']['matched'], False)
            self.assertIsInstance(evidence['frame_ts'], float)
            self.assertFalse(yy.wait_forte3('second cap'))
            self.assertNotIn('cap_observation', yy.summary.data['gates'][-1])

    def test_three_segment_gate_and_four_complete_tables(self):
        yy = self.yy
        with patch.object(self.task, 'find_one', side_effect=(True, False)):
            self.assertFalse(yy.forte3_full())
        yy.yy_ex_read = lambda: (True, 0.8, 0.01, 0)
        yy.liuxiang_level = lambda: 0
        yy.yy_form = lambda: ('羽', 0.3)
        yy.chi_e_glyph = lambda: 'e1'
        yy.e_icon_white = lambda: 0.16
        yy.flying = lambda: False
        yy.is_mouse_forte_full = lambda: False
        yy.game_foreground = lambda: False
        with tempfile.TemporaryDirectory() as tmp:
            path = self.task._yqs2_summary_path = Path(tmp) / 'summary.json'
            self.sui.do_perform()
            for _ in range(3):
                yy.do_perform()
            rows = json.loads(path.read_text(encoding='utf8'))['rounds']
        self.assertEqual([r['round'] for r in rows], ['opener', 'loop#1', 'loop#2', 'loop#3'])
        self.assertEqual([r['last_completed_row'] for r in rows], [59, 55, 55, 55])
        for row in rows:
            self.assertFalse(row['interrupted'])
            self.assertEqual(len(row['source_sha256']), 64)
            for r in ['Chisa.R', 'Suisui.R', 'YangYangSp.R']:
                self.assertEqual(row['actions'][r]['status'], 'verified')
            for attack in ('cang', 'yu1', 'yu2'):
                self.assertTrue(row['actions'][attack]['released'])
                self.assertTrue(row['actions'][attack]['forte_icon_trace'])
            self.assertIsNotNone(row['last_chisa_confirm_game_s'])

    def test_atomic_write_failure_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'result.json'
            atomic_json(target, {'original': 3})
            with patch('os.replace', side_effect=OSError('locked')), self.assertRaises(OSError):
                atomic_json(target, {'original': 4})
            self.assertEqual(json.loads(target.read_text()), {'original': 3})
            self.assertEqual(list(Path(tmp).iterdir()), [target])



class TestInstalledVariant(unittest.TestCase):
    def test_cli_router_six_slots_helper_reload_fallback_and_old_variant(self):
        self.addCleanup(loader.clear_team_cache)
        class LiveParty(BaseCombatTask):
            _yqs2_benchmark = True

            def __init__(self, order):
                self.char_config = {}
                self.info_set = Mock()
                self.name = 'offline live party'
                self.chars = [char_dict[label]['cls'](self, i, char_name=label) for i, label in enumerate(order)]

        labels = (Labels.char_chisa, Labels.char_suisui, Labels.yangyang_sp)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'custom_teams'
            old = import_team_source(SOURCE.with_name('yqs'), root=root)
            imported = subprocess.run(
                [sys.executable, '-X', 'utf8', 'tools/import_team.py', str(SOURCE.relative_to(ROOT)),
                 '--root', str(root), '--variant', 'yqs-2yu1cang'],
                cwd=ROOT, capture_output=True, encoding='utf8', errors='replace', timeout=60)
            self.assertEqual(imported.returncode, 0, imported.stderr[-1000:])
            target = root / (old['folder_name'] + '__yqs-2yu1cang')
            parties = [LiveParty(order) for order in permutations(labels)]
            executor = SimpleNamespace(get_all_tasks=lambda: parties)

            def reload():
                self.assertEqual(len(loader.reload_live_tasks(executor, root=root)), 6)

            reload()
            for task in parties:
                self.assertEqual(task._active_custom_team['folder_name'], target.name)
                for i, char in enumerate(task.chars):
                    self.assertEqual((char.name, char.index), (char_dict[char.char_name]['cls'].__name__, i))
                    self.assertEqual(Path(sys.modules[type(char).__module__].__file__).parent, target)

            helper = target / 'macro_tables.py'
            original = helper.read_text(encoding='utf8')
            helper.write_text(original.replace('OPENER_CANG_TRIM = YY_CANG_TRIM', 'OPENER_CANG_TRIM = 0.037'), encoding='utf8')
            reload()
            for task in parties:
                yy = next(c for c in task.chars if c.name == 'YangYangSp')
                task._yqs2_profile = 'baseline'
                yy.select_profile()
                self.assertEqual(yy.OPENER_CANG_TRIM, 0.037)

            # Missing role falls back individually. A broken imported helper fails the whole package.
            (target / 'Chisa.py').unlink()
            reload()
            for char in parties[0].chars:
                self.assertEqual(type(char) is char_dict[char.char_name]['cls'], char.name == 'Chisa')
            helper.write_text('raise RuntimeError("broken fixture")', encoding='utf8')
            reload()
            self.assertIsNone(parties[0]._active_custom_team)
            self.assertTrue(all(type(c) is char_dict[c.char_name]['cls'] for c in parties[0].chars))
            loader.set_active_team(ROLES, old['folder_name'], root=root)
            reload()
            self.assertTrue(all(t._active_custom_team['folder_name'] == old['folder_name'] for t in parties))
            self.assertTrue(all(Path(sys.modules[type(c).__module__].__file__).parent == Path(old['target_dir'])
                                for t in parties for c in t.chars))


class TestBenchmark(unittest.TestCase):
    def test_request_defaults_override_and_settlement_8031(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, OKWW_BENCH_REQUEST=str(Path(tmp) / 'request.json')):
            req = bench.load_request()
            self.assertEqual((req['expected_team'], req['timeout_s'], req['profile']), (bench.DEFAULT_TEAM, 260, 'yanlan_tune'))
            for profile in (None, 'baseline', 'yanlan_tune'):
                with self.subTest(profile=profile):
                    payload = {'timeout_s': 199}
                    if profile is not None:
                        payload['profile'] = profile
                    Path(os.environ['OKWW_BENCH_REQUEST']).write_text(json.dumps(payload), encoding='utf8')
                    self.assertEqual(bench.load_request()['timeout_s'], 199)
                    self.assertEqual(bench.load_request()['profile'], profile or 'yanlan_tune')
        words = ['队伍得分', '8031', 'SS', '当前总积分', '31223', '挑战进度', '第2轮（1/5）', '0%', '36.28%', '重新挑战']
        self.assertEqual(bench.parse_settlement(words), dict(score=8031, rank='SS', progress='第2轮（1/5）', boss_hp='36.28%'))
        self.assertIsNone(bench.parse_settlement(words[3:])['score'])

    def test_closed_loop_and_timeout_cleanup(self):
        for timeout in (False, True):
            with self.subTest(timeout=timeout), tempfile.TemporaryDirectory() as tmp:
                auto = type('AutoCombatTask', (), {})()
                auto.enabled, auto.enable, auto.disable = True, Mock(), Mock()
                task = Mock(spec=bench.Task)
                task.executor = SimpleNamespace(get_all_tasks=lambda: [auto])
                task.req = dict(timeout_s=260, profile='yanlan_tune')
                task.artifact_directory = tmp
                task._verify_party.return_value = {'folder_name': 'offline'}
                task._prep.return_value = True
                task._release.return_value = []
                task.in_combat.side_effect = (True, False)
                task._settlement.return_value = dict(score=8031, rank='SS', progress='第2轮', boss_hp='36.28%')
                if timeout:
                    task.get_current_char.return_value.perform.side_effect = TimeoutError('in macro')
                with patch.object(bench, 'reload_live_tasks') as reload:
                    if timeout:
                        with self.assertRaises(TimeoutError):
                            bench.Task.run(task)
                    else:
                        bench.Task.run(task)
                    reload.assert_called_once_with(task.executor)
                auto.disable.assert_called_once()
                auto.enable.assert_called_once()
                task.walk_until_f.assert_called_once()
                task.pick_f.assert_called_once_with(handle_claim=False)
                task.wait_combat.assert_called_once_with(target=True, time_out=25, raise_if_not_found=False)
                task.get_current_char.return_value.perform.assert_called_once()
                self.assertTrue(task.use_liberation)
                self.assertEqual(task._yqs2_summary_path, Path(tmp) / 'yqs_2yu1cang_summary.json')
                self.assertEqual(task._yqs2_profile, 'yanlan_tune')
                result = json.loads((Path(tmp) / 'result.json').read_text(encoding='utf8'))
                self.assertEqual(result['status'], 'timeout' if timeout else 'completed')
                self.assertTrue(result['returned_to_prep'])

    def test_deadline_interrupts_an_active_hold(self):
        clock = Clock()
        task = SimTask(clock)
        task._yqs2_deadline = clock.now + 0.1
        yy = task.chars[-1]
        with patch.object(macro_kit, 'time', clock), self.assertRaises(TimeoutError):
            yy.tap(4.4)
        self.assertLess(clock.now, task._yqs2_deadline + 0.11)
        self.assertEqual(task.events, [(0, 'down'), (0, 'up')])
