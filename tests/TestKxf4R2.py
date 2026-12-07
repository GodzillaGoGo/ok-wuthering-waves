import ast
import builtins
import importlib
import itertools
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np

from ok.device.interaction_methods.post_message import PostMessageInteraction

from src.char.BaseChar import Elements, SwitchPriority
from src.char.Cartethyia import Cartethyia as NativeCartethyia
from src.char.Ciaccona import Ciaccona as NativeCiaccona
from src.char.Rover import Rover as NativeRover
from src.teams import loader
from src.teams.kxf_4r2 import lshan_macro, profiles, telemetry
from src.teams.kxf_4r2.Cartethyia import Cartethyia
from src.teams.kxf_4r2.Ciaccona import Ciaccona
from src.teams.kxf_4r2.Rover import Rover
from tools import bench_custom_team as bench
from tools.import_team import import_team_source


REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / 'src/teams/kxf_4r2'
PLANS = REPO.parent / 'plans'
NATIVE = (NativeCartethyia, NativeCiaccona, NativeRover)
CUSTOM = (Cartethyia, Ciaccona, Rover)
ROLES = tuple(cls.__name__ for cls in CUSTOM)


class TestKxf4R2(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.summary = self.tmp / telemetry.SUMMARY_NAME
        self.enterContext(patch.dict(os.environ, OKWW_KXF_PROFILE='', OKWW_KXF_SUMMARY_PATH=''))
        self.clock = self.enterContext(patch.object(lshan_macro, 'time'))
        self.clock.time.return_value = 100.0
        self.real_watch = lshan_macro.start_enable_watch
        self.watch = self.enterContext(patch.object(lshan_macro, 'start_enable_watch'))

    def party(self, classes=CUSTOM):
        task = SimpleNamespace(
            chars=[], use_liberation=True, skip_combat_check=False,
            executor=SimpleNamespace(interaction=Mock(spec=PostMessageInteraction)),
            send_key=Mock(), next_frame=Mock(), in_team=Mock(return_value=(False, 0, 0)),
            mouse_up=Mock(), _kxf_summary_path=self.summary,
            frame=np.zeros((16, 16, 3), dtype=np.uint8),
            get_feature_by_name=Mock(return_value=SimpleNamespace(mat=np.zeros((4, 4), dtype=np.uint8))),
            get_box_by_name=Mock(return_value=SimpleNamespace(height=4)),
        )
        task.chars = [
            cls(task, index, char_name=f'char_{cls.__name__.lower()}', ring_index=Elements.WIND)
            for index, cls in enumerate(classes)
        ]
        return task, *task.chars

    def read_summary(self):
        return json.loads(self.summary.read_text(encoding='utf-8'))

    def use_virtual_wait(self, cart):
        def advance(seconds):
            self.clock.time.return_value += max(seconds, 0)

        cart.macro_wait = Mock(side_effect=advance)
        return advance

    def test_recognition_and_reset_in_all_slot_orders(self):
        for order in itertools.permutations(CUSTOM):
            with self.subTest(order=order):
                task, *members = self.party(order)
                for member in members:
                    member.check_f_on_switch = True
                    member.reset_state()
                    self.assertTrue(member.is_in_cart_cycle)
                    self.assertFalse(member.check_f_on_switch)
                    priority = SwitchPriority.MUST if isinstance(member, Cartethyia) else SwitchPriority.NO
                    self.assertEqual(member.get_switch_priority(), priority)
                self.watch.assert_called_with(task, next(c.logger for c in members if isinstance(c, Cartethyia)))

    def test_non_team_delegates_to_native(self):
        task, *members = self.party()
        for char, native in zip(members, NATIVE):
            with self.subTest(role=char.name):
                task.chars = [char, None, SimpleNamespace(name='Other')]
                self.assertFalse(char.is_in_cart_cycle)
                with patch.object(native, 'do_perform') as perform, \
                        patch.object(native, 'get_switch_priority') as priority:
                    self.assertIs(char.do_perform(), perform.return_value)
                    self.assertIs(char.get_switch_priority(char, True, True), priority.return_value)
                    perform.assert_called_once_with()
                    priority.assert_called_once_with(char, True, True)

    def test_recovery_handoffs_and_rover_native_fallback(self):
        task, cart, ciac, rover = self.party()
        task.in_team.return_value = (True, rover.index, 3)
        ciac.continues_normal_attack = Mock()
        ciac.switch_next_char = Mock()
        self.assertIs(ciac.do_perform(), ciac.switch_next_char.return_value)
        ciac.continues_normal_attack.assert_called_once_with(0.6)
        ciac.switch_next_char.assert_called_once_with()

        rover.switch_next_char = Mock()
        cart.perform_loop = Mock(return_value=False)
        self.assertIs(rover.do_perform(), rover.switch_next_char.return_value)
        rover.switch_next_char.assert_called_once_with()
        cart.perform_loop.assert_not_called()
        cart.opener_armed = False
        with patch.object(NativeRover, 'do_perform') as native:
            self.assertIs(rover.do_perform(), native.return_value)
        cart.perform_loop.assert_called_once_with(rover)

    def test_backend_guard_and_non_team_skip(self):
        task, cart, _, rover = self.party()
        task.executor.interaction = object()
        for perform, entry in ((cart.perform_opener, cart), (cart.perform_loop, rover)):
            with self.assertRaisesRegex(RuntimeError, 'KXF requires the PostMessage interaction backend'):
                perform(entry)
        task.chars = [cart]
        self.assertFalse(cart.perform_opener())
        self.assertFalse(cart.perform_loop())
        self.assertFalse(self.summary.exists())

    def test_profile_resolution_and_invalid_profile(self):
        task = SimpleNamespace()
        self.assertEqual(profiles.select_profile(task), 'matrix_tune')
        self.assertEqual(profiles.profile_config(task), profiles.PROFILES['matrix_tune'])
        with patch.dict(os.environ, OKWW_KXF_PROFILE='baseline_nof'):
            self.assertEqual(profiles.profile_config(task), {'f_break': False})
            task._custom_team_profile = 'baseline'
            self.assertEqual(profiles.select_profile(task), 'baseline')
            task._kxf_profile = 'baseline_nof'
            self.assertEqual(profiles.select_profile(task), 'baseline_nof')
            task._kxf_profile = 'unknown'
            with self.assertRaisesRegex(ValueError, 'Unknown profile'):
                profiles.select_profile(task)

    def test_matrix_profiles_preserve_baseline_and_only_differ_on_f_break(self):
        self.assertEqual(profiles.DEFAULT_PROFILE, 'matrix_tune')
        matrix = profiles.PROFILES['matrix_tune']
        self.assertEqual(profiles.PROFILES['matrix_tune_nof'], dict(matrix, f_break=False))
        self.assertTrue(matrix['f_break'])
        for key in ('fleur_ee_cd_fix', 'r_form_retry', 'wipe_abort', 'hud_trace',
                    'guard_fleur_r2_ready', 'tail_transform_require_ready'):
            self.assertTrue(matrix[key])
            self.assertFalse(profiles.PROFILES['baseline'].get(key, False))
            self.assertFalse(profiles.PROFILES['baseline_nof'].get(key, False))

    def test_rover_air_attacks_and_forte_wait_by_profile(self):
        for profile, clicks, cap in (('matrix_tune', 8, 0.48), ('matrix_tune_nof', 8, 0.48),
                                     ('baseline', 5, 2.50), ('baseline_nof', 5, 2.50)):
            for first_loop in (False, True):
                with self.subTest(profile=profile, first_loop=first_loop):
                    task, cart, ciac, rover = self.party()
                    task._kxf_profile = profile
                    cart.first_loop = first_loop
                    self.stub_loop_primitives(cart, rover)

                    cart.loop_seg1(rover, ciac)

                    self.assertEqual(cart.rover_air_a.call_count, 2)
                    self.assertEqual(cart.rover_air_a.call_args, call(8 if first_loop else clicks))
                    cart.wait_rover_forte.assert_called_once_with(rover, cap=cap, poke=False)

    def test_rover_liberation_retry_cap_only_applies_after_first_attempt_fails(self):
        for profile, cap in (('matrix_tune', 1.65), ('matrix_tune_nof', 1.65),
                             ('baseline', 1.20), ('baseline_nof', 1.20)):
            for fires_first in (True, False):
                with self.subTest(profile=profile, fires_first=fires_first):
                    task, cart, ciac, rover = self.party()
                    task._kxf_profile = profile
                    cart.first_loop = False
                    self.stub_loop_primitives(cart, rover)
                    actions = Mock()
                    cart.fire_lib = actions.fire_lib
                    cart.fire_lib.side_effect = [fires_first, True]
                    cart.wait_lib_ready = actions.wait_lib_ready

                    cart.loop_seg1(rover, ciac)

                    expected = [call.fire_lib(rover, tag='风主R')]
                    if not fires_first:
                        expected.extend([call.wait_lib_ready(rover, cap=cap, tag='风主能量'),
                                         call.fire_lib(rover, tag='风主R2')])
                    self.assertEqual(actions.mock_calls, expected)

    def test_ciac_forte_caps_for_landing_and_recovery_by_profile(self):
        for profile, cap in (('matrix_tune', 2.20), ('matrix_tune_nof', 2.20),
                             ('baseline', 1.60), ('baseline_nof', 1.60)):
            with self.subTest(profile=profile):
                task, cart, ciac, rover = self.party()
                task._kxf_profile = profile
                land_and_forte = cart.ciac_land_and_forte
                self.stub_loop_primitives(cart, rover)
                cart.ciac_land_and_forte = land_and_forte
                cart.spam_then_hold = Mock()
                cart.ciac_forte.return_value = 2
                cart.wait_ciac_forte = Mock()

                cart.loop_seg2(rover, ciac)

                self.assertEqual(cart.wait_ciac_forte.call_args_list,
                                 [call(ciac, 2, cap=cap), call(ciac, 3, cap=cap)])

    def test_matrix_fleur_r2_requires_ready_icon(self):
        for wait_ready, recheck_ready in ((True, False), (False, True), (False, False)):
            with self.subTest(wait_ready=wait_ready, recheck_ready=recheck_ready):
                task, cart, ciac, rover = self.party()
                task._kxf_profile = 'matrix_tune'
                self.stub_loop_primitives(cart, rover)
                cart._last_transform_at = 75.0
                cart.wait_lib_big.return_value = wait_ready
                cart.is_lib_big_available = Mock(return_value=recheck_ready)
                cart.fire_fleur_lib = Mock()
                cart.wait_lib_ready = Mock()
                cart.spam_f = Mock()
                cart.macro_start()

                cart.loop_seg3(rover, ciac)

                cart.wait_lib_big.assert_called_once_with(cap=5.20)
                self.assertEqual(cart.is_lib_big_available.call_count, int(not wait_ready))
                marker = 'R芙大招(决意未满,跳过)'
                if wait_ready or recheck_ready:
                    cart.fire_fleur_lib.assert_called_once_with()
                    self.assertNotIn(marker, cart.macro_timeline())
                else:
                    cart.fire_fleur_lib.assert_not_called()
                    self.assertIn(marker, cart.macro_timeline())
                    self.assertIn('R变身(跳过R2后免试)', cart.macro_timeline())
                    cart.liberation_available.assert_not_called()
                    cart.time_elapsed_accounting_for_freeze.assert_not_called()
                    cart.fire_lib.assert_not_called()
                    cart.wait_lib_ready.assert_not_called()
                    cart.switch_on_a4_launch.assert_called_once_with(rover, cap=1.45)

    def test_matrix_tail_transform_requires_liberation_ready(self):
        for ready in (False, True, RuntimeError('HUD read failed')):
            with self.subTest(ready=ready):
                task, cart, ciac, rover = self.party()
                task._kxf_profile = 'matrix_tune'
                self.stub_loop_primitives(cart, rover)
                cart.spam_f = Mock()
                cart.wait_lib_ready = Mock()
                if isinstance(ready, Exception):
                    cart.liberation_available.side_effect = ready
                else:
                    cart.liberation_available.return_value = ready
                tail = Mock()
                tail.attach_mock(cart.fire_lib, 'fire_lib')
                tail.attach_mock(cart.press_r_form, 'press_r_form')
                tail.attach_mock(cart.switch_on_a4_launch, 'handoff')
                cart.macro_start()

                cart.loop_seg3(rover, ciac)

                cart.liberation_available.assert_called_once_with()
                cart.wait_lib_ready.assert_not_called()
                marker = 'R变身(能量未满,跳过)'
                handoff = call.handoff(rover, cap=0.90 if ready is True else 1.45)
                if ready is True:
                    self.assertEqual(tail.mock_calls[-3:], [
                        call.fire_lib(cart, tag='R变身'),
                        call.press_r_form(to_fleur=False, tag='R>小卡(存显化)'),
                        handoff,
                    ])
                    self.assertNotIn(marker, cart.macro_timeline())
                else:
                    cart.fire_lib.assert_called_once_with(cart, tag='R芙大招')
                    self.assertNotIn(call(to_fleur=False, tag='R>小卡(存显化)'), cart.press_r_form.call_args_list)
                    self.assertEqual(tail.mock_calls[-1], handoff)
                    self.assertIn(marker, cart.macro_timeline())

    def test_tail_transform_cd_uses_freeze_adjusted_elapsed_time(self):
        for profile, elapsed, skips in (('matrix_tune', 23.45, True),
                                        ('matrix_tune_nof', 24.49, True),
                                        ('matrix_tune', 24.50, False),
                                        ('matrix_tune', 24.51, False),
                                        ('baseline', 23.45, False),
                                        ('baseline_nof', 23.45, False)):
            with self.subTest(profile=profile, elapsed=elapsed):
                task, cart, ciac, rover = self.party()
                task._kxf_profile = profile
                self.stub_loop_primitives(cart, rover)
                cart._last_transform_at = 68.0
                cart.lib_press_at = 99.0
                cart.time_elapsed_accounting_for_freeze.return_value = elapsed
                cart.spam_f = Mock()
                cart.macro_start()

                cart.loop_seg3(rover, ciac)

                marker = 'R变身(CD未好,跳过)'
                if profile.startswith('matrix_tune'):
                    cart.time_elapsed_accounting_for_freeze.assert_called_once_with(68.0)
                else:
                    cart.time_elapsed_accounting_for_freeze.assert_not_called()
                if skips:
                    cart.liberation_available.assert_not_called()
                    cart.fire_lib.assert_called_once_with(cart, tag='R芙大招')
                    self.assertIn(marker, cart.macro_timeline())
                    self.assertEqual(cart._last_transform_at, 68.0)
                    cart.switch_on_a4_launch.assert_called_once_with(rover, cap=1.45)
                else:
                    cart.fire_lib.assert_called_with(cart, tag='R变身')
                    self.assertNotIn(marker, cart.macro_timeline())
                    self.assertEqual(cart._last_transform_at, 99.0)
                    cart.switch_on_a4_launch.assert_called_once_with(rover, cap=0.90)

    def test_baseline_tail_handoff_after_failed_transform(self):
        for profile in ('baseline', 'baseline_nof'):
            with self.subTest(profile=profile):
                task, cart, ciac, rover = self.party()
                task._kxf_profile = profile
                self.stub_loop_primitives(cart, rover)
                cart.fire_lib.side_effect = [True, False, False]
                cart.wait_lib_ready = Mock()
                cart.spam_f = Mock()

                cart.loop_seg3(rover, ciac)

                cart.fire_lib.assert_called_with(cart, tag='R变身2')
                cart.switch_on_a4_launch.assert_called_once_with(rover, cap=0.90)
                self.assertEqual(cart._last_transform_at, -1.0)

    def test_matrix_fleur_ee_stops_on_cd_and_retries_only_with_charge(self):
        for white, expect_retry in ((0.04, False), (0.50, True)):
            with self.subTest(white=white):
                task, cart, ciac, rover = self.party()
                task._kxf_profile = 'matrix_tune'
                task.in_team.return_value = (True, cart.index, 3)
                real_spam = cart.spam_key
                self.stub_loop_primitives(cart, rover)
                advance = self.use_virtual_wait(cart)
                task.next_frame.side_effect = lambda: advance(0.001)
                cart.spam_f = Mock()
                cart.send_resonance_key = Mock()
                cart.current_resonance.return_value = white
                cart.resonance_available = Mock(return_value=True)
                spam_durations = {}

                def timed_spam(*args, **kwargs):
                    start = self.clock.time()
                    result = real_spam(*args, **kwargs)
                    spam_durations[kwargs['tag']] = self.clock.time() - start
                    return result

                cart.spam_key = Mock(side_effect=timed_spam)
                cart.macro_start()
                started = self.clock.time()
                cd_reads = []
                cart.resonance_available.side_effect = lambda: cd_reads.append(self.clock.time()) or True

                cart.loop_seg3(rover, ciac)

                ee_tags = [call.kwargs['tag'] for call in cart.spam_key.call_args_list]
                self.assertEqual(ee_tags, ['芙EE', '芙E补'] if expect_retry else ['芙EE'])
                self.assertGreaterEqual(cd_reads[0] - started, 0.90)
                if not expect_retry:
                    self.assertLess(spam_durations['芙EE'], cart.FLEUR_EE_WINDOW)
                timeline = cart.macro_timeline()
                for tag in ('R>芙', 'R>小卡', 'R芙大招'):
                    self.assertIn(f'{tag}_hud({cart.index}/3)', timeline)

    def test_matrix_r_to_small_retries_after_first_press_is_swallowed(self):
        task, cart, *_ = self.party()
        task._kxf_profile = 'matrix_tune'
        task.in_team.return_value = (True, cart.index, 3)
        advance = self.use_virtual_wait(cart)
        task.next_frame.side_effect = lambda: advance(0.01)
        cart.click = Mock()
        cart.macro_spam = Mock()
        cart.send_liberation_key = Mock()
        cart.is_small = Mock(side_effect=lambda: cart.send_liberation_key.call_count >= 2)
        cart.macro_start()

        self.assertTrue(cart.press_r_form(to_fleur=False))

        self.assertEqual(cart.send_liberation_key.call_count, 2)
        self.assertIn('form(小卡FAIL', cart.macro_timeline())
        self.assertIn('R>小卡补(ok)', cart.macro_timeline())

    def test_r_to_fleur_retries_only_on_matrix_profiles_and_cart_slot(self):
        for profile, on_cart, retries in (('matrix_tune', True, True),
                                          ('matrix_tune_nof', True, True),
                                          ('matrix_tune', False, False),
                                          ('baseline', True, False),
                                          ('baseline_nof', True, False)):
            with self.subTest(profile=profile, on_cart=on_cart):
                task, cart, _, rover = self.party()
                task._kxf_profile = profile
                task.in_team.return_value = (True, cart.index if on_cart else rover.index, 3)
                advance = self.use_virtual_wait(cart)
                task.next_frame.side_effect = lambda: advance(0.01)
                cart.click = Mock()
                cart.macro_spam = Mock()
                cart.send_liberation_key = Mock()
                cart.is_small = Mock(side_effect=lambda: cart.send_liberation_key.call_count < 2)
                cart.liberation_available = Mock(return_value=True)
                cart.wait_lib_ready = Mock()
                cart.record_liberation_use = Mock()
                cart.macro_start()

                self.assertEqual(cart.press_r_form(to_fleur=True), retries)

                self.assertEqual(cart.send_liberation_key.call_count, 2 if retries else 1)
                self.assertEqual('R>芙补(ok)' in cart.macro_timeline(), retries)
                cart.wait_lib_ready.assert_not_called()
                cart.record_liberation_use.assert_not_called()

    def test_press_r_form_records_only_long_transform_to_fleur(self):
        for to_fleur, long_anim in ((True, True), (True, False), (False, True)):
            with self.subTest(to_fleur=to_fleur, long_anim=long_anim):
                task, cart, *_ = self.party()
                self.use_virtual_wait(cart)
                task.in_team.return_value = (not long_anim, cart.index, 3)
                cart.send_liberation_key = Mock()
                cart.click = Mock()
                cart.macro_spam = Mock()
                cart.poke_until_hud_back = Mock()
                cart.record_liberation_use = Mock()
                cart.wait_form = Mock(return_value=True)
                cart._last_transform_at = 70.0

                self.assertTrue(cart.press_r_form(to_fleur=to_fleur))

                self.assertEqual(cart._last_transform_at, 100.0 if to_fleur and long_anim else 70.0)

    def test_matrix_r_to_fleur_charges_before_retry_and_confirms_long_transform(self):
        task, cart, *_ = self.party()
        task._kxf_profile = 'matrix_tune'
        advance = self.use_virtual_wait(cart)
        task.next_frame.side_effect = lambda: advance(0.01)
        cart.click = Mock()
        cart.macro_spam = Mock()
        actions = Mock()
        cart.send_liberation_key = actions.press_r
        cart.press_e = actions.press_e
        cart.wait_lib_ready = actions.charge
        cart.poke_until_hud_back = actions.wait_hud
        cart.record_liberation_use = actions.record
        cart.liberation_available = Mock(return_value=False)
        cart.is_small = Mock(side_effect=lambda: not actions.wait_hud.called)
        task.in_team.side_effect = lambda: (actions.press_r.call_count < 2 or actions.wait_hud.called,
                                            cart.index, 3)
        cart.macro_start()

        self.assertTrue(cart.press_r_form(to_fleur=True))

        self.assertEqual(actions.mock_calls, [
            call.press_r(),
            call.press_e(cart, tag='卡提补能E'),
            call.charge(cart, cap=1.50, tag='卡提变身能量'),
            call.press_r(),
            call.wait_hud(tag='transformAnim', time_out=cart.CART_TRANSFORM_ANIM + 3),
            call.record(),
        ])
        timeline = cart.macro_timeline()
        self.assertIn('form(芙FAIL', timeline)
        self.assertIn('R>芙补_transform', timeline)
        self.assertIn('R>芙补(ok)', timeline)
        self.assertEqual(cart._last_transform_at, cart.last_form_switch)
        self.assertGreater(cart._last_transform_at, 100.0)

    def test_matrix_r_to_fleur_retry_stops_on_slot_change_or_timeout(self):
        for changes_slot in (True, False):
            with self.subTest(changes_slot=changes_slot):
                task, cart, _, rover = self.party()
                task._kxf_profile = 'matrix_tune'
                advance = self.use_virtual_wait(cart)
                task.next_frame.side_effect = lambda: advance(0.01)
                cart.send_liberation_key = Mock()
                cart.liberation_available = Mock(return_value=True)
                cart.is_small = Mock(return_value=True)
                task.in_team.return_value = (True, rover.index if changes_slot else cart.index, 3)
                started = self.clock.time()

                self.assertFalse(cart._retry_r_to_fleur(cart._profile_cfg()))

                if changes_slot:
                    cart.send_liberation_key.assert_called_once_with()
                    cart.is_small.assert_not_called()
                else:
                    self.assertEqual(cart.send_liberation_key.call_count, 8)
                    self.assertAlmostEqual(self.clock.time() - started, 0.66)

    def test_matrix_wait_form_rejects_other_characters(self):
        task, cart, _, rover = self.party()
        task._kxf_profile = 'matrix_tune'
        task.in_team.return_value = (True, rover.index, 3)
        cart.click = Mock()
        cart.is_small = Mock(return_value=False)
        cart.macro_start()

        self.assertFalse(cart.wait_form(small=False))
        cart.is_small.assert_not_called()
        self.assertIn(f'form(非卡提idx={rover.index}', cart.macro_timeline())
        self.assertNotIn('form(芙,', cart.macro_timeline())

    def test_matrix_wipe_aborts_loop_and_rover_yields_to_combat_check(self):
        task, cart, ciac, rover = self.party()
        task._kxf_profile = 'matrix_tune'
        task.in_team.return_value = (False, -1, 1)
        cart.opener_armed = False
        cart.holding_attack = True
        self.use_virtual_wait(cart)
        cart.click = Mock()
        cart.add_freeze_duration = Mock()
        cart.loop_seg2 = Mock()
        cart.loop_seg3 = Mock()

        def lose_hud(*args):
            self.assertTrue(task.skip_combat_check)
            self.assertFalse(cart._await_switch(ciac, rover, '2', self.clock.time(),
                                                0, 0, False, 0, False))
            self.assertEqual(cart._consec_hud_lost, 1)
            cart.poke_until_hud_back(time_out=0.1, tail=0)
            self.fail('Loop continued after confirming HUD loss')

        cart.loop_seg1 = lose_hud
        self.assertFalse(cart.perform_loop(rover))
        task.mouse_up.assert_called_once_with()
        cart.loop_seg2.assert_not_called()
        cart.loop_seg3.assert_not_called()
        cart.macro_wait.assert_any_call(0.25)
        self.assertFalse(cart.holding_attack)
        self.assertFalse(cart.poking)
        self.assertFalse(task.skip_combat_check)
        summary = self.read_summary()
        cycle, = summary['cycles']
        self.assertTrue(cycle['hud_lost_abort'])
        self.assertEqual(summary['hud_lost_aborts'], 1)

        cart.perform_loop = Mock(return_value=False)
        with patch.object(NativeRover, 'do_perform') as native:
            self.assertIsNone(rover.do_perform())
            native.assert_not_called()
            task.in_team.return_value = (True, rover.index, 3)
            self.assertIs(rover.do_perform(), native.return_value)
            native.assert_called_once_with()

    def test_bench_request(self):
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(PLANS / 'bench_request_kxf.json')):
            req = bench.load_request()
        self.assertFalse(req['require_foreground'])
        self.assertEqual(req['foreground_wait_s'], 0)
        self.assertEqual(req['expected_variant'], 'kxf-4r2')
        self.assertIn(req['profile'], profiles.PROFILES)
        request_path = self.tmp / 'bench.json'
        req.pop('profile')
        req.pop('expected_variant')
        request_path.write_text(json.dumps(req), encoding='utf-8')
        with patch.dict(os.environ, OKWW_BENCH_REQUEST=str(request_path)):
            self.assertEqual(bench.load_request()['expected_variant'], 'kxf-4r2')
            self.assertEqual(bench.load_request()['profile'], 'matrix_tune')
            for profile in ('baseline', 'baseline_nof', 'matrix_tune_nof'):
                req['profile'] = profile
                request_path.write_text(json.dumps(req), encoding='utf-8')
                self.assertEqual(bench.load_request()['profile'], profile)

    def test_opener_transform_then_a4_handoff_or_low_energy_skip(self):
        for has_energy in (True, False):
            with self.subTest(has_energy=has_energy):
                task, cart, _, rover = self.party()
                actions = Mock()
                cart.fire_lib = actions.fire_lib
                cart.fire_lib.return_value = has_energy
                cart.lib_press_at = 99.0
                cart.poke_until_hud_back = actions.wait_animation
                cart.wait_form = actions.wait_form
                cart.press_r_form = actions.press_r_form
                cart.switch_on_a4_launch = actions.handoff
                cart.rover_needs_lift = cart.first_loop = False
                self.assertIsNone(cart.do_perform())
                self.assertEqual([action[0] for action in actions.mock_calls],
                                 ['fire_lib', 'wait_animation', 'wait_form', 'press_r_form', 'handoff']
                                 if has_energy else ['fire_lib', 'handoff'])
                cart.fire_lib.assert_called_once_with(cart, tag='R变身')
                if has_energy:
                    cart.press_r_form.assert_called_once_with(to_fleur=False, tag='R>小卡(存显化)')
                self.assertEqual(cart._last_transform_at, 99.0 if has_energy else -1.0)
                cart.switch_on_a4_launch.assert_called_once_with(rover, cap=cart.O_CART_A_TO_SWITCH)
                self.assertTrue(cart.rover_needs_lift)
                self.assertTrue(cart.first_loop)
                self.assertFalse(cart.opener_pending())
                self.assertFalse(task.skip_combat_check)
                cart.reset_state()
                self.assertEqual(cart._last_transform_at, -1.0)

    def stub_loop_primitives(self, cart, rover):
        # Keep the three segments, their branching, and spam_f running as production code.
        for name in ('rover_lift_e', 'fire_echo', 'poll_wait', 'rover_air_a', 'rover_fall_to',
                     'ciac_land_and_forte', 'press_e', 'macro_gap', 'quick_switch', 'macro_wait',
                     'macro_spam', 'poke_until_hud_back', 'wait_rover_forte', 'hold_until_heavy_fired',
                     'fall_attack', 'press_r_form', 'spam_key', 'macro_hold_attack', 'jump_once',
                     'dodge', 'wait_lib_big', 'wait_form'):
            setattr(cart, name, Mock())
        cart.ciac_forte = Mock(return_value=3)
        cart.wait_lib_big.return_value = True
        cart.liberation_available = Mock(return_value=True)
        cart.current_resonance = Mock(return_value=0.5)
        cart.time_elapsed_accounting_for_freeze = Mock(return_value=2.0)
        rover.is_forte_full = Mock(return_value=False)
        cart.fire_lib = Mock(side_effect=lambda char, tag: cart.macro_mark(f'{tag}_fired(x1)') or True)
        cart.switch_on_a4_launch = Mock(side_effect=lambda *a, **k: cart.macro_mark('A4交棒'))

    def test_rover_drives_full_loop_in_both_profiles(self):
        for profile, fires_f in (('baseline', True), ('baseline_nof', False)):
            with self.subTest(profile=profile):
                task, cart, ciac, rover = self.party()
                task._kxf_profile = profile
                cart.opener_armed = False
                self.stub_loop_primitives(cart, rover)
                cart.wait_lib_big.return_value = False
                cart.is_lib_big_available = Mock(return_value=False)
                cart.logger = Mock()
                segments = Mock()
                for name in ('loop_seg1', 'loop_seg2', 'loop_seg3'):
                    segment = Mock(wraps=getattr(cart, name))
                    segments.attach_mock(segment, name)
                    setattr(cart, name, segment)
                self.assertIsNone(rover.do_perform())
                self.assertEqual([action[0] for action in segments.mock_calls],
                                 ['loop_seg1', 'loop_seg2', 'loop_seg3'])
                cart.loop_seg1.assert_called_once_with(rover, ciac)
                cart.wait_lib_big.assert_called_once_with(cap=3.50)
                cart.is_lib_big_available.assert_not_called()
                cart.liberation_available.assert_not_called()
                cart.fall_attack.assert_called_once_with(tag='下落1', check_ready=False)
                self.assertIn('下落2', [action.kwargs.get('tag') for action in cart.macro_spam.call_args_list])
                cart.switch_on_a4_launch.assert_called_once_with(rover, cap=cart.O_CART_A_TO_SWITCH)
                self.assertFalse(cart.rover_needs_lift)
                self.assertFalse(cart.first_loop)
                if fires_f:
                    task.send_key.assert_called_once_with('f', after_sleep=0)
                else:
                    task.send_key.assert_not_called()
                self.assertTrue(any(action.args[0].startswith('loop total 2.00s')
                                    for action in cart.logger.info.call_args_list))
                summary = self.read_summary()
                cycle = summary['cycles'][0]
                self.assertEqual(summary['profile'], profile)
                self.assertEqual(cycle['f_break_triggered'], fires_f)
                self.assertIsNone(cycle['error'])
                markers = [mark.split('@')[0] for mark in cycle['timeline'].split()]
                expected = ['风主R_fired(x1)', '夏空R_fired(x1)', '芙E充能0.50', 'R芙大招_fired(x1)']
                if fires_f:
                    expected.append('R2后处决(x1,触发,0.00s)')
                self.assertEqual(markers, expected + ['R变身_fired(x1)', 'A4交棒'])

    def test_macro_flag_can_disable_f_without_profile_override(self):
        task, cart, *_ = self.party()
        cart.USE_F_BREAK = False
        self.assertEqual(cart.spam_f(), 0)
        task.send_key.assert_not_called()

    def test_exception_releases_attack_restores_check_and_records_partial_cycle(self):
        task, cart, _, rover = self.party()
        cart.opener_armed = False
        self.stub_loop_primitives(cart, rover)
        cart.loop_seg2 = Mock(side_effect=RuntimeError('offline fault'))
        cart.holding_attack = True
        cart.loop_seg3 = Mock()
        with self.assertRaisesRegex(RuntimeError, 'offline fault'):
            rover.do_perform()
        task.mouse_up.assert_called_once_with()
        cart.loop_seg3.assert_not_called()
        self.assertFalse(cart.holding_attack)
        self.assertFalse(cart.poking)
        self.assertFalse(task.skip_combat_check)
        cycle, = self.read_summary()['cycles']
        self.assertEqual(cycle['error'], 'RuntimeError: offline fault')
        self.assertTrue(cycle['rover_r_fired'])
        self.assertFalse(cycle['ciac_r_fired'])

    def test_combat_end_clears_state_even_if_release_fails(self):
        task, cart, ciac, _ = self.party()
        cart.cur = ciac
        cart.poking = True
        cart.release_attack = Mock(side_effect=RuntimeError('release fault'))
        with patch.object(NativeCartethyia, 'on_combat_end') as native:
            with self.assertRaisesRegex(RuntimeError, 'release fault'):
                cart.on_combat_end(task.chars)
        native.assert_called_once_with(task.chars)
        self.assertIsNone(cart.cur)
        self.assertFalse(cart.poking)

    def test_reenable_watch_records_only_false_to_true_transition(self):
        task, cart, *_ = self.party()
        task.enabled = True
        transitions = iter((False, True, False, True))

        def tick(interval):
            self.assertEqual(interval, lshan_macro.ENABLE_POLL_INTERVAL)
            task.enabled = next(transitions)

        self.clock.sleep.side_effect = tick
        self.clock.time.side_effect = (97.0, 99.0)
        with patch.object(lshan_macro.threading, 'Thread') as thread:
            self.real_watch(task, cart.logger)
            self.real_watch(task, cart.logger)
        thread.assert_called_once()
        self.assertTrue(thread.call_args.kwargs['daemon'])
        self.assertEqual(task._ww_task_restarted_at, -1)
        thread.call_args.kwargs['target']()
        self.assertEqual(task._ww_task_restarted_at, 99.0)
        self.assertEqual(self.clock.time.call_count, 2)
        self.watch.assert_not_called()

    def test_opener_restart_and_external_f_delay(self):
        task, cart, *_ = self.party()
        cart.last_opener = 90.0
        self.assertIn('< 60s', cart.opener_blocked_by())
        f_task = type('FStartCombatTask', (), {'enabled': True, 'f_start_delay': 3.0})
        task.executor.trigger_tasks = [f_task()]
        task._f_last_press = 98.0
        self.assertIn('waiting 3.00s', cart.opener_blocked_by())
        self.clock.time.return_value = 101.0
        self.assertIsNone(cart.opener_blocked_by())
        self.assertEqual(task._f_last_press, 98.0)
        cart.opener_armed = False
        self.assertIn('already armed-down', cart.opener_blocked_by())
        task._ww_task_restarted_at = 100.0
        self.clock.time.return_value = 100.0
        self.assertIn('waiting 3.00s', cart.opener_blocked_by())
        self.clock.time.return_value = 101.0
        self.assertIsNone(cart.opener_blocked_by())
        self.assertTrue(cart.opener_armed)
        self.assertIsNone(cart.opener_blocked_by())

    def test_summary_path_and_aggregates(self):
        _, _, cart, _ = self.party((Rover, Cartethyia, Ciaccona))
        override = SimpleNamespace(artifact_directory=self.tmp)
        self.assertEqual(telemetry.summary_path(override), self.summary)
        with patch.dict(os.environ, OKWW_KXF_SUMMARY_PATH='env.json'):
            self.assertEqual(telemetry.summary_path(override), 'env.json')
            override._custom_team_summary_path = 'custom.json'
            self.assertEqual(telemetry.summary_path(override), 'custom.json')
            override._kxf_summary_path = self.summary
            self.assertEqual(telemetry.summary_path(override), self.summary)

        with telemetry.record_cycle(cart, 'opener'):
            cart.macro_mark('R变身_fired(x1)')
        with telemetry.record_cycle(cart, 'loop'):
            for marker in ('风主R2_fired(x1)', '夏空R2_fired(x1)', 'R芙大招_fired(x1)',
                           'R变身2_fired(x1)', 'R2后处决(x2,触发,0.15s)', '>CiaFAIL', '>RovFAIL'):
                cart.macro_mark(marker)
        summary = self.read_summary()
        self.assertEqual(summary['input_backend'], 'postmessage')
        self.assertEqual(summary['slots'], {'Rover': 1, 'Cartethyia': 2, 'Ciaccona': 3})
        self.assertEqual(summary['source_sha256'], telemetry.source_fingerprint())
        self.assertEqual([row['idx'] for row in summary['cycles']], [1, 2])
        self.assertEqual([row['kind'] for row in summary['cycles']], ['opener', 'loop'])
        self.assertEqual(summary['cycles'][0]['t_s'], 0)
        self.assertGreaterEqual(summary['cycles'][1]['elapsed_s'], 0)
        for key in ('opener_count', 'loop_count', 'rover_r_cycles', 'ciac_r_cycles',
                    'fleur_r2_cycles', 'f_break_cycles'):
            self.assertEqual(summary[key], 1, key)
        self.assertEqual(summary['cart_transform_cycles'], 2)
        self.assertEqual(summary['switch_fail_total'], 2)

    def test_static_hygiene_and_reference_macro_preservation(self):
        for path in SOURCE.glob('*.py'):
            with self.subTest(path=path.name):
                content = path.read_text(encoding='utf-8')
                for token in ('SendInput', 'win32api', 'ctypes', 'src.teams.'):
                    self.assertNotIn(token, content)

        def class_members(path, class_name):
            tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            return next(node.body for node in tree.body
                        if isinstance(node, ast.ClassDef) and node.name == class_name)

        reference = PLANS / 'refs/github_kxf/lshan_kxf_v100/Cartethyia.py'
        changes = {'__init__', 'reset_state', 'opener_blocked_by', 'spam_f', 'perform_loop', 'on_combat_end',
                   '_profile_cfg', '_mark_hud', '_check_hud_lost', '_await_switch',
                   'poke_until_hud_back', 'wait_form', 'press_r_form', '_retry_r_to_small',
                   '_retry_r_to_fleur', '_fleur_ee_on_cd', 'perform_opener', 'ciac_land_and_forte',
                   'loop_seg1', 'loop_seg2', 'loop_seg3'}
        original = [ast.dump(node) for node in class_members(reference, 'Cartethyia')
                    if not isinstance(node, ast.FunctionDef) or node.name not in changes]
        port = [ast.dump(node) for node in class_members(SOURCE / 'lshan_macro.py', 'LshanKxfMacroMixin')
                if not isinstance(node, ast.FunctionDef) or node.name not in changes]
        self.assertEqual(original, port)

    def test_import_and_runtime_loading_with_team_source_imports_blocked(self):
        real_import = builtins.__import__

        def isolated_import(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 0 and (name == 'src.teams' or name.startswith('src.teams.')):
                raise ImportError(f'Blocked repository team import: {name}')
            return real_import(name, globals, locals, fromlist, level)

        with patch('builtins.__import__', side_effect=isolated_import), \
                patch.object(lshan_macro.threading, 'Thread'):
            result = import_team_source(SOURCE, root=self.tmp, variant='kxf-4r2')
            installed = Path(result['target_dir'])
            self.assertEqual(installed.name, 'Cartethyia__Ciaccona__Rover__kxf-4r2')
            self.assertEqual(loader.resolve_active_team_folder(ROLES, root=self.tmp), installed)
            task, *_ = self.party(classes=NATIVE)
            loader.apply_team_char_classes(task, root=self.tmp, enabled=True)
            for cls, char in zip(NATIVE, task.chars):
                self.assertIsInstance(char, cls)
                self.assertTrue(char.is_in_cart_cycle)
                self.assertEqual(Path(char.do_perform.__code__.co_filename).parent, installed)
            module = type(task.chars[0]).__module__.rsplit('.', 1)[0]
            installed_telemetry = importlib.import_module(module + '.telemetry')
            self.assertEqual(installed_telemetry.source_fingerprint(), telemetry.source_fingerprint())


if __name__ == '__main__':
    unittest.main()
