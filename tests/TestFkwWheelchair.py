import ast
import importlib
import itertools
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from ok.device.interaction_methods.post_message import PostMessageInteraction

from src.char.BaseChar import CharType, SwitchPriority
from src.char.Cantarella import Cantarella as NativeCantarella
from src.char.Phrolova import Phrolova as NativePhrolova
from src.char.Verina import Verina as NativeVerina
from src.teams import loader
from src.teams.fkw_wheelchair import lshan_macro, profiles, telemetry
from src.teams.fkw_wheelchair.Cantarella import Cantarella
from src.teams.fkw_wheelchair.Phrolova import Phrolova
from src.teams.fkw_wheelchair.Verina import Verina
from tools import bench_custom_team as bench
from tools.import_team import import_team_source

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'src' / 'teams' / 'fkw_wheelchair'
PLANS = REPO.parent / 'plans'
REFERENCE = PLANS / 'refs' / 'github_fkw' / 'lshan_fkb_v110' / 'Phrolova.py'
NATIVE = {'Cantarella': NativeCantarella, 'Phrolova': NativePhrolova, 'Verina': NativeVerina}
CUSTOM = {'Cantarella': Cantarella, 'Phrolova': Phrolova, 'Verina': Verina}
ROLES = tuple(CUSTOM)


class Clock:
    now = 100.0

    def time(self):
        return self.now

    monotonic = time

    def advance(self, seconds, *args, **kwargs):
        self.now += seconds


class TestFkwWheelchair(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.summary = Path(tmp) / telemetry.SUMMARY_NAME
        self.enterContext(patch.object(lshan_macro, 'start_enable_watch'))

    def party(self, order=ROLES, classes=CUSTOM):
        task = SimpleNamespace(
            chars=[], use_liberation=True, skip_combat_check=False,
            executor=SimpleNamespace(interaction=Mock(spec=PostMessageInteraction)),
            _fkw_summary_path=self.summary,
        )
        members = {
            role: classes[role](task, slot, char_name='char_' + role.lower(),
                                char_type=CharType.MAIN_DPS if role == 'Phrolova' else CharType.HEALER)
            for slot, role in enumerate(order)
        }
        task.chars = list(members.values())
        return task, members['Phrolova'], members['Cantarella'], members['Verina']

    def test_static_background_and_isolated_dependencies(self):
        forbidden = ('SendInput', 'win32api', 'ctypes', 'src.teams.', 'Douling', 'bl_gua',
                     'start_f_watch', 'F_VK')
        for path in SOURCE.glob('*.py'):
            with self.subTest(path=path.name):
                content = path.read_text(encoding='utf-8')
                for token in forbidden:
                    self.assertNotIn(token, content)
        self.assertFalse((SOURCE / 'common.py').exists())

    def test_import_and_loader_in_isolation(self):
        packages = {name: None for name in sys.modules if name.startswith('src.teams.')
                    and name not in {'src.teams.loader', 'src.teams.axis_spec'}}
        for name in ('cyb_wheelchair', 'csv_double_intro', 'kzs_matrix', 'fkw_wheelchair'):
            packages[f'src.teams.{name}'] = None
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, packages):
            result = import_team_source(SOURCE, root=tmp, variant='fkw-wheelchair')
            installed = Path(result['target_dir'])
            self.assertEqual(installed.name, 'Cantarella__Phrolova__Verina__fkw-wheelchair')
            self.assertEqual(loader.resolve_active_team_folder(ROLES, root=tmp), installed)
            task, *_ = self.party(classes=NATIVE)
            loader.apply_team_char_classes(task, root=tmp, enabled=True)
            for role, char in zip(ROLES, task.chars):
                self.assertIsInstance(char, NATIVE[role])
                self.assertEqual(Path(char.do_perform.__code__.co_filename).parent, installed)
                self.assertTrue(char.is_in_phro_cycle)
            package = type(task.chars[1]).__module__.rsplit('.', 1)[0]
            imported = importlib.import_module(package + '.telemetry')
            self.assertEqual(imported.source_fingerprint(), telemetry.source_fingerprint())

    def test_manifest(self):
        manifest = json.loads((SOURCE / 'team.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['version'], '2.0.0')
        self.assertEqual(manifest['name'], 'FKW Lshan-Verina (Phrolova-Cantarella-Verina)')
        self.assertEqual(manifest['characters'], list(ROLES))
        self.assertEqual(manifest['files'], {name: f'{name}.py' for name in ROLES})
        self.assertEqual(manifest['code_mode'], 'import')

    def test_target_supports_do_not_claim_healer_slot(self):
        _, phro, can, ver = self.party()
        self.assertFalse(can.is_healer)
        self.assertFalse(ver.is_healer)
        self.assertFalse(phro.is_healer)

    def test_non_target_supports_delegate_to_native(self):
        task, _, can, ver = self.party()
        task.chars.remove(next(char for char in task.chars if char.name == 'Phrolova'))
        for char, native in ((can, NativeCantarella), (ver, NativeVerina)):
            with self.subTest(role=char.name), patch.object(native, 'do_perform') as perform, \
                    patch.object(native, 'get_switch_priority') as priority:
                self.assertTrue(char.is_healer)
                self.assertIs(char.do_perform(), perform.return_value)
                self.assertIs(char.get_switch_priority(None, True, False), priority.return_value)
                perform.assert_called_once_with()
                priority.assert_called_once_with(None, True, False)

    def test_target_support_fallback_yields_after_short_attack(self):
        _, _, can, ver = self.party()
        for char in (can, ver):
            with self.subTest(role=char.name):
                char.continues_normal_attack = Mock()
                char.switch_next_char = Mock()
                char.do_perform()
                self.assertFalse(char.check_f_on_switch)
                char.continues_normal_attack.assert_called_once_with(0.6)
                char.switch_next_char.assert_called_once_with()

    def test_opener_priority_and_all_slot_orders(self):
        for order in itertools.permutations(ROLES):
            with self.subTest(order=order):
                task, phro, can, ver = self.party(order)
                self.assertTrue(phro.opener_pending())
                for char, expected in ((phro, SwitchPriority.MUST),
                                       (can, SwitchPriority.NO), (ver, SwitchPriority.NO)):
                    self.assertIs(phro.teammate(char.name), char)
                    self.assertIs(task.chars[char.index], char)
                    self.assertEqual(char.get_switch_priority(), expected)

    def test_external_f_timestamp_still_rearms_opener(self):
        task, phro, *_ = self.party()
        clock = Clock()
        phro.last_opener = 99.0
        with patch.object(lshan_macro, 'time', clock):
            self.assertFalse(phro.opener_pending())
            task._f_last_press = 99.5
            self.assertTrue(phro.opener_pending())

    def mock_rotation(self, phro):
        sequence = Mock()
        for name in ('seg_phrolova', 'quick_switch', 'switch_to_verina', 'seg_can_pass',
                     'seg_verina', 'seg_cantarella', 'release_attack'):
            setattr(phro, name, getattr(sequence, name))
        phro.time_elapsed_accounting_for_freeze = Mock(return_value=0.0)
        return sequence

    def test_opener_order(self):
        task, phro, can, ver = self.party()
        sequence = self.mock_rotation(phro)
        self.assertTrue(phro.perform_opener(phro))
        self.assertEqual(sequence.mock_calls, [
            call.seg_phrolova(opener=True),
            call.switch_to_verina(ver, tag='op', read_con=True, click_during=True),
            call.seg_verina(ver, can, opener=True, tag='op维'),
            call.seg_cantarella(can),
            call.release_attack(),
        ])
        self.assertFalse(task.skip_combat_check)
        self.assertTrue(all(not char.check_f_on_switch for char in task.chars))

    def test_opener_switches_from_current_support_first(self):
        _, phro, can, _ = self.party()
        sequence = self.mock_rotation(phro)
        phro.perform_opener(can)
        self.assertEqual(sequence.mock_calls[0], call.quick_switch(phro, click_during=False))

    def test_loop_order_cantarella_enters_twice(self):
        task, phro, can, ver = self.party()
        sequence = self.mock_rotation(phro)
        self.assertTrue(phro.perform_loop(phro))
        self.assertEqual(sequence.mock_calls, [
            call.seg_phrolova(opener=False),
            call.quick_switch(can, read_con=True, click_during=True),
            call.seg_can_pass(can, ver),
            call.seg_verina(ver, can, opener=False, tag='L维'),
            call.seg_cantarella(can),
            call.release_attack(),
        ])
        self.assertFalse(task.skip_combat_check)

    def test_cycle_exception_releases_and_restores_combat_check(self):
        task, phro, _, _ = self.party()
        sequence = self.mock_rotation(phro)
        for kind, previous in (('opener', False), ('loop', True)):
            with self.subTest(kind=kind):
                task.skip_combat_check = previous
                sequence.seg_phrolova.side_effect = RuntimeError('interrupted')
                sequence.release_attack.reset_mock()
                with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                    getattr(phro, 'perform_' + kind)(phro)
                sequence.release_attack.assert_called_once_with()
                self.assertEqual(task.skip_combat_check, previous)
                self.assertFalse(phro.poking)

    def test_failed_handoff_stops_before_wrong_character_skills(self):
        task, phro, _, _ = self.party()
        sequence = self.mock_rotation(phro)
        sequence.switch_to_verina.return_value = False
        self.assertFalse(phro.perform_opener(phro))
        sequence.seg_verina.assert_not_called()
        sequence.seg_cantarella.assert_not_called()
        sequence.release_attack.assert_called_once_with()
        self.assertFalse(task.skip_combat_check)
        summary = json.loads(self.summary.read_text(encoding='utf-8'))
        self.assertEqual(summary['cycles'][0]['error'], 'handoff_failed')

    def test_cantarella_pass_switches_without_attacking(self):
        _, phro, can, ver = self.party()
        can.has_intro = True
        phro.switch_to_verina = Mock(return_value=True)
        self.assertTrue(phro.seg_can_pass(can, ver))
        phro.switch_to_verina.assert_called_once_with(
            ver, tag='坎过门', read_con=True, click_during=False)

    def test_switch_to_verina_retries_with_four_second_window(self):
        _, phro, _, ver = self.party()
        phro.quick_switch = Mock(side_effect=[False, True])
        self.assertTrue(phro.switch_to_verina(ver, 'pass', True, False))
        self.assertEqual(phro.quick_switch.call_args_list,
                         [call(ver, read_con=True, click_during=False, time_out=4.0)] * 2)

    def prepare_verina(self, phro, ver, cd=False):
        clock = Clock()
        self.enterContext(patch.object(lshan_macro, 'time', clock))
        actions = Mock()
        phro.macro_wait = actions.wait
        actions.wait.side_effect = clock.advance
        phro.macro_spam = actions.attack
        actions.attack.side_effect = clock.advance
        phro.press_res_until_cd = actions.press_e
        phro.spam_key = actions.press_q
        phro.fire_lib = actions.press_r
        actions.press_r.return_value = True
        phro.poke_until_hud_back = actions.hud
        phro.quick_switch = actions.switch
        actions.switch.return_value = True
        ver.task.next_frame = Mock()
        ver.task.jump = actions.jump
        actions.jump.side_effect = lambda after_sleep: clock.advance(after_sleep)
        ver.record_resonance_use = actions.record_e
        ver.record_echo_use = actions.record_q
        ver.flying = Mock(return_value=False)
        ver.has_cd = Mock(side_effect=lambda skill: cd and skill == 'liberation')
        ver.resonance_available = Mock(return_value=False)
        phro.con_now = Mock(return_value=1.0)
        return actions, clock

    def test_verina_intro_then_all_skills_even_if_concerto_full(self):
        for opener, tag in ((True, 'op维'), (False, 'L维')):
            with self.subTest(opener=opener):
                _, phro, can, ver = self.party()
                actions, _ = self.prepare_verina(phro, ver)
                ver.has_intro = True
                ver.flying.side_effect = [True, False]
                self.assertTrue(phro.seg_verina(ver, can, opener=opener, tag=tag))
                self.assertEqual(actions.mock_calls[:5], [
                    call.attack(1.15, interval=0.14, tag=f'{tag}变奏空A'),
                    call.wait(0.06), call.wait(0.10),
                    call.press_e(ver, 1.2, tag=f'{tag}E', poke=False), call.record_e(),
                ])
                self.assertEqual([entry[0] for entry in actions.mock_calls if entry[0].startswith('press_')],
                                 ['press_e', 'press_q', 'press_r'])
                actions.hud.assert_called_once_with(tag=f'{tag}R演出', tail=0.0)
                actions.switch.assert_called_once_with(can, assume_con=True, click_during=True)
                actions.jump.assert_not_called()
                self.assertTrue(phro._verina_intro_air)
                self.assertTrue(phro._verina_con_full)

    def test_verina_ground_starts_e_q_r(self):
        _, phro, can, ver = self.party()
        actions, _ = self.prepare_verina(phro, ver)
        self.assertTrue(phro.seg_verina(ver, can, opener=False, tag='L维'))
        self.assertEqual(actions.mock_calls[0], call.wait(0.12))
        self.assertEqual([entry[0] for entry in actions.mock_calls if entry[0].startswith('press_')],
                         ['press_e', 'press_q', 'press_r'])
        actions.attack.assert_not_called()
        ver.flying.assert_not_called()

    def test_verina_q_stops_only_on_unavailable_and_cd(self):
        _, phro, can, ver = self.party()
        actions, _ = self.prepare_verina(phro, ver)
        ver.echo_available = Mock(side_effect=[True, False, False])
        ver.has_cd.side_effect = lambda skill: next(echo_cd) if skill == 'echo' else False
        echo_cd = iter((False, True))
        phro.seg_verina(ver, can, opener=False, tag='L维')
        q_done = actions.press_q.call_args.kwargs['stop_when']
        self.assertFalse(q_done())
        self.assertFalse(q_done())
        self.assertTrue(q_done())
        actions.record_q.assert_called_once_with()

    def test_verina_on_r_cd_fills_with_jump_three_attacks(self):
        _, phro, can, ver = self.party()
        actions, _ = self.prepare_verina(phro, ver, cd=True)
        phro.con_now.side_effect = [0.3, 0.3, 0.5, 0.7, 0.99, 1.0]
        self.assertTrue(phro.seg_verina(ver, can, opener=False, tag='L维'))
        actions.press_r.assert_not_called()
        actions.hud.assert_not_called()
        actions.jump.assert_called_once_with(after_sleep=0.01)
        self.assertEqual(actions.attack.call_args_list,
                         [call(0.32, interval=0.14, tag=f'L维空A{i}') for i in (1, 2, 3)])
        actions.switch.assert_called_once_with(can, assume_con=True, click_during=True)

    def test_verina_concerto_rejects_single_frame_false_full(self):
        task, phro, can, ver = self.party()
        actions, _ = self.prepare_verina(phro, ver)
        phro.con_now.side_effect = [1.0, 0.84, 0.99, 1.0]
        phro.seg_verina(ver, can, opener=False, tag='L维')
        actions.jump.assert_called_once_with(after_sleep=0.01)
        actions.switch.assert_called_once_with(can, assume_con=True, click_during=True)
        self.assertEqual(task.next_frame.call_count, 4)

    def test_verina_fill_is_bounded_and_reports_partial_concerto(self):
        _, phro, can, ver = self.party()
        actions, clock = self.prepare_verina(phro, ver, cd=True)
        phro.con_now.return_value = 0.5
        ver.resonance_available.return_value = True
        ver.send_resonance_key = Mock()
        start = clock.now
        phro.seg_verina(ver, can, opener=False, tag='L维')
        self.assertAlmostEqual(clock.now - start, 0.12 + 4.5, places=6)
        self.assertEqual(actions.jump.call_count, 2)
        self.assertEqual(ver.send_resonance_key.call_count, 2)
        self.assertFalse(phro._verina_con_full)
        actions.switch.assert_called_once_with(can, assume_con=False, click_during=True)

    def test_nof_profile_immediately_preholds_without_f_or_attacks(self):
        task, phro, *_ = self.party()
        task._fkw_profile = 'lshan_verina_nof'
        events = Mock()
        task.mouse_down = events.down
        task.send_key = events.key
        task.next_frame = events.frame
        phro.click = events.click
        phro.macro_wait = events.wait
        self.assertFalse(phro.f_break_then_hold(keep_held=True))
        self.assertEqual(events.mock_calls, [call.down(), call.wait(phro.CAN_FALLBACK_HOLD),
                                            call.wait(phro.CAN_HEAVY_TAIL)])
        self.assertTrue(phro.holding_attack)

    def test_default_profile_f_executes_before_prehold(self):
        task, phro, *_ = self.party()
        task.send_key = Mock()
        task.mouse_down = Mock()
        task.mouse_up = Mock()
        task.next_frame = Mock()
        task.in_team = Mock(return_value=(False, -1, 0))
        phro.click = Mock()
        phro.add_freeze_duration = Mock()
        self.assertTrue(phro.f_break_then_hold(anim_cap=0, tail=0))
        task.send_key.assert_called_once_with('f', after_sleep=0)
        task.mouse_down.assert_called_once_with()
        task.mouse_up.assert_called_once_with()

    def test_cycle_requires_background_backend(self):
        task, phro, *_ = self.party()
        task.executor.interaction = object()
        phro.seg_phrolova = Mock()
        with self.assertRaisesRegex(RuntimeError, 'requires the PostMessage'):
            phro.perform_opener(phro)
        phro.seg_phrolova.assert_not_called()

    def test_combat_end_releases_and_clears_macro_state(self):
        _, phro, can, _ = self.party()
        phro.cur = can
        phro.prehold_at = phro.can_buff_at = 12.0
        phro.poking = True
        phro.release_attack = Mock()
        with patch.object(NativePhrolova, 'on_combat_end') as native:
            phro.on_combat_end(phro.task.chars)
        phro.release_attack.assert_called_once_with()
        native.assert_called_once_with(phro.task.chars)
        self.assertIsNone(phro.cur)
        self.assertIsNone(phro.prehold_at)
        self.assertIsNone(phro.can_buff_at)
        self.assertFalse(phro.poking)

    def test_profile_resolution_and_bench_request(self):
        request = PLANS / 'bench_request_fkw.json'
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(request)):
            req = bench.load_request()
        self.assertEqual(req['profile'], 'lshan_verina')
        self.assertFalse(req['require_foreground'])
        self.assertEqual(req['foreground_wait_s'], 0)
        self.assertEqual(req['expected_variant'], 'fkw-wheelchair')
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bench.json'
            req.pop('profile')
            path.write_text(json.dumps(req), encoding='utf-8')
            with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(path)):
                self.assertEqual(bench.load_request()['profile'], 'lshan_verina')
                req['profile'] = 'unknown'
                path.write_text(json.dumps(req), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'Unknown profile'):
                    bench.load_request()
        with patch.dict(os.environ, OKWW_FKW_PROFILE='lshan_verina_nof'):
            self.assertEqual(profiles.select_profile(SimpleNamespace()), 'lshan_verina_nof')
            self.assertEqual(profiles.select_profile(SimpleNamespace(
                _fkw_profile='lshan_verina', _custom_team_profile='lshan_verina_nof')), 'lshan_verina')
            self.assertEqual(profiles.select_profile(SimpleNamespace(
                _custom_team_profile='lshan_verina')), 'lshan_verina')
            with self.assertRaisesRegex(ValueError, 'Unknown profile'):
                profiles.select_profile(SimpleNamespace(_fkw_profile='unknown'))

    def test_atomic_summary_contains_two_cycles_and_error(self):
        task, phro, *_ = self.party(('Verina', 'Phrolova', 'Cantarella'))
        sequence = self.mock_rotation(phro)

        def mark_verina(*args, **kwargs):
            phro._verina_intro_air = phro._verina_con_full = True
            phro.macro_mark('维EQR')
            return True

        def mark_cantarella(can):
            phro._can_con_full = True

        sequence.seg_verina.side_effect = mark_verina
        sequence.seg_cantarella.side_effect = mark_cantarella
        with patch.object(telemetry.os, 'replace', wraps=os.replace) as replace:
            phro.perform_opener(phro)
            sequence.seg_phrolova.side_effect = RuntimeError('interrupted')
            with self.assertRaises(RuntimeError):
                phro.perform_loop(phro)
        self.assertEqual(replace.call_count, 2)
        self.assertEqual(list(self.summary.parent.iterdir()), [self.summary])
        summary = json.loads(self.summary.read_text(encoding='utf-8'))
        self.assertEqual(summary['input_backend'], 'postmessage')
        self.assertEqual(summary['profile'], profiles.DEFAULT_PROFILE)
        self.assertEqual(summary['source_sha256'], telemetry.source_fingerprint())
        self.assertEqual(summary['slots'], {'Verina': 1, 'Phrolova': 2, 'Cantarella': 3})
        for key in ('opener_count', 'loop_count', 'verina_intro_air_cycles',
                    'verina_con_full_cycles', 'can_con_full_cycles'):
            self.assertEqual(summary[key], 1)
        opener, loop = summary['cycles']
        self.assertEqual([row['idx'] for row in (opener, loop)], [1, 2])
        self.assertEqual(set(opener), {'idx', 'kind', 't_s', 'elapsed_s', 'verina_intro_air',
                                      'verina_con_full', 'can_con_full', 'timeline', 'error'})
        self.assertEqual(opener['kind'], 'opener')
        self.assertIn('维EQR', opener['timeline'])
        self.assertIsNone(opener['error'])
        self.assertEqual(loop['kind'], 'loop')
        self.assertEqual(loop['error'], 'RuntimeError: interrupted')
        self.assertFalse(loop['verina_con_full'])
        self.assertEqual(loop['timeline'], '')
        self.assertGreaterEqual(loop['t_s'], opener['t_s'])

    def test_summary_path_resolution(self):
        base = SimpleNamespace(artifact_directory=self.summary.parent)
        with patch.dict(os.environ, OKWW_FKW_SUMMARY_PATH='environment.json'):
            self.assertEqual(telemetry.summary_path(base), 'environment.json')
            base._custom_team_summary_path = 'shared.json'
            self.assertEqual(telemetry.summary_path(base), 'shared.json')
            base._fkw_summary_path = 'team.json'
            self.assertEqual(telemetry.summary_path(base), 'team.json')
        self.assertEqual(telemetry.summary_path(SimpleNamespace(
            artifact_directory=self.summary.parent)), self.summary)

    def test_reference_macro_core_is_lossless(self):
        def class_nodes(path):
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            return next(node for node in tree.body if isinstance(node, ast.ClassDef)).body

        def methods(nodes):
            result = {}
            for node in nodes:
                if isinstance(node, ast.FunctionDef):
                    if ast.get_docstring(node) is not None:
                        node.body = node.body[1:]
                    result[node.name] = ast.dump(node)
            return result

        def constants(nodes):
            return {node.targets[0].id: ast.dump(node.value) for node in nodes
                    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}

        reference = class_nodes(REFERENCE)
        current = class_nodes(SOURCE / 'lshan_macro.py')
        original_methods, new_methods = methods(reference), methods(current)
        for name in ('seg_phrolova', 'phro_ea_cycle', 'phro_note_count', 'phro_forte_full',
                     'seg_cantarella', 'can_ea_phase', 'can_ee_lit', '_can_tail_after_q',
                     'con_now', 'wait_hud_up', 'press_key_until_cd', 'press_res_until_cd', 'warn_no_con'):
            self.assertTrue(callable(getattr(Phrolova, name)))
        changed = {'__init__', 'reset_state', 'is_in_phro_cycle', 'opener_blocked_by',
                   'f_break_then_hold', 'phro_forte_full', 'seg_can_pass',
                   'perform_opener', 'perform_loop'}
        for name, source in original_methods.items():
            if name not in changed | {'on_combat_end', 'switch_to_buling', 'seg_buling'} and not name.startswith('bl_'):
                with self.subTest(method=name):
                    self.assertEqual(new_methods.get(name), source)
        original_constants, new_constants = constants(reference), constants(current)
        for name, value in original_constants.items():
            if not (name.startswith(('BL', 'L_BL')) or name == 'TO_BL_TIME_OUT'):
                with self.subTest(constant=name):
                    self.assertEqual(new_constants.get(name), value)
        self.assertEqual(new_constants['TO_VER_TIME_OUT'], original_constants['TO_BL_TIME_OUT'])

    def test_phro_forte_full_blocks_whiteout_flash_but_keeps_normal_template_fallback(self):
        _, phro, _, _ = self.party()
        phro.is_mouse_forte_full = Mock(return_value=True)
        with patch.object(phro, 'phro_forte_pct', return_value=0.95), \
                patch.object(phro, 'phro_forte_yellow_pct', return_value=0.0):
            self.assertEqual(phro.phro_forte_full(phro, need_yellow=True), (False, ''))
        phro.is_mouse_forte_full.assert_not_called()

        with patch.object(phro, 'phro_forte_pct', return_value=0.29), \
                patch.object(phro, 'phro_forte_yellow_pct', return_value=0.008):
            self.assertEqual(phro.phro_forte_full(phro, need_yellow=True), (True, '模板'))
        phro.is_mouse_forte_full.assert_called_once()


if __name__ == '__main__':
    unittest.main()
