"""Offline contract tests for the 楽山 v1.0.2 QDM rotation."""

import ast
import json
import os
import tempfile
import time
import unittest
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.Labels import Labels
from src.char.BaseChar import CharType, SwitchPriority
from src.char.CharFactory import char_dict
from src.teams import loader
from src.teams.qdm_5r5z import macro_kit, macro_tables, telemetry
from src.teams.qdm_5r5z.Denia import Denia, NativeDenia
from src.teams.qdm_5r5z.Mornye import Mornye, NativeMornye
from src.teams.qdm_5r5z.Qingxiao import NativeQingxiao, Qingxiao
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src/teams/qdm_5r5z'
REFERENCE = ROOT.parent / 'plans/refs/github_qdm/lshan_5r5z_v102'
REQUEST = ROOT.parent / 'plans/bench_request_qdm.json'
LABELS = (Labels.char_denia, Labels.char_moning, Labels.char_qingxiao)
OPENER_SEGMENTS = ('JUMP', 'MOR-FALL', 'DEN-ER', 'MOR-R', 'DEN-EE', 'QING')
LOOP_SEGMENTS = ('MORNYE', 'DENIA', 'QING')


def constants(nodes):
    result = {}
    for node in nodes:
        if isinstance(node, ast.ClassDef):
            result.update(constants(node.body))
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    result[target.id] = ast.dump(node.value)
    return result


class PostMessageInteraction:
    """Fake backend used only to expose the runtime class name."""


class OfflineTask:
    _yqs2_benchmark = True
    skip_combat_check = False
    use_liberation = True

    def __init__(self, labels=LABELS, custom=True):
        self.executor = SimpleNamespace(interaction=PostMessageInteraction(), check_enabled=Mock())
        self.chars = []
        for index, label in enumerate(labels):
            info = char_dict[label]
            cls = dict(zip(LABELS, (Denia, Mornye, Qingxiao)))[label] if custom else info['cls']
            self.chars.append(cls(self, index, char_name=label, char_type=info['char_type']))
        self.chars[0].is_current_char = True
        self.jump = Mock()
        self.mouse_up = Mock()
        self.is_pick_f = Mock(return_value=False)

    def in_team(self):
        return True, 0, len(self.chars)

    def time_elapsed_accounting_for_freeze(self, start, intro_motion_freeze=False):
        return time.time() - start


def stub_primitives(den):
    """Leave the full opener, loop and segment orchestration in production code."""
    for name in (
        'macro_wait', 'macro_spam', 'macro_spam_live', 'spam_key', 'poke_until_hud_back',
        'mor_click_heavy', 'wait_forte_e', 'record_resonance_use', 'f_break_window',
        'spam_attack_and_f',
    ):
        setattr(den, name, Mock())

    def switch(target, **kwargs):
        den.cur = target
        den.macro_mark(f'>{target.name[:3]}')
        return True

    def fire(char, tag, **kwargs):
        den.macro_mark(f'{tag}_fired(x1)')
        return True

    def heavy(qing, *, tag, hold_since):
        den.macro_mark(f'{tag}Z1(forte)@1.0')
        den.macro_mark(f'{tag}Z2(hud)@2.0')
        return True, True, True

    den.quick_switch = Mock(side_effect=switch)
    den.fire_lib = Mock(side_effect=fire)
    den.fire_lib_through_anim = Mock(side_effect=fire)
    den.mor_hold_burst = Mock(return_value=True)
    den.den_ee_into_r = Mock(side_effect=lambda: fire(den, 'denEER'))
    den.qing_air_open = Mock(side_effect=lambda qing, *, with_a4, hold_at_e2: 1.0 if hold_at_e2 else None)
    den.qing_hold_burst = Mock(side_effect=heavy)
    den.spam_f = Mock(side_effect=lambda window, tag, **kw: den.macro_mark(f'{tag}(x2)'))
    den.wait_con_for_intro = Mock(return_value=True)


class TestQdm5R5Z(unittest.TestCase):
    def test_baseline_constants_match_reference_ast(self):
        ref = constants(ast.parse((REFERENCE / 'Denia.py').read_text(encoding='utf8')).body)
        actual = constants(ast.parse((SOURCE / 'macro_tables.py').read_text(encoding='utf8')).body)
        self.assertGreater(len(ref), 100)
        self.assertEqual(
            set(actual) - {
                'PROFILES', 'PROFILE_OVERRIDES',
                'ODD_LOOP_HOLD_AT_E2', 'ODD_LOOP_SKIP_F1',
                'DEN_R2_CHECK_LIT_FIRST', 'QING_Z2_REGRIP_AFTER_Z1', 'QING_RETRY_SKIP_Z1',
                'MOR_E_CD_CONFIRM_MIN',
            },
            set(ref),
        )
        for name, value in ref.items():
            with self.subTest(name=name):
                self.assertEqual(actual[name], value)
        self.assertEqual(macro_tables.PROFILES, ('baseline', 'zero_one_tune'))
        self.assertEqual(macro_tables.PROFILE_OVERRIDES['baseline'], {})
        self.assertEqual(macro_tables.MacroTables.ODD_LOOP_HOLD_AT_E2, True)
        self.assertEqual(macro_tables.MacroTables.ODD_LOOP_SKIP_F1, True)

    def test_background_input_and_benchmark_deadline(self):
        for path in SOURCE.glob('*.py'):
            with self.subTest(path=path.name):
                self.assertNotIn('SendInput', path.read_text(encoding='utf8'))
        task = OfflineTask()
        den = task.chars[0]
        with patch.object(macro_kit.threading, 'Thread') as thread:
            den.reset_state()
            thread.assert_not_called()
        task._yqs2_deadline = time.monotonic() - 1
        for delay in (0, 0.1):
            with self.subTest(delay=delay), self.assertRaises(TimeoutError):
                den.macro_wait(delay)

    def test_chinese_aliases_and_six_slot_permutations(self):
        aliases = {
            '清霄': 'Qingxiao', '清宵': 'Qingxiao', '达妮娅': 'Denia',
            '达尼亚': 'Denia', '达尼娅': 'Denia', '莫宁': 'Mornye',
        }
        for alias, name in aliases.items():
            self.assertEqual(loader.resolve_char_name(alias), name)
        self.assertEqual(loader.normalize_team(('清宵', '达尼亚', '莫宁')), bench.QDM_TEAM)
        self.addCleanup(loader.clear_team_cache)
        with tempfile.TemporaryDirectory() as root:
            imported = import_team_source(SOURCE, root=root, variant='qdm-5r5z')
            target = Path(imported['target_dir'])
            self.assertEqual(target.name, 'Denia__Mornye__Qingxiao__qdm-5r5z')
            for labels in permutations(LABELS):
                with self.subTest(labels=labels):
                    task = OfflineTask(labels, custom=False)
                    loader.apply_team_char_classes(task, root=root, enabled=True)
                    self.assertEqual(task._active_custom_team['folder_name'], target.name)
                    for index, (label, char) in enumerate(zip(labels, task.chars)):
                        self.assertEqual((char.name, char.index), (char_dict[label]['cls'].__name__, index))
                        self.assertEqual(char.char_name, label)
                        self.assertIsNot(type(char), char_dict[label]['cls'])
                    mor = next(char for char in task.chars if char.name == 'Mornye')
                    den = mor.macro()
                    qing = den.teammate('Qingxiao')
                    self.assertIs(qing.macro(), den)
                    self.assertFalse(mor.is_healer)
                    task.chars[qing.index] = None
                    self.assertEqual(mor.is_healer, NativeMornye(task, mor.index, char_type=CharType.HEALER).is_healer)

    def test_opener_priority_and_physical_f_rearm(self):
        task = OfflineTask()
        den, mor, qing = task.chars
        with (patch.object(NativeDenia, 'get_switch_priority', return_value=-1),
              patch.object(NativeMornye, 'get_switch_priority', return_value=-2),
              patch.object(NativeQingxiao, 'get_switch_priority', return_value=-3)):
            self.assertTrue(den.opener_pending())
            self.assertEqual(qing.get_switch_priority(), SwitchPriority.MUST)
            self.assertEqual(den.get_switch_priority(), SwitchPriority.NO)
            self.assertEqual(mor.get_switch_priority(), -2)
            self.assertIsNone(den.opener_blocked_by())

            with patch.object(den, 'perform_opener', return_value=True) as opener:
                qing.do_perform()
                opener.assert_called_once_with(qing)
            self.assertIn('armed-down', den.opener_blocked_by())
            self.assertEqual(mor.get_switch_priority(), SwitchPriority.MUST)
            self.assertEqual(qing.get_switch_priority(), -3)
            self.assertEqual(den.get_switch_priority(), -1)
            with patch.object(den, 'perform_loop', return_value=True) as loop:
                mor.do_perform()
                loop.assert_called_once_with(mor)
            den.reset_state()
            self.assertIn('ran ', den.opener_blocked_by())

            card = type('FStartCombatTask', (), {'enabled': True, 'f_start_delay': 2.0})()
            task.executor.trigger_tasks = [card]
            task._f_last_press = den.last_opener + 0.1
            with patch('src.teams.qdm_5r5z.rotation.time.time', return_value=task._f_last_press + 1):
                self.assertIn('waiting 2.00s', den.opener_blocked_by())
                card.f_start_delay = 0
                self.assertTrue(den.opener_pending())
                with patch.object(den, 'perform_opener', return_value=True) as opener:
                    mor.do_perform()
                    opener.assert_called_once_with(mor)

    def test_physical_f_watcher_records_only_press_edges(self):
        task = OfflineTask()
        task._yqs2_benchmark = False
        reader = Mock(side_effect=[0, 0x8000, 0x8000, 0, 0x8000, StopIteration])
        logger = Mock()
        with (patch.object(macro_kit.ctypes, 'windll', SimpleNamespace(user32=SimpleNamespace(GetAsyncKeyState=reader))),
              patch.object(macro_kit.threading, 'Thread') as thread,
              patch.object(macro_kit.time, 'sleep'),
              patch.object(macro_kit.time, 'time', side_effect=[10.0, 12.0])):
            macro_kit.start_f_watch(task, logger)
            macro_kit.start_f_watch(task, logger)
            thread.assert_called_once()
            thread.call_args.kwargs['target']()
        self.assertEqual(task._f_last_press, 12.0)
        self.assertEqual(task._f_pressed_at, 12.0)
        self.assertEqual(logger.info.call_count, 2)

    def test_opener_two_loops_and_summary(self):
        task = OfflineTask()
        den, mor, qing = task.chars
        stub_primitives(den)
        # Initialize a held attack so round cleanup also exercises native mouse-up.
        den.holding_attack = True
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / 'qdm_5r5z_summary.json'
            task._qdm_summary_path = summary
            task._custom_team_summary_path = Path(tmp) / 'ignored.json'
            self.assertTrue(den.perform_opener(qing))
            self.assertIs(den.cur, mor)
            self.assertEqual(den.loop_count, 0)
            self.assertFalse(den.holding_attack)
            task.mouse_up.assert_called_once()
            self.assertTrue(den.perform_loop(mor))
            self.assertTrue(den.perform_loop(mor))
            self.assertFalse(task.skip_combat_check)
            self.assertFalse(den.poking)
            self.assertEqual(den.loop_count, 2)
            self.assertEqual(
                [call.kwargs['hold_at_e2'] for call in den.qing_air_open.call_args_list],
                [False, True, False],
            )
            self.assertEqual(
                [call.kwargs['poke_after_hud'] for call in den.fire_lib_through_anim.call_args_list],
                [False, True, True],
            )
            self.assertEqual([call.kwargs['tag'] for call in den.spam_f.call_args_list], ['denF'])
            rounds = json.loads(summary.read_text(encoding='utf8'))['rounds']
            self.assertEqual([row['round'] for row in rounds], ['opener', 'loop_1', 'loop_2'])
            self.assertEqual([row['metrics']['mor_r_fired'] for row in rounds], [1, 0, 1])
            for row, segments in zip(rounds, (OPENER_SEGMENTS, LOOP_SEGMENTS, LOOP_SEGMENTS)):
                self.assertEqual(tuple(row['timelines']), segments)
                self.assertEqual(row['slots'], {'Denia': 1, 'Mornye': 2, 'Qingxiao': 3})
                self.assertEqual(row['profile'], 'baseline')
                self.assertEqual(row['input_backend'], 'postmessage')
                self.assertEqual(row['source_sha256'], telemetry.source_fingerprint())
                self.assertRegex(row['source_sha256'], r'^[0-9a-f]{64}$')
                self.assertTrue(row['completed'])
                self.assertIsNone(row['broken_reason'])
                self.assertGreaterEqual(row['wall_s'], 0)
                self.assertGreaterEqual(row['game_s'], 0)
                for metric in ('den_r1_fired', 'den_r2_fired', 'qing_r_fired', 'qing_h1', 'qing_h2'):
                    self.assertEqual(row['metrics'][metric], 1)
                self.assertEqual(row['metrics']['switch_timeouts'], 0)
                self.assertEqual(row['metrics']['con_not_full'], 0)
            self.assertIn('denF(x2)', rounds[1]['timelines']['DENIA'])
            self.assertIn('denF_none', rounds[2]['timelines']['DENIA'])
            self.assertEqual(list(Path(tmp).iterdir()), [summary])

    def test_round_exception_keeps_partial_marks_and_cleans_up(self):
        task = OfflineTask()
        den, mor, qing = task.chars
        stub_primitives(den)

        def fail(*args, **kwargs):
            den.holding_attack = True
            den.poking = True
            den.macro_mark('>MorFAIL')
            den.macro_mark('con(timeout)')
            raise TimeoutError('offline deadline')

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'qdm_5r5z_summary.json'
            with patch.dict(os.environ, {'OKWW_QDM_SUMMARY_PATH': str(path)}):
                for previous, method, entry, segment in (
                    (False, den.perform_opener, qing, 'JUMP'),
                    (True, den.perform_loop, mor, 'MORNYE'),
                ):
                    with self.subTest(segment=segment):
                        task.skip_combat_check = previous
                        den.opener_qing_jump = den.loop_seg_mornye = fail
                        with self.assertRaisesRegex(TimeoutError, 'offline deadline'):
                            method(entry)
                        self.assertIs(task.skip_combat_check, previous)
                        self.assertFalse(den.poking)
                        self.assertFalse(den.holding_attack)
                        row = json.loads(path.read_text(encoding='utf8'))['rounds'][-1]
                        self.assertFalse(row['completed'])
                        self.assertEqual(row['broken_reason'], 'TimeoutError: offline deadline')
                        self.assertIn('>MorFAIL', row['timelines'][segment])
                        self.assertEqual(row['metrics']['switch_timeouts'], 1)
                        self.assertEqual(row['metrics']['con_not_full'], 1)
            self.assertEqual(task.mouse_up.call_count, 2)

    def test_benchmark_request_defaults_and_passive_foreground(self):
        with patch.dict(os.environ, {'OKWW_BENCH_REQUEST': str(REQUEST)}):
            request = bench.load_request()
        self.assertEqual(request['profile'], 'baseline')
        self.assertEqual(request['expected_variant'], 'qdm-5r5z')
        self.assertIs(request['require_foreground'], False)
        with tempfile.TemporaryDirectory() as tmp, patch.object(bench, 'reload_live_tasks'):
            root = Path(tmp)
            minimal = root / 'request.json'
            minimal.write_text(json.dumps({'expected_team': bench.QDM_TEAM}), encoding='utf8')
            with patch.dict(os.environ, {'OKWW_BENCH_REQUEST': str(minimal)}):
                defaults = bench.load_request()
            self.assertEqual((defaults['profile'], defaults['expected_variant']), ('baseline', 'qdm-5r5z'))
            win = SimpleNamespace(hwnd=1, is_foreground=Mock(return_value=False))
            task = Mock(spec=bench.Task)
            task.executor = SimpleNamespace(get_all_tasks=lambda: [], interaction=SimpleNamespace(hwnd_window=win))
            task.artifact_directory = tmp
            task.req = request
            task._prep.return_value = True
            task._verify_party.return_value = {'folder_name': 'offline'}
            task.in_combat.return_value = False
            task._release.return_value = []
            task._settlement.return_value = {'score': 1}
            with patch.object(bench.ctypes, 'windll') as windll:
                result = bench.Task.run(task)
                windll.user32.ShowWindow.assert_not_called()
                windll.user32.SwitchToThisWindow.assert_not_called()
            win.is_foreground.assert_called_once()
            self.assertIs(result['foreground_before_combat'], False)
            self.assertEqual(task._qdm_summary_path, root / 'qdm_5r5z_summary.json')
            self.assertEqual(task._custom_team_summary_path, task._qdm_summary_path)
            self.assertEqual(task._qdm_profile, 'baseline')

    def test_zero_one_tune_profile_and_early_qing_r_telemetry(self):
        task = OfflineTask()
        task._qdm_profile = 'zero_one_tune'
        den, mor, qing = task.chars
        stub_primitives(den)
        den.qing_air_open = Mock(return_value=None)
        den.f_break_window = Mock(return_value=False)
        den.qing_hold_burst = Mock(return_value=(True, True, False))
        den.mor_click_heavy = Mock(return_value=True)
        den.mor_finish = Mock()
        den.loop_seg_denia = Mock()

        with tempfile.TemporaryDirectory() as tmp:
            summary_path = Path(tmp) / 'qdm_5r5z_summary.json'
            task._qdm_summary_path = summary_path
            self.assertTrue(den.perform_loop(mor))
            self.assertEqual(den.profile, 'zero_one_tune')
            self.assertEqual(den.L_MOR_HOLD_TO_E, 3.10)
            self.assertEqual(den.MOR_E_TO_HEAVY, 0.90)
            self.assertEqual(den.L_MOR_HEAVY_TO_R, 1.34)
            self.assertEqual(den.MOR_E_CD_CONFIRM_MIN, 3.0)
            self.assertIsNone(den.QING_Z2_REGRIP_AFTER_Z1)
            den.qing_air_open.assert_called_once_with(qing, with_a4=False, hold_at_e2=False)
            den.f_break_window.assert_not_called()

            # Early R fired in qingZ2AF -> NOFIRE(back0) followed by qingRanim(ok,anim,>=0.80s)
            summary = telemetry.RoundSummary(task, 'opener', 'zero_one_tune', 0.0)
            summary.finish(
                [
                    'qingR_NOFIRE(x44,back0,2.53s)@38.20',
                    'qingRanim(ok,anim,x16,2.14s)@40.35',
                ],
                27.6,
                41.6,
            )
            rounds = json.loads(summary_path.read_text(encoding='utf8'))['rounds']
            metrics = rounds[-1]['metrics']
            self.assertEqual(metrics['qing_r_anim_ok'], 1)
            self.assertEqual(metrics['qing_r_early_in_z2af'], 1)
            self.assertEqual(metrics['qing_r_fired'], 1)

            # Retry after h1=True, h2=False must pass skip_z1=True under zero_one_tune
            den.qing_hold_burst = Mock(side_effect=[(True, False, False), (True, True, True)])
            den.seg_qingxiao(qing, mor, with_a4=False, hold_at_e2=False, skip_f1=True)
            self.assertEqual(den.qing_hold_burst.call_count, 2)
            self.assertNotIn('skip_z1', den.qing_hold_burst.call_args_list[0].kwargs)
            self.assertIs(den.qing_hold_burst.call_args_list[1].kwargs.get('skip_z1'), True)

            # mor_send_e under zero_one_tune must not short-circuit on residual 0.7s CD before sending E
            task.get_cd = Mock(side_effect=[0.7, 16.0, 16.0])
            task.next_frame = Mock()
            mor.send_resonance_key = Mock()
            mor.record_resonance_use = Mock()
            self.assertTrue(den.mor_send_e(mor, tag='morHeavy'))
            mor.send_resonance_key.assert_called_once()


if __name__ == '__main__':
    unittest.main()
