import ast
from importlib import import_module
import json
import logging
import os
from itertools import permutations
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from src.char.BaseChar import BaseChar, SwitchPriority
from src.task.BaseCombatTask import NotInCombatException
from src.teams import loader
from src.teams.kzs_matrix import profiles, telemetry
from src.teams.kzs_matrix.common import KzsAxisMixin
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


REPO = Path(__file__).resolve().parents[1]
REFERENCE = REPO.parent / 'plans/refs/github_kzs/xiaoxi_v101'
SOURCE = REPO / 'src/teams/kzs_matrix'
PACKAGE = 'src.teams.kzs_matrix'
ROLES = bench.KZS_TEAM
CLASSES = {role: getattr(import_module(f'{PACKAGE}.{role}'), role) for role in ROLES}
OPENER = ('Zhezhi.f1', 'ShoreKeeper.f1', 'Zhezhi.f2', 'ShoreKeeper.f2',
          'Carlotta.f2', 'Zhezhi.f3', 'Carlotta.f3')
LOOP = ('Zhezhi.s1', 'ShoreKeeper.s1', 'Zhezhi.s2', 'ShoreKeeper.s2',
        'Carlotta.s1', 'Zhezhi.s3', 'Carlotta.s2')
INTRO_NODES = {'ShoreKeeper.f2', 'Zhezhi.f3', 'Carlotta.f3',
               'ShoreKeeper.s2', 'Zhezhi.s3', 'Carlotta.s2'}


def class_members(path):
    cls = next(node for node in ast.parse(path.read_text(encoding='utf-8-sig')).body
               if isinstance(node, ast.ClassDef))
    members = {}
    for node in cls.body:
        if isinstance(node, ast.FunctionDef):
            members[node.name] = node
        elif isinstance(node, ast.AnnAssign):
            members[node.target.id] = node
        elif isinstance(node, ast.Assign):
            members[node.targets[0].id] = node
    return members


def load_reference_classes():
    classes = {}
    for role in ROLES:
        path = REFERENCE / f'{role}.py'
        namespace = {'__name__': f'xiaoxi_v101.{role}'}
        exec(compile(path.read_text(encoding='utf-8-sig'), str(path), 'exec'), namespace)
        classes[role] = namespace[role]
    return classes


def make_chars(task, order=ROLES, classes=CLASSES):
    task.chars = []
    for index, role in enumerate(order):
        label = 'char_' + role.lower()
        info = loader.char_dict[label]
        char = classes[role](task, index, char_name=label, char_type=info['char_type'])
        char.reset_state()
        task.chars.append(char)
    return task.chars


class OfflineCombat:
    """Deterministic HUD, clock and input log for the real turn and switch methods."""

    def __init__(self, classes, order, initial, path=None):
        self.now = 100.0
        self.actions = []
        self.freezes = []
        self.keys = []
        self.index = order.index(initial)
        self._kzs_summary_path = path
        self._custom_team_profile = 'baseline'
        make_chars(self, order, classes)
        self.chars[self.index].is_current_char = True
        self.settle_checks = iter(())
        for char in self.chars:
            char.logger = logging.getLogger('tests.kzs_matrix.rotation')
            char.sleep = self.sleep
            char.flying = lambda: False
            char.check_combat = lambda: None
            char.click = lambda: self.actions.append('A')
            char.heavy_attack = lambda duration: self.actions.append(('z', duration))
            char.has_cd = lambda _: False
            char.is_mouse_forte_full = lambda: True
            char.heavy_click_forte = self.forte
            char.liberation_available = lambda: True
            char.click_liberation = self.liberation
            char.resonance_available = lambda: False
            char.send_resonance_key = lambda: self.actions.append('E')
            char.echo_available = lambda: False
            char.send_echo_key = lambda: self.actions.append('Q')
            char.is_con_full = lambda member=char: self.con_full(member)
            char.get_current_con = Mock(side_effect=AssertionError('Unexpected concerto vision read'))
            char.switch_next_char = Mock(side_effect=AssertionError('Unexpected framework fallback'))

    def con_full(self, char):
        full = char.name == 'Zhezhi' and char._node in ('f3', 's3')
        char.current_con = 1.0 if full else 0.25
        return full

    def next_frame(self):
        self.actions.append('frame')

    def sleep(self, duration, **kwargs):
        self.now += duration
        self.actions.append(('wait', duration, kwargs))

    def time_elapsed_accounting_for_freeze(self, started, *_):
        return self.now - started

    def in_team(self):
        return True, self.index, None

    def send_key(self, key):
        self.keys.append(key)
        self.actions.append(('switch', key))
        self.index = key - 1

    def add_freeze_duration(self, start, duration, freeze_time):
        self.freezes.append((start, duration, freeze_time))

    def click(self, *, key):
        self.actions.append(key)

    def mouse_down(self):
        self.actions.append('mouse_down')

    def mouse_up(self):
        self.actions.append('mouse_up')

    def jump(self, *, after_sleep):
        self.actions.append(('jump', after_sleep))

    def forte(self, _):
        self.actions.append('Z')
        return True

    def liberation(self, **kwargs):
        self.actions.append(('R', kwargs))
        return True

    def get_liberation_key(self):
        return 'r'

    def send_key_down(self, key):
        self.actions.append(('down', key))
        self.settle_checks = iter((True, True))

    def send_key_up(self, key):
        self.actions.append(('up', key))

    def wait_until(self, condition, **kwargs):
        self.actions.append(('until', kwargs))
        return next(self.settle_checks, None) or condition()


class TestKzsMatrix(unittest.TestCase):
    def test_reference_members_and_method_resolution(self):
        shared = class_members(SOURCE / 'common.py')
        instrumented = {'do_perform', 'on_combat_end', '_force_switch_to',
                        'reset_state', 'reset_fixed_rotation'}
        for role in ROLES:
            with self.subTest(role=role):
                original = class_members(REFERENCE / f'{role}.py')
                port = {**shared, **class_members(SOURCE / f'{role}.py')}
                for name, member in original.items():
                    self.assertIn(name, port)
                    if name in instrumented:
                        continue
                    if name == 'get_switch_priority':
                        # Zhezhi's duplicate differed only in its docstring.
                        self.assertEqual(ast.dump(ast.Module(body=member.body[1:], type_ignores=[])),
                                         ast.dump(ast.Module(body=port[name].body[1:], type_ignores=[])))
                    elif role == 'ShoreKeeper' and name == 'FAST_INTRO_MODES':
                        self.assertEqual(ast.dump(member), ast.dump(shared[name]))
                        self.assertEqual(ast.literal_eval(port[name].value), ('ws1',))
                    elif name == 'attack_chain':
                        docstring, wheelchair_branch, *baseline = port[name].body
                        self.assertIsInstance(wheelchair_branch, ast.If)
                        self.assertEqual(ast.unparse(wheelchair_branch.test), 'self._is_wheelchair()')
                        self.assertEqual(wheelchair_branch.orelse, [])
                        port[name].body = [docstring, *baseline]
                        self.assertEqual(ast.dump(member), ast.dump(port[name]), name)
                        port[name].body.insert(1, wheelchair_branch)
                    elif name in {'_exit_intro', 'forte_heavy', 'fire_liberation', '_action_zigzag'}:
                        # _normal_click's baseline dispatch is tested separately.
                        click_calls = [node.func for node in ast.walk(port[name])
                                       if isinstance(node, ast.Call) and not node.args and not node.keywords
                                       and ast.unparse(node.func) == 'self._normal_click']
                        for func in click_calls:
                            func.attr = 'click'
                        self.assertEqual(ast.dump(member), ast.dump(port[name]), name)
                        for func in click_calls:
                            func.attr = '_normal_click'
                    else:
                        self.assertEqual(ast.dump(member), ast.dump(port[name]), name)
                self.assertIs(CLASSES[role].__bases__[0], KzsAxisMixin)
                self.assertEqual(CLASSES[role].__bases__[1].__module__, f'src.char.{role}')
                for name in ('do_perform', 'get_switch_priority', 'reset_state', 'on_combat_end'):
                    self.assertIs(getattr(CLASSES[role], name), getattr(KzsAxisMixin, name))
        original = json.loads((REFERENCE / 'team.json').read_text(encoding='utf-8-sig'))
        manifest = json.loads((SOURCE / 'team.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest, {**original, 'code_mode': 'import', 'builtin_fallback_roles': []})

    def test_background_input_and_local_imports(self):
        for path in SOURCE.glob('*.py'):
            raw = path.read_text(encoding='utf-8')
            self.assertNotRegex(raw, r'\b(?:SendInput|ctypes|win32api)\b', path.name)
            for node in ast.walk(ast.parse(raw)):
                if isinstance(node, ast.ImportFrom) and not node.level:
                    self.assertFalse(node.module.startswith('src.teams'), path.name)
                if isinstance(node, ast.Import):
                    self.assertTrue(all(not name.name.startswith('src.teams') for name in node.names),
                                    path.name)

    def run_rotation(self, task, initial):
        lead = {'Carlotta': ('Carlotta.f1',), 'ShoreKeeper': ('ShoreKeeper.f0',), 'Zhezhi': ()}
        nodes = lead[initial] + OPENER + LOOP * 2
        with patch('time.time', side_effect=lambda: task.now):
            for idx, node in enumerate(nodes):
                char = task.chars[task.index]
                role, mode = node.split('.')
                self.assertEqual(char.name, role)
                self.assertEqual(char.OPENER_MODE if idx == 0 else char._entry_mode, mode)
                next_role, next_mode = (nodes + LOOP)[idx + 1].split('.')
                char.do_perform()
                target = task.chars[task.index]
                intro = node in INTRO_NODES
                self.assertEqual((target.name, target._entry_mode), (next_role, next_mode))
                self.assertEqual(task.keys[-1], target.index + 1)
                self.assertEqual((target.has_intro, target.intro_pending, target.handoff_source),
                                 (intro, intro, role))
                self.assertTrue(target.is_current_char)
                self.assertFalse(char.is_current_char)
                self.assertTrue(all(not member._force_switch_me for member in task.chars))
                self.assertAlmostEqual(target.last_switch_in_time, task.now - char.SWITCH_SETTLE)
                if intro:
                    self.assertEqual(char.last_outro_time, task.now)
                    self.assertEqual(task.freezes[-1],
                                     (task.now, target.intro_motion_freeze_duration, -100))
                if node in ('ShoreKeeper.f2', 'ShoreKeeper.s2'):
                    self.assertEqual((char.outrotime, char.dodge_count), (task.now, 5))
        self.assertTrue(all(char._startup_done for char in task.chars))
        self.assertEqual(len(task.keys), len(nodes))
        return nodes

    def test_full_rotation_all_openers_and_slot_orders(self):
        references = load_reference_classes()
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {'OKWW_KZS_SUMMARY_PATH': ''}):
            for order in permutations(ROLES):
                for initial in ROLES:
                    with self.subTest(order=order, initial=initial):
                        path = Path(tmp) / 'kzs_matrix_summary.json'
                        original = OfflineCombat(references, order, initial)
                        port = OfflineCombat(CLASSES, order, initial, path)
                        self.run_rotation(original, initial)
                        nodes = self.run_rotation(port, initial)
                        self.assertEqual(port.actions, original.actions)
                        self.assertEqual(port.freezes, original.freezes)
                        data = json.loads(path.read_text(encoding='utf-8'))
                        self.assertEqual(data['slots'], {role: i + 1 for i, role in enumerate(order)})
                        self.assertEqual(data['profile'], 'baseline')
                        self.assertEqual(data['input_backend'], 'postmessage')
                        self.assertRegex(data['source_sha256'], r'^[0-9a-f]{64}$')
                        self.assertIn('Carlotta.f3', data['timeline'])
                        self.assertEqual(len(data['turns']), len(nodes))
                        for i, (node, turn) in enumerate(zip(nodes, data['turns'], strict=True)):
                            self.assertEqual(set(turn), {
                                'idx', 't_s', 'char', 'node', 'entry', 'intro', 'source',
                                'con_before', 'con_after', 'elapsed_s', 'next_target',
                                'next_mode', 'handoff_intro', 'error',
                            })
                            self.assertEqual(turn['idx'], i + 1)
                            self.assertEqual(f"{turn['char']}.{turn['node']}", node)
                            self.assertEqual(turn['entry'], 'forced' if i else 'natural')
                            self.assertEqual(turn['source'], nodes[i - 1].split('.')[0] if i else None)
                            self.assertEqual(turn['intro'], i > 0 and nodes[i - 1] in INTRO_NODES)
                            self.assertEqual(f"{turn['next_target']}.{turn['next_mode']}",
                                             (nodes + LOOP)[i + 1])
                            self.assertEqual(turn['handoff_intro'], node in INTRO_NODES)
                            self.assertIsNone(turn['error'])

    def test_liberation_hold_timeout_and_exception_release(self):
        task = SimpleNamespace(get_liberation_key=lambda: 'r', send_key_down=Mock(),
                               send_key_up=Mock(), wait_until=Mock())
        char = make_chars(task)[0]
        char.sleep = Mock()
        char.click = Mock()
        fallback = Mock(wraps=char._click_liberation_shots)
        char._click_liberation_shots = fallback
        sequence = Mock()
        for name in ('send_key_down', 'send_key_up', 'wait_until'):
            sequence.attach_mock(getattr(task, name), name)
        sequence.attach_mock(fallback, 'fallback')
        task.wait_until.side_effect = [True, True]
        self.assertTrue(char.finish_liberation())
        self.assertEqual(task.wait_until.call_count, 2)
        task.send_key_up.assert_called_once_with('r')
        fallback.assert_not_called()

        sequence.reset_mock()
        task.wait_until.side_effect = [False] * (1 + char.LIB_SHOTS)
        self.assertFalse(char.finish_liberation())
        self.assertEqual([item[0] for item in sequence.mock_calls[:4]],
                         ['send_key_down', 'wait_until', 'send_key_up', 'fallback'])
        self.assertEqual(char.click.call_count, char.LIB_SHOTS)
        self.assertEqual([item.kwargs['time_out'] for item in task.wait_until.call_args_list],
                         [char.LIB_HOLD_WINDOW] + [char.LIB_SHOT_GAP] * char.LIB_SHOTS)

        sequence.reset_mock()
        task.wait_until.side_effect = RuntimeError('interrupted')
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            char.finish_liberation()
        task.send_key_up.assert_called_once_with('r')
        fallback.assert_not_called()

    def test_native_reset_priority_and_combat_end_cleanup(self):
        task = SimpleNamespace(mouse_up=Mock(side_effect=RuntimeError), send_key_up=Mock(),
                               get_liberation_key=lambda: 'r')
        carlotta, keeper, zhezhi = make_chars(task)
        zhezhi._force_switch_me = True
        self.assertEqual(zhezhi.get_switch_priority(), SwitchPriority.MUST)
        self.assertEqual(carlotta.get_switch_priority(), SwitchPriority.NO)
        zhezhi._force_switch_me = False
        self.assertEqual(zhezhi.get_switch_priority(), SwitchPriority.NORMAL)
        keeper.current_con = 1.0
        keeper.is_current_char = True
        with patch('time.time', return_value=100):
            keeper.switch_out(con_full=True)
        self.assertEqual((keeper.outrotime, keeper.dodge_count), (100, 5))
        self.assertFalse(keeper.is_current_char)
        self.assertEqual(keeper.current_con, 0)
        carlotta.release_all()
        task.send_key_up.assert_called_once_with('r')
        task.send_key_up.side_effect = RuntimeError

        for char in task.chars:
            char.note_handoff_source(carlotta)
            char.note_intro_handoff()
            char.started = char.has_intro = True
            char.reset_state()
            self.assertFalse(char.started or char.has_intro or char.check_f_on_switch)
            self.assertTrue(char.intro_pending)
        chars = [*task.chars, None]
        with patch.object(BaseChar, 'on_combat_end', autospec=True, side_effect=ValueError('end')) as native:
            with self.assertRaisesRegex(ValueError, 'end'):
                keeper.on_combat_end(chars)
            native.assert_called_once_with(keeper, chars)
        self.assertEqual(task.mouse_up.call_count, 2)
        self.assertEqual(task.send_key_up.call_args_list, [call('r'), call('r')])
        for char in task.chars:
            self.assertEqual((char.intro_pending, char.intro_pending_at,
                              char.handoff_source, char.handoff_source_at), (False, 0, None, 0))

    def test_baseline_reset_always_clears_rotation_state(self):
        task = OfflineCombat(CLASSES, ROLES, 'ShoreKeeper')
        char = task.chars[task.index]
        char.started = char._startup_done = True
        char._entry_mode = 's2'
        char._entry_mode_at = char._last_active_at = task.now
        with patch('time.time', return_value=task.now):
            char.reset_state()
        self.assertEqual((char.started, char._startup_done, char._entry_mode,
                          char._entry_mode_at, char._last_active_at), (False, False, None, 0, 0))

    def test_telemetry_disabled_error_and_cached_values(self):
        task = SimpleNamespace(_kzs_profile='baseline')
        char = make_chars(task)[0]
        char.flying = Mock(return_value=False)
        char.perform_f1 = Mock(return_value='result')
        with patch.dict(os.environ, {'OKWW_KZS_SUMMARY_PATH': ''}), patch(
                f'{PACKAGE}.common.record_turn', side_effect=AssertionError('Telemetry enabled')):
            self.assertEqual(char.do_perform(), 'result')

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'kzs_matrix_summary.json'
            task._custom_team_summary_path = path
            char._entry_mode = 'f1'
            char.current_con = 0.125

            def fail():
                char.current_con = 0.875
                raise ValueError('turn failed')

            char.perform_f1 = fail
            with self.assertRaisesRegex(ValueError, 'turn failed'):
                char.do_perform()
            data = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(data['turns'][0]['con_before'], 0.125)
            self.assertEqual(data['turns'][0]['con_after'], 0.875)
            self.assertEqual(data['turns'][0]['error'], 'ValueError')
            self.assertIsNone(char._kzs_turn)
            with patch.object(telemetry.os, 'replace', side_effect=OSError('busy')):
                with self.assertLogs(telemetry.logger, level='WARNING'):
                    with telemetry.record_turn(char):
                        pass
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), data)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_isolated_import_and_char_factory_swap(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = import_team_source(SOURCE, root=root, variant='kzs-matrix')
            installed = Path(result['target_dir'])
            self.assertEqual(installed.name, 'Carlotta__ShoreKeeper__Zhezhi__kzs-matrix')
            self.assertEqual(loader.resolve_active_team_folder(ROLES, root=root), installed)
            blocked = {name: None for name in tuple(sys.modules)
                       if name == PACKAGE or name.startswith(PACKAGE + '.')}
            natives = {role: CLASSES[role].__bases__[1] for role in ROLES}
            task = SimpleNamespace()
            make_chars(task, classes=natives)
            with patch.dict(sys.modules, blocked):
                loader.apply_team_char_classes(task, root=root, enabled=True)
                task._custom_team_profile = 'wheelchair_25s'
                for char in task.chars:
                    cls = type(char)
                    self.assertIsNot(cls, CLASSES[char.name])
                    self.assertIs(cls.__bases__[1], natives[char.name])
                    self.assertEqual(Path(cls.do_perform.__code__.co_filename).parent, installed)
                    self.assertFalse(char.check_f_on_switch)
                    self.assertTrue(callable(getattr(char, 'perform_' + char.WHEELCHAIR_OPENER_MODE)))
                    self.assertTrue(callable(char.perform_ws1))
                installed_profiles = import_module(type(task.chars[0]).__module__.rsplit('.', 1)[0]
                                                   + '.profiles')
                self.assertEqual(installed_profiles.select_profile(task), 'wheelchair_25s')
                installed_telemetry = import_module(type(task.chars[0]).__module__.rsplit('.', 1)[0]
                                                    + '.telemetry')
                self.assertEqual(installed_telemetry.source_fingerprint(), telemetry.source_fingerprint())

    def test_profile_and_bench_request(self):
        task = SimpleNamespace(_kzs_profile='unknown', _custom_team_profile='baseline')
        with patch.dict(os.environ, {'OKWW_KZS_PROFILE': 'env'}):
            with self.assertLogs(profiles.logger) as logs:
                self.assertEqual(profiles.select_profile(task), 'wheelchair_25s')
            self.assertIn("'unknown'", logs.output[0])
            task._kzs_profile = None
            self.assertIsNone(profiles.tuning_for(SimpleNamespace(task=task, TAG='carlotta')))
            task._custom_team_profile = None
            with self.assertLogs(profiles.logger) as logs:
                self.assertEqual(profiles.select_profile(task), 'wheelchair_25s')
            self.assertIn("'env'", logs.output[0])

        path = REPO.parent / 'plans/bench_request_kzs.json'
        with patch.dict(os.environ, {'OKWW_BENCH_REQUEST': str(path)}):
            request = bench.load_request()
        self.assertEqual(request, {
            'expected_team': list(ROLES), 'expected_variant': 'kzs-matrix', 'profile': 'wheelchair_25s',
            'require_foreground': False, 'foreground_wait_s': 0, 'timeout_s': 260,
        })
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bench.json'
            path.write_text(json.dumps({'expected_team': ROLES}), encoding='utf-8')
            with patch.dict(os.environ, {'OKWW_BENCH_REQUEST': str(path)}):
                inferred = bench.load_request()
            self.assertEqual((inferred['expected_variant'], inferred['profile']), ('kzs-matrix', 'wheelchair_25s'))


class TestWheelchair25s(unittest.TestCase):
    OPENER = ('Carlotta.wf1', 'ShoreKeeper.wf1', 'Zhezhi.wf1',
              'ShoreKeeper.wf2', 'Zhezhi.wf2', 'Carlotta.wf2')
    LOOP = ('ShoreKeeper.ws1', 'Zhezhi.ws1', 'ShoreKeeper.ws2', 'Zhezhi.ws2', 'Carlotta.ws1')
    INTRO_NODES = {'ShoreKeeper.wf2', 'Zhezhi.wf2', 'Carlotta.wf2',
                   'ShoreKeeper.ws2', 'Zhezhi.ws2', 'Carlotta.ws1'}

    def make_combat(self, initial, order=ROLES):
        task = OfflineCombat(CLASSES, order, initial)
        task._custom_team_profile = 'wheelchair_25s'
        carlotta = task.chars[order.index('Carlotta')]
        carlotta.click_resonance = Mock(return_value=(True, 0.0, False))
        zhezhi = task.chars[order.index('Zhezhi')]
        cast_e1 = zhezhi.cast_e1
        e_started = False
        zhezhi._quick_e = Mock(wraps=zhezhi._quick_e)
        zhezhi.judge_forte = lambda: 0 if e_started and zhezhi._quick_e.call_count == 0 else 3

        def start_e_chain():
            nonlocal e_started
            e_started = True
            zhezhi._quick_e.reset_mock()
            return cast_e1()

        zhezhi.cast_e1 = start_e_chain
        zhezhi.resonance_blue = lambda: zhezhi._quick_e.call_count < 3
        zhezhi.is_con_full = lambda: zhezhi._node in ('wf2', 'ws2')
        return task

    def test_normal_click_profile_and_exception_release(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        char._normal_click()
        self.assertEqual(task.actions, ['mouse_down', ('wait', 0.06, {'check_combat': False}),
                                        'mouse_up'])

        task.actions.clear()
        with patch.object(char, 'sleep', side_effect=RuntimeError('cancelled')) as sleep:
            with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                char._normal_click()
        sleep.assert_called_once_with(0.06, check_combat=False)
        self.assertEqual(task.actions, ['mouse_down', 'mouse_up'])

        task.actions.clear()
        task._custom_team_profile = 'baseline'
        char._normal_click()
        self.assertEqual(task.actions, ['A'])

    def test_attack_chain_preserves_press_cadence(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        presses = []
        with patch.object(task, 'mouse_down', side_effect=lambda: presses.append(task.now)):
            start = task.now
            char.attack_chain(3, 0.32, last_interval=0.12)
        self.assertEqual(len(presses), 3)
        for actual, offset in zip(presses, (0.0, 0.32, 0.64)):
            self.assertAlmostEqual(actual - start, offset)
        self.assertAlmostEqual(task.now - start, 0.76)
        self.assertEqual(task.actions.count('mouse_up'), 3)

    def test_full_rotation_all_openers_and_slot_orders(self):
        for order in permutations(ROLES):
            for initial in ROLES:
                with self.subTest(order=order, initial=initial):
                    task = self.make_combat(initial, order)
                    nodes = self.OPENER + self.LOOP * 2
                    if initial != 'Carlotta':
                        nodes = (f'{initial}.wf0',) + nodes
                    with patch('time.time', side_effect=lambda: task.now):
                        for idx, (node, nxt) in enumerate(zip(nodes, nodes[1:] + self.LOOP[:1])):
                            role, mode = node.split('.')
                            char = task.chars[task.index]
                            self.assertEqual(char.name, role)
                            self.assertEqual(char._entry_mode, mode if idx else None)
                            actions_before = len(task.actions)
                            char.do_perform()
                            if mode == 'wf0':
                                self.assertEqual(task.actions[actions_before:], [
                                    ('switch', order.index('Carlotta') + 1), 'frame',
                                    ('wait', char.SWITCH_KEY_INTERVAL, {'check_combat': False}),
                                    ('wait', char.SWITCH_SETTLE, {'check_combat': False}),
                                ])
                            target = task.chars[task.index]
                            self.assertEqual(f'{target.name}.{target._entry_mode}', nxt)
                            self.assertEqual(task.keys[-1], target.index + 1)
                            intro = node in self.INTRO_NODES
                            self.assertEqual((target.has_intro, target.intro_pending, target.handoff_source),
                                             (intro, intro, role))
                            self.assertTrue(target.is_current_char)
                            self.assertFalse(char.is_current_char)
                            self.assertTrue(all(member._startup_done == mode.startswith('ws')
                                                for member in task.chars))
                    self.assertEqual(len(task.keys), len(nodes))
                    self.assertNotIn('jump', [action[0] for action in task.actions
                                              if isinstance(action, tuple)])

    def test_carlotta_burst_waits_for_both_ee_windows(self):
        for mode in ('wf2', 'ws1'):
            with self.subTest(mode=mode):
                task = self.make_combat('Carlotta')
                char = task.chars[task.index]
                char._entry_mode = mode
                # Exercise the real native double-E loop with simulated cooldown and frames.
                ready_at = task.now + 1.15
                e_stages = []
                char.click_resonance = super(type(char), char).click_resonance
                char.current_resonance = lambda: 1
                char.resonance_available = lambda: True

                def use_e():
                    e_stages.append(task.now)
                    task.actions.append('E')

                char.send_resonance_key = use_e
                char.has_cd = lambda _: task.now < ready_at or len(e_stages) == 2

                def finish_liberation():
                    nonlocal ready_at
                    ready_at = task.now + 0.25
                    e_stages.clear()
                    task.actions.append('finish R')

                char.finish_liberation = finish_liberation
                task.next_frame = lambda: task.sleep(0.05)
                with patch('time.time', side_effect=lambda: task.now):
                    char.do_perform()
                tap = 'mouse_down'
                actions = [action for action in task.actions if action in (tap, 'E', 'Z', 'finish R', 'Q')]
                self.assertEqual([action for action in actions if action != tap],
                                 ['E', 'E', 'Z', 'finish R', 'E', 'E'])
                self.assertIn(tap, actions[:actions.index('E')])
                self.assertIn(tap, actions[actions.index('finish R') + 1:])

    def test_carlotta_burst_uses_eight_second_r_window_and_short_tail_ee(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        burst = Mock()
        for name in ('_cast_ee', '_try_f_break', '_tap_normal', 'forte_heavy', 'sleep', 'fire_liberation',
                     'finish_liberation', '_fire_echo_wheelchair'):
            setattr(char, name, getattr(burst, name))
        char.fire_liberation.return_value = True
        char._cast_ee.return_value = True
        char._wheelchair_burst('ws1', 'ShoreKeeper.ws1')
        self.assertEqual(burst.mock_calls, [
            call._cast_ee(ready_timeout=3.5),
            call.forte_heavy(),
            call.sleep(char.HEAVY_TO_LIB),
            call.fire_liberation(window=8.0),
            call.finish_liberation(),
            call._cast_ee(ready_timeout=0.4),
            call._tap_normal(),
            call.sleep(0.25, check_combat=False),
            call._try_f_break(tag='ws1-postEE', send_timeout=1.80),
        ])

    def test_wave_reset_keeps_carlotta_handoff_and_combat_end_clears_team(self):
        task = self.make_combat('ShoreKeeper')
        keeper = task.chars[task.index]
        with patch('time.time', side_effect=lambda: task.now):
            for _ in ('ShoreKeeper.wf0',) + self.OPENER + self.LOOP:
                task.chars[task.index].do_perform()
            self.assertIs(task.chars[task.index], keeper)
            self.assertEqual((keeper.handoff_source, keeper._entry_mode), ('Carlotta', 'ws1'))
            entry_at = keeper._entry_mode_at
            self.assertGreater(entry_at, 0)
            keeper._exit_fill = 1.5
            keeper._con_full_confirmed = keeper._skip_con_check = True
            for char in task.chars:
                char.reset_state()
                self.assertTrue(char._startup_done)
            self.assertTrue(keeper.started)
            self.assertEqual((keeper._entry_mode, keeper._entry_mode_at), ('ws1', entry_at))
            self.assertEqual((keeper._exit_fill, keeper._con_full_confirmed, keeper._skip_con_check),
                             (0.0, False, False))
            with patch.object(keeper, 'perform_ws1') as loop:
                keeper.do_perform()
                loop.assert_called_once_with()
            self.assertEqual((keeper._entry_mode, keeper._entry_mode_at), (None, 0))

            for char in task.chars:
                char._entry_mode = 'ws1'
                char._entry_mode_at = task.now
                char.note_intro_handoff()
                char.note_handoff_source(keeper)
            keeper.on_combat_end(task.chars)
            for char in task.chars:
                self.assertEqual((char.started, char._startup_done, char._entry_mode,
                                  char._entry_mode_at, char._last_active_at,
                                  char.intro_pending, char.handoff_source),
                                 (False, False, None, 0, 0, False, None))

    def test_wave_activity_and_entry_mode_expire_independently(self):
        task = self.make_combat('ShoreKeeper')
        char = task.chars[task.index]
        with patch('time.time', side_effect=lambda: task.now):
            char.started = char._startup_done = True
            char._entry_mode = 'ws2'
            char._entry_mode_at = char._last_active_at = task.now - 9
            char.reset_state()
            self.assertTrue(char.started and char._startup_done)
            self.assertEqual((char._entry_mode, char._entry_mode_at), (None, 0))

            char._entry_mode = 'ws2'
            char._entry_mode_at = task.now - 9
            with patch.object(char, 'perform_ws1') as loop:
                char.do_perform()
                loop.assert_called_once_with()
            self.assertEqual((char._entry_mode, char._entry_mode_at), (None, 0))

            task.now += 12.01
            char._entry_mode = 'ws2'
            char._entry_mode_at = task.now
            char.reset_state()
        self.assertEqual((char.started, char._startup_done, char._entry_mode,
                          char._entry_mode_at, char._last_active_at), (False, False, None, 0, 0))

    def test_f_break_without_prompt_or_with_pickup_does_not_send_or_wait(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        task.send_key = Mock()
        task.box_of_screen = Mock(return_value=object())
        task.find_one = Mock(side_effect=LookupError('missing template'))
        task.check_f_break = Mock(side_effect=AttributeError('missing fallback'))
        self.assertFalse(char._try_f_break())

        task.find_one.side_effect = None
        task.find_one.return_value = True
        task.is_pick_f = Mock(return_value=True)
        task.check_f_break.reset_mock(side_effect=True)
        task.check_f_break.return_value = True
        self.assertFalse(char._try_f_break())
        task.check_f_break.assert_not_called()
        task.send_key.assert_not_called()
        self.assertEqual(task.actions, [])

    def test_f_break_tracks_hud_and_writes_summary(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        task.box_of_screen = Mock(return_value=object())
        task.find_one = Mock(return_value=True)
        task.is_pick_f = Mock(return_value=False)
        task.send_key = Mock()
        task.in_team = Mock(side_effect=[(False, task.index, None), (True, task.index, None)])
        task.wait_until = Mock(wraps=task.wait_until)
        char.perform_wf1 = lambda: char._try_f_break(tag='wf1-preZ')
        with TemporaryDirectory() as tmp, patch('time.time', side_effect=lambda: task.now):
            task._kzs_summary_path = Path(tmp) / 'kzs_matrix_summary.json'
            self.assertTrue(char.do_perform())
            data = json.loads(task._kzs_summary_path.read_text(encoding='utf-8'))
        task.box_of_screen.assert_called_once_with(0.2, 0.2, 0.75, 0.8, hcenter=True, vcenter=True)
        task.find_one.assert_called_once_with('f_break', box=task.box_of_screen.return_value,
                                              target_height=720)
        task.send_key.assert_called_once_with('f', down_time=0.06, after_sleep=0)
        self.assertEqual(task.in_team.call_count, 2)
        self.assertEqual(task.wait_until.call_args.kwargs, {'time_out': 3.5, 'settle_time': 0.05})
        self.assertEqual(task.actions[:2], [('wait', 0.08, {'check_combat': False}), 'frame'])
        self.assertFalse(task.can_break)
        self.assertEqual(data['f_breaks'], 1)
        self.assertNotIn('f_breaks', data['turns'][0])
        self.assertEqual(data['timeline'], '1 Carlotta.wf1 @0.000s +Fx1')

    def test_f_break_requires_center_prompt_and_stops_after_two_missing_frames(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        task.can_break = True
        task.send_key = Mock()
        task.box_of_screen = Mock()
        task.find_one = Mock(return_value=None)
        task.is_pick_f = Mock(return_value=False)
        with patch('time.time', side_effect=lambda: task.now):
            self.assertFalse(char._try_f_break())
        task.send_key.assert_not_called()

        task.find_one = Mock(side_effect=(object(), None, None, None, None))
        with patch('time.time', side_effect=lambda: task.now):
            self.assertTrue(char._try_f_break())
        self.assertEqual(task.send_key.call_args_list, [call('f', down_time=0.06, after_sleep=0)] * 2)
        self.assertEqual(task.actions, [('wait', 0.08, {'check_combat': False}), 'frame'] * 2)
        self.assertFalse(task.can_break)

    def test_zhezhi_refills_before_e1_and_still_attempts_ea_on_timeout(self):
        for reaches_full in (True, False):
            with self.subTest(reaches_full=reaches_full):
                task = self.make_combat('Zhezhi')
                char = task.chars[task.index]
                start = task.now
                char.judge_forte = lambda: min(3, task.actions.count('mouse_up')) if reaches_full else 0
                char._wheelchair_convert_forte = Mock(return_value=True)
                char._wheelchair_press_blue_e = Mock(return_value=True)
                cast_times = []

                def cast_e1():
                    if reaches_full:
                        self.assertEqual(char.judge_forte(), 3)
                    cast_times.append(task.now - start)
                    task.actions.append('E1')

                char.cast_e1 = cast_e1
                with patch('time.time', side_effect=lambda: task.now):
                    char._wheelchair_ea_eee_rq('ws2', 'Carlotta.ws1')
                self.assertEqual(len(cast_times), 1)
                char._wheelchair_convert_forte.assert_called_once_with()
                char._wheelchair_press_blue_e.assert_called_once_with()
                if reaches_full:
                    self.assertAlmostEqual(cast_times[0], 3 * (0.06 + 0.22))
                    self.assertEqual(task.actions[:task.actions.index('E1')].count('mouse_down'), 3)
                else:
                    self.assertEqual(task.actions[:task.actions.index('E1')].count('mouse_down'), 5)
                    self.assertAlmostEqual(cast_times[0], 1.2)

    def test_zhezhi_waits_for_conversion_and_debounces_blue_before_rq(self):
        task = self.make_combat('Zhezhi')
        char = task.chars[task.index]
        char.judge_forte = Mock(side_effect=(3, 3, 0, 0, 0, 0))
        char.resonance_blue = Mock(side_effect=(
            True, True, False, True, True,  # A single valid conversion frame is insufficient.
            True, True, False, True, True, False, True, False, False, False,
        ))
        char.is_con_full = Mock(return_value=True)
        with patch('time.time', side_effect=lambda: task.now):
            char._wheelchair_ea_eee_rq('ws2', 'Carlotta.ws1')
        self.assertEqual([action for action in task.actions
                          if action in ('E', 'mouse_down', 'Q') or isinstance(action, tuple) and action[0] == 'R'],
                         ['E', 'mouse_down', 'mouse_down', 'mouse_down', 'E', 'E', 'E',
                          ('R', {'wait_if_cd_ready': 0.3, 'click_f': False}), 'Q', 'Q'])
        self.assertEqual(char.resonance_blue.call_count, 15)
        self.assertEqual(char._exit_fill, 2.0)
        self.assertTrue(char._con_full_confirmed)

    def test_hud_blind_window_and_fast_intro(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        char._entry_mode = 'wf2'
        normal_send = task.send_key
        blind_until = 0.0

        def send_key(key):
            nonlocal blind_until
            normal_send(key)
            if not blind_until:
                blind_until = task.now + 3.5

        task.send_key = send_key
        task.in_team = lambda: (task.now >= blind_until, task.index, None)
        char.finish_liberation = Mock(return_value=True)
        shorekeeper = task.chars[ROLES.index('ShoreKeeper')]
        shorekeeper._action_3ae = Mock()
        shorekeeper._force_switch_to = Mock()
        def switch_with_profile(index):
            self.assertEqual(char.TEAM_HUD_WAIT, 5.0)
            return switch_to_index(index)

        switch_to_index = char.switch_to_index
        with patch.object(char, 'switch_to_index', side_effect=switch_with_profile) as switch:
            with patch('time.time', side_effect=lambda: task.now):
                char.do_perform()
                switch.assert_called_once_with(shorekeeper.index)
                self.assertEqual(task.keys, [shorekeeper.index + 1] * 2)
                self.assertEqual(char.TEAM_HUD_WAIT, 3.0)
                self.assertTrue(shorekeeper.has_intro)
                shorekeeper.do_perform()
                self.assertAlmostEqual(task.now - shorekeeper.last_switch_in_time, 0.40)
                self.assertTrue(shorekeeper._startup_done)
                shorekeeper.has_intro = False
                shorekeeper.do_perform()  # Natural re-entry after startup completes.
        self.assertEqual(shorekeeper._action_3ae.call_args_list, [call('ws1', 'Zhezhi.ws1')] * 2)

    def test_wheelchair_check_combat_retargets_during_wave_transition_only_in_team(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        del char.check_combat
        task.middle_click = Mock()
        checks = [NotInCombatException('wave gap'), NotInCombatException('still spawning'), None]

        with patch.object(BaseChar, 'check_combat', side_effect=checks):
            with patch('time.time', side_effect=lambda: task.now):
                char.check_combat()
        self.assertEqual(task.middle_click.call_count, 2)

        task.in_team = lambda: (False, 0, None)
        task.middle_click.reset_mock()
        with patch.object(BaseChar, 'check_combat', side_effect=NotInCombatException('settled')):
            with self.assertRaises(NotInCombatException):
                char.check_combat()
        task.middle_click.assert_not_called()

    def test_carlotta_cast_ee_ignores_e2_sub_timer_cd(self):
        task = self.make_combat('Carlotta')
        char = task.chars[task.index]
        # Before E1: ready (0.0); after E1: E2 combo sub-timer reads 2.0 (must NOT break!);
        # after E2: real 13.2s cooldown breaks the cast loop immediately.
        e_presses = []
        cds = [0.0, 2.0, 2.0, 13.2]

        def get_cd(_):
            return cds[min(len(e_presses), len(cds) - 1)]

        task.get_cd = get_cd
        char.has_cd = lambda box: get_cd(box) > 0.2
        char.send_resonance_key = lambda: e_presses.append('E')
        task.next_frame = lambda: task.sleep(0.05)
        with patch('time.time', side_effect=lambda: task.now):
            self.assertTrue(char._cast_ee(ready_timeout=0.5, cast_timeout=1.0))
        self.assertGreaterEqual(len(e_presses), 3)

    def test_wheelchair_nof_disables_f_break(self):
        task = self.make_combat('Carlotta')
        task._kzs_profile = 'wheelchair_25s_nof'
        char = task.chars[task.index]
        task.box_of_screen = Mock(return_value=object())
        task.find_one = Mock(return_value=True)
        task.is_pick_f = Mock(return_value=False)
        task.send_key = Mock()
        self.assertTrue(char._is_wheelchair())
        self.assertFalse(char._f_break_enabled())
        self.assertFalse(char._try_f_break(tag='ws1-postEE'))
        task.send_key.assert_not_called()

        burst = Mock()
        for name in ('_cast_ee', '_try_f_break', '_tap_normal', 'forte_heavy', 'sleep', 'fire_liberation',
                     'finish_liberation'):
            setattr(char, name, getattr(burst, name))
        char.fire_liberation.return_value = True
        char._cast_ee.return_value = True
        char._wheelchair_burst('ws1', 'ShoreKeeper.ws1')
        self.assertEqual(burst.mock_calls, [
            call._cast_ee(ready_timeout=3.5),
            call.forte_heavy(),
            call.sleep(char.HEAVY_TO_LIB),
            call.fire_liberation(window=8.0),
            call.finish_liberation(),
            call._cast_ee(ready_timeout=0.4),
        ])

    def test_wheelchair_direct_switch_raises_when_team_hud_missing(self):
        task = self.make_combat('ShoreKeeper')
        char = task.chars[task.index]
        target = task.chars[ROLES.index('Zhezhi')]
        task.in_team = lambda: (False, task.index, None)
        char.switch_to_index = Mock()
        char._skip_con_check = True
        with patch('time.time', side_effect=lambda: task.now):
            with self.assertRaises(NotInCombatException):
                char._force_switch_to(target, 'ws1')
        char.switch_to_index.assert_not_called()


if __name__ == '__main__':
    unittest.main()
