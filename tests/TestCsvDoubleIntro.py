"""Offline contracts for the CSV baseline and matrix profiles."""

import ast
from importlib import import_module
from itertools import permutations
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, call, patch

from src.char.BaseChar import BaseChar, CharType, SwitchPriority
from src.task.BaseCombatTask import BaseCombatTask, NotInCombatException
from src.teams import loader
from src.teams.csv_double_intro import profiles, telemetry
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src/teams/csv_double_intro'
REFERENCE = ROOT.parent / 'plans/refs/github_csv/wwlibrary_v100'
TEAM = ('Camellya', 'Sanhua', 'Verina')
CAMELLYA = import_module('src.teams.csv_double_intro.Camellya')
SANHUA = import_module('src.teams.csv_double_intro.Sanhua')
VERINA = import_module('src.teams.csv_double_intro.Verina')


def parse(path):
    return ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path))


def assignments(tree):
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            values[node.targets[0].id] = node.value
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            values[node.target.id] = node.value
    return values


class TestCsvDoubleIntro(unittest.TestCase):
    def setUp(self):
        self.actions = Mock()
        self.task = SimpleNamespace(
            mouse_down=self.actions.down, mouse_up=self.actions.up,
            next_frame=self.actions.frame, find_one=self.actions.find,
            wait_until=self.actions.wait, in_team=Mock(return_value=(True, 2, 3)),
            jump=self.actions.jump, _csv_profile='baseline',
        )
        self.cam = CAMELLYA.Camellya(self.task, 0, char_type=CharType.MAIN_DPS)
        self.san = SANHUA.Sanhua(self.task, 1, char_type=CharType.SUB_DPS)
        self.ver = VERINA.Verina(self.task, 2, char_type=CharType.HEALER)
        self.task.chars = [self.cam, self.san, self.ver]
        self.now = 100.0
        clock = patch('time.time', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        env = patch.dict(os.environ, {'OKWW_CSV_SUMMARY_PATH': '', 'OKWW_CSV_PROFILE': ''})
        env.start()
        self.addCleanup(env.stop)
        for char in self.task.chars:
            char.sleep = self.actions.sleep
            char.continues_normal_attack = self.actions.attack
            char.click_resonance = self.actions.skill
            char.click_echo = self.actions.echo
            char.click_liberation = self.actions.lib
            char.switch_next_char = self.actions.switch
            char.resonance_available = Mock(return_value=True)
            char.is_con_full = Mock(return_value=False)
        self.actions.find.return_value = None
        self.actions.skill.return_value = (True, 0, False)

    def test_reference_baseline_ast_and_manifest(self):
        cam_reference = assignments(parse(REFERENCE / 'Camellya.py'))
        for name in ('camellya_red_color', 'camellya_forte_color', 'camellya_budding_forte_color'):
            self.assertEqual(getattr(CAMELLYA, name), ast.literal_eval(cam_reference[name]))

        def role_class(folder, name):
            return next(node for node in parse(folder / (name + '.py')).body if isinstance(node, ast.ClassDef))

        def methods(cls):
            return {node.name: node for node in cls.body if isinstance(node, ast.FunctionDef)}

        def assert_reference_methods(actual, reference):
            for name, method in reference.items():
                self.assertEqual(ast.dump(actual[name]), ast.dump(method), name)

        ver_reference = role_class(REFERENCE, 'Verina')
        for name, value in assignments(ver_reference).items():
            self.assertEqual(getattr(VERINA.Verina, name), ast.literal_eval(value))
        verina = methods(role_class(SOURCE, 'Verina'))
        del verina['__init__'].body[2]
        perform = verina['do_perform']
        perform.body[1:] = perform.body[1].body[2:]
        del verina['get_switch_priority'].body[1:3]
        assert_reference_methods(verina, methods(ver_reference))

        sanhua = methods(role_class(SOURCE, 'Sanhua'))
        # Project the shared body onto baseline, then compare every reference statement.
        perform = sanhua['do_perform']
        perform.body = perform.body[0].body[2:]
        matrix_assignments = {'pre_ready', 'needs_top_up', 'check_intro_outro'}
        matrix_conditions = {
            ast.unparse(ast.parse(condition, mode='eval').body)
            for condition in ('switch_if_intro_full()', 'needs_top_up',
                              'tuning and not needs_top_up and not skill_used and not liber_clicked')
        }

        class SanhuaBaseline(ast.NodeTransformer):
            def visit_Assign(self, node):
                target = ast.unparse(node.targets[0])
                if target in matrix_assignments:
                    return None
                if ast.unparse(node) == 'skill_used = not tuning or resonance[0]':
                    node.value = ast.Constant(value=True)
                if ast.unparse(node) == 'resonance = self.click_resonance(send_click=False)':
                    return ast.Expr(value=node.value)
                return node

            def visit_FunctionDef(self, node):
                if node.name == 'switch_if_intro_full':
                    return None
                return self.generic_visit(node)

            def visit_If(self, node):
                if ast.unparse(node.test) in matrix_conditions:
                    return None
                return self.generic_visit(node)

            def visit_Call(self, node):
                if ast.unparse(node) == 'switch()':
                    return ast.parse('self.switch_next_char()', mode='eval').body
                return self.generic_visit(node)

            def visit_IfExp(self, node):
                if ast.unparse(node.test) == 'tuning':
                    return node.orelse
                return self.generic_visit(node)

        SanhuaBaseline().visit(perform)
        hold_index, hold = next((index, stmt) for index, stmt in enumerate(perform.body)
                                if isinstance(stmt, ast.Try))
        self.assertFalse(hold.handlers)
        self.assertFalse(hold.orelse)
        self.assertEqual([ast.unparse(stmt) for stmt in hold.finalbody], ['self.task.mouse_up()'])
        perform.body[hold_index:hold_index + 1] = hold.body + hold.finalbody
        assert_reference_methods(sanhua, methods(role_class(REFERENCE, 'Sanhua')))

        cam_reference = methods(role_class(REFERENCE, 'Camellya'))
        camellya = methods(role_class(SOURCE, 'Camellya'))
        del camellya['get_switch_priority'].body[1]
        del camellya['reset_state'].body[-1]
        del camellya['should_retry_heavy_attack'].body[3:5]

        perform = camellya['do_perform']
        _, _, heavy_flag, protected = perform.body[1].body
        perform.body[1:] = protected.body
        budding_flag = next(i for i, stmt in enumerate(perform.body) if ast.unparse(stmt) == 'budding = False')
        perform.body.insert(budding_flag + 1, heavy_flag)
        for node in ast.walk(perform):
            # Ignore event recording and the flag reset used by the mouse-release guard.
            for block in ast.iter_child_nodes(node):
                if isinstance(block, ast.If):
                    block.body = [stmt for stmt in block.body if not ast.unparse(stmt).startswith('events.append(')]
                    if [ast.unparse(stmt) for stmt in block.body] == [
                        'self.task.mouse_up()', 'heavy_att = False', 'self.sleep(0.1)',
                    ]:
                        del block.body[1]
        del camellya['on_combat_end'].body[1:3]

        # The v3 heavy helper adds optional matrix arguments and releases on exceptions.
        heavy = camellya['heavy_attack']
        del heavy.args.args[-2:]
        del heavy.args.defaults[-2:]
        protected = heavy.body[5]
        heavy.body[5:6] = protected.body + protected.finalbody
        loop = heavy.body[7]
        self.assertEqual(ast.unparse(loop.body[0].test), 'stop_con is not None and self.get_current_con() >= stop_con')
        del loop.body[0]
        empty_forte = loop.body[0].test.values[1]
        self.assertEqual(ast.unparse(empty_forte.values[0]), 'not min_duration or time.time() - start >= min_duration')
        loop.body[0].test.values[1] = empty_forte.values[1]
        self.assertEqual(ast.unparse(heavy.body[8].test), 'stop_con is None')
        heavy.body[8:9] = heavy.body[8].body
        assert_reference_methods(camellya, cam_reference)
        self.assertIs(self.cam.get_switch_priority(has_intro=True), SwitchPriority.MUST)

        reference = json.loads((REFERENCE / 'team.json').read_text(encoding='utf-8-sig'))
        manifest = json.loads((SOURCE / 'team.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(manifest, {**reference, 'code_mode': 'import', 'builtin_fallback_roles': []})

    def test_background_input_and_local_imports(self):
        local = {path.stem for path in SOURCE.glob('*.py')}
        for path in SOURCE.glob('*.py'):
            for node in ast.walk(parse(path)):
                name = (node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute)
                        else node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else '')
                self.assertNotIn('sendinput', name.casefold(), path)
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [item.name for item in node.names]
                    self.assertTrue(all('sendinput' not in name.casefold() for name in names), path)
                    if isinstance(node, ast.ImportFrom):
                        self.assertEqual(node.level, 1 if node.level else 0, path)
                        if node.level:
                            self.assertIn(node.module, local, path)
                        names.append(node.module or '')
                    self.assertTrue(all(not name.startswith(('src.teams.', '_okww_custom_teams'))
                                        or name.startswith('src.teams.csv_double_intro.')
                                        for name in names), path)

    def test_isolated_import_removes_old_files_and_routes_all_slots(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            kwargs = {'root': root, 'variant': 'csv-double-intro'}
            result = import_team_source(SOURCE, **kwargs)
            installed = Path(result['target_dir'])
            for name in ('macro_kit.py', 'macro_tables.py', 'vision_gates.py', 'rotation.py'):
                (installed / name).write_text('# old helper', encoding='utf-8')
            result = import_team_source(SOURCE, **kwargs)
            self.assertTrue((Path(result['backup_dir']) / 'rotation.py').exists())
            expected = {'team.json', 'profiles.py', 'telemetry.py', *(name + '.py' for name in TEAM)}
            self.assertEqual({p.name for p in installed.iterdir() if p.is_file()}, expected)

            for aliases in permutations(('椿', 'Sanhua', '维利奈')):
                self.assertEqual(loader.normalize_team(aliases), TEAM)
                self.assertEqual(loader.resolve_active_team_folder(aliases, root=root), installed)
            self.assertEqual(loader.normalize_team(('camellya', '散华', '维里奈')), TEAM)

            for order in permutations(TEAM):
                with self.subTest(order=order):
                    task = SimpleNamespace()
                    task.chars = []
                    for index, name in enumerate(order):
                        label = 'char_' + name.lower()
                        info = loader.char_dict[label]
                        task.chars.append(info['cls'](task, index, char_name=label, char_type=info['char_type']))
                    loader.apply_team_char_classes(task, root=root, enabled=True)
                    self.assertEqual([char.name for char in task.chars], list(order))
                    self.assertEqual([char.index for char in task.chars], [0, 1, 2])
                    self.assertTrue(all(char.is_in_csv for char in task.chars))
                    self.assertTrue(all(char.__class__.__module__ != 'src.char.' + char.name
                                        for char in task.chars))
                    self.assertFalse(task.chars[order.index('Verina')].check_f_on_switch)

    def test_verina_healer_flags_and_opening(self):
        self.task.switch_healer_enabled = lambda: True
        self.task.get_current_char = lambda: self.cam
        self.cam.switch_other_char = Mock()
        self.assertFalse(self.ver.is_healer)
        BaseCombatTask.switch_healer(self.task)
        self.cam.switch_other_char.assert_not_called()

        self.task.chars[1] = None
        self.assertFalse(self.ver.is_in_csv)
        self.assertTrue(self.ver.is_healer)
        BaseCombatTask.switch_healer(self.task)
        self.cam.switch_other_char.assert_called_once_with(allow_auto_combat=True)

    def test_camellya_low_concerto_opener(self):
        self.cam.get_current_con = Mock(side_effect=[0.40, 0.55])
        self.cam.ephemeral_ready = Mock(return_value=False)
        self.cam.click = self.actions.click
        self.cam.do_perform()
        self.assertEqual(self.actions.mock_calls, [call.skill(), call.click(interval=0.1),
                                                  call.echo(), call.switch()])

    def test_baseline_camellya_checks_combat_immediately_when_target_is_missing(self):
        self.task.has_target = Mock(return_value=False)
        self.task.middle_click = self.actions.retarget
        self.cam.check_combat = self.actions.check

        self.cam.check_target()

        self.task.in_team.assert_not_called()
        self.assertEqual(self.actions.mock_calls, [call.check(), call.frame()])

    def prepare_budding(self):
        self.cam.get_current_con = Mock(return_value=0.82)
        self.cam.is_con_full.return_value = True
        self.cam.ephemeral_ready = Mock(return_value=True)
        self.cam.ephemeral_cast = self.actions.ephemeral
        self.cam.check_target = self.actions.target
        self.cam.should_retry_heavy_attack = Mock(return_value=0)
        self.cam.liberation_available = Mock(side_effect=lambda: self.now == 100.0)
        self.task.freeze_durations = []
        self.task.log_debug = Mock()
        self.task.time_elapsed_accounting_for_freeze = (
            BaseCombatTask.time_elapsed_accounting_for_freeze.__get__(self.task))
        self.actions.frame.side_effect = lambda: setattr(self, 'now', self.now + 1.5)

    def test_camellya_intro_budding_and_liberation_window(self):
        self.prepare_budding()
        self.cam.has_intro = True
        self.cam.heavy_attack = self.actions.heavy
        self.cam.do_perform()
        self.assertEqual(self.actions.mock_calls, [
            call.attack(1.2), call.sleep(0.1), call.heavy(4.6, until_con_full=True),
            call.ephemeral(), call.target(), call.down(), call.lib(),
            call.up(), call.sleep(0.2, False), call.down(),
            *(entry for _ in range(4) for entry in (call.target(True), call.frame())),
            call.find('camellya_budding', threshold=0.7),
            call.up(), call.sleep(0.1), call.skill(), call.sleep(0.1), call.echo(), call.switch(),
        ])
        self.cam.liberation_available.assert_called_once()

    def test_camellya_releases_mouse_on_both_exception_paths_and_combat_end(self):
        self.prepare_budding()
        self.actions.frame.side_effect = NotInCombatException
        with self.assertRaises(NotInCombatException):
            self.cam.do_perform()
        self.assertEqual(self.actions.mock_calls[-2:], [call.frame(), call.up()])
        self.actions.reset_mock()
        self.cam.get_forte = Mock(return_value=0.8)
        with self.assertRaises(NotInCombatException):
            self.cam.heavy_attack(4.6)
        self.assertEqual(self.actions.mock_calls, [call.down(), call.target(True), call.frame(), call.up()])
        self.actions.reset_mock()
        self.cam.switch_other_char = self.actions.switch_other
        with patch.object(BaseChar, 'on_combat_end', self.actions.base_end):
            self.cam.on_combat_end(self.task.chars)
        self.assertEqual(self.actions.mock_calls, [call.up(), call.base_end(self.task.chars), call.switch_other()])

    def test_baseline_camellya_heavy_releases_immediately_on_empty_forte(self):
        for forte in (0.0, 0.01):
            with self.subTest(forte=forte):
                self.actions.reset_mock()
                self.cam.get_forte = Mock(return_value=forte)

                self.cam.heavy_attack(4.6)

                self.assertEqual(self.actions.mock_calls, [call.down(), call.sleep(0.1, False), call.up()])

    def test_sanhua_skill_liberation_detonation_and_full_concerto(self):
        self.san.time_elapsed_accounting_for_freeze = Mock(return_value=0.05)
        self.san.is_con_full.side_effect = [False, False, False, True]
        self.san.do_perform()
        self.assertEqual(self.actions.mock_calls, [
            call.sleep(0.02), call.skill(send_click=False), call.sleep(0.1, False), call.sleep(0.2, False),
            call.lib(send_click=False), call.sleep(0.15, False),
            call.down(), call.sleep(0.85 - 0.05, False), call.up(), call.sleep(0.8), call.echo(), call.switch(),
        ])
        for checks, calls in (
            ([True], [call.echo(), call.switch()]),
            ([False, True], [call.sleep(0.02), call.skill(send_click=False), call.sleep(0.1, False),
                             call.sleep(0.2, False), call.echo(), call.switch()]),
        ):
            self.actions.reset_mock()
            self.san.is_con_full.side_effect = checks
            self.san.do_perform()
            self.assertEqual(self.actions.mock_calls, calls)

    def test_sanhua_releases_mouse_when_hold_is_interrupted(self):
        self.san.time_elapsed_accounting_for_freeze = Mock(return_value=0)
        self.actions.sleep.side_effect = self.interrupt_hold
        with self.assertRaises(NotInCombatException):
            self.san.do_perform()
        self.assertEqual(self.actions.mock_calls[-3:], [call.down(), call.sleep(0.85, False), call.up()])
        self.actions.switch.assert_not_called()

    def interrupt_hold(self, duration, *_):
        if duration == 0.85:
            raise NotInCombatException

    def test_verina_repeats_until_full_concerto(self):
        self.ver.liberation_available = Mock(return_value=True)
        self.ver.echo_available = Mock(return_value=True)
        self.ver.is_mouse_forte_full = Mock(return_value=True)
        self.ver.time_elapsed_accounting_for_freeze = lambda start: self.now - start
        self.ver.heavy_attack = self.actions.heavy
        self.ver.is_con_full.side_effect = [False] * 16 + [True]
        self.ver.do_perform()
        calls = self.actions.mock_calls
        self.assertEqual(calls[-1], call.switch())
        self.assertEqual(self.actions.wait.call_count, 2)
        for args, kwargs in self.actions.wait.call_args_list:
            self.assertTrue(args[0]())
            self.assertEqual(kwargs, {'time_out': 2.0})
        one_pass = [call.attack(0.6), call.lib(), call.skill(send_click=True, time_out=0), call.echo(time_out=0),
                    call.sleep(0.8), call.jump(after_sleep=0.01), *([call.attack(0.5)] * 3)]
        self.assertEqual([entry for entry in calls if entry[0] != 'wait'],
                         one_pass[:5] + [call.heavy(0.7)] + one_pass[5:] + one_pass + [call.switch()])

    def test_bench_request_and_profile_precedence(self):
        self.assertEqual(set(profiles.PROFILES), {'baseline', 'matrix_tune'})
        self.assertEqual(profiles.PROFILES['baseline'], {})
        with TemporaryDirectory() as tmp:
            request = Path(tmp) / 'request.json'
            with patch.dict(os.environ, {'OKWW_BENCH_REQUEST': str(request)}):
                request.write_text(json.dumps({'expected_team': TEAM}), encoding='utf-8')
                self.assertEqual(bench.load_request()['profile'], 'matrix_tune')
                request.write_text(json.dumps({'expected_team': TEAM, 'profile': 'baseline'}), encoding='utf-8')
                self.assertEqual(bench.load_request()['profile'], 'baseline')
                request.write_text(json.dumps({
                    'expected_team': TEAM, 'profile': 'matrix_tune',
                    'require_foreground': False, 'foreground_wait_s': 0,
                }), encoding='utf-8')
                req = bench.load_request()
                self.assertEqual(req['profile'], 'matrix_tune')
                self.assertIs(req['require_foreground'], False)
                self.assertEqual((req['foreground_wait_s'], req['timeout_s']), (0, 260))

        with patch.dict(os.environ, {'OKWW_CSV_PROFILE': 'unknown_env'}):
            self.task._csv_profile = 'baseline'
            self.task._custom_team_profile = 'unknown_generic'
            self.assertEqual(profiles.select_profile(self.task), 'baseline')
            del self.task._csv_profile
            with self.assertLogs(profiles.logger, 'WARNING') as logs:
                self.assertEqual(profiles.select_profile(self.task), 'matrix_tune')
                del self.task._custom_team_profile
                self.assertEqual(profiles.select_profile(self.task), 'matrix_tune')
            self.assertIn('unknown_generic', logs.output[0])
            self.assertIn('unknown_env', logs.output[1])
        self.assertEqual(profiles.select_profile(self.task), 'matrix_tune')

    def use_matrix(self):
        self.task._csv_profile = 'matrix_tune'
        self.task.get_current_con = Mock(return_value=0)
        self.task.time_elapsed_accounting_for_freeze = lambda start, _: self.now - start
        clock = patch('time.monotonic', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def test_matrix_camellya_opener_below_concerto_threshold(self):
        self.use_matrix()
        self.task._csv_cam_pre_ready = True
        self.cam.get_current_con = Mock(return_value=0.44)
        self.cam.ephemeral_ready = Mock(return_value=False)
        self.cam.do_perform()
        self.assertFalse(self.task._csv_cam_pre_ready)
        self.assertEqual(self.actions.mock_calls, [
            call.skill(), call.attack(0.45), call.switch(post_action=ANY),
        ])

        self.cam.ephemeral_ready.return_value = True
        self.actions.reset_mock()
        self.cam.do_perform()
        self.assertEqual(self.actions.mock_calls, [call.attack(0.45), call.switch(post_action=ANY)])

    def test_matrix_camellya_pre_field_hands_off_without_stance_or_echo(self):
        self.use_matrix()
        self.cam.has_intro = True
        self.task._csv_last_outro = 'Verina'
        self.cam.get_current_con = Mock()
        self.cam.heavy_attack = self.actions.heavy
        self.cam.ephemeral_ready = self.actions.ready

        for con, preparation in (
            (0.83, [call.attack(1.1), call.sleep(0.1),
                    call.heavy(4.6, until_con_full=False, stop_con=0.84, min_duration=2.0)]),
            (0.84, []),
        ):
            with self.subTest(con=con):
                self.cam.get_current_con.return_value = con
                self.actions.reset_mock()
                self.cam.do_perform()
                self.assertTrue(self.task._csv_cam_pre_ready)
                self.assertEqual(self.actions.mock_calls, [
                    *preparation, call.switch(post_action=ANY),
                ])

    def test_matrix_camellya_sanhua_outro_selects_fast_or_build_burst(self):
        self.use_matrix()
        self.cam.has_intro = True
        self.task._csv_last_outro = 'Sanhua'
        self.cam.get_current_con = Mock()
        self.cam.ephemeral_ready = Mock()
        self.cam.heavy_attack = self.actions.heavy
        self.cam.perform_matrix_burst = self.actions.burst
        for con, ready, preparation in (
            (0.75, False, [call.attack(0.45), call.heavy(3.0, until_con_full=True)]),
            (0.74, True, [call.attack(0.45), call.heavy(3.0, until_con_full=True)]),
            (0.74, False, [call.attack(1.1), call.sleep(0.1),
                           call.heavy(4.8, until_con_full=True, min_duration=2.0)]),
        ):
            with self.subTest(con=con, ready=ready):
                self.actions.reset_mock()
                self.cam.get_current_con.return_value = con
                self.cam.ephemeral_ready.return_value = ready
                self.cam.do_perform()
                self.assertFalse(self.task._csv_cam_pre_ready)
                self.assertEqual(self.actions.mock_calls, [
                    *preparation, call.burst(profiles.tuning_for(self.cam), []),
                    call.echo(), call.switch(post_action=ANY),
                ])

    def test_matrix_camellya_burst_tops_up_before_casting_ephemeral(self):
        self.use_matrix()
        self.prepare_budding()
        self.cam.is_con_full.side_effect = [False, True]
        self.cam.heavy_attack = self.actions.heavy
        events = []
        self.cam.perform_matrix_burst(profiles.tuning_for(self.cam), events)
        self.assertEqual(self.actions.mock_calls[:2], [
            call.heavy(3.5, until_con_full=True), call.ephemeral(),
        ])
        self.assertEqual(events, ['ephemeral', 'budding', 'lib'])

        self.actions.reset_mock()
        self.cam.is_con_full.side_effect = [False, False]
        self.cam.perform_matrix_burst(profiles.tuning_for(self.cam), [])
        self.assertEqual(self.actions.mock_calls, [
            call.heavy(3.5, until_con_full=True),
        ])

    def test_matrix_camellya_heavy_stops_at_concerto_forte_or_timeout(self):
        self.use_matrix()
        started = self.now
        self.cam.get_forte = Mock()
        self.cam.check_target = self.actions.target
        self.cam.should_retry_heavy_attack = Mock(return_value=0)
        self.actions.frame.side_effect = lambda: setattr(self, 'now', self.now + 0.5)
        self.cam.is_con_full.side_effect = lambda: self.now - started >= 2.5
        self.cam.get_current_con = Mock(side_effect=lambda: 0.84 if self.now - started >= 3.0 else 0.5)
        for forte, options, frames in (
            (0.0, {'min_duration': 2.0}, 4),
            (0.5, {'until_con_full': True}, 5),
            (0.5, {'stop_con': 0.84, 'min_duration': 2.0}, 6),
            (0.5, {}, 8),
        ):
            with self.subTest(forte=forte, options=options):
                self.now = started
                self.actions.reset_mock()
                self.cam.get_forte.return_value = forte
                self.cam.heavy_attack(4.0, **options)
                self.assertEqual(self.actions.mock_calls, [
                    call.down(), *([call.target(True), call.frame()] * frames),
                    *([call.sleep(0.1, False)] if 'stop_con' not in options else []), call.up(),
                ])
                self.assertFalse(self.cam.waiting_for_forte_drop)

    def test_matrix_camellya_budding_uses_template_and_freeze_adjusted_liberation_window(self):
        self.use_matrix()
        self.prepare_budding()
        started = self.now
        tuning = profiles.tuning_for(self.cam)
        self.assertEqual(tuning['budding_s'], 5.1)
        self.assertEqual(tuning['liberation_window_s'], 1.8)
        self.actions.target.side_effect = None
        self.actions.frame.side_effect = lambda: setattr(self, 'now', self.now + 0.25)

        for ready_at, expect_lib in ((1.75, True), (2.0, False)):
            with self.subTest(ready_at=ready_at):
                self.now = started
                self.actions.reset_mock()
                self.actions.find.side_effect = [True, False]
                self.task.freeze_durations[:] = [(started + 0.5, 0.5, 0)]
                self.cam.liberation_available.side_effect = (
                    lambda: self.cam.time_elapsed_accounting_for_freeze(started) >= ready_at
                )
                events = []
                self.cam.perform_matrix_burst(tuning, events)
                self.assertEqual(events, ['ephemeral', 'budding'] + (['lib'] if expect_lib else []))
                self.assertEqual(self.actions.find.call_args_list, [
                    call('camellya_budding', threshold=0.7),
                    call('camellya_budding', threshold=0.7),
                ])
                self.assertEqual(self.actions.frame.call_count, 24)
                self.assertEqual(self.actions.mock_calls[-1], call.up())
                self.assertEqual(self.actions.lib.call_count, int(expect_lib))

    def test_matrix_camellya_ephemeral_wait_times_out_and_releases_mouse(self):
        self.use_matrix()
        self.cam.is_con_full.return_value = True
        self.cam.ephemeral_ready = Mock(return_value=False)
        self.cam.check_target = self.actions.target
        self.cam.should_retry_heavy_attack = Mock(return_value=0)
        self.actions.frame.side_effect = lambda: setattr(self, 'now', self.now + 0.5)
        started = self.now
        events = []
        self.cam.perform_matrix_burst(profiles.tuning_for(self.cam), events)
        self.assertEqual(self.now - started, 6.5)
        self.assertEqual(events, [])
        self.assertEqual(self.actions.mock_calls, [
            call.down(), *([call.target(True), call.frame()] * 13), call.up(),
        ])

    def test_matrix_sanhua_retries_resonance_if_initial_cast_is_unconfirmed(self):
        self.use_matrix()
        self.san.time_elapsed_accounting_for_freeze = Mock(return_value=0)
        self.actions.lib.return_value = True
        skill = call.skill(send_click=False)
        for cast_ok in (True, False):
            with self.subTest(cast_ok=cast_ok):
                self.actions.reset_mock()
                self.actions.skill.return_value = (cast_ok, 0, False)
                self.san.do_perform()
                self.assertEqual(self.actions.mock_calls, [
                    call.sleep(0.02), skill, call.sleep(0.1, False), call.sleep(0.2, False),
                    call.lib(send_click=False), call.sleep(0.15, False),
                    call.down(), call.sleep(0.85, False), call.up(), call.sleep(0.38),
                    *([skill, call.sleep(0.3)] if not cast_ok else []),
                    call.switch(post_action=ANY),
                ])

    def test_matrix_sanhua_uses_fill_and_top_up_budgets(self):
        self.use_matrix()
        self.san.get_current_con = Mock()
        self.san.resonance_available.return_value = False
        self.actions.lib.return_value = False
        self.san.time_elapsed_accounting_for_freeze = Mock(return_value=0)
        self.actions.attack.side_effect = lambda duration, **_: setattr(self, 'now', self.now + duration)
        started = self.now

        for pre_ready, con, budget, full_after in (
            (True, 0.2, 2.8, None),
            (False, 0.45, 1.8, None),
            (False, 0.45, 1.8, 1.0),
        ):
            with self.subTest(pre_ready=pre_ready, con=con, full_after=full_after):
                self.now = started
                self.actions.reset_mock()
                self.task._csv_cam_pre_ready = pre_ready
                self.san.get_current_con.return_value = con
                self.san.is_con_full.side_effect = lambda: (
                    full_after is not None and self.now - started >= full_after
                )
                self.actions.switch.side_effect = lambda post_action: post_action(self.cam, self.san.is_con_full())

                self.san.do_perform()

                elapsed = full_after if full_after is not None else budget
                self.assertAlmostEqual(self.now - started, elapsed)
                attacks = self.actions.attack.call_args_list
                full_steps = int(elapsed / 0.25)
                self.assertEqual(attacks[:full_steps], [call(0.25, interval=0.25, until_con_full=True)] * full_steps)
                remainder = elapsed - full_steps * 0.25
                self.assertEqual(len(attacks), full_steps + bool(remainder))
                if remainder:
                    args, kwargs = attacks[-1]
                    self.assertAlmostEqual(args[0], remainder)
                    self.assertEqual(kwargs, {'interval': args[0], 'until_con_full': True})
                if full_after is not None:
                    self.actions.echo.assert_called_once_with()
                    self.assertEqual(self.actions.mock_calls[-2], call.echo())
                else:
                    self.actions.echo.assert_not_called()
                self.assertEqual(self.actions.mock_calls[-1], call.switch(post_action=ANY))
                self.assertEqual(self.task._csv_last_outro, 'Sanhua' if full_after is not None else None)

    def test_matrix_sanhua_switch_priorities(self):
        self.use_matrix()
        self.san.liberation_available = Mock(return_value=False)
        self.ver.liberation_available = Mock(return_value=False)
        for pre_ready, has_intro, sanhua_ready, verina_ready, verina_con, expected in (
            (False, False, False, True, 0, SwitchPriority.MUST),
            (True, True, False, True, 1, SwitchPriority.MUST),
            (False, True, True, True, 1, SwitchPriority.MUST),
            (False, True, False, True, 0, SwitchPriority.LOW),
            (False, True, False, False, 1, SwitchPriority.LOW),
            (False, True, False, False, 0, SwitchPriority.MUST),
        ):
            with self.subTest(pre_ready=pre_ready, has_intro=has_intro, sanhua_ready=sanhua_ready,
                              verina_ready=verina_ready, verina_con=verina_con):
                self.task._csv_cam_pre_ready = pre_ready
                self.san.resonance_available.return_value = sanhua_ready
                self.ver.liberation_available.return_value = verina_ready
                self.ver.current_con = verina_con
                self.assertIs(self.san.get_switch_priority(self.cam, has_intro), expected)
                self.assertIs(self.san.get_switch_priority(self.ver, True),
                              SwitchPriority.MUST if pre_ready else SwitchPriority.NO)

    def test_matrix_verina_runs_at_most_three_combos_and_ends_with_echo(self):
        self.use_matrix()
        self.assertEqual(profiles.tuning_for(self.ver)['max_loops'], 3)
        self.ver.liberation_available = Mock(return_value=True)
        self.ver.echo_available = Mock(return_value=True)
        for full_after, loops in ((0, 0), (1, 1), (4, 3)):
            with self.subTest(full_after=full_after):
                self.actions.reset_mock()
                self.ver.is_con_full.side_effect = lambda: self.actions.jump.call_count >= full_after and (
                    self.actions.attack.call_count >= 4 * full_after)
                self.ver.do_perform()
                combo = [
                    call.skill(send_click=True, time_out=0), call.lib(), call.jump(after_sleep=0.01),
                    *([call.attack(0.34)] * 3), call.attack(0.45, until_con_full=True),
                ]
                self.assertEqual(self.actions.mock_calls, [
                    *(combo * loops if loops else combo[:2]), call.echo(time_out=0), call.switch(post_action=ANY),
                ])

    def test_matrix_verina_and_camellya_switch_priorities(self):
        self.use_matrix()
        self.assertIs(self.ver.get_switch_priority(self.san, True), SwitchPriority.NO)
        self.assertIs(self.ver.get_switch_priority(self.san, False), SwitchPriority.MUST)
        with patch.object(BaseChar, 'get_switch_priority', return_value=SwitchPriority.LOW):
            self.san.current_con = 0.34
            self.assertIs(self.ver.get_switch_priority(self.cam, False), SwitchPriority.LOW)
            self.san.current_con = 0.35
            self.assertIs(self.ver.get_switch_priority(self.cam, False), SwitchPriority.NO)
            self.task._csv_cam_pre_ready = True
            self.san.current_con = 0
            self.assertIs(self.ver.get_switch_priority(self.cam, False), SwitchPriority.NO)
        self.assertIs(self.cam.get_switch_priority(self.san, True), SwitchPriority.MUST)
        self.assertIs(self.cam.get_switch_priority(self.san, False), SwitchPriority.NO)
        self.assertIs(self.cam.get_switch_priority(self.ver, True), SwitchPriority.NO)
        self.task._csv_cam_pre_ready = False
        self.assertIs(self.cam.get_switch_priority(self.ver, True), SwitchPriority.MUST)

    def test_matrix_outro_tracks_late_full_concerto_and_ignores_failed_switch(self):
        self.use_matrix()
        self.task._csv_last_outro = 'Verina'
        self.actions.switch.side_effect = NotInCombatException
        with self.assertRaises(NotInCombatException):
            profiles.switch_with_outro(self.san)
        self.assertEqual(self.task._csv_last_outro, 'Verina')
        self.actions.switch.side_effect = lambda post_action: post_action(self.cam, True)
        profiles.switch_with_outro(self.san)
        self.assertEqual(self.task._csv_last_outro, 'Sanhua')

    def test_turn_summary_uses_cache_and_writes_atomically(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'csv_double_intro_summary.json'
            self.task._csv_summary_path = path
            self.task._custom_team_summary_path = Path(tmp) / 'ignored.json'
            self.prepare_budding()
            self.cam.current_con = 0.8
            self.actions.switch.side_effect = lambda: setattr(self.cam, 'current_con', 0)
            self.cam.do_perform()
            previous = path.read_bytes()
            self.san.is_con_full.return_value = True
            self.actions.echo.side_effect = self.san.record_echo_use
            self.actions.switch.side_effect = NotInCombatException
            real_replace = os.replace

            def replace(pending, destination):
                self.assertEqual(Path(destination).read_bytes(), previous)
                self.assertEqual(Path(pending).parent, path.parent)
                return real_replace(pending, destination)

            with patch.object(telemetry.os, 'replace', side_effect=replace) as replaced:
                with self.assertRaises(NotInCombatException):
                    self.san.do_perform()
            replaced.assert_called_once()

            data = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(data['profile'], 'baseline')
            self.assertEqual(data['input_backend'], 'postmessage')
            self.assertRegex(data['source_sha256'], r'^[0-9a-f]{64}$')
            self.assertEqual(data['slots'], dict(zip(TEAM, (1, 2, 3))))
            first, second = data['turns']
            self.assertEqual((first['idx'], second['idx']), (1, 2))
            self.assertEqual(first['events'], ['ephemeral', 'budding', 'lib'])
            self.assertEqual((first['con_before'], first['con_after']), (0.8, 0))
            self.assertIsNone(first['error'])
            self.assertEqual(second['error'], 'NotInCombatException')
            self.assertEqual(second['events'], ['echo'])
            self.assertIn('NotInCombatException', data['timeline'])
            self.assertNotIn('\n', data['timeline'])
            self.assertEqual(list(path.parent.iterdir()), [path])

            with patch.object(telemetry.os, 'replace', side_effect=OSError('locked')):
                with self.assertLogs(telemetry.logger, 'WARNING'):
                    with self.assertRaises(NotInCombatException):
                        self.san.do_perform()
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), data)
            self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == '__main__':
    unittest.main()
