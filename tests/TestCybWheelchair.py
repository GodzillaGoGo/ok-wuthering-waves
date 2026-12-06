import importlib
from itertools import cycle, permutations
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

from src.char.BaseChar import BaseChar, SwitchPriority
from src.task.BaseCombatTask import NotInCombatException
from src.teams import loader
from src.teams.cyb_wheelchair import Calcharo, common, profiles, telemetry
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


PACKAGE = 'src.teams.cyb_wheelchair'
REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'src/teams/cyb_wheelchair'
ROLES = bench.CYB_TEAM
CLASSES = {role: getattr(importlib.import_module(f'{PACKAGE}.{role}'), role) for role in ROLES}
REQUEST = REPO.parent / 'plans/bench_request_cyb.json'


class OfflineCombat:
    """Exercise real turn dispatch and switching with a deterministic clock and HUD."""

    def __init__(self, order=ROLES, initial='Baizhi', profile='wheelchair_25s'):
        self.now = 100.0
        self.index = order.index(initial)
        self.visible = True
        self.actions = []
        self.in_liberation = False
        self.target_enemy_time_out = 30
        self._cyb_profile = profile
        self.chars = [CLASSES[role](self, index) for index, role in enumerate(order)]
        self.current.is_current_char = True
        self.mouse_down = Mock(side_effect=lambda: self.actions.append('down'))
        self.mouse_up = Mock(side_effect=lambda: self.actions.append('up'))
        self.send_key_up = Mock()
        self.get_current_con = Mock(return_value=1.0)
        self.check_health_bar = Mock(return_value=True)
        self.target_visible = Mock(return_value=True)
        self.check_combat = Mock()
        self.middle_click = Mock()
        self.add_freeze_duration = Mock()
        self.next_frame = Mock()
        self.wait_until = Mock(return_value=True)
        self.box_of_screen = Mock()
        self.find_one = Mock(return_value=None)
        self.is_pick_f = Mock(return_value=False)
        self.get_liberation_key = Mock(return_value='r')
        self.send_key = Mock(side_effect=self._send_key)
        for char in self.chars:
            char.reset_state()
            char.flying = Mock(return_value=False)
            char.resonance_available = Mock(return_value=True)
            char.send_resonance_key = Mock(side_effect=lambda: self.actions.append('E'))
            char.has_cd = Mock(return_value=True)
            char.echo_available = Mock(side_effect=cycle((True, False)))
            char.send_echo_key = Mock(side_effect=lambda: self.actions.append('Q'))
            char.liberation_available = Mock(return_value=True)
            char.click_liberation = Mock(side_effect=self._liberation)
            char.is_mouse_forte_full = Mock(return_value=True)
            char.switch_next_char = Mock(side_effect=AssertionError('unexpected framework fallback'))

    @property
    def current(self):
        return self.chars[self.index]

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, duration):
        self.now += duration

    def in_team(self):
        return self.visible, self.index, len(self.chars)

    def _send_key(self, key, **_):
        self.actions.append(key)
        if isinstance(key, int):
            self.index = key - 1

    def _liberation(self, **_):
        self.actions.append('R')
        return True


class TestCybWheelchair(unittest.TestCase):
    def make_combat(self, *args, **kwargs):
        task = OfflineCombat(*args, **kwargs)
        for module in (common, Calcharo, telemetry):
            clock = patch.object(module, 'time', task)
            clock.start()
            self.addCleanup(clock.stop)
        return task

    def test_background_input_and_imports(self):
        for path in SOURCE.glob('*.py'):
            with self.subTest(path=path.name):
                content = path.read_text(encoding='utf-8')
                for forbidden in ('SendInput', 'win32api', 'ctypes'):
                    self.assertNotIn(forbidden, content)
                self.assertNotIn('src.teams.', content)

    def test_isolated_import_and_loader(self):
        blocked_packages = ('src.teams.kzs_matrix', 'src.teams.csv_double_intro', PACKAGE)
        blocked = {name: None for name in (*blocked_packages, *tuple(sys.modules))
                   if any(name == package or name.startswith(package + '.') for package in blocked_packages)}
        source_hash = telemetry.source_fingerprint()
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, blocked):
            result = import_team_source(SOURCE, root=tmp, variant='cyb-wheelchair')
            installed = Path(result['target_dir'])
            self.assertEqual(installed.name, 'Baizhi__Calcharo__Yangyang__cyb-wheelchair')
            self.assertEqual(loader.resolve_active_team_folder(ROLES, root=tmp), installed)
            task = OfflineCombat()
            native = {role: CLASSES[role].__bases__[1] for role in ROLES}
            task.chars = [native[role](task, index, char_name='char_' + role.lower())
                          for index, role in enumerate(ROLES)]
            loader.apply_team_char_classes(task, root=tmp, enabled=True)
            for role, char in zip(ROLES, task.chars):
                self.assertIs(type(char).__bases__[1], native[role])
                self.assertEqual(Path(char.do_perform.__code__.co_filename).parent, installed)
            self.assertTrue(all(char._is_target_team() for char in task.chars))
            task.chars[0]._startup_done = True
            task.chars[1].on_combat_end(task.chars)
            self.assertFalse(task.chars[0]._startup_done)
            installed_package = type(task.chars[0]).__module__.rsplit('.', 1)[0]
            installed_telemetry = importlib.import_module(installed_package + '.telemetry')
            self.assertEqual(installed_telemetry.source_fingerprint(), source_hash)

    def test_all_slot_orders_and_initial_roles_converge_for_three_loops(self):
        cycle_roles = ('Baizhi', 'Yangyang', 'Calcharo')
        for order in permutations(ROLES):
            for opener in ROLES:
                with self.subTest(order=order, opener=opener), TemporaryDirectory() as tmp:
                    task = self.make_combat(order, opener)
                    task._cyb_summary_path = Path(tmp) / 'summary.json'
                    if opener != 'Baizhi':
                        task.current.perform()
                        self.assertEqual(task.actions, [task.index + 1])
                        task.get_current_con.assert_not_called()
                    for lap in range(4):
                        for role in cycle_roles:
                            self.assertEqual(task.current.name, role)
                            self.assertEqual(sum(char.is_current_char for char in task.chars), 1)
                            task.current.perform()
                            started = lap > 0 or role == 'Calcharo'
                            self.assertEqual([char._startup_done for char in task.chars], [started] * 3)
                    summary = json.loads(task._cyb_summary_path.read_text(encoding='utf-8'))
                    turns = summary['turns']
                    expected = [(role, 'f1') for role in cycle_roles] + [(role, 's1') for role in cycle_roles] * 3
                    if opener != 'Baizhi':
                        expected.insert(0, (opener, 'f0'))
                        self.assertFalse(turns[0]['handoff_intro'])
                    self.assertEqual([(turn['char'], turn['node']) for turn in turns], expected)
                    for row in turns:
                        self.assertEqual(row['handoff_intro'], row['node'] != 'f0')
                    for previous, current in zip(turns, turns[1:]):
                        self.assertEqual(current['source'], previous['char'])
                        self.assertEqual(current['intro'], previous['handoff_intro'])
                    self.assertEqual(task.current.name, 'Baizhi')
                    self.assertEqual(len(task.add_freeze_duration.call_args_list), 12)

    def test_role_skill_order(self):
        task = self.make_combat()
        task.current.perform()
        self.assertEqual(task.actions, ['down', 'up'] * 4 + ['E', 'Q', 'R', 3])
        task.actions.clear()
        task.current.perform()
        self.assertEqual(task.actions, ['E', 'R'] + ['down', 'up'] * 5 + ['Q', 2])

    def test_input_order_and_release_on_exceptions(self):
        task = self.make_combat()
        char = task.current
        char.sleep = Mock(side_effect=lambda duration, **_: task.actions.append(duration))
        char._tap_normal()
        self.assertEqual(task.actions, ['down', 0.06, 'up'])
        char.sleep.assert_called_once_with(0.06, check_combat=False)
        char.sleep.side_effect = RuntimeError('cancelled during hold')
        with self.assertRaisesRegex(RuntimeError, 'cancelled during hold'):
            char._timed_heavy()
        self.assertEqual(task.actions[-2:], ['down', 'up'])
        task.wait_until.side_effect = RuntimeError('cancelled during forte')
        with self.assertRaisesRegex(RuntimeError, 'cancelled during forte'):
            char.heavy_click_forte(char.is_mouse_forte_full)
        self.assertEqual(task.actions[-2:], ['down', 'up'])

    def test_burst_profiles_and_timed_fallback(self):
        scenarios = [('wheelchair_25s', True, 3, 0),
                     ('strict_2dm', True, 2, 0),
                     ('wheelchair_25s', False, 3, 3)]
        for profile, forte, expected, timed in scenarios:
            with self.subTest(profile=profile, forte=forte), TemporaryDirectory() as tmp:
                task = self.make_combat(initial='Calcharo', profile=profile)
                task._cyb_summary_path = Path(tmp) / 'summary.json'
                char = task.current
                char._entry_mode = 'f1'
                char.is_mouse_forte_full.return_value = forte
                with patch.object(char, '_timed_heavy', wraps=char._timed_heavy) as holds:
                    char.perform()
                summary = json.loads(task._cyb_summary_path.read_text(encoding='utf-8'))
                self.assertEqual(summary['turns'][0]['death_messengers'], expected)
                self.assertEqual(summary['death_messengers'], expected)
                self.assertEqual(summary['timed_death_messengers'], timed)
                self.assertEqual(holds.call_args_list.count(call()), timed)
                self.assertEqual(task.wait_until.call_count, expected - timed)
                self.assertEqual(task.current.name, 'Baizhi')
                self.assertEqual(task.current._entry_mode, 's1')

    def test_burst_falls_back_if_forte_hold_times_out(self):
        task = self.make_combat(initial='Calcharo', profile='strict_2dm')
        char = task.current
        task.wait_until.return_value = False
        char._cyb_turn = {'death_messengers': 0, 'timed_death_messengers': 0}
        char._death_messenger_burst()
        self.assertEqual(char._cyb_turn, {'death_messengers': 2, 'timed_death_messengers': 2})
        self.assertEqual(task.mouse_down.call_count, 4)
        self.assertEqual(task.mouse_up.call_count, 4)

    def test_calcharo_uses_e_to_charge_then_immediately_casts_qr(self):
        task = self.make_combat(initial='Calcharo')
        char = task.current
        char._entry_mode = 'f1'
        char.liberation_available.side_effect = lambda: 'E' in task.actions
        char.perform()
        self.assertEqual(task.actions[:3], ['E', 'Q', 'R'])
        char.click_liberation.assert_called_once_with(wait_if_cd_ready=0.3, click_f=False)

    def test_fire_liberation_retries_after_stiff_echo_swallow(self):
        task = self.make_combat(initial='Calcharo')
        char = task.current
        char.click_liberation.side_effect = [False, True]
        self.assertTrue(char._fire_liberation(window=1.0))
        self.assertEqual(char.click_liberation.call_count, 2)

    def test_missing_liberation_still_advances(self):
        task = self.make_combat(initial='Calcharo')
        char = task.current
        char._entry_mode = 'f1'
        char.liberation_available.return_value = False
        char.perform()
        char.click_liberation.assert_not_called()
        self.assertEqual(task.actions.count('E'), 7)
        self.assertEqual(task.current.name, 'Baizhi')

    def test_double_read_discards_transient_full_and_flat_switch_skips_reads(self):
        task = self.make_combat()
        char = task.current
        char.current_con = 1
        task.get_current_con.side_effect = [1.0, 0.99, 1.0, 1.0]
        self.assertFalse(char._exit_intro())
        self.assertAlmostEqual(task.now, 100.12)
        self.assertTrue(char._exit_intro())
        char._skip_con_check = True
        self.assertFalse(char._exit_intro())
        self.assertEqual(task.get_current_con.call_count, 4)

    def test_wave_grace_and_final_cleanup(self):
        task = self.make_combat(initial='Calcharo')
        task.current._entry_mode = 'f1'
        task.current.perform()
        char = task.current
        task.now += 12.0
        for member in task.chars:
            member.reset_state()
        self.assertTrue(all(member._startup_done for member in task.chars))
        self.assertEqual(char._entry_mode, 's1')
        self.assertTrue(char.intro_pending)
        task.now += 0.01
        for member in task.chars:
            member.reset_state()
        self.assertTrue(all(not member._startup_done for member in task.chars))
        self.assertIsNone(char._entry_mode)
        self.assertFalse(char.intro_pending)

        for member in task.chars:
            member._startup_done = True
            member._entry_mode = 's1'
        task.mouse_up.side_effect = RuntimeError('mouse release failed')
        with patch.object(char, 'release_all', wraps=char.release_all) as release:
            char.on_combat_end(task.chars)
        release.assert_called_once_with()
        task.send_key_up.assert_called_once_with('r')
        self.assertTrue(all(not member._startup_done and member._entry_mode is None for member in task.chars))

    def test_switch_aborts_cleanly_without_hud_and_falls_back_on_key_failure(self):
        task = self.make_combat()
        char = task.current
        target = char._find_teammate('Yangyang')
        task.visible = False
        with patch.object(char, 'wait_team_hud', return_value=False):
            with self.assertRaisesRegex(NotInCombatException, 'team hud missing before switch'):
                char._force_switch_to(target, 'f1')
        task.send_key.assert_not_called()
        char.switch_next_char.assert_not_called()
        self.assertIsNone(target._entry_mode)

        def fallback(free_intro):
            self.assertEqual(target.get_switch_priority(), SwitchPriority.MUST)
            self.assertEqual(char.get_switch_priority(), SwitchPriority.NO)
            char.handoff_to(target, free_intro)

        task.visible = True
        char.switch_next_char.side_effect = fallback
        with patch.object(char, 'switch_to_index', return_value=False):
            self.assertTrue(char._force_switch_to(target, 'f1'))
        self.assertEqual(target._entry_mode, 'f1')
        self.assertEqual(target.get_switch_priority(), SwitchPriority.NORMAL)

    def test_framework_fallback_keeps_opener_flat_without_reading_concerto(self):
        task = self.make_combat(initial='Yangyang')
        char = task.current
        target = char._find_teammate('Baizhi')

        def fallback(free_intro):
            self.assertFalse(free_intro)
            self.assertLess(char.get_current_con(), 1)
            self.assertFalse(char.is_con_full())
            char.handoff_to(target, free_intro)

        char.switch_next_char.side_effect = fallback
        with patch.object(char, 'switch_to_index', return_value=False):
            char.perform()
        task.get_current_con.assert_not_called()
        self.assertFalse(target.intro_pending)

    def test_combat_fast_path_and_bounded_retarget(self):
        task = self.make_combat()
        char = task.current
        task.target_visible.return_value = False
        self.assertTrue(char.check_combat())
        task.middle_click.assert_called_once_with(after_sleep=0)
        task.check_combat.assert_not_called()

        task.check_health_bar.return_value = False
        calls = []

        def wave():
            calls.append(task.target_enemy_time_out)
            if len(calls) == 1:
                raise NotInCombatException('wave')

        task.check_combat.side_effect = wave
        self.assertTrue(char.check_combat())
        self.assertEqual(calls, [1.5, 1.5])
        self.assertEqual(task.target_enemy_time_out, 30)
        self.assertEqual(task.middle_click.call_count, 2)
        task.check_combat.side_effect = NotInCombatException('lost')
        started = task.now
        with self.assertRaisesRegex(NotInCombatException, 'lost'):
            char.check_combat()
        self.assertAlmostEqual(task.now - started, 2.5)

    def test_f_break_confirmations_and_profile(self):
        for profile, prompts, expected in [
            ('wheelchair_25s', [True, False, True, False, False], 1),
            ('wheelchair_25s', cycle([True]), 0),
            ('wheelchair_25s_nof', [True], 0),
        ]:
            with self.subTest(profile=profile, confirmed=expected):
                task = self.make_combat(profile=profile)
                char = task.current
                char._cyb_turn = {'f_breaks': 0}
                with patch.object(char, '_f_break_prompt_ready', side_effect=prompts) as prompt:
                    self.assertEqual(char._try_f_break(), bool(expected))
                if profile == 'wheelchair_25s_nof':
                    prompt.assert_not_called()
                    task.send_key.assert_not_called()
                else:
                    task.send_key.assert_called_once_with('f', down_time=0.06, after_sleep=0)
                self.assertEqual(char._cyb_turn['f_breaks'], expected)

    def test_f_break_checks_labels_and_hud_loss(self):
        task = self.make_combat()
        char = task.current
        char._cyb_turn = {'f_breaks': 0}
        task.find_one.side_effect = [None, True]
        task.next_frame.side_effect = lambda: setattr(task, 'visible', False)
        self.assertTrue(char._try_f_break())
        self.assertEqual(char._cyb_turn['f_breaks'], 1)
        self.assertEqual(task.find_one.call_args_list, [
            call('f_break', box=task.box_of_screen.return_value, target_height=720, threshold=0.92),
            call('f_break_full', threshold=0.92),
        ])

    def test_non_target_team_delegates_to_builtins(self):
        task = self.make_combat()
        char = task.current
        for replacement in (None, BaseChar(task, 2)):
            task.chars[-1] = replacement
            with patch.object(CLASSES['Baizhi'].__bases__[1], 'do_perform', return_value='native') as perform:
                self.assertEqual(char.do_perform(), 'native')
                perform.assert_called_once()
            with patch.object(BaseChar, 'get_switch_priority', return_value=SwitchPriority.NO) as priority:
                self.assertEqual(char.get_switch_priority(), SwitchPriority.NO)
                priority.assert_called_once_with(None, False, False)

    def test_profile_and_summary_path_precedence(self):
        task = self.make_combat()
        task._cyb_summary_path = 'local.json'
        task._custom_team_summary_path = 'generic.json'
        task._custom_team_profile = 'strict_2dm'
        with patch.dict(os.environ, OKWW_CYB_PROFILE='wheelchair_25s_nof', OKWW_CYB_SUMMARY_PATH='env.json'):
            self.assertEqual(profiles.select_profile(task), 'wheelchair_25s')
            self.assertEqual(telemetry.summary_path(task), 'local.json')
            task._cyb_profile = None
            task._cyb_summary_path = None
            self.assertEqual(profiles.select_profile(task), 'strict_2dm')
            self.assertEqual(telemetry.summary_path(task), 'generic.json')
            task._custom_team_profile = None
            task._custom_team_summary_path = None
            self.assertEqual(profiles.select_profile(task), 'wheelchair_25s_nof')
            self.assertEqual(telemetry.summary_path(task), 'env.json')
            task._cyb_profile = 'unknown'
            with self.assertLogs(profiles.__name__, 'WARNING'):
                self.assertEqual(profiles.select_profile(task), profiles.DEFAULT_PROFILE)

    def test_bench_run_offline_writes_cyb_summary(self):
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(REQUEST)), TemporaryDirectory() as tmp:
            task = self.make_combat(initial='Calcharo')
            task.req = bench.load_request()
            self.assertEqual(task.req['expected_variant'], 'cyb-wheelchair')
            self.assertEqual(task.req['profile'], 'wheelchair_25s')
            self.assertIs(task.req['require_foreground'], False)
            task.current._entry_mode = 'f1'
            task.find_one.side_effect = [True, None, None, None, None]
            task.artifact_directory = tmp
            task.executor = Mock()
            task.executor.get_all_tasks.return_value = []
            task._prep = Mock(return_value=True)
            task.load_chars = Mock()
            task._verify_party = Mock(return_value=list(ROLES))
            task.walk_until_f = Mock(return_value=True)
            task.pick_f = Mock(return_value=True)
            task.wait_combat = Mock(return_value=True)
            task.switch_healer = Mock()
            task.in_combat = Mock(side_effect=[True, False])
            task.get_current_char = Mock(side_effect=lambda **_: task.current)
            task._release = Mock(return_value=[])
            task._settlement = Mock(return_value={'score': 100})
            with patch.object(bench, 'reload_live_tasks'), patch.object(bench, '_ensure_foreground') as foreground:
                foreground.return_value = False
                self.assertEqual(bench.Task.run(task)['status'], 'completed')
                foreground.assert_called_once_with(task, activate=False)
            summary = json.loads((Path(tmp) / 'cyb_wheelchair_summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['profile'], 'wheelchair_25s')
            self.assertEqual(summary['input_backend'], 'postmessage')
            self.assertEqual(summary['source_sha256'], telemetry.source_fingerprint())
            self.assertEqual(summary['death_messengers'], 3)
            self.assertEqual(summary['f_breaks'], 1)
            self.assertEqual(summary['turns'][0]['f_breaks'], 1)
            self.assertIn('Calcharo.f1', summary['timeline'])
            self.assertEqual(summary['slots'], {'Baizhi': 1, 'Calcharo': 2, 'Yangyang': 3})

    def test_telemetry_preserves_turn_error(self):
        task = self.make_combat()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'summary.json'
            with self.assertRaisesRegex(RuntimeError, 'turn failed'):
                with telemetry.record_turn(task.current, path):
                    raise RuntimeError('turn failed')
            summary = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(summary['turns'][0]['error'], 'RuntimeError')
