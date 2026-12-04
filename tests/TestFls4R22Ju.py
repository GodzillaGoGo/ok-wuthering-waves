"""Deterministic offline comparisons with the 楽山 4R22居 reference."""

import ast
import base64
import ctypes
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from hashlib import sha256
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from ok_tasks.TeamRouterTask import TeamRouterTask
from src.Labels import Labels
from src.char.BaseChar import CharType, Elements, SwitchPriority
from src.char.CharFactory import char_dict
from src.task.BaseCombatTask import BaseCombatTask
from src.teams import loader
from src.teams.fls_4r22ju import macro_kit, rotation, telemetry, templates_data, vision_gates
from src.teams.fls_4r22ju.Hiyuki import Hiyuki, NativeHiyuki
from src.teams.fls_4r22ju.Lucilla import Lucilla, NativeLucilla
from src.teams.fls_4r22ju.Suisui import Suisui, NativeSuisui
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src/teams/fls_4r22ju'
REFERENCE = ROOT.parent / 'plans/refs/github_fls/lshan_4r22ju_v100'
ROLES = (Suisui, Lucilla, Hiyuki)
BASE_CHAR = importlib.import_module('src.char.BaseChar')


class Clock:
    def __init__(self):
        self.now = 100.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class SimTask:
    use_liberation = True
    skip_combat_check = False
    key_config = {'Jump Key': 'space'}
    _ww_enable_watch_started = True
    _f_watch_started = True

    def __init__(self, clock, driver, *, backend='sendinput', scene='normal', roles=ROLES):
        self.clock = clock
        self.scene = scene
        self.slot = next(i for i, role in enumerate(roles) if role.__name__ == 'Suisui')
        self.keys = {32: 'space', **{ord(key.upper()): key for key in '123erq'}}
        interaction = SimpleNamespace(
            hwnd_window=SimpleNamespace(is_foreground=lambda: backend == 'sendinput'),
            get_key_by_str=lambda name: next(vk for vk, key in self.keys.items() if key == name),
        )
        self.executor = SimpleNamespace(check_enabled=Mock(), interaction=interaction)
        self.events = []
        self.axes = []
        self.freezes = []
        self.lookups = []
        self.keys_held = set()
        self.animation = (0.0, 0.0)
        self.switch = None
        self.lib_count = dict.fromkeys(('Hiyuki', 'Lucilla', 'Suisui'), 0)
        self.dsl_count = 0
        self.jump_at = -99
        self.frames = 0
        self._fls_profile = 'baseline'
        self.chars = []
        self.chars = [role(self, i, char_type=CharType.HEALER if role.__name__ == 'Suisui' else CharType.MAIN_DPS)
                      for i, role in enumerate(roles)]
        self.chars[self.slot].is_current_char = True
        self.hy = next(char for char in self.chars if char.name == 'Hiyuki')
        self.hy.logger = Mock()
        for char in self.chars:
            char.logger = self.hy.logger
        self.user32 = SimpleNamespace(SendInput=self.send_input, MapVirtualKeyW=lambda vk, _: vk)
        self.driver = driver

    @property
    def current(self):
        return self.chars[self.slot]

    @property
    def frame(self):
        airborne = self.scene == 'recovery' and 0.04 <= self.clock.now - self.jump_at < 0.70
        return AIR_FRAME if airborne else GROUND_FRAME

    def send_input(self, count, ptr, size):
        data = ptr._obj
        if data.type == 0:
            for key, flags in self.driver._MOUSE_FLAGS.items():
                if data.u.mi.dwFlags in flags:
                    self.edge(key, data.u.mi.dwFlags == flags[1], 'sendinput')
                    break
        else:
            self.edge(self.keys[data.u.ki.wVk], bool(data.u.ki.dwFlags & 2), 'sendinput')
        return count

    def edge(self, key, up, backend='postmessage'):
        self.events.append((self.clock.now, 'up' if up else 'down', key, self.slot, backend))
        if up:
            self.keys_held.discard(key)
            return
        self.keys_held.add(key)
        if key in '123' and self.scene != 'switch_fail':
            if self.switch is None:
                self.switch = (int(key) - 1, self.clock.now + 0.088)
        if key == 'space':
            self.jump_at = self.clock.now
        if key == 'r':
            role = self.current.name
            self.lib_count[role] += 1
            if self.scene == 'r1_fail' and role == 'Hiyuki':
                return
            n = self.lib_count[role]
            duration = {'Lucilla': 4.44, 'Suisui': 4.30}.get(role, 4.02 if n % 2 else 5.62)
            delay = 0.70 if role == 'Hiyuki' and n % 4 == 0 else 0.0
            self.play_animation(duration, delay)

    def play_animation(self, duration, delay=0.0):
        start = self.clock.now + delay
        self.animation = (start, start + duration)

    def next_frame(self):
        self.clock.sleep(0.017)
        self.frames += 1
        if self.scene == 'interrupt' and any(event[2].isdigit() for event in self.events):
            raise KeyboardInterrupt('simulated stop')
        if self.switch is not None and self.clock.now >= self.switch[1] and self.in_team()[0]:
            old = self.current.name
            self.slot, _ = self.switch
            self.switch = None
            if (self.current.name == 'Lucilla' and old == 'Hiyuki' and 'left' in self.keys_held
                    and self.lib_count['Lucilla'] > self.dsl_count):
                self.dsl_count += 1
                if self.scene != 'recovery':
                    self.play_animation(1.40, 0.22)

    def in_team(self):
        start, end = self.animation
        return not (start <= self.clock.now < end), self.slot, len(self.chars)

    def mouse_down(self, key='left'):
        self.edge(key, False)

    def mouse_up(self, key='left'):
        self.edge(key, True)

    def middle_click(self):
        self.mouse_down('middle')
        self.mouse_up('middle')

    def send_key_down(self, key):
        self.edge(key, False)

    def send_key_up(self, key):
        self.edge(key, True)

    def send_key(self, key, down_time):
        self.send_key_down(key)
        self.clock.sleep(down_time)
        self.send_key_up(key)

    def add_freeze_duration(self, start, duration, *args):
        self.freezes.append((start, duration))

    def axis_mark(self, *args):
        self.axes.append(args)

    def get_liberation_key(self):
        return 'r'

    def get_resonance_key(self):
        return 'e'

    def get_echo_key(self):
        return 'q'

    def box_of_screen(self, *coords):
        return coords

    def box_of_screen_scaled(self, *coords, **kwargs):
        return coords

    def is_pick_f(self):
        return False

    def get_target_names(self):
        return 'locked', 'unlocked'

    def get_box_by_name(self, name):
        return SimpleNamespace(scale=lambda _: name)

    def find_best_match_in_box(self, *args, **kwargs):
        if self.scene == 'recovery' and self.lib_count['Hiyuki'] == 2:
            after = self.clock.now - self.animation[1]
            if 0 <= after < 1.10:
                return SimpleNamespace(name='unlocked')
        return SimpleNamespace(name='locked')

    def has_health_bar(self):
        return False

    def find_one(self, name, **kwargs):
        self.lookups.append((name, kwargs))
        if name == self.hy.CAPE_TPL:
            ready = self.scene != 'recovery' or self.clock.now - self.jump_at > 1.12
        elif name == self.hy.KUS_TPL:
            ready = self.scene != 'recovery' or self.hy.iai_watch and '补' in self.hy.iai_watch['tag']
        elif name == 'f_break':
            ready = self.lib_count['Lucilla'] == 1 and self.hy.iai_on
        else:
            ready = False
        return SimpleNamespace(confidence=0.98) if ready else None


def icon_frame(template):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    x = int(640 + (Hiyuki.EAIR_CENTER[0] - Hiyuki.EAIR_HALF - 1920) / 3) + 4
    y = int((Hiyuki.EAIR_CENTER[1] - Hiyuki.EAIR_HALF) / 3) + 4
    frame[y:y + 48, x:x + 48] = template[..., None]
    return frame


AIR_FRAME = icon_frame(templates_data.EAIR_TPL_A)
GROUND_FRAME = icon_frame(templates_data.EAIR_TPL_G)


def load_reference(name):
    spec = importlib.util.spec_from_file_location(f'fls_reference_{name}', REFERENCE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestReferenceParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (REFERENCE / 'Hiyuki.py').is_file():
            raise unittest.SkipTest('workspace reference package is unavailable')
        cls.reference = load_reference('Hiyuki')
        cls.reference_roles = (load_reference('Suisui').Suisui, load_reference('Lucilla').Lucilla,
                               cls.reference.Hiyuki)

    def test_tables_and_template_bytes(self):
        source = ast.parse((REFERENCE / 'Hiyuki.py').read_text(encoding='utf8'))
        original = next(n for n in source.body if isinstance(n, ast.ClassDef) and n.name == 'Hiyuki')
        names = {target.id for node in original.body if isinstance(node, ast.Assign)
                 for target in node.targets if isinstance(target, ast.Name)}
        self.assertGreater(len(names), 95)
        for name in sorted(names):
            with self.subTest(constant=name):
                self.assertEqual(getattr(Hiyuki, name), getattr(self.reference.Hiyuki, name))
        for name in ('IAI_TPL', 'EAIR_TPL_G', 'EAIR_TPL_A'):
            with self.subTest(template=name):
                encoded = f'{name}_B64'
                self.assertEqual(getattr(templates_data, encoded), getattr(self.reference, encoded))
                digest = sha256(base64.b64decode(getattr(self.reference, encoded))).digest()
                self.assertEqual(sha256(getattr(templates_data, name).tobytes()).digest(), digest)
        for name in ('IAI_DISK', 'EAIR_MASK'):
            np.testing.assert_array_equal(getattr(templates_data, name), getattr(self.reference, name))

    def simulate(self, driver, roles, scene, backend, summary_path=None):
        clock = Clock()
        with ExitStack() as stack:
            for module in (driver, BASE_CHAR) if driver is self.reference else (macro_kit, rotation, vision_gates, BASE_CHAR):
                stack.enter_context(patch.object(module, 'time', clock))
            task = SimTask(clock, driver, scene=scene, backend=backend, roles=roles)
            stack.enter_context(patch.object(ctypes, 'windll', SimpleNamespace(user32=task.user32)))
            hy = task.hy
            stack.enter_context(patch.object(hy, 'iai_read', side_effect=lambda: (2, hy.iai_k < 3, (0.98, 0.98))))
            if summary_path is not None:
                task._custom_team_summary_path = summary_path
            schedule = []
            play = hy.play

            def trace(rows, anchor, tag):
                try:
                    return play(rows, anchor, tag)
                finally:
                    schedule.append((tag, anchor, hy.shift))

            stack.enter_context(patch.object(hy, 'play', side_effect=trace))
            stack.enter_context(patch.dict(os.environ, OKWW_FLS_SUMMARY_PATH=''))
            if scene == 'interrupt':
                with self.assertRaisesRegex(KeyboardInterrupt, 'simulated stop'):
                    task.current.do_perform()
            else:
                task.current.do_perform()
                if scene not in ('switch_fail', 'r1_fail'):
                    task.current.do_perform()
            self.assertFalse(hy.held)
            self.assertFalse(task.keys_held)
            self.assertFalse(task.skip_combat_check)
            self.assertFalse(task._ww_macro_busy)
            state = (task.slot, hy.opener_armed, hy.last_opener, hy.hy_form, hy.loop_count,
                     hy.r2_back_at, hy.sw_target, hy.sw_out_at, hy.shift, hy.macro_timeline(),
                     tuple((c.name, c.is_current_char, c.last_switch_in_time, c.last_liberation) for c in task.chars))
            return task, (task.events, task.axes, task.lookups, task.freezes, task.frames, schedule, state)

    def test_full_rounds_and_failure_paths_match_all_input_edges(self):
        for scene, backend in (('normal', 'sendinput'), ('recovery', 'postmessage'),
                               ('switch_fail', 'sendinput'), ('r1_fail', 'sendinput'),
                               ('interrupt', 'sendinput')):
            with self.subTest(scene=scene, backend=backend), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'fls_4r22ju_summary.json'
                _, expected = self.simulate(self.reference, self.reference_roles, scene, backend)
                task, actual = self.simulate(macro_kit, ROLES, scene, backend, path)
                self.assertEqual(actual, expected)
                rounds = json.loads(path.read_text(encoding='utf8'))['rounds']
                self.assertTrue(all(round_data['profile'] == 'baseline' for round_data in rounds))
                self.assertEqual(list(Path(tmp).iterdir()), [path])
                self.assertEqual(rounds[0]['source_sha256'], telemetry.source_fingerprint())
                self.assertEqual(rounds[0]['slots'], {'Suisui': 1, 'Lucilla': 2, 'Hiyuki': 3})
                self.assertEqual(rounds[0]['input_backend'], backend)
                if scene in ('switch_fail', 'r1_fail', 'interrupt'):
                    self.assertFalse(rounds[0]['completed'])
                    self.assertIn({'switch_fail': '切 Hiyuki', 'r1_fail': 'R1(见心)', 'interrupt': 'KeyboardInterrupt'}[scene],
                                  rounds[0]['broken_reason'])
                    if scene == 'r1_fail':
                        self.assertFalse(rounds[0]['skills']['R1']['confirmed'])
                        self.assertGreater(rounds[0]['skills']['R1']['attempts'], 1)
                else:
                    self.assertEqual([r['round'] for r in rounds], ['opener', 'loop#1'])
                    self.assertEqual([r['completed'] for r in rounds], [True, True])
                    self.assertEqual(len(actual[5]), 10)
                    self.assertEqual([segment['shift_s'] for row in rounds for segment in row['segments']],
                                     [round(shift, 3) for _, _, shift in actual[5]])
                    for round_data in rounds:
                        self.assertTrue(round_data['timeline'])
                        self.assertGreater(round_data['wall_s'], round_data['game_s'])
                        self.assertGreater(round_data['yanlan_est_s'], 0)
                        self.assertTrue(round_data['iai_records'])
                        self.assertTrue(all(skill['confirmed'] for skill in round_data['skills'].values()))
                    self.assertEqual([r['skills']['R2']['hold_s'] for r in rounds], [0.06, None])
                    self.assertGreater(rounds[1]['skills']['R2']['elapsed_s'], 0.6)
                    self.assertTrue(any(g['gate'] == 'execution_spam' for g in rounds[1]['gates']))
                    self.assertTrue(any(g['gate'] == 'execution' and g['input_sent'] for g in rounds[0]['gates']))
                    self.assertTrue(any(key == 'left' and edge == 'up' and slot == 0
                                        for _, edge, key, slot, _ in task.events))
                    if scene == 'recovery':
                        gates = rounds[0]['gates']
                        self.assertTrue(any(g['gate'] == 'target_wait' for g in gates))
                        self.assertTrue(any(g['gate'] == 'cape' and g['extra_attacks'] > 0 for g in gates))
                        self.assertTrue(any(g['gate'] == 'kus' and g['extra_iai'] > 0 for g in gates))
                        self.assertTrue(any(g['gate'] == 'disengage' and not g['confirmed'] for g in gates))
                        self.assertTrue(any(shift > 0.1 for _, _, shift in actual[5]))


class TestFlsContracts(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.clock = Clock()
        for module in (macro_kit, rotation, vision_gates, BASE_CHAR):
            self.stack.enter_context(patch.object(module, 'time', self.clock))
        self.stack.enter_context(patch.dict(os.environ, OKWW_FLS_PROFILE='baseline', OKWW_FLS_SUMMARY_PATH=''))
        self.task = SimTask(self.clock, macro_kit)
        self.su, self.lu, self.hy = self.task.chars
        self.stack.enter_context(patch.object(ctypes, 'windll', SimpleNamespace(user32=self.task.user32)))

    def test_shells_switch_and_fallback(self):
        self.assertFalse(self.su.is_healer)
        for char in self.task.chars:
            char.reset_state()
        self.assertTrue(all(not c.check_f_on_switch for c in self.task.chars))
        self.assertEqual([c.get_switch_priority() for c in self.task.chars],
                         [SwitchPriority.MUST, SwitchPriority.NO, SwitchPriority.NO])
        self.hy.opener_armed = False
        for native, char in zip((NativeSuisui, NativeLucilla, NativeHiyuki), self.task.chars):
            with patch.object(native, 'get_switch_priority', return_value=SwitchPriority.HIGH) as method:
                self.assertEqual(char.get_switch_priority(), SwitchPriority.HIGH)
                method.assert_called_once()
        with patch.object(self.hy, 'drive') as drive:
            for c in self.task.chars:
                c.do_perform()
            self.assertEqual([call.args[0] for call in drive.call_args_list], self.task.chars)
        with patch.object(self.hy, 'drive', return_value=False):
            for native, char in zip((NativeSuisui, NativeLucilla, NativeHiyuki), self.task.chars):
                with patch.object(native, 'do_perform', return_value='native') as method:
                    self.assertEqual(char.do_perform(), 'native')
                    method.assert_called_once()
        self.task.chars = self.task.chars[:1]
        self.assertTrue(self.su.is_healer)
        for native, char in ((NativeHiyuki, self.hy), (NativeLucilla, self.lu), (NativeSuisui, self.su)):
            with patch.object(native, 'do_perform', return_value='native') as method:
                self.assertEqual(char.do_perform(), 'native')
                method.assert_called_once()
        self.assertEqual([loader.resolve_char_name(s) for s in ('绯雪', '洛瑟菈', '洛瑟拉')],
                         ['Hiyuki', 'Lucilla', 'Lucilla'])

    def test_hot_loaded_team_routes_every_slot_permutation(self):
        class OfflineParty(BaseCombatTask):
            _ww_enable_watch_started = True

            def __init__(self, order):
                self.name = 'offline party'
                self.char_config = {}
                self.info_set = Mock()
                self.chars = [char_dict[label]['cls'](self, index, char_name=label)
                              for index, label in enumerate(order)]

        labels = (Labels.char_hiyuki, Labels.char_lucilla, Labels.char_suisui)
        parties = [OfflineParty(order) for order in permutations(labels)]
        executor = SimpleNamespace(get_all_tasks=lambda: parties)
        self.addCleanup(loader.clear_team_cache)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = import_team_source(SOURCE, variant='fls-4r22ju', root=root)
            target = Path(result['target_dir'])
            with patch('src.teams.router_task.reload_live_tasks',
                       side_effect=lambda active: loader.reload_live_tasks(active, root=root)) as reload:
                router = Mock(_ready=True, _executor=executor)
                TeamRouterTask.validate_config(router, '切换以热重载队伍代码', True)
                self.assertEqual(len(reload.call_args_list), 1)
            for party in parties:
                self.assertEqual(party._active_custom_team['folder_name'], target.name)
                for i, char in enumerate(party.chars):
                    self.assertEqual((char.name, char.index), (char_dict[char.char_name]['cls'].__name__, i))
                    self.assertEqual(Path(sys.modules[type(char).__module__].__file__).parent, target)
            hy = next(char for char in parties[0].chars if char.name == 'Hiyuki')
            package = type(hy).__module__.rsplit('.', 1)[0]
            self.assertEqual(sys.modules[f'{package}.telemetry'].source_fingerprint(), telemetry.source_fingerprint())
            helper = target / 'macro_tables.py'
            text = helper.read_text(encoding='utf8')
            helper.write_text(text.replace('OP_R2_HOLD = 0.06', 'OP_R2_HOLD = 0.071'), encoding='utf8')
            self.assertEqual(len(loader.reload_live_tasks(executor, root=root)), 6)
            for party in parties:
                hy = next(char for char in party.chars if char.name == 'Hiyuki')
                self.assertEqual(hy.OP_R2_HOLD, 0.071)
                self.assertIs(hy.teammate('Suisui'), next(c for c in party.chars if c.name == 'Suisui'))
                package = type(hy).__module__.rsplit('.', 1)[0]
                self.assertNotEqual(sys.modules[f'{package}.telemetry'].source_fingerprint(), telemetry.source_fingerprint())

    def test_air_template_skips_jump_and_ground_template_allows_it(self):
        self.hy.iai_on = True
        self.task.scene = 'recovery'
        self.task.jump_at = self.clock.now - 0.30
        self.assertEqual(self.hy.air_read(), 'A')
        for _ in range(self.hy.EAIR_CONFIRM):
            self.hy.iai_update(True, self.clock.now)
        self.hy.play(((0, 'J', 0.03),), self.clock.now, 'air')
        self.assertEqual(self.task.events, [])
        self.assertFalse(self.hy.j_skip)
        self.task.jump_at = -99
        self.assertEqual(self.hy.air_read(), 'G')
        for _ in range(self.hy.EAIR_CONFIRM):
            self.hy.iai_update(True, self.clock.now)
        self.hy.play(((0, 'J', 0.03),), self.clock.now, 'ground')
        self.assertEqual([(edge, key) for _, edge, key, _, _ in self.task.events],
                         [('down', 'space'), ('up', 'space')])

    def test_recent_execution_uses_full_width_and_skips_extra_read_at_due(self):
        with patch.object(self.task, 'find_one', return_value=True) as find:
            self.assertTrue(self.hy.break_prompt())
            self.assertEqual(find.call_args.kwargs['box'], (0.0, 0.08, 1.0, 0.92))
            with patch.object(self.task, 'is_pick_f', return_value=True):
                self.assertFalse(self.hy.break_prompt())
        self.hy.brk_seen_at = self.clock.now - 0.2
        with patch.object(self.hy, 'poll') as poll:
            self.assertEqual(self.hy.brk(self.clock.now, 'op', 'seen'), 0.0)
            poll.assert_not_called()
        self.assertEqual([(edge, key) for _, edge, key, _, _ in self.task.events],
                         [('down', 'f'), ('up', 'f')])

    def test_sendinput_is_resolved_per_edge_and_combat_end_releases_all(self):
        self.hy.cur = self.su
        self.hy.press('LMB', False)
        self.hy.sw_press('Hiyuki')
        self.hy.need_field()
        self.assertEqual(self.task.keys_held, {'left'})
        self.assertEqual(self.task.current.name, 'Hiyuki')
        self.hy.press('E', False)
        self.hy.press('R', False)
        self.hy.use_si = False
        send_input = Mock(side_effect=self.task.send_input)
        self.task.user32.SendInput = send_input
        self.hy.on_combat_end(self.task.chars)
        self.assertEqual(send_input.call_count, 3)
        self.assertFalse(self.task.keys_held)
        self.assertFalse(self.hy.held)
        self.assertEqual([event[1:] for event in self.task.events[-3:]],
                         [('up', key, self.hy.index, 'sendinput') for key in ('left', 'e', 'r')])

    def test_telemetry_failure_after_cleanup_leaves_previous_file_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'summary.json'
            telemetry.atomic_json(path, {'old': True})
            self.task._fls_summary_path = path
            self.task.scene = 'interrupt'
            replace = Mock(side_effect=OSError('replace blocked'))
            with patch.object(telemetry.os, 'replace', replace), self.assertRaises(KeyboardInterrupt):
                self.su.do_perform()
            replace.assert_called_once()
            self.assertEqual(json.loads(path.read_text(encoding='utf8')), {'old': True})
            self.assertEqual(list(Path(tmp).iterdir()), [path])
            self.assertFalse(self.hy.held)

    def test_profile_defaults_to_sig_tune_and_accepts_explicit_baseline(self):
        del self.task._fls_profile
        with patch.dict(os.environ):
            os.environ.pop('OKWW_FLS_PROFILE', None)
            self.hy.select_profile()
            self.assertEqual(self.hy.profile, 'sig_tune')

            os.environ['OKWW_FLS_PROFILE'] = 'unknown'
            self.hy.select_profile()
            self.assertEqual(self.hy.profile, 'sig_tune')

            os.environ['OKWW_FLS_PROFILE'] = 'baseline'
            self.hy.select_profile()
            self.assertEqual(self.hy.profile, 'baseline')
            self.assertFalse(self.hy.R1_ENERGY_POKE)

            os.environ['OKWW_FLS_PROFILE'] = 'sig_tune'
            self.task._fls_profile = 'baseline'
            self.hy.select_profile()
            self.assertEqual(self.hy.profile, 'baseline')

    def test_profile_and_summary_path_precedence(self):
        del self.task._fls_profile
        with patch.dict(rotation.PROFILES, {'test': {'OP_R2_HOLD': 0.1}}):
            with patch.dict(os.environ, OKWW_FLS_PROFILE='test', OKWW_FLS_SUMMARY_PATH='env.json'):
                self.hy.select_profile()
                self.assertEqual(self.hy.OP_R2_HOLD, 0.1)
                self.task._custom_team_profile = 'baseline'
                self.hy.select_profile()
                self.assertEqual(self.hy.OP_R2_HOLD, 0.06)
                self.task._fls_profile = 'test'
                self.hy.select_profile()
                self.assertEqual(self.hy.profile, 'test')
                for attr, path in ((None, 'env.json'), ('_custom_team_summary_path', 'generic.json'),
                                   ('_fls_summary_path', 'fls.json')):
                    if attr:
                        setattr(self.task, attr, path)
                    self.hy.begin_summary('opener')
                    self.assertEqual(self.hy.summary.path, path)

    def test_suisui_reset_uses_ice_when_ring_is_unknown(self):
        for before, expected in ((-1, Elements.ICE), (Elements.FIRE, Elements.FIRE)):
            with self.subTest(before=before):
                self.su.ring_index = before
                self.su.reset_state()
                self.assertEqual(self.su.ring_index, expected)

    def test_sig_tune_tops_up_in_opener_and_loop_before_hiyuki_r1(self):
        self.task._fls_profile = 'sig_tune'
        windows = {}
        head_due = {}
        active_since = None
        wait_pre_r1 = self.hy.wait_suisui_pre_r1_con
        play_segment = self.hy.play_segment

        def trace_pre_r1(su, tag):
            nonlocal active_since
            active_since = self.clock.now
            self.assertAlmostEqual(active_since, head_due[tag])
            self.assertIs(self.task.current, su)
            self.assertIn('LMB', self.hy.held)
            su.current_con = 1
            shift = self.hy.shift
            extra = wait_pre_r1(su, tag)
            self.assertIn('LMB', self.hy.held)
            self.assertAlmostEqual(self.hy.shift, shift + extra)
            windows[tag] = (active_since, active_since + extra)
            active_since = None

        def trace_segment(rows, anchor, tag):
            play_segment(rows, anchor, tag)
            if tag in ('op前', 'L1前'):
                pre = self.hy.OP_PRE if tag == 'op前' else self.hy.LP_PRE
                head_due[tag[:-1]] = anchor + pre[-2][0] + self.hy.shift

        def read_con():
            if active_since is None:
                return 1.0
            taps = sum(t >= active_since and edge == 'down' and key in ('e', 'left') and slot == self.su.index
                       for t, edge, key, slot, _ in self.task.events)
            return (0.62, 0.67, 0.78)[taps]

        with patch.object(self.hy, 'wait_suisui_pre_r1_con', side_effect=trace_pre_r1), \
             patch.object(self.hy, 'play_segment', side_effect=trace_segment), \
             patch.object(self.hy, 'record_gate', wraps=self.hy.record_gate) as gate, \
             patch.object(self.task, 'is_con_full', create=True, return_value=False), \
             patch.object(self.task, 'get_current_con', create=True, side_effect=read_con), \
             patch.object(self.hy, '_suisui_e1_lit', return_value=True):
            self.assertTrue(self.hy.drive(self.su))
            self.assertTrue(self.hy.drive(self.hy))

        self.assertEqual(list(windows), ['op', 'L1'])
        for tag, pre, r1_at in (('op', self.hy.OP_PRE, self.hy.OP_R1_AT),
                                ('L1', self.hy.LP_PRE, self.hy.LP_R1_AT)):
            with self.subTest(tag=tag):
                start, end = windows[tag]
                events = [event for event in self.task.events if event[0] >= start]
                switch_index = next(i for i, (_, edge, key, _, _) in enumerate(events)
                                    if edge == 'down' and key == str(self.hy.index + 1))
                switch = events[switch_index][0]
                q = next(t for t, edge, key, _, _ in events if edge == 'down' and key == 'q')
                r1 = next(t for t, edge, key, _, _ in events if edge == 'down' and key == 'r')
                self.assertEqual([(edge, key) for _, edge, key, _, _ in events[:switch_index]],
                                 [('up', 'left'), ('down', 'e'), ('up', 'e'), ('down', 'left'),
                                  ('up', 'left'), ('down', 'left')])
                self.assertAlmostEqual(switch, end)
                self.assertAlmostEqual(q - switch, pre[-1][0] - pre[-2][0])
                self.assertAlmostEqual(r1 - q, r1_at - pre[-1][0])
                self.assertFalse(any(switch < t <= r1 and edge == 'up' and key == 'left'
                                     for t, edge, key, _, _ in events))
        self.assertNotIn('suisui_pre_r_con', [call.args[0] for call in gate.call_args_list])
        evidence = [call.kwargs for call in gate.call_args_list if call.args == ('suisui_pre_r1_con',)]
        self.assertEqual(len(evidence), 2)
        for pre in evidence:
            self.assertGreater(pre.pop('wait_s'), 0.0)
            self.assertEqual(pre, dict(before_con=0.62, after_con=0.78, hit=True, taps=2, e1_used=True))

    def test_sig_tune_pre_r1_waits_past_072_even_with_forte3(self):
        self.task._fls_profile = 'sig_tune'
        self.hy.select_profile()

        self.assertEqual(self.hy.SU_PRE_R1_CON_TARGET, 0.78)
        self.assertEqual(self.hy.SU_PRE_R1_CON_CAP, 3.6)
        with patch.object(self.hy, '_suisui_e1_lit', return_value=False), \
             patch.object(self.hy, '_suisui_forte3_lit', return_value=True), \
             patch.object(self.task, 'is_con_full', create=True, return_value=False), \
             patch.object(self.task, 'get_current_con', create=True, side_effect=[0.62, 0.72, 0.78]), \
             patch.object(self.hy, 'record_gate') as gate:
            self.hy.wait_suisui_pre_r1_con(self.su, 'L1')
        self.assertEqual([(edge, key) for _, edge, key, _, _ in self.task.events],
                         [('down', 'left'), ('up', 'left')])
        gate.assert_called_once_with('suisui_pre_r1_con', before_con=0.62, after_con=0.78,
                                     hit=True, wait_s=self.clock.now - 100.0, taps=1, e1_used=False)

    def test_sig_tune_post_r_con_rejects_single_full_frames_and_reanchors_lucilla(self):
        self.task._fls_profile = 'sig_tune'
        hud_returns = {}
        lu_anchors = {}
        wait_hud_back = self.hy.wait_hud_back
        play_segment = self.hy.play_segment

        def trace_hud(tag, *args, **kwargs):
            anchor = wait_hud_back(tag, *args, **kwargs)
            hud_returns[tag] = anchor
            return anchor

        def trace_segment(rows, anchor, tag):
            if tag.endswith('洛'):
                lu_anchors[tag] = anchor
            return play_segment(rows, anchor, tag)

        samples = []

        def read_con():
            self.assertEqual(self.su.current_con, 0)
            self.su.current_con = 1
            start = hud_returns.get('op穗R演出')
            if start is None:
                return 0.76
            taps = [event for event in self.task.events
                    if event[0] >= start and event[1] == 'down' and event[2] in ('e', 'left')
                    and event[3] == self.su.index]
            sample = 1.0 if len(taps) >= 2 or len(samples) in (0, 2) else 0.94
            samples.append((self.clock.now, self.task.frames, sample))
            return sample

        with patch.object(self.hy, 'wait_hud_back', side_effect=trace_hud), \
             patch.object(self.hy, 'play_segment', side_effect=trace_segment), \
             patch.object(self.hy, 'record_gate', wraps=self.hy.record_gate) as gate, \
             patch.object(self.task, 'is_con_full', create=True, return_value=False), \
             patch.object(self.su, 'resonance_available', return_value=True) as resonance, \
             patch.object(self.task, 'get_current_con', create=True, side_effect=read_con):
            self.assertTrue(self.hy.drive(self.su))

        start = hud_returns['op穗R演出']
        anchor = lu_anchors['op洛']
        self.assertGreater(anchor, start)
        taps = [(t, key) for t, edge, key, slot, _ in self.task.events
                if start <= t < anchor and edge == 'down' and slot == self.su.index]
        self.assertEqual([key for _, key in taps], ['left', 'left'])
        self.assertGreaterEqual(samples[0][0] - start, self.hy.SU_CON_SETTLE - 1e-9)
        self.assertGreaterEqual(taps[0][0], samples[1][0])
        self.assertEqual([con for _, _, con in samples[:4]], [1.0, 0.94, 1.0, 0.94])
        self.assertEqual([con for _, _, con in samples[-2:]], [1.0, 1.0])
        self.assertEqual(len({frame for _, frame, _ in samples}), len(samples))
        self.assertEqual(anchor, samples[-1][0])
        resonance.assert_not_called()
        self.assertGreaterEqual(taps[1][0] - taps[0][0], self.hy.SU_CON_TAP_GAP - 1e-9)
        evidence, = [call.kwargs for call in gate.call_args_list if call.args == ('suisui_con_gate',)]
        self.assertEqual(evidence, dict(before_con=1.0, after_con=1.0, full=True,
                                        wait_s=anchor - samples[0][0], taps=2))
        self.assertIn('穗协奏', self.hy.macro_timeline())

    def test_sig_tune_suisui_con_initially_full_only_settles_and_confirms(self):
        self.task._fls_profile = 'sig_tune'
        self.hy.select_profile()
        start = self.clock.now
        with patch.object(self.su, 'is_con_full', return_value=True), \
             patch.object(self.task, 'get_current_con', create=True, return_value=1.0), \
             patch.object(self.hy, 'poll', wraps=self.hy.poll) as poll, patch.object(self.hy, 'tap_now') as tap, \
             patch.object(self.hy, 'record_gate') as gate:
            end = self.hy.wait_suisui_con(self.su, 'L1')
        self.assertAlmostEqual(end - start, self.hy.SU_CON_SETTLE + 2 * 0.017)
        self.assertEqual(poll.call_count, 2)
        tap.assert_not_called()
        gate.assert_called_once_with('suisui_con_gate', before_con=1.0, after_con=1.0,
                                     full=True, wait_s=0.0, taps=0)

    def test_sig_tune_suisui_con_times_out_when_reads_fail(self):
        self.task._fls_profile = 'sig_tune'
        self.hy.select_profile()
        start = self.clock.now
        self.su.current_con = 1
        with patch.object(self.task, 'is_con_full', create=True, side_effect=ValueError) as full_read, \
             patch.object(self.task, 'get_current_con', create=True, side_effect=ValueError), \
             patch.object(self.hy, 'record_gate') as gate:
            end = self.hy.wait_suisui_con(self.su, 'L1')
        budget_start = start + self.hy.SU_CON_SETTLE + 0.017
        self.assertLessEqual(end, budget_start + self.hy.SU_CON_CAP)
        self.assertGreaterEqual(end - budget_start, self.hy.SU_CON_CAP - self.hy.KEY_TAP)
        taps = sum(edge == 'down' and key == 'left' for _, edge, key, _, _ in self.task.events)
        self.assertGreater(taps, 1)
        self.assertGreater(full_read.call_count, taps)
        gate.assert_called_once_with('suisui_con_gate', before_con=None, after_con=None,
                                     full=False, wait_s=end - budget_start, taps=taps)

    def test_sig_tune_disengage_repulses_only_before_animation(self):
        self.task._fls_profile = 'sig_tune'
        self.hy.select_profile()
        self.task.slot = self.lu.index
        for delay, expected in ((2.14, ()), (2.60, ()), (4.0, (2.60,)), (None, (2.60, 4.20))):
            with self.subTest(animation_delay=delay):
                self.hy.press('LMB', False)
                self.task.events.clear()
                # Start waiting after the scheduled switch, as run_round does.
                start = self.clock.now - 0.15
                self.task.animation = (0.0, 0.0)
                if delay is not None:
                    self.task.play_animation(1.4, start + delay - self.clock.now)
                with patch.object(self.hy, 'record_gate') as gate:
                    gone = self.hy.wait_disengage_with_repulse('L1', start)
                if delay is None:
                    self.assertIsNone(gone)
                    self.assertGreaterEqual(self.clock.now, start + self.hy.DSL_GONE_CAP)
                else:
                    self.assertAlmostEqual(gone, start + delay, delta=0.05)
                self.assertEqual(len(self.task.events), 2 * len(expected))
                self.assertEqual(gate.call_count, len(expected))
                for i, at_s in enumerate(expected):
                    up, down = self.task.events[2 * i:2 * i + 2]
                    self.assertEqual((up[1:3], down[1:3]), (('up', 'left'), ('down', 'left')))
                    self.assertGreaterEqual(up[0], start + at_s)
                    self.assertAlmostEqual(up[0], start + at_s, delta=0.05)
                    self.assertAlmostEqual(down[0] - up[0], 0.04)
                    gate.assert_any_call('dsl_repulse', at_s=at_s, count=i + 1)
                    self.assertIn(f'L1断续按#{i + 1}', self.hy.macro_timeline())
                self.hy.release_all()

    def test_sig_tune_r1_pokes_between_retries_until_ready(self):
        self.task._fls_profile = 'sig_tune'
        self.hy.select_profile()
        self.task.slot = self.hy.index
        self.task.scene = 'r1_fail'
        self.hy.cur = self.hy
        self.hy.press('LMB', False)
        start = self.clock.now
        tap_now = self.hy.tap_now
        attacks = []

        def tap(key, hold):
            if key in ('E', 'LMB'):
                attacks.append(key)
            if key == 'R' and len(attacks) == 2 and self.task.lib_count['Hiyuki'] == 5:
                self.task.play_animation(4.0)
            tap_now(key, hold)

        with patch.object(self.hy, 'tap_now', side_effect=tap), \
             patch.object(self.hy, 'liberation_available', side_effect=lambda: len(attacks) == 2), \
             patch.object(self.hy, 'resonance_available', return_value=True) as resonance, \
             patch.object(self.hy, 'record_gate') as gate:
            gone = self.hy.fire_lib(self.hy, 'L2R1', self.hy.R1_CAP, self.hy.R1_EVERY)

        self.assertIsNotNone(gone)
        self.assertEqual([(edge, key) for _, edge, key, _, _ in self.task.events],
                         [('down', 'left'), ('down', 'r'), ('up', 'r'), ('down', 'r'), ('up', 'r'),
                          ('down', 'r'), ('up', 'r'), ('up', 'left'), ('down', 'e'), ('up', 'e'),
                          ('down', 'r'), ('up', 'r'), ('down', 'left'), ('up', 'left'),
                          ('down', 'r'), ('up', 'r'), ('down', 'r'), ('up', 'r')])
        presses = [t for t, edge, key, _, _ in self.task.events if (edge, key) == ('down', 'r')]
        for first, second in zip(presses, presses[1:]):
            self.assertAlmostEqual(second - first, self.hy.R1_EVERY, delta=0.020)
        resonance.assert_called_once_with()
        gate.assert_called_once_with('r1_energy_poke', pokes=2, elapsed_s=round(gone - start, 3))
        self.assertIn('L2R1补能x2', self.hy.macro_timeline())

    def test_baseline_r1_retries_with_lmb_held_and_no_energy_pokes(self):
        self.hy.select_profile()
        self.task.slot = self.hy.index
        self.task.scene = 'r1_fail'
        self.hy.cur = self.hy
        self.hy.press('LMB', False)
        with patch.object(self.hy, 'liberation_available', return_value=False) as liberation, \
             patch.object(self.hy, 'resonance_available', return_value=True) as resonance, \
             patch.object(self.hy, 'record_gate') as gate:
            self.assertIsNone(self.hy.fire_lib(self.hy, 'L2R1', self.hy.R1_CAP, self.hy.R1_EVERY))
        self.assertGreater(self.task.lib_count['Hiyuki'], 3)
        self.assertIn('LMB', self.hy.held)
        self.assertEqual([edge for _, edge, key, _, _ in self.task.events if key == 'left'], ['down'])
        self.assertFalse(any(key == 'e' for _, _, key, _, _ in self.task.events))
        liberation.assert_called_once_with()  # 超时诊断
        resonance.assert_not_called()
        gate.assert_not_called()

    def test_sig_tune_lucilla_r_failure_records_diagnostics(self):
        self.task._fls_profile = 'sig_tune'
        fire_lib = self.hy.fire_lib

        def fail_lucilla(char, *args):
            return None if char is self.lu else fire_lib(char, *args)

        with patch.object(self.hy, 'fire_lib', side_effect=fail_lucilla) as fire, \
             patch.object(self.hy, 'record_gate', wraps=self.hy.record_gate) as gate, \
             patch.object(self.task, 'get_current_con', create=True, return_value=0.67), \
             patch.object(self.task, 'get_cd', create=True, return_value=9.5) as cd, \
             patch.object(self.su, 'is_con_full', return_value=True):
            self.assertTrue(self.hy.drive(self.su))
        self.assertEqual(fire.call_args_list[0].args[2], 4.00)
        cd.assert_called_once_with('resonance')
        evidence, = [call.kwargs for call in gate.call_args_list if call.args == ('lucilla_r_diag',)]
        self.assertEqual(evidence, dict(con=0.67, e_cd=9.5))
        self.hy.logger.warning.assert_any_call('op洛R: con=0.67, e_cd=9.5')

    def test_sig_tune_second_switch_timeout_yields_to_native_after_cleanup(self):
        self.task.scene = 'switch_fail'
        self.task._fls_profile = 'sig_tune'
        self.hy.opener_armed = False

        def native():
            self.assertFalse(self.hy.held)
            self.assertFalse(self.task.keys_held)
            self.assertFalse(self.task.skip_combat_check)
            self.assertFalse(self.task._ww_macro_busy)
            return 'native'

        with patch.object(NativeSuisui, 'do_perform', side_effect=native) as fallback:
            self.assertIsNone(self.su.do_perform())
            self.assertEqual(self.hy.consecutive_sw_fails, 1)
            fallback.assert_not_called()
            self.assertEqual(self.su.do_perform(), 'native')
            self.assertEqual(self.hy.consecutive_sw_fails, 2)
            fallback.assert_called_once()
        self.hy.logger.warning.assert_any_call(
            'hls: consecutive switch failures (teammate likely down), yielding to native fallback')
        self.task.scene = 'normal'
        self.hy.sw_out_at.clear()
        self.hy.cur = self.su
        self.hy.sw_press('Hiyuki')
        self.hy.need_field()
        self.assertEqual(self.hy.consecutive_sw_fails, 0)
        self.hy.consecutive_sw_fails = 1
        self.hy.reset_state()
        self.assertEqual(self.hy.consecutive_sw_fails, 0)
        self.task._fls_profile = 'baseline'
        self.hy.select_profile()
        self.assertEqual(self.hy.R1_CAP, 2.50)
        self.assertFalse(self.hy.R1_ENERGY_POKE)
        self.assertFalse(self.hy.SU_CON_GATE)
        self.assertFalse(self.hy.LU_FAIL_DIAG)
        self.assertEqual(self.hy.DEAD_FALLBACK_MAX, 0)


class TestFlsBenchmark(unittest.TestCase):
    def test_request_defaults_and_profile_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'request.json'
            with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(path)):
                self.assertEqual(bench.load_request()['profile'], 'yanlan_tune')
                for team, variant, profile in ((('洛瑟菈', '穗穗', '绯雪'), 'fls-4r22ju', 'sig_tune'),
                                               (bench.DEFAULT_TEAM, 'yqs-2yu1cang', 'yanlan_tune'),
                                               (('Hiyuki', 'Chisa', 'Suisui'), None, 'baseline')):
                    request = {'expected_team': team}
                    path.write_text(json.dumps(request), encoding='utf8')
                    self.assertEqual((bench.load_request().get('expected_variant'), bench.load_request()['profile']),
                                     (variant, profile))
                    path.write_text(json.dumps(dict(request, profile='bogus')), encoding='utf8')
                    with self.assertRaises(ValueError):
                        bench.load_request()
                path.write_text(json.dumps({'expected_team': bench.FLS_TEAM, 'profile': 'yanlan_tune'}), encoding='utf8')
                with self.assertRaises(ValueError):
                    bench.load_request()
                for profile in ('sig_tune', 'baseline'):
                    path.write_text(json.dumps({'expected_team': bench.FLS_TEAM, 'profile': profile}), encoding='utf8')
                    self.assertEqual(bench.load_request()['profile'], profile)

    def test_release_both_hooks_even_if_one_fails(self):
        first = SimpleNamespace(release_all=Mock(side_effect=ValueError('release_all failed')), release_attack=Mock())
        second = SimpleNamespace(release_all=Mock())
        task = SimpleNamespace(chars=[first, None, second], mouse_up=Mock(), send_key_up=Mock())
        self.assertEqual(bench.Task._release(task), ['release_all failed'])
        first.release_all.assert_called_once()
        first.release_attack.assert_called_once()
        second.release_all.assert_called_once()

    def test_run_sets_fls_and_common_summary_contract(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bench, 'reload_live_tasks'):
            task = Mock(spec=bench.Task)
            task.executor = SimpleNamespace(get_all_tasks=lambda: [])
            task.artifact_directory = tmp
            task.req = dict(expected_team=bench.FLS_TEAM, timeout_s=260, profile='baseline')
            task._prep.return_value = True
            task._verify_party.return_value = {'folder_name': 'offline'}
            task.in_combat.return_value = False
            task._release.return_value = []
            task._settlement.return_value = {'score': 8031}
            bench.Task.run(task)
            self.assertEqual(task._fls_summary_path, Path(tmp) / 'fls_4r22ju_summary.json')
            self.assertEqual(task._fls_summary_path, task._custom_team_summary_path)
            self.assertEqual(task._fls_profile, task._custom_team_profile)


if __name__ == '__main__':
    unittest.main()
