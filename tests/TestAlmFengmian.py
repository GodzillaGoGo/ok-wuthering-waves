import ast
import importlib
import itertools
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from ok.device.interaction_methods.post_message import PostMessageInteraction

from src.char.BaseChar import Elements, SwitchPriority
from src.char.CharFactory import char_dict
from src.teams import loader
from src.teams.alm_fengmian import common, profiles, telemetry
from src.teams.alm_fengmian.Aemeath import Aemeath
from src.teams.alm_fengmian.Linnai import Linnai
from src.teams.alm_fengmian.Mornye import Mornye
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'src/teams/alm_fengmian'
REQUEST = REPO.parent / 'plans/bench_request_alm.json'
REFERENCE = REPO.parent / 'plans/refs/github_alm/fengmian_v100'
CUSTOM = (Aemeath, Linnai, Mornye)
ROLES = tuple(role.__name__ for role in CUSTOM)
PORTRAITS = dict(Aemeath='char_aemeath', Linnai='char_linnai2', Mornye='char_moning_new')


class TestAlmFengmian(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.summary = self.tmp / telemetry.SUMMARY_NAME
        self.now = 100.0
        clock = SimpleNamespace(time=lambda: self.now)
        for role in (*CUSTOM, common):
            module = common if role is common else importlib.import_module(role.__module__)
            self.enterContext(patch.object(module, 'time', clock))
        self.watch = self.enterContext(patch.object(common, 'start_enable_watch'))
        self.enterContext(patch.dict(os.environ, OKWW_ALM_PROFILE='', OKWW_ALM_SUMMARY_PATH='',
                                     OKWW_ALM_SNAP_DIR=''))

    def advance(self, seconds, **kwargs):
        self.now += seconds

    def party(self, order=CUSTOM):
        task = SimpleNamespace(
            artifact_directory=self.tmp, chars=[], _alm_phase='OP_MOR', _alm_last_active=self.now,
            executor=SimpleNamespace(interaction=Mock(spec=PostMessageInteraction)),
            f_break=Mock(return_value=True), mouse_up=Mock(), mouse_down=Mock(),
            next_frame=Mock(), middle_click=Mock(), reset_to_false=Mock(),
            get_current_con=Mock(return_value=1.0), is_con_full=Mock(return_value=True),
            time_elapsed_accounting_for_freeze=lambda start, intro: self.now - start,
        )
        task.chars = [
            cls(task, index, char_name=PORTRAITS[cls.__name__], ring_index=Elements.WIND)
            for index, cls in enumerate(order)
        ]
        by_name = {char.name: char for char in task.chars}
        task.field = by_name['Mornye'].index
        for char in task.chars:
            char.alm_field_index = lambda: task.field
            char.switch_next_char = Mock(side_effect=lambda: setattr(
                task, 'field', by_name[common.PHASE_OWNER[task._alm_phase]].index))
            char.alm_hud = Mock(return_value=True)
            char.sleep = Mock(side_effect=self.advance)
        return task, *task.chars

    def read_summary(self):
        return json.loads(self.summary.read_text(encoding='utf-8'))

    def prepare_aemeath(self, aem):
        aem.alm_spam_a = Mock(return_value=4)
        aem.alm_spam = Mock()
        aem.alm_poll = Mock(side_effect=lambda cond, *args, **kwargs: cond())
        aem.click_echo = Mock()
        aem.cast_lib = Mock(return_value=True)
        aem.heavy_if_lit = Mock(return_value=True)
        aem.cast_enhanced_e = Mock(return_value=True)
        aem.enhance_e_available = Mock(return_value=True)
        aem.enhanced_e_into_heavy = Mock(return_value=(True, True))
        aem.cast_r2 = Mock(return_value=False)
        aem.alm_wait_con = Mock(return_value=(True, [1., 1.]))

    def prepare_linnai(self, lin):
        lin.alm_sleep = Mock(side_effect=self.advance)
        lin.alm_poll = Mock(side_effect=lambda cond, *args, **kwargs: cond())
        lin.liberation_available = Mock(return_value=True)
        lin.click_liberation = Mock(return_value=True)
        lin.alm_spam = Mock()
        lin.forte_full_stable = Mock(return_value=True)
        lin.is_mouse_forte_full = Mock(return_value=False)
        lin.resonance_available = Mock(return_value=False)
        lin.send_echo_key = Mock()
        lin.wait_for_accelerate_ready = Mock(return_value=False)
        lin.alm_wait_con = Mock(return_value=(True, [1., 1.]))

    def test_package_static_boundaries(self):
        for path in SOURCE.glob('*'):
            if path.suffix not in ('.py', '.json'):
                continue
            with self.subTest(path=path.name):
                code = path.read_text(encoding='utf-8')
                for forbidden in ('SendInput', 'win32api', 'ctypes', 'GetAsyncKeyState', 'D:/hsw-dev'):
                    self.assertNotIn(forbidden, code)
                if path.suffix == '.py':
                    for node in ast.walk(ast.parse(code)):
                        if isinstance(node, ast.ImportFrom) and node.level == 0:
                            self.assertFalse((node.module or '').startswith('src.teams'))
                        elif isinstance(node, ast.Import):
                            self.assertFalse(any(n.name.startswith('src.teams') for n in node.names))
        self.assertFalse(common.SNAP_ENABLED)

    def test_reference_constants_and_unmodified_methods_match(self):
        def members(path, class_name, exclude):
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            body = tree.body if class_name is None else next(
                node.body for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
            return [ast.dump(node) for node in body
                    if isinstance(node, ast.Assign) and not any(
                        isinstance(target, ast.Name) and target.id in exclude for target in node.targets)
                    or isinstance(node, ast.FunctionDef) and node.name not in exclude]

        for role, changed in {
            'Aemeath': {'burst', 'enhanced_e_into_heavy', 'spam_e_through_anim'},
            'Linnai': {'full_combo', 'alm_probe', 'lin_try_f', 'alm_fill_extra'},
            'Mornye': {'ground_rise', 'air_combo'},
        }.items():
            with self.subTest(role=role):
                exclude = changed | {'do_perform', 'on_combat_end'}
                self.assertEqual(members(REFERENCE / f'{role}.py', role, exclude),
                                 members(SOURCE / f'{role}.py', role, exclude))
        self.assertEqual(members(REFERENCE / 'Aemeath.py', None, {'SNAP_DIR'}),
                         members(SOURCE / 'common.py', None, set()))

    def test_all_slot_orders_and_portrait_aliases(self):
        for portrait, role in (('char_linnai', Linnai), ('char_linnai2', Linnai),
                               ('char_moning', Mornye), ('char_moning_new', Mornye)):
            self.assertIs(char_dict[portrait]['cls'], role.__bases__[1])
        for order in itertools.permutations(CUSTOM):
            task, *chars = self.party(order)
            for phase, owner in common.PHASE_OWNER.items():
                with self.subTest(order=order, phase=phase):
                    common.alm_set_phase(task, phase)
                    self.assertTrue(common.alm_in_team(task))
                    for char in chars:
                        priority = SwitchPriority.MUST if char.name == owner else SwitchPriority.NO
                        self.assertEqual(char.get_switch_priority(), priority)
                    active = next(char for char in chars if char.name == owner)
                    self.assertEqual(active.alm_begin(), phase)
                    self.assertFalse(active.check_f_on_switch)

    def test_native_fallback_accepts_non_postmessage_backend(self):
        task, *chars = self.party()
        task.executor.interaction = object()
        for char in chars:
            task.chars = [char, None, SimpleNamespace(name='Other')]
            native = type(char).__bases__[1]
            with self.subTest(role=char.name), patch.object(native, 'do_perform') as perform, \
                    patch.object(native, 'get_switch_priority') as priority:
                self.assertIs(char.do_perform(), perform.return_value)
                self.assertIs(char.get_switch_priority(char, True, True), priority.return_value)
                perform.assert_called_once_with()
                priority.assert_called_once_with(char, True, True)
        self.watch.assert_not_called()
        self.assertFalse(self.summary.exists())

    def test_rejects_non_postmessage_for_alm(self):
        task, *chars = self.party()
        task.executor.interaction = object()
        for char in chars:
            with self.subTest(role=char.name), self.assertRaisesRegex(
                    RuntimeError, '^ALM requires the PostMessage interaction backend$'):
                char.do_perform()
        self.watch.assert_not_called()
        task.mouse_down.assert_not_called()
        self.assertFalse(self.summary.exists())

    def test_wrong_owner_hands_off_without_recording_stage(self):
        task, aem, _, mor = self.party()
        aem.do_perform()
        aem.switch_next_char.assert_called_once_with()
        self.assertEqual(task.field, mor.index)
        self.assertEqual(task._alm_phase, 'OP_MOR')
        self.assertFalse(self.summary.exists())

    def test_complete_opener_and_loop_with_phase_specific_actions(self):
        task, aem, lin, mor = self.party()
        task.add_freeze_duration = Mock()
        self.prepare_aemeath(aem)
        self.prepare_linnai(lin)
        mor.ground_rise = Mock(side_effect=lambda tl: tl.mark('groundA'))
        mor.alm_spam_a = Mock(return_value=3)
        mor.alm_sleep = Mock(side_effect=self.advance)
        mor.alm_poll = Mock(return_value=True)
        mor.click_liberation = Mock(return_value=True)
        mor.click_echo = Mock()
        mor.alm_wait_con = Mock(return_value=(True, [1., 1.]))
        phases = ['OP_MOR', 'OP_LIN', 'OP_AEM', 'LP_MOR', 'LP_LIN_E',
                  'LP_AEM_A', 'LP_LIN', 'LP_AEM', 'LP_MOR']
        for phase, following in itertools.pairwise(phases):
            with self.subTest(phase=phase):
                self.assertEqual(task._alm_phase, phase)
                char = task.chars[task.field]
                self.assertEqual(char.name, common.PHASE_OWNER[phase])
                char.do_perform()
                self.assertEqual(task._alm_phase, following)
        summary = self.read_summary()
        stages = summary['stages']
        self.assertEqual([row['phase'] for row in stages], phases[:-1])
        self.assertEqual([row['next_phase'] for row in stages], phases[1:])
        marks = {row['phase']: [mark.rsplit('@', 1)[0] for mark in row['timeline']] for row in stages}
        self.assertIn('mechHeavy(ok)', marks['OP_AEM'])
        self.assertFalse(any(mark.startswith('mechHeavy') for mark in marks['LP_AEM']))
        self.assertIn('E', marks['OP_LIN'])
        self.assertNotIn('E', marks['LP_LIN'])
        self.assertIn('F_accel', marks['OP_LIN'])
        self.assertIn('F_accel', marks['LP_LIN'])
        self.assertIn('E(cd)', marks['LP_LIN_E'])
        self.assertIn('intro_air', marks['LP_MOR'])
        mor.ground_rise.assert_called_once()
        self.assertEqual(aem.heavy_if_lit.call_count, 1)
        self.assertEqual(task.f_break.call_count, 4)
        self.assertEqual(summary['mor_r_ok_count'], 2)
        self.assertEqual(summary['lin_r_ok_count'], 2)
        self.assertEqual(summary['aem_r1_ok_count'], 2)
        self.assertEqual(summary['aem_f_ok_count'], 2)
        self.assertEqual(summary['switch_retry_total'], 0)

    def test_aemeath_heavy_requires_dark_then_fresh_lit_and_dark(self):
        task, aem, _, _ = self.party()
        task._alm_profile = 'baseline'
        aem.alm_sleep = Mock(side_effect=self.advance)
        aem.send_ee_until_dark = Mock(return_value=True)
        for fresh_highlight in (False, True):
            with self.subTest(fresh_highlight=fresh_highlight):
                start = self.now
                aem.has_long_action = lambda: (self.now - start < 0.6 or
                                              fresh_highlight and 3.0 <= self.now - start < 3.25)
                self.assertEqual(aem.enhanced_e_into_heavy(), (True, fresh_highlight))
        self.assertEqual(task.mouse_up.call_count, 2)
        self.assertFalse(task._alm_holding)

    def test_human_ee_retry_restarts_heavy_hold_only_in_matrix_tune(self):
        for profile, retry in (('matrix_tune', True), ('baseline', False)):
            with self.subTest(profile=profile):
                task, aem, _, _ = self.party()
                task._alm_profile = profile
                aem.alm_sleep = Mock(side_effect=self.advance)
                start = self.now
                sends = []

                def send_ee():
                    sends.append(self.now)
                    return True

                aem.send_ee_until_dark = Mock(side_effect=send_ee)
                aem.enhance_e_available = Mock(return_value=True)
                aem.has_long_action = lambda: len(sends) == 2 and 3.0 <= self.now - sends[-1] < 3.25
                inputs = Mock()
                inputs.attach_mock(aem.send_ee_until_dark, 'ee')
                inputs.attach_mock(task.mouse_down, 'down')
                inputs.attach_mock(task.mouse_up, 'up')

                self.assertEqual(aem.enhanced_e_into_heavy(), (True, retry))
                expected = [call.ee(), call.down(), call.up()]
                self.assertEqual(inputs.mock_calls, expected * (2 if retry else 1))
                self.assertFalse(task._alm_holding)
                if retry:
                    aem.enhance_e_available.assert_called_once_with()
                    self.assertGreaterEqual(sends[1] - start, 0.85)
                    self.assertLess(sends[1] - start, 0.85 + aem.AEM_HEAVY_POLL)
                    self.assertGreaterEqual(self.now - start, 0.85 + 3.25)
                else:
                    aem.alm_hud.assert_not_called()
                    aem.enhance_e_available.assert_not_called()

    def test_matrix_tune_does_not_retry_human_ee_after_animation_or_while_icon_is_dark(self):
        for hud_hides in (False, True):
            with self.subTest(hud_hides=hud_hides):
                task, aem, _, _ = self.party()
                task._alm_profile = 'matrix_tune'
                start = self.now
                aem.alm_sleep = Mock(side_effect=self.advance)
                aem.alm_hud.side_effect = lambda: not (hud_hides and 0.2 <= self.now - start < 2.5)
                aem.send_ee_until_dark = Mock(return_value=True)
                aem.enhance_e_available = Mock(return_value=hud_hides)
                aem.has_long_action = lambda: 3.0 <= self.now - start < 3.25
                self.assertEqual(aem.enhanced_e_into_heavy(), (True, True))
                aem.send_ee_until_dark.assert_called_once_with()
                task.mouse_up.assert_called_once_with()
                if hud_hides:
                    aem.enhance_e_available.assert_not_called()
                else:
                    aem.enhance_e_available.assert_called()

    def test_aemeath_r2_gate_does_not_fire_r1_and_recovers_at_most_twice(self):
        task, aem, _, _ = self.party()
        task._alm_profile = 'baseline'
        aem._aem_burst_n = 1
        aem.enhance_e_available = Mock(return_value=True)
        aem.enhanced_e_into_heavy = Mock(return_value=(True, True))
        aem.send_liberation_key = Mock()
        aem.liberation_available = Mock(return_value=True)
        aem.lib2_available = Mock(return_value=False)
        aem.record_liberation_use = Mock()

        def poll(cond, timeout, action=None, interval=0.05):
            if action is aem.send_liberation_key:
                action()
                aem.alm_hud.return_value = False
            return cond()

        aem.alm_poll = Mock(side_effect=poll)
        with self.subTest(locked=True):
            tl = common.Timeline(aem, 'locked')
            self.assertFalse(aem.cast_r2(tl))
            self.assertEqual(aem.enhanced_e_into_heavy.call_count, 2)
            self.assertEqual(aem.lib2_available.call_count, 3)
            aem.send_liberation_key.assert_not_called()
        with self.subTest(locked=False):
            tl = common.Timeline(aem, 'unlocks on first recovery')
            aem.lib2_available.side_effect = [False, True]
            self.assertTrue(aem.cast_r2(tl))
            aem.send_liberation_key.assert_called_once_with()
            aem.record_liberation_use.assert_called_once_with()

    def test_baseline_nof_skips_initial_f_and_retry(self):
        task, aem, _, _ = self.party()
        self.prepare_aemeath(aem)
        task._alm_profile = 'baseline_nof'
        common.alm_set_phase(task, 'OP_AEM')
        aem.do_perform()
        task.f_break.assert_not_called()
        summary = self.read_summary()
        self.assertEqual(summary['profile'], 'baseline_nof')
        self.assertTrue(any(mark.startswith('F(disabled)@') for mark in summary['stages'][0]['timeline']))
        self.assertEqual(summary['aem_f_ok_count'], 0)
        aem.heavy_if_lit.assert_called_once()

    def test_baseline_retries_f_after_initial_failure(self):
        task, aem, _, _ = self.party()
        task._alm_profile = 'baseline'
        self.prepare_aemeath(aem)
        task.f_break.side_effect = [False, True]
        common.alm_set_phase(task, 'LP_AEM')
        aem.do_perform()
        self.assertEqual(task.f_break.call_count, 2)
        summary = self.read_summary()
        self.assertTrue(any(mark.startswith('F_retry(ok)@') for mark in summary['stages'][0]['timeline']))
        self.assertEqual(summary['aem_f_ok_count'], 1)

    def test_linnai_e_fallback_and_late_liberation(self):
        task, _, lin, _ = self.party()
        task._alm_profile = 'baseline'
        self.prepare_linnai(lin)
        common.alm_set_phase(task, 'LP_LIN')
        lin.liberation_available.side_effect = [False, False, True]
        lin.click_liberation.side_effect = [False, True]
        lin.forte_full_stable.side_effect = [False, True]
        lin.resonance_available.return_value = True
        lin.do_perform()
        summary = self.read_summary()
        marks = [mark.rsplit('@', 1)[0] for mark in summary['stages'][0]['timeline']]
        self.assertLess(marks.index('R(no)'), marks.index('E_fallback'))
        self.assertLess(marks.index('E_fallback'), marks.index('R_late(ok)'))
        self.assertEqual(summary['lin_r_ok_count'], 0)
        self.assertEqual(summary['lin_r_late_ok_count'], 1)
        self.assertEqual(lin.click_liberation.call_args_list, [call(click_f=False)] * 2)
        lin.alm_wait_con.assert_called_once_with(1.5)
        task.f_break.assert_not_called()

    def test_linnai_rescue_f_triggers_only_in_matrix_tune_rescue_points(self):
        for profile, point in itertools.product(
                ('matrix_tune', 'baseline'), ('start_and_probe', 'forte', 'accel', 'con')):
            with self.subTest(profile=profile, point=point):
                task, _, lin, _ = self.party()
                task._alm_profile = profile
                task._alm_phase = 'OP_LIN'
                task.field = lin.index
                lin.is_current_char = True
                task.wait_until = Mock()
                task.add_freeze_duration = Mock()
                self.prepare_linnai(lin)
                lin.click = Mock()
                lin.alm_guard = Mock()
                lin.alm_glow = Mock(return_value=False)
                lin.is_forte_full = Mock(return_value=False)
                lin.alm_spam_a = Mock()
                lin.forte_full_stable.return_value = point != 'forte'
                lin.wait_for_accelerate_ready.return_value = point != 'accel'
                if point == 'con':
                    task.get_current_con.side_effect = lambda: 1.0 if task.f_break.called else 0.6
                    lin.alm_glow.side_effect = lambda: task.f_break.called
                    task.is_con_full.side_effect = [False] + [True] * common.FULL_CONFIRM
                    lin.alm_wait_con.return_value = (False, 'stalled')

                timeline = Mock()
                lin._alm_tl = timeline
                lin.alm_probe()
                task.f_break.assert_not_called()
                lin.full_combo(timeline, with_e=True)

                if profile == 'matrix_tune' and point != 'start_and_probe':
                    task.f_break.assert_called_once_with()
                    timeline.mark.assert_any_call(f'F_{point}')
                else:
                    task.f_break.assert_not_called()

    def test_mornye_ground_fallback_when_loop_intro_is_not_airborne(self):
        task, _, _, mor = self.party()
        common.alm_set_phase(task, 'LP_MOR')
        mor.alm_poll = Mock(side_effect=[False, True])
        mor.ground_rise = Mock()
        mor.air_combo = Mock()
        actions = Mock()
        actions.attach_mock(mor.ground_rise, 'rise')
        actions.attach_mock(mor.air_combo, 'air')
        mor.do_perform()
        self.assertEqual([entry[0] for entry in actions.mock_calls], ['rise', 'air'])
        self.assertEqual(task._alm_phase, 'LP_LIN_E')

    def test_guard_waits_for_wave_releases_attack_and_relocks(self):
        for profile, threshold, settle in (('baseline', 1.5, 1.5), ('matrix_tune', 1.0, 0.35)):
            with self.subTest(profile=profile):
                task, aem, _, _ = self.party()
                task._alm_profile = profile
                task._alm_guard_on = True
                task._alm_holding = True
                aem.alm_enemy_bar = Mock(side_effect=[False, False, True])
                aem.alm_target_visible = Mock(side_effect=[False, False, False, True])
                with telemetry.record_stage(aem, 'OP_AEM'):
                    aem.alm_guard(force=True)
                    self.advance(threshold)
                    aem.alm_guard(force=True)
                task.mouse_up.assert_called_once_with()
                task.middle_click.assert_called_once_with()
                self.assertEqual(aem.sleep.call_args_list, [call(settle, check_combat=False),
                                                           call(common.RELOCK_CONFIRM, check_combat=False)])
                self.assertFalse(task._alm_holding)
                self.assertEqual(self.read_summary()['wave_wait_total'], 1)

    def test_alm_poll_excludes_next_wave_pause_only_in_matrix(self):
        for profile in ('matrix_tune', 'matrix_tune_nof', 'baseline', 'baseline_nof'):
            with self.subTest(profile=profile):
                task, aem, _, _ = self.party()
                task._alm_profile = profile
                task._alm_wave_paused_s = 8.0
                start = self.now
                wave_pause = 3.5
                settle = aem._cfg('wave_resume_settle', common.WAVE_RESUME_SETTLE)
                aem.alm_enemy_bar = Mock(return_value=True)
                aem.alm_target_visible = Mock(side_effect=[False, True])
                wave_wait = Mock(wraps=aem.alm_wait_next_wave)

                def first_boss_frame():
                    self.advance(wave_pause - settle - common.RELOCK_CONFIRM)
                    task.next_frame.side_effect = None

                def guard():
                    if self.now - start >= 0.25 and not wave_wait.called:
                        task.next_frame.side_effect = first_boss_frame
                        wave_wait('next boss')

                aem.alm_guard = guard
                condition = lambda: self.now - start >= wave_pause + 0.75
                matrix = profile.startswith('matrix_tune')
                self.assertIs(aem.alm_poll(condition, 1.0), matrix)
                wave_wait.assert_called_once_with('next boss')
                task.middle_click.assert_called_once_with()
                self.assertAlmostEqual(task._alm_wave_paused_s, 8.0 + (wave_pause if matrix else 0.0))

    def test_wave_wait_cap_uses_shorter_matrix_limit_only_after_hud_loss(self):
        for profile, hud_lost, cap in (('baseline', True, 20), ('matrix_tune', True, 4),
                                       ('matrix_tune', False, 20)):
            with self.subTest(profile=profile, hud_lost=hud_lost):
                task, aem, _, _ = self.party()
                task._alm_profile = profile
                task._alm_guard_on = True
                aem.alm_hud.return_value = not hud_lost
                aem.alm_enemy_bar = Mock(return_value=False)
                aem.alm_target_visible = Mock(return_value=False)
                aem.alm_guard(force=True)
                self.advance(common.HUD_LOST_ABORT + 0.1 if hud_lost else 1.0)
                start = self.now
                with self.assertRaisesRegex(common.AlmBossGone, f'，{cap}s'):
                    aem.alm_guard(force=True)
                self.assertGreaterEqual(self.now - start, cap)
                self.assertLess(self.now - start, cap + 0.21)

    def test_guard_relock_throttles_and_stops_after_confirmation(self):
        task, aem, _, _ = self.party()
        task._alm_guard_on = True
        task._alm_holding = True
        aem.alm_enemy_bar = Mock(return_value=True)
        aem.alm_target_visible = Mock(return_value=False)
        aem.alm_guard(force=True)
        task.middle_click.assert_not_called()
        task._alm_holding = False
        aem.alm_guard(force=True)
        aem.alm_guard(force=True)
        task.middle_click.assert_called_once_with()
        self.advance(common.RELOCK_CONFIRM + 0.01)
        aem.alm_guard(force=True)
        self.assertEqual(task.middle_click.call_count, 2)
        aem.alm_target_visible.return_value = True
        aem.alm_guard(force=True)
        self.assertIsNone(task._alm_g['unlocked'])
        self.assertEqual(task._alm_g['relock_n'], 0)

    def test_abort_resets_general_mode_and_keeps_4c_checkpoint(self):
        for farm in (False, True):
            with self.subTest(farm=farm):
                task, aem, _, _ = self.party()
                if farm:
                    task._restart_done_time = 0
                common.alm_set_phase(task, 'LP_AEM')
                aem.alm_target_visible = Mock(return_value=False)
                aem.alm_enemy_bar = Mock(return_value=False)

                def lose_enemy(*args, **kwargs):
                    aem.alm_guard(force=True)
                    self.advance(common.NO_ENEMY_ABORT)
                    aem.alm_guard(force=True)

                if not farm:
                    aem.alm_wait_next_wave = Mock(side_effect=common.AlmBossGone('no next wave'))
                aem.burst = Mock(side_effect=lose_enemy)
                aem.do_perform()
                summary = self.read_summary()
                stage = summary['stages'][0]
                self.assertTrue(stage['aborted'])
                self.assertIn('AlmBossGone:', stage['error'])
                self.assertEqual(summary['abort_total'], 1)
                task.mouse_up.assert_called_once_with()
                if farm:
                    task.reset_to_false.assert_called_once()
                    self.assertEqual(stage['next_phase'], 'LP_AEM')
                    self.advance(common.NEW_FIGHT_GAP + 1)
                    self.assertEqual(common.alm_phase(task), 'LP_AEM')
                else:
                    self.assertEqual(stage['next_phase'], 'OP_MOR')
                    task.reset_to_false.assert_not_called()

    def test_pause_discards_stage_and_4c_three_failures_restart_loop(self):
        task, aem, _, _ = self.party()
        task._restart_done_time = 0
        common.alm_set_phase(task, 'LP_AEM')

        def paused(*args, **kwargs):
            self.advance(common.PAUSE_GAP + 1)
            aem.alm_guard(force=True)

        aem.burst = Mock(side_effect=paused)
        aem.alm_open_fight = Mock(return_value=True)
        task._alm_guard_on = True
        for _ in range(3):
            task._alm_guard_on = True
            aem.do_perform()
        self.assertEqual(task._alm_phase, 'LP_MOR')
        self.assertEqual(self.read_summary()['abort_total'], 3)

    def test_release_attack_and_combat_end_delegate_even_if_release_raises(self):
        task, *chars = self.party()
        for char in chars:
            with self.subTest(role=char.name):
                task.mouse_up.reset_mock()
                char.alm_mouse_down()
                char.release_attack()
                task.mouse_up.assert_called_once_with()
                self.assertFalse(task._alm_holding)
                native = type(char).__bases__[1]
                with patch.object(native, 'on_combat_end') as combat_end:
                    self.assertIs(char.on_combat_end(task.chars), combat_end.return_value)
                    self.assertEqual(task.mouse_up.call_count, 2)
                    with patch.object(char, 'release_attack', side_effect=RuntimeError('up failed')):
                        self.assertIs(char.on_combat_end(task.chars), combat_end.return_value)
                    self.assertEqual(combat_end.call_args_list, [call(task.chars)] * 2)

    def test_telemetry_records_counts_buffs_retry_and_framework_error(self):
        task, aem, _, _ = self.party()
        common.alm_set_phase(task, 'OP_AEM')
        aem.has_intro = True
        aem._alm_con_full = False
        aem.switch_next_char = Mock()
        aem.alm_poll = Mock(side_effect=[False, True, True])

        def burst(tl, opener):
            for mark in ('F_retry(ok)', 'R1(ok)', 'R2_recover1', 'R2(ok)', 'con_wait(TIMEOUT)'):
                tl.mark(mark)
            aem.alm_buff_report('R2')

        aem.burst = Mock(side_effect=burst)
        aem.do_perform()
        common.alm_set_phase(task, 'LP_AEM')
        aem.burst.side_effect = RuntimeError('framework stopped')
        with self.assertRaisesRegex(RuntimeError, 'framework stopped'):
            aem.do_perform()
        summary = self.read_summary()
        self.assertEqual(summary['source_sha256'], telemetry.source_fingerprint())
        self.assertEqual(len(summary['source_sha256']), 64)
        self.assertEqual(summary['input_backend'], 'postmessage')
        self.assertEqual(summary['profile'], 'matrix_tune')
        self.assertEqual(summary['slots'], dict(Aemeath=1, Linnai=2, Mornye=3))
        rows = summary['stages']
        self.assertEqual([row['idx'] for row in rows], [1, 2])
        self.assertEqual(rows[0]['t_s'], 0)
        self.assertGreaterEqual(rows[0]['elapsed_s'], 0)
        self.assertIsNone(rows[0]['error'])
        self.assertTrue(rows[0]['intro'])
        self.assertEqual(rows[0]['actor'], 'Aemeath')
        self.assertEqual(rows[0]['next_phase'], 'LP_MOR')
        self.assertEqual(rows[0]['buff_reports'][0]['tag'], 'R2')
        self.assertEqual(len(rows[0]['buff_reports'][0]['details']), len(common.BUFFS))
        self.assertEqual(rows[1]['error'], 'RuntimeError: framework stopped')
        self.assertTrue(rows[1]['aborted'])
        self.assertTrue(rows[1]['timeline'][-1].startswith('EXC@'))
        for key, expected in dict(stage_count=2, opener_aem_count=1, loop_aem_count=1,
                                  aem_r1_ok_count=1, aem_r2_ok_count=1, aem_r2_recover_total=1,
                                  aem_f_ok_count=1, con_timeout_total=1, abort_total=1,
                                  switch_retry_total=1, wave_wait_total=0).items():
            self.assertEqual(summary[key], expected, key)

    def test_atomic_write_failure_preserves_file_and_does_not_interrupt_stage(self):
        task, aem, _, _ = self.party()
        self.summary.write_text('{"prior": true}', encoding='utf-8')
        common.alm_set_phase(task, 'LP_AEM_A')
        aem.alm_spam_a = Mock(return_value=4)
        aem.alm_poll = Mock(return_value=True)
        with patch.object(telemetry.os, 'replace', side_effect=OSError('busy')), \
                self.assertLogs(telemetry.__name__, level='WARNING'):
            aem.do_perform()
        self.assertEqual(task._alm_phase, 'LP_LIN')
        self.assertEqual(self.read_summary(), {'prior': True})
        self.assertEqual(list(self.tmp.iterdir()), [self.summary])

    def test_linnai_con_confirm_prefers_glow_and_requires_stable_reading_in_matrix_tune(self):
        def check(method, profile, role, readings, glow, expected_frames, expected_source):
            task, *chars = self.party()
            task._alm_profile = profile
            task.is_con_full.side_effect = readings
            char = next(char for char in chars if char.name == role)
            char.alm_guard = Mock()
            char.alm_glow = Mock(side_effect=glow)
            char.alm_fill_extra = None
            char.resonance_available = Mock(return_value=False)
            char.click = Mock()
            char.sleep.side_effect = lambda *args, **kwargs: self.advance(0.125)
            start = self.now

            confirmed, reason = getattr(char, method)(3.0)

            self.assertTrue(confirmed)
            self.assertTrue(char._alm_con_full)
            self.assertEqual(task.next_frame.call_count, expected_frames)
            self.assertEqual(self.now - start, (expected_frames - 1) * 0.125)
            self.assertTrue(reason.startswith(expected_source), reason)

        for method in ('alm_wait_con', 'alm_fill_con'):
            fill = method == 'alm_fill_con'
            reading_source = '補滿' if fill else '讀數'
            with self.subTest(method=method, signal='glow within grace'):
                check(method, 'matrix_tune', 'Linnai', [True] * 7, [False] * 5 + [True] * 2,
                      7, '補滿' if fill else '光圈')
            with self.subTest(method=method, signal='reading at grace boundary'):
                check(method, 'matrix_tune', 'Linnai', [True] * 13, [False] * 13,
                      13, reading_source)
            with self.subTest(method=method, signal='reading streak reset'):
                check(method, 'matrix_tune', 'Linnai', [True] * 11 + [False] + [True] * 5,
                      [False] * 17, 17, reading_source)
            for profile, role in (('baseline', 'Linnai'), ('matrix_tune', 'Mornye'),
                                  ('matrix_tune', 'Aemeath')):
                with self.subTest(method=method, profile=profile, role=role):
                    check(method, profile, role, [True] * 2, [False] * 2, 2, reading_source)

    def test_profile_and_summary_path_precedence(self):
        task = SimpleNamespace(artifact_directory=self.tmp)
        self.assertEqual(profiles.DEFAULT_PROFILE, 'matrix_tune')
        self.assertEqual(profiles.select_profile(task), 'matrix_tune')
        self.assertEqual(profiles.PROFILES['baseline'], dict(aem_f_break=True, lin_f_mode='off'))
        self.assertEqual(profiles.PROFILES['baseline_nof'], dict(aem_f_break=False, lin_f_mode='off'))
        self.assertEqual(set(profiles.PROFILES), {'baseline', 'baseline_nof', 'matrix_tune', 'matrix_tune_nof'})
        matrix_tune = profiles.PROFILES['matrix_tune']
        self.assertEqual(matrix_tune, dict(
            aem_f_break=True,
            lin_f_mode='rescue',
            lin_con_glow_grace=1.5,
            lin_con_full_confirm=5,
            no_enemy_abort=1.0,
            wave_resume_settle=0.35,
            wave_wait_hud_cap=4.0,
            wave_pause_clock=True,
            aem_human_ee_verify_anim=True,
            aem_human_ee_anim_hide=0.85,
        ))
        self.assertEqual(profiles.PROFILES['matrix_tune_nof'], dict(matrix_tune, aem_f_break=False))
        self.assertEqual(telemetry.summary_path(task), self.summary)
        with patch.dict(os.environ, OKWW_ALM_PROFILE='baseline_nof', OKWW_ALM_SUMMARY_PATH='env.json'):
            self.assertEqual(profiles.select_profile(task), 'baseline_nof')
            self.assertEqual(telemetry.summary_path(task), 'env.json')
            task._custom_team_profile = 'baseline'
            task._custom_team_summary_path = 'generic.json'
            self.assertEqual(profiles.select_profile(task), 'baseline')
            self.assertEqual(telemetry.summary_path(task), 'generic.json')
            task._alm_profile = 'baseline_nof'
            task._alm_summary_path = 'alm.json'
            self.assertEqual(profiles.select_profile(task), 'baseline_nof')
            self.assertEqual(telemetry.summary_path(task), 'alm.json')

    def test_bench_request_profiles(self):
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(REQUEST)):
            request = bench.load_request()
        self.assertEqual(tuple(request['expected_team']), ROLES)
        self.assertEqual(request['expected_variant'], 'alm-fengmian')
        self.assertEqual(request['profile'], 'matrix_tune')
        self.assertFalse(request['require_foreground'])
        self.assertEqual(request['foreground_wait_s'], 0)
        tmp_request = self.tmp / 'request.json'
        request.pop('expected_variant')
        request.pop('profile')
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(tmp_request)):
            tmp_request.write_text(json.dumps(request), encoding='utf-8')
            self.assertEqual(bench.load_request()['profile'], 'matrix_tune')
            for profile in ('baseline', 'baseline_nof', 'matrix_tune', 'matrix_tune_nof'):
                with self.subTest(profile=profile):
                    tmp_request.write_text(json.dumps(dict(request, profile=profile)), encoding='utf-8')
                    loaded = bench.load_request()
                    self.assertEqual(loaded['profile'], profile)
                    self.assertEqual(loaded['expected_variant'], 'alm-fengmian')
            tmp_request.write_text(json.dumps(dict(request, profile='unknown')), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Unknown profile'):
                bench.load_request()

    def test_import_to_temp_root_loads_independent_roles_and_helpers(self):
        result = import_team_source(SOURCE, root=self.tmp, variant='alm-fengmian')
        installed = loader.resolve_active_team_folder(ROLES, root=self.tmp)
        self.assertIsNotNone(installed)
        self.assertEqual(installed.name, 'Aemeath__Linnai__Mornye__alm-fengmian')
        self.assertEqual(result['team'], list(ROLES))
        classes = loader.load_team_classes(ROLES, installed)
        self.assertEqual(set(classes), set(ROLES))
        mixins = {cls.__bases__[0] for cls in classes.values()}
        self.assertEqual(len(mixins), 1)
        self.assertNotIn(common.AlmMixin, mixins)
        for role, cls in classes.items():
            self.assertEqual(cls.__name__, role)
            self.assertTrue(issubclass(cls, loader.get_builtin_char_classes()[role]))
            self.assertEqual(Path(importlib.import_module(cls.__module__).__file__).parent, installed)
        synthetic = next(iter(mixins)).__module__.rsplit('.', 1)[0]
        installed_telemetry = importlib.import_module(f'{synthetic}.telemetry')
        self.assertEqual(installed_telemetry.source_fingerprint(), telemetry.source_fingerprint())
