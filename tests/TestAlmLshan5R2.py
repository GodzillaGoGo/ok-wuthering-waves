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

from src.char.Aemeath import Aemeath as NativeAemeath
from src.char.BaseChar import CharType, SwitchPriority
from src.char.Linnai import Linnai as NativeLinnai
from src.char.Mornye import Mornye as NativeMornye
from src.teams import loader
from src.teams.alm_lshan_5r2 import lshan_macro, profiles, telemetry
from src.teams.alm_lshan_5r2.Aemeath import Aemeath
from src.teams.alm_lshan_5r2.Linnai import Linnai
from src.teams.alm_lshan_5r2.Mornye import Mornye
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'src/teams/alm_lshan_5r2'
PLANS = REPO.parent / 'plans'
REFERENCE = PLANS / 'refs/github_alm/lshan_v200'
CUSTOM = (Aemeath, Linnai, Mornye)
NATIVE = (NativeAemeath, NativeLinnai, NativeMornye)
ROLES = tuple(cls.__name__ for cls in CUSTOM)


class TestAlmLshan5R2(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.summary = self.tmp / telemetry.SUMMARY_NAME
        self.enterContext(patch.dict(os.environ, OKWW_ALM_LSHAN_PROFILE='', OKWW_ALM_LSHAN_SUMMARY_PATH=''))
        self.enterContext(patch.object(lshan_macro, 'start_enable_watch'))
        self.clock = self.enterContext(patch.object(lshan_macro, 'time'))
        self.clock.time.return_value = 100.0

    def party(self, order=CUSTOM):
        task = SimpleNamespace(
            chars=[], use_liberation=True, skip_combat_check=False, artifact_directory=self.tmp,
            executor=SimpleNamespace(interaction=Mock(spec=PostMessageInteraction)),
            in_team=Mock(return_value=(True, 0, 3)), next_frame=Mock(),
            send_key=Mock(), mouse_down=Mock(), mouse_up=Mock(), screenshot=Mock(),
            has_target=Mock(return_value=True), check_health_bar=Mock(return_value=True),
        )
        names = {Aemeath: 'char_aemeath', Linnai: 'char_linnai2', Mornye: 'char_moning_new'}
        task.chars = [
            cls(task, idx, char_name=names[cls],
                char_type=CharType.HEALER if cls is Mornye else CharType.MAIN_DPS)
            for idx, cls in enumerate(order)
        ]
        return task, *(next(char for char in task.chars if type(char) is cls) for cls in CUSTOM)

    def read_summary(self):
        return json.loads(self.summary.read_text(encoding='utf-8'))

    def test_package_has_no_cross_team_or_system_input_imports(self):
        for path in SOURCE.rglob('*'):
            if not path.is_file() or path.suffix not in {'.py', '.json'}:
                continue
            with self.subTest(path=path.name):
                source = path.read_text(encoding='utf-8')
                self.assertNotRegex(source, r'SendInput|win32api|ctypes|GetAsyncKeyState')
                if path.suffix != '.py':
                    continue
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.ImportFrom):
                        self.assertNotRegex(node.module or '', r'^src\.teams(?:\.|$)')
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotRegex(alias.name, r'^src\.teams(?:\.|$)')

    def test_constants_and_untouched_primitives_match_reference(self):
        def parsed_class(folder, filename):
            module = ast.parse((folder / filename).read_text(encoding='utf-8-sig'))
            return next(node for node in module.body if isinstance(node, ast.ClassDef))

        def constants(cls):
            return {target.id: ast.dump(node.value)
                    for node in cls.body if isinstance(node, ast.Assign)
                    for target in node.targets if isinstance(target, ast.Name) and target.id.isupper()}

        def methods(cls):
            return {node.name: ast.dump(node) for node in cls.body if isinstance(node, ast.FunctionDef)}

        self.assertEqual(
            (Mornye.OPENER_VERSION, Mornye.LOOP_VERSION, Mornye.L2_CHAIN,
             Mornye.V3_DIRECT_BURST, Mornye.OPENER_ENTRY_SHOT),
            (6, 2, True, True, False),
        )
        self.assertEqual(lshan_macro.ENABLE_POLL_INTERVAL, 0.2)
        self.assertEqual(lshan_macro.LINNAI_NAMES, {'char_linnai', 'char_linnai2'})
        self.assertEqual(lshan_macro.AEMEATH_NAMES, {'char_aemeath'})
        for ref_name, source_name, changed_methods in (
                ('Mornye.py', 'lshan_macro.py', {'perform_opener', 'perform_loop', 'perform_loop_v2',
                                                'get_switch_priority'}),
                ('Aemeath.py', 'Aemeath.py', {'perform_loop_burst', 'v6_f_after_cannon', 'f_break_persist',
                                             'do_perform', 'lib', 'perform_everything', 'record_enhance_e',
                                             'handle_heavy', 'get_switch_priority', 'on_combat_end',
                                             'spam_e_then_f', 'spam_e_f_through_lib'}),
                ('Linnai.py', 'Linnai.py', {'perform_under_intro', 'get_switch_priority'})):
            reference = parsed_class(REFERENCE, ref_name)
            port = parsed_class(SOURCE, source_name)
            self.assertEqual(constants(port), constants(reference))
            current_methods = methods(port)
            for name, method in methods(reference).items():
                if name not in changed_methods:
                    with self.subTest(file=source_name, method=name):
                        self.assertEqual(current_methods[name], method)

    def test_all_slot_orders_and_both_portraits(self):
        for order, alternate in itertools.product(itertools.permutations(CUSTOM), (False, True)):
            with self.subTest(order=[cls.__name__ for cls in order], alternate=alternate):
                task, aem, lin, mor = self.party(order)
                if not alternate:
                    lin.char_name, mor.char_name = 'char_linnai', 'char_moning'
                for char in task.chars:
                    self.assertTrue(char.is_in_25s_cycle)
                self.assertFalse(mor.is_healer)
                self.assertEqual(mor.get_switch_priority(), SwitchPriority.MUST)
                self.assertEqual(lin.get_switch_priority(mor, has_intro=True), SwitchPriority.MUST)
                self.assertEqual(aem.get_switch_priority(lin), SwitchPriority.MUST)
                self.assertIs(aem.burst_macro(), mor)
                self.assertIsNone(lin.opener_macro())
                mor.handoff = Mock()
                mor.macro_wait = Mock()
                for target in task.chars:
                    task.send_key.reset_mock()
                    task.in_team.return_value = (True, target.index, 3)
                    self.assertTrue(mor.quick_switch(target))
                    task.send_key.assert_called_once_with(target.index + 1, down_time=mor.SWITCH_KEY_DOWN_TIME)
                task.send_key.reset_mock()
                task.in_team.return_value = (True, mor.index, 3)
                self.assertTrue(lin.yield_to_mornye_opener())
                task.send_key.assert_called_once_with(mor.index + 1, down_time=mor.SWITCH_KEY_DOWN_TIME)

    def test_other_parties_delegate_to_native_behavior(self):
        task, *chars = self.party()
        for char, native in zip(chars, NATIVE):
            with self.subTest(role=char.name):
                task.chars = [char, None, SimpleNamespace(name='Other')]
                self.assertIsInstance(char, native)
                self.assertFalse(char.is_in_25s_cycle)
                with patch.object(native, 'do_perform') as perform, \
                        patch.object(native, 'get_switch_priority') as priority:
                    self.assertIs(char.do_perform(), perform.return_value)
                    self.assertIs(char.get_switch_priority(char, True, True), priority.return_value)
                    perform.assert_called_once_with()
                    priority.assert_called_once_with(char, True, True)
        self.assertTrue(chars[-1].is_healer)
        for name in ('lib', 'perform_everything', 'handle_heavy', 'record_enhance_e'):
            with self.subTest(virtual_call=name), patch.object(NativeAemeath, name) as native_method:
                self.assertIs(getattr(chars[0], name)(), native_method.return_value)
        with patch.object(NativeLinnai, 'perform_under_intro') as native_intro:
            self.assertIs(chars[1].perform_under_intro(), native_intro.return_value)
        task.chars = [chars[0], SimpleNamespace(name='Denia'), SimpleNamespace(name='Chisa')]
        with patch.object(chars[0], 'do_denia_perform') as denia:
            self.assertIs(chars[0].do_perform(), denia.return_value)

    def test_backend_guard_and_missing_teammates(self):
        task, _, _, mor = self.party()
        task.executor.interaction = object()
        for perform in (mor.perform_opener, mor.perform_loop):
            with self.assertRaisesRegex(RuntimeError, '^ALM Lshan 5R2 requires the PostMessage interaction backend$'):
                perform()
        task.executor.interaction = Mock(spec=PostMessageInteraction)
        task.chars = [mor]
        self.assertFalse(mor.perform_opener())
        self.assertFalse(mor.perform_loop())
        self.assertFalse(self.summary.exists())
        task.send_key.assert_not_called()

    def stub_loop_primitives(self, mor):
        steps = Mock()
        for name in (
                'macro_spam', 'wait_con_for_intro', 'quick_switch', 'l2_linnai_intro_e', 'l2_mornye_a12',
                'resend_until_fired', 'l2_linnai_charge', 'l2_linnai_jumps', 'macro_wait', 'l2_mornye_rise',
                'l2_mornye_air', 'l2_aem_a34', 'l2_linnai_r', 'v6_wait_con'):
            setattr(mor, name, getattr(steps, name))
        mor.get_resonance_key = Mock(return_value='e')
        mor.time_elapsed_accounting_for_freeze = Mock(return_value=0.0)
        steps.l2_linnai_intro_e.return_value = True
        return steps

    def test_opener_flows_into_loop_and_persists_completed_and_interrupted_cycles(self):
        task, aem, lin, mor = self.party()
        steps = self.stub_loop_primitives(mor)
        steps.attach_mock(task.mouse_down, 'mouse_down')
        mor.opener_seg1_v6 = steps.seg1
        mor.opener_seg2_v6 = steps.seg2
        aem.v6_fire_r1 = steps.fire_r1
        aem.v6_hold_r1_cannon = steps.hold_cannon
        aem.v6_f_after_cannon = steps.f_after_cannon
        aem.v6_cast_e1 = steps.cast_e1
        aem.burst_tail = steps.opener_burst_tail
        aem.time_elapsed_accounting_for_freeze = Mock(return_value=0.0)
        steps.hold_cannon.return_value = True
        aem.perform_loop_burst = steps.loop_burst
        actual_chain = mor.l2_loop_chain

        def chain(aemeath, linnai):
            self.assertTrue(task.skip_combat_check)
            self.assertEqual([row['kind'] for row in self.read_summary()['cycles']], ['opener'])
            return actual_chain(aemeath, linnai)

        mor.l2_loop_chain = Mock(side_effect=chain)

        def opener_burst_tail(macro, skip_e1):
            self.assertTrue(aem.opener_burst_now)
            self.assertTrue(skip_e1)
            macro.macro_mark('R2_fired(x1)')
            return True

        def loop_burst():
            self.assertIs(mor.cur, aem)
            self.assertFalse(aem.opener_burst_now)
            if steps.loop_burst.call_count == 1:
                mor.macro_mark('R2_fired(x2)')
                return True
            self.assertEqual(self.read_summary()['loop_count'], 1)
            mor.macro_mark('>AemFAIL')
            raise RuntimeError('battle ended')

        steps.opener_burst_tail.side_effect = opener_burst_tail
        steps.l2_linnai_r.side_effect = lambda _: mor.macro_mark('linR_SKIP(R x0,A x1,1.0)')
        steps.loop_burst.side_effect = loop_burst
        with self.assertRaisesRegex(RuntimeError, 'battle ended'):
            mor.perform_opener(mor)

        expected_loop = [
            call.macro_spam(mor.L2_MECHA_A_WINDOW, mor.M_OPEN_A_INTERVAL, tag='mechA'),
            call.wait_con_for_intro(aem, 'linnai', soft_min=mor.L2_AEM_CON_SOFT_MIN),
            call.quick_switch(lin, read_con=True), call.l2_linnai_intro_e(lin),
            call.quick_switch(mor, click=True), call.l2_mornye_a12(), call.quick_switch(aem),
            call.resend_until_fired(aem, 'resonance', 'e', mor.L2_AEM_E_TIME_OUT,
                                   interval=mor.L2_KEY_INTERVAL, tag='aemE'),
            call.mouse_down(), call.quick_switch(lin), call.l2_linnai_charge(lin), call.l2_linnai_jumps(),
            call.quick_switch(aem, click=True), call.macro_wait(mor.L2_AEM_PLUNGE_TO_MOR),
            call.quick_switch(mor, click=True), call.l2_mornye_rise(), call.l2_mornye_air(),
            call.quick_switch(aem, read_con=True), call.l2_aem_a34(aem), call.quick_switch(lin, click=True),
            call.l2_linnai_r(lin), call.v6_wait_con(lin, poke_after=0.0, tag='linCon', hud_wait=True),
            call.quick_switch(aem, read_con=True), call.loop_burst(),
        ]
        expected_opener = [
            call.seg1(aem, lin), call.seg2(aem, lin), call.fire_r1(mor), call.macro_wait(aem.M_R1_TO_HEAVY),
            call.hold_cannon(mor), call.f_after_cannon(mor), call.cast_e1(mor), call.opener_burst_tail(mor, skip_e1=True),
        ]
        self.assertEqual(steps.mock_calls, expected_opener + expected_loop * 2)
        self.assertTrue(mor.l2_linnai_e)
        self.assertFalse(task.skip_combat_check)
        self.assertFalse(mor.holding_attack)
        task.mouse_up.assert_called_once_with()
        task.screenshot.assert_not_called()
        summary = self.read_summary()
        self.assertEqual(summary['slots'], dict(Aemeath=1, Linnai=2, Mornye=3))
        self.assertEqual(summary['input_backend'], 'postmessage')
        self.assertEqual(summary['profile'], 'baseline')
        self.assertEqual(summary['source_sha256'], telemetry.source_fingerprint())
        self.assertRegex(summary['source_sha256'], r'^[a-f0-9]{64}$')
        for key, expected in dict(opener_count=1, loop_count=2, r2_ok_count=2,
                                  lin_r_skip_count=2, switch_fail_total=1).items():
            self.assertEqual(summary[key], expected, key)
        opener, loop, interrupted = summary['cycles']
        self.assertEqual([row['idx'] for row in (opener, loop, interrupted)], [1, 2, 3])
        self.assertEqual([row['kind'] for row in (opener, loop, interrupted)], ['opener', 'loop', 'loop'])
        self.assertEqual(opener['t_s'], 0)
        self.assertGreaterEqual(interrupted['t_s'], loop['t_s'])
        self.assertGreaterEqual(interrupted['elapsed_s'], 0)
        self.assertNotIn('preCharge', opener['timeline'])
        self.assertNotIn('>AemFAIL', loop['timeline'])
        self.assertIsNone(loop['error'])
        self.assertIs(loop['r2_fired'], True)
        self.assertIs(interrupted['r2_fired'], False)
        self.assertIs(interrupted['lin_r_skipped'], True)
        self.assertIn('>AemFAIL', interrupted['timeline'])
        self.assertEqual(interrupted['error'], 'RuntimeError: battle ended')

    def test_loop_chain_stops_cleanly_when_r2_does_not_fire(self):
        task, aem, _, mor = self.party()
        self.stub_loop_primitives(mor)
        task.skip_combat_check = True
        aem.perform_loop_burst = Mock(return_value=False)
        self.assertTrue(mor.perform_loop())
        self.assertTrue(task.skip_combat_check)
        task.next_frame.assert_not_called()
        aem.perform_loop_burst.assert_called_once_with()
        self.assertEqual(self.read_summary()['r2_ok_count'], 0)

    def test_interrupted_opener_releases_attack_and_restores_state(self):
        task, aem, _, mor = self.party()
        mor.opener_seg1_v6 = Mock(return_value=True)
        mor.opener_seg2_v6 = Mock()
        mor.time_elapsed_accounting_for_freeze = Mock(return_value=0.0)

        def interrupted_burst():
            mor.holding_attack = True
            mor.macro_mark('R2_fired(x1)')
            raise RuntimeError('interrupted after R2')

        aem.perform_v6_opener_burst = Mock(side_effect=interrupted_burst)
        mor.perform_loop = Mock()
        with self.assertRaisesRegex(RuntimeError, 'interrupted after R2'):
            mor.perform_opener(mor)
        mor.perform_loop.assert_not_called()
        task.mouse_up.assert_called_once_with()
        self.assertFalse(task.skip_combat_check)
        self.assertFalse(aem.opener_burst_now)
        self.assertEqual(self.read_summary()['r2_ok_count'], 1)
        self.assertEqual(self.read_summary()['cycles'][0]['error'], 'RuntimeError: interrupted after R2')

    def test_combat_end_releases_hold_before_native_cleanup(self):
        task, *chars = self.party()
        mor = chars[-1]
        for char, native in zip(chars, NATIVE):
            with self.subTest(role=char.name):
                mor.holding_attack = True
                task.mouse_up.reset_mock()

                def native_cleanup(party):
                    self.assertIs(party, task.chars)
                    self.assertFalse(mor.holding_attack)
                    task.mouse_up.assert_called_once_with()
                    return 'cleaned'

                with patch.object(native, 'on_combat_end', side_effect=native_cleanup) as cleanup:
                    self.assertEqual(char.on_combat_end(task.chars), 'cleaned')
                    cleanup.assert_called_once_with(task.chars)

    def test_profiles_and_summary_path_precedence(self):
        task = SimpleNamespace(artifact_directory=self.tmp)
        self.assertEqual(profiles.profile_config(task), dict(f_break=True))
        self.assertEqual(telemetry.summary_path(task), self.summary)
        with patch.dict(os.environ, OKWW_ALM_LSHAN_PROFILE='baseline_nof',
                        OKWW_ALM_LSHAN_SUMMARY_PATH='env.json'):
            self.assertEqual(profiles.profile_config(task), dict(f_break=False))
            self.assertEqual(telemetry.summary_path(task), 'env.json')
            task._custom_team_profile = 'baseline'
            task._custom_team_summary_path = 'generic.json'
            self.assertEqual(profiles.select_profile(task), 'baseline')
            self.assertEqual(telemetry.summary_path(task), 'generic.json')
            task._alm_lshan_profile = 'baseline_nof'
            task._alm_lshan_summary_path = 'specific.json'
            self.assertEqual(profiles.select_profile(task), 'baseline_nof')
            self.assertEqual(telemetry.summary_path(task), 'specific.json')
            task._alm_lshan_profile = 'unknown'
            with self.assertRaisesRegex(ValueError, 'Unknown profile'):
                profiles.select_profile(task)

    def test_f_break_in_opener_and_loop_can_be_disabled(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                task, aem, _, mor = self.party()
                task._alm_lshan_profile = 'baseline' if enabled else 'baseline_nof'
                task.in_team.side_effect = [(False, 0, 0), (False, 0, 0), (True, 0, 3)]
                mor.macro_wait = Mock()
                aem.add_freeze_duration = Mock()
                aem.time_elapsed_accounting_for_freeze = Mock(return_value=0.0)
                self.assertIs(aem.v6_f_after_cannon(mor), enabled)
                self.assertEqual(task.send_key.call_args_list, [call('f'), call('f')] if enabled else [])
                with patch.object(NativeAemeath, 'f_break', return_value=True) as native_break:
                    self.assertIs(aem.f_break_persist(), enabled)
                    self.assertEqual(native_break.call_count, int(enabled))
                    native_break.reset_mock()
                    mor.macro_wait.reset_mock()
                    aem.spin_until = Mock()
                    aem.loop_wait_r_ready = Mock()
                    aem.spam_r_e_until_lib = Mock(return_value=True)
                    aem.burst_tail = Mock(return_value=True)
                    self.assertTrue(aem.perform_loop_burst())
                    self.assertEqual(native_break.call_count, int(enabled))
                    self.assertEqual(mor.macro_wait.call_args_list, [call(aem.M_AFTER_F)] if enabled else [])
                    aem.burst_tail.assert_called_once_with(mor, skip_e1=aem.LOOP_E_SPAM_WINDOW > 0)

    def test_atomic_write_failure_preserves_previous_summary(self):
        _, _, _, mor = self.party()
        with telemetry.record_cycle(mor, 'opener'):
            mor.macro_mark('R2_fired(x1)')
        original = self.summary.read_bytes()
        with patch.object(telemetry.os, 'replace', side_effect=OSError('busy')), \
                self.assertLogs(telemetry.__name__, level='WARNING'):
            with self.assertRaisesRegex(RuntimeError, 'original error'):
                with telemetry.record_cycle(mor, 'loop'):
                    raise RuntimeError('original error')
        self.assertEqual(self.summary.read_bytes(), original)
        self.assertEqual(list(self.tmp.iterdir()), [self.summary])

    def test_bench_loads_lshan_request_and_validates_variant_profiles(self):
        shipped = PLANS / 'bench_request_alm_lshan.json'
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(shipped)):
            request = bench.load_request()
        self.assertEqual(tuple(request['expected_team']), ROLES)
        self.assertEqual(request['expected_variant'], 'alm-lshan-5r2')
        self.assertEqual(request['profile'], 'baseline')
        self.assertFalse(request['require_foreground'])
        self.assertEqual(request['foreground_wait_s'], 0)
        path = self.tmp / 'request.json'
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(path)):
            path.write_text(json.dumps(dict(request, profile='baseline_nof')), encoding='utf-8')
            self.assertEqual(bench.load_request()['profile'], 'baseline_nof')
            path.write_text(json.dumps(dict(request, profile='matrix_tune')), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Unknown profile'):
                bench.load_request()

    def test_importer_loads_all_roles_from_isolated_variant(self):
        result = import_team_source(SOURCE, root=self.tmp, variant='alm-lshan-5r2')
        installed = loader.resolve_active_team_folder(ROLES, root=self.tmp)
        self.assertEqual(installed.name, 'Aemeath__Linnai__Mornye__alm-lshan-5r2')
        self.assertEqual(result['team'], list(ROLES))
        classes = loader.load_team_classes(ROLES, installed)
        self.assertEqual(set(classes), set(ROLES))
        for role, native, source in zip(ROLES, NATIVE, CUSTOM):
            with self.subTest(role=role):
                cls = classes[role]
                self.assertTrue(issubclass(cls, native))
                self.assertIsNot(cls, source)
                self.assertEqual(Path(importlib.import_module(cls.__module__).__file__).parent, installed)
        mixin = classes['Mornye'].__bases__[0]
        self.assertIsNot(mixin, lshan_macro.LshanAlmMacroMixin)
        package = mixin.__module__.rsplit('.', 1)[0]
        self.assertEqual(importlib.import_module(f'{package}.telemetry').source_fingerprint(),
                         telemetry.source_fingerprint())
