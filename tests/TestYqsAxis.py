"""Offline regression for the frozen YQS contract, actions, and imported roles."""

from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from src.Labels import Labels
from src.char.BaseChar import BaseChar
from src.char.YangYangSp import YangYangSp as NativeYangYangSp
from src.teams.chars import CHISA_ACTIONS, SUISUI_ACTIONS, YANGYANG_SP_ACTIONS, LiveAxisIO
from src.teams.framework import (
    MODE_BOUNDED_RECOVERY,
    MODE_STRICT_TRACE,
    AxisEngine,
    RecordedTraceIO,
    RecoveryPolicy,
    TelemetryCollector,
    assert_no_axis_drift,
    verify_run_events,
)
from src.teams.loader import apply_team_char_classes, clear_team_cache, load_team_classes
from src.teams.yqs.runtime import ACTIONS, SPEC
from tests.TestTeamImporterAndRouter import FakeTask, _make_builtin_party
from tools.import_team import import_team_source
from tools.summarize_axis_run import summarize_run


REPO_ROOT = Path(__file__).resolve().parents[1]
TEAM_DIR = REPO_ROOT / "src" / "teams" / "yqs"
SPEC_PATH = TEAM_DIR / "axis_spec.toml"
FROZEN_SHA = "7b791668f18f1a7034f6aec76034e3a6281231d6116aec0628ba2914a6cbd727"
STAGES = {stage.id: stage for stage in SPEC.opener + SPEC.loop}
TEAM_LABELS = (Labels.yangyang_sp, Labels.char_chisa, Labels.char_suisui)


def drive_axis(telemetry, stages, **options):
    # Use the middle of the budget to avoid floating point error at the boundary.
    durations = {
        (stage.id, stage.actor, stage.next_actor, stage.handoff): sum(stage.timing_budget_s) / 2
        for stage in SPEC.opener + SPEC.loop
    }
    io = RecordedTraceIO(durations=durations)
    engine = AxisEngine(SPEC, telemetry=telemetry, mode=MODE_STRICT_TRACE, **options)
    for _ in stages:
        engine.step(io)
    return engine, io


class TestYqsContract(unittest.TestCase):
    def test_frozen_contract_and_complete_action_registry(self):
        self.assertEqual(SPEC.sha256, FROZEN_SHA)
        self.assertEqual((SPEC.schema_version, SPEC.spec_version, SPEC.locked), (1, "1.0", True))
        self.assertEqual(SPEC.team, ("YangYangSp", "Chisa", "Suisui"))
        self.assertEqual([s.handoff for s in SPEC.opener], ["short_swap"] * 3 + ["outro"] * 3)
        self.assertEqual([s.handoff for s in SPEC.loop], ["short_swap"] * 2 + ["outro"] * 3)
        chain = SPEC.opener + SPEC.loop + SPEC.loop[:1]
        self.assertEqual([s.next_actor for s in chain[:-1]], [s.actor for s in chain[1:]])
        self.assertEqual(set(ACTIONS), {(s.actor, a) for s in chain for a in s.actions})

    def test_three_loop_drift_guard(self):
        events = assert_no_axis_drift(SPEC, loops=3)
        self.assertEqual(events[-1]["completed_cycles"], 3)

    def assert_scope(self, stages, cycles, **options):
        telemetry = TelemetryCollector(run_dir=None)
        engine, io = drive_axis(telemetry, stages, **options)
        self.assertTrue(engine.finished)
        self.assertEqual(engine.completed_cycles, cycles)
        self.assertEqual(io.actions, [(s.id, s.actor, a) for s in stages for a in s.actions])
        self.assertEqual(io.handoffs, [(s.id, s.actor, s.next_actor, s.handoff) for s in stages])
        events = telemetry.events
        self.assertEqual(events[0]["mode"], MODE_STRICT_TRACE)
        self.assertEqual(events[-1]["status"], "completed")
        self.assertEqual([e["verdict"] for e in events if e["event"] == "stage_end"],
                         ["PASS"] * len(stages))
        proof = verify_run_events(SPEC, events)
        self.assertTrue(proof["passed"], proof)

    def test_opener_only(self):
        self.assert_scope(SPEC.opener, 0, scope="opener_only")

    def test_single_stage_for_each_burst(self):
        for stage_id in ("o5_chisa_burst", "o6_yangyang_burst"):
            with self.subTest(stage_id=stage_id):
                self.assert_scope((STAGES[stage_id],), 0, scope="single_stage", target_stage_id=stage_id)

    def test_full_with_two_loops(self):
        self.assert_scope(SPEC.opener + SPEC.loop * 2, 2, cycle_limit=2)

    def test_jsonl_summary_clean_and_bounded(self):
        with TemporaryDirectory() as tmp:
            telemetry = TelemetryCollector(run_dir=tmp)
            engine, _ = drive_axis(telemetry, SPEC.opener + SPEC.loop * 2, cycle_limit=2)
            self.assertTrue(engine.finished)
            event_log = Path(tmp) / "axis-events.jsonl"
            self.assertGreater(event_log.stat().st_size, 0)
            summary = summarize_run(event_log, spec_path=SPEC_PATH)
            self.assertIn("drift=no", summary)
            self.assertLessEqual(len(summary.splitlines()), 35)


class TestYqsActions(unittest.TestCase):
    def setUp(self):
        self.char = Mock()
        self.elapsed = 0.0
        self.char.sleep.side_effect = self.advance_time
        self.char.task.use_liberation = True
        self.char.task.in_liberation = False
        self.char.task.in_team.return_value = (True, 0, None)
        self.char.task.wait_until.side_effect = lambda predicate, **kwargs: predicate()
        self.char.get_current_con.return_value = 0.0
        self.char.is_con_full.return_value = False
        self.char.is_forte_full.return_value = False
        self.char.flying.return_value = False
        self.char.has_intro = False
        for module in ("suisui", "chisa", "yangyang_sp"):
            self.enterContext(patch(f"src.teams.chars.{module}.monotonic", lambda: self.elapsed))

    def advance_time(self, seconds, **kwargs):
        self.elapsed += seconds

    def perform(self, action, stage_id, mode=MODE_STRICT_TRACE, policy=SPEC.recovery_policy):
        stage = STAGES[stage_id]
        return ACTIONS[stage.actor, action](self.char, stage=stage, mode=mode, recovery_policy=policy)

    def test_suisui_three_normals_sample_forte_without_claiming_hits(self):
        self.char.forte2_available.return_value = True
        self.char.forte3_available.return_value = False
        result = self.perform("3A", "o2_suisui_3ae")
        self.assertFalse(result.verified)
        self.assertTrue(result.cv_metrics["forte2"])
        self.assertFalse(result.cv_metrics["forte3"])
        self.assertEqual(result.cv_metrics["concerto"], 0.0)
        self.assertAlmostEqual(result.cv_metrics["elapsed_s"], 1.4)
        self.assertEqual(self.char.click.call_count, 14)

    def test_suisui_three_normals_uses_concerto_or_stops_at_deadline(self):
        self.char.forte2_available.return_value = False
        self.char.forte3_available.return_value = False
        for concerto, expected in ((0.30, 1.4), (0.29, 1.95)):
            with self.subTest(concerto=concerto):
                self.elapsed = 0.0
                self.char.get_current_con.return_value = concerto
                result = self.perform("3A", "o2_suisui_3ae")
                self.assertFalse(result.verified)
                self.assertEqual(result.cv_metrics["concerto"], concerto)
                self.assertAlmostEqual(result.cv_metrics["elapsed_s"], expected)

    def test_suisui_four_normals_stop_when_forte3_lights(self):
        self.char.forte3_available.return_value = True
        result = self.perform("4A", "o4_suisui_4aqr")
        self.assertEqual(self.char.click.call_count, 18)
        self.assertTrue(result.verified)
        self.assertTrue(result.cv_metrics["forte3"])
        self.assertFalse(result.cv_metrics["forte_full"])
        self.assertAlmostEqual(result.cv_metrics["elapsed_s"], 1.8)

    def test_suisui_four_normals_accepts_full_forte_with_or_without_forte3_reader(self):
        self.char.forte3_available.return_value = False
        self.char.is_forte_full.side_effect = lambda: self.elapsed >= 1.4
        self.char.get_current_con.side_effect = lambda: 0.75 if self.elapsed >= 2.0 else 0.60
        for has_forte3_reader in (True, False):
            with self.subTest(has_forte3_reader=has_forte3_reader):
                if not has_forte3_reader:
                    del self.char.forte3_available
                self.elapsed = 0.0
                result = self.perform("4A", "o4_suisui_4aqr")
                self.assertTrue(result.verified)
                self.assertFalse(result.cv_metrics["forte3"])
                self.assertTrue(result.cv_metrics["forte_full"])
                self.assertAlmostEqual(result.cv_metrics["concerto"], 0.75)
                self.assertAlmostEqual(result.cv_metrics["elapsed_s"], 2.0)

    def test_suisui_four_normals_timeout(self):
        self.char.forte3_available.return_value = False
        for stage_id, expected in (("o4_suisui_4aqr", 3.4), ("l3_suisui_4aqr", 3.5)):
            with self.subTest(stage_id=stage_id):
                self.elapsed = 0.0
                result = self.perform("4A", stage_id)
                self.assertFalse(result.verified)
                self.assertFalse(result.cv_metrics["forte3"])
                self.assertFalse(result.cv_metrics["forte_full"])
                self.assertAlmostEqual(result.cv_metrics["elapsed_s"], expected)

        # High concerto (>= 0.68) stops early at min_duration even if forte_full flickers False.
        self.elapsed = 0.0
        self.char.get_current_con.return_value = 0.90
        result = self.perform("4A", "l3_suisui_4aqr")
        self.assertTrue(result.verified)
        self.assertAlmostEqual(result.cv_metrics["elapsed_s"], 1.7)

    def test_suisui_e_template_transition_and_no_extra_attack(self):
        self.char.task.find_one.side_effect = (True, False)
        self.char.task.in_team.return_value = (True, 0, None)
        self.char.resonance_available.return_value = True
        self.char.task.wait_until.side_effect = lambda predicate, **kwargs: predicate()
        self.assertTrue(self.perform("E", "o2_suisui_3ae").verified)
        self.assertEqual(self.char.task.find_one.call_args_list, [call(Labels.suisui_e1)] * 2)
        self.char.send_resonance_key.assert_called_once_with()
        self.char.click.assert_not_called()

    def test_suisui_e_already_unavailable_without_template_change_is_unverified(self):
        self.char.task.find_one.return_value = True
        self.char.task.in_team.return_value = (True, 0, None)
        self.char.resonance_available.return_value = False
        self.char.task.wait_until.side_effect = lambda predicate, **kwargs: predicate()
        self.assertFalse(self.perform("E", "l1_suisui_e").verified)
        self.char.send_resonance_key.assert_called_once_with()

    def test_suisui_l1_e_waits_for_intro_and_settles_before_swap(self):
        for has_intro, expected_sleeps in ((True, [call(0.50), call(0.20)]), (False, [call(0.35)])):
            with self.subTest(has_intro=has_intro):
                self.char.sleep.reset_mock()
                self.char.send_resonance_key.reset_mock()
                self.char.has_intro = has_intro
                self.char.task.find_one.side_effect = (True, False)
                self.char.resonance_available.return_value = True
                result = self.perform("E", "l1_suisui_e")
                self.assertTrue(result.verified)
                self.assertEqual(self.char.sleep.call_args_list, expected_sleeps)
                self.char.send_resonance_key.assert_called_once_with()

    def test_chisa_burst_two_normals_stop_at_forte(self):
        self.char.is_forte_full.side_effect = lambda: self.elapsed >= 1.4
        self.char.get_current_con.return_value = 0.29
        self.assertTrue(self.perform("2A", "l4_chisa_burst").verified)
        self.assertAlmostEqual(self.elapsed, 1.4)

        # High concerto alone must NOT skip 2A while forte_full is still False.
        self.elapsed = 0.0
        self.char.is_forte_full.side_effect = None
        self.char.is_forte_full.return_value = False
        self.char.get_current_con.return_value = 0.45
        result = self.perform("2A", "l4_chisa_burst")
        self.assertFalse(result.verified)
        self.assertAlmostEqual(self.elapsed, 1.85)

    def test_chisa_l2_e_waits_for_intro_only_when_has_intro(self):
        with patch("src.teams.chars.chisa._resonance", return_value=Mock(verified=True)) as res:
            for has_intro, expected_sleeps in ((True, [call(0.55)]), (False, [])):
                with self.subTest(has_intro=has_intro):
                    self.char.sleep.reset_mock()
                    res.reset_mock()
                    self.char.has_intro = has_intro
                    result = self.perform("E", "l2_chisa_era")
                    self.assertTrue(result.verified)
                    self.assertEqual(self.char.sleep.call_args_list, expected_sleeps)
                    res.assert_called_once_with(self.char, 1)

    def test_chisa_echo_waits_before_input_only_on_intro(self):
        parent = Mock()
        parent.attach_mock(self.char.sleep, "sleep")
        with patch("src.teams.chars.chisa.echo") as echo:
            parent.attach_mock(echo, "echo")
            for stage_id, intro in (("o5_chisa_burst", True), ("l4_chisa_burst", True),
                                    ("l4_chisa_burst", False)):
                with self.subTest(stage_id=stage_id, intro=intro):
                    parent.reset_mock()
                    self.char.has_intro = intro
                    self.perform("Q", stage_id)
                    expected = [call.sleep(0.45)] if intro else []
                    expected.append(call.echo(self.char, stage=STAGES[stage_id], mode=MODE_STRICT_TRACE,
                                              recovery_policy=SPEC.recovery_policy))
                    self.assertEqual(parent.mock_calls, expected)

    def test_chisa_enhanced_e_lands_holds_and_confirms_transition(self):
        self.char.flying.return_value = True
        self.char.is_forte_full.side_effect = (True, False)
        self.char.resonance_available.return_value = False
        self.char.task.in_team.return_value = (True, 0, None)
        self.char.task.wait_until.side_effect = lambda predicate, **kwargs: predicate()
        result = self.perform("ENHANCED_E", "o5_chisa_burst")
        self.assertTrue(result.verified)
        self.assertEqual(result.cv_metrics, {"forte_ready_before": True, "forte_full_after": False,
                                             "con_delta": 0.0})
        self.char.wait_down.assert_called_once_with(click=False)
        self.char.send_resonance_key.assert_called_once_with(down_time=1.2)
        self.char.record_resonance_use.assert_called_once_with()
        self.char.resonance_available.assert_not_called()
        self.char.click.assert_not_called()

    def test_chisa_enhanced_e_sends_after_readiness_timeout(self):
        self.char.flying.return_value = False
        for con_after, expected in ((0.20, False), (0.25, True)):
            with self.subTest(con_after=con_after):
                self.char.reset_mock()
                self.char.get_current_con.side_effect = (0.20, con_after)
                result = self.perform("ENHANCED_E", "l4_chisa_burst")
                self.assertEqual(result.verified, expected)
                self.assertFalse(result.cv_metrics["forte_ready_before"])
                self.char.send_resonance_key.assert_called_once_with(down_time=1.2)
                self.assertEqual([c.kwargs for c in self.char.task.wait_until.call_args_list], [
                    {"time_out": 0.25, "settle_time": 0}, {"time_out": 0.45, "settle_time": 0},
                ])

    def test_chisa_chainsaw_releases_immediately_at_full_concerto(self):
        self.char.is_con_full.return_value = True
        result = self.perform("CHAINSAW_HOLD", "o5_chisa_burst")
        self.assertTrue(result.verified)
        self.assertEqual(result.cv_metrics, {"con_full": True, "hold_s": 0.0})
        self.assertEqual(self.char.task.mock_calls, [call.mouse_down(), call.mouse_up()])
        self.char.is_forte_full.assert_not_called()
        self.char.sleep.assert_not_called()

    def test_chisa_chainsaw_releases_on_exception(self):
        self.char.is_con_full.side_effect = RuntimeError("HUD unavailable")
        with self.assertRaisesRegex(RuntimeError, "HUD unavailable"):
            self.perform("CHAINSAW_HOLD", "o5_chisa_burst")
        self.assertEqual(self.char.task.mock_calls, [call.mouse_down(), call.mouse_up()])

    def test_chisa_chainsaw_checks_forte_transition_after_minimum_hold(self):
        self.char.is_con_full.return_value = False
        self.char.is_forte_full.side_effect = lambda: self.elapsed < 1
        result = self.perform("CHAINSAW_HOLD", "l4_chisa_burst")
        self.assertTrue(result.verified)
        self.assertAlmostEqual(result.cv_metrics["hold_s"], 4.2)
        self.char.task.mouse_up.assert_called_once()

    def test_chisa_chainsaw_does_not_treat_already_empty_forte_as_finisher(self):
        self.char.is_con_full.return_value = False
        self.char.is_forte_full.return_value = False
        result = self.perform("CHAINSAW_HOLD", "l4_chisa_burst")
        self.assertFalse(result.verified)
        self.assertAlmostEqual(result.cv_metrics["hold_s"], 4.8)
        self.char.task.mouse_up.assert_called_once()

    def test_yangyang_heavies_release_and_settle(self):
        for action, max_duration in (("CANG_HEAVY", 1.50), ("YU_HEAVY", 1.85)):
            with self.subTest(action=action):
                self.elapsed = 0.0
                self.char.task.mouse_down.reset_mock()
                self.char.task.mouse_up.reset_mock()
                result = self.perform(action, "o6_yangyang_burst")
                self.assertFalse(result.verified)
                self.assertAlmostEqual(result.cv_metrics["hold_s"], max_duration)
                self.assertFalse(result.cv_metrics["forte_before"])
                self.assertFalse(result.cv_metrics["forte_after"])
                self.assertFalse(result.cv_metrics["airborne_after"])
                self.char.task.mouse_down.assert_called_once_with()
                self.char.task.mouse_up.assert_called_once_with()
                self.assertEqual(self.char.sleep.call_args_list[-1], call(0.1, check_combat=False))

    def test_yangyang_heavies_stop_early_on_forte_loss_airborne_or_concerto(self):
        # CANG_HEAVY stops once forte is consumed at/after min_duration (1.25s).
        self.elapsed = 0.0
        self.char.is_forte_full.side_effect = lambda: self.elapsed < 1.3
        result = self.perform("CANG_HEAVY", "o6_yangyang_burst")
        self.assertFalse(result.verified)
        self.assertAlmostEqual(result.cv_metrics["hold_s"], 1.3)
        self.assertTrue(result.cv_metrics["forte_before"])
        self.assertFalse(result.cv_metrics["forte_after"])

        # YU_HEAVY stops once airborne at/after min_duration (1.55s).
        self.elapsed = 0.0
        self.char.is_forte_full.side_effect = None
        self.char.is_forte_full.return_value = True
        self.char.flying.side_effect = lambda: self.elapsed >= 1.6
        result = self.perform("YU_HEAVY", "o6_yangyang_burst")
        self.assertFalse(result.verified)
        self.assertAlmostEqual(result.cv_metrics["hold_s"], 1.6)
        self.assertTrue(result.cv_metrics["airborne_after"])

        # Full concerto stops immediately once min_duration is reached.
        self.elapsed = 0.0
        self.char.flying.side_effect = None
        self.char.flying.return_value = False
        self.char.is_con_full.return_value = True
        result = self.perform("CANG_HEAVY", "o6_yangyang_burst")
        self.assertAlmostEqual(result.cv_metrics["hold_s"], 1.3)

    def test_yangyang_heavies_release_and_settle_on_exception(self):
        for action in ("CANG_HEAVY", "YU_HEAVY"):
            with self.subTest(action=action):
                self.elapsed = 0.0
                self.char.task.mouse_up.reset_mock()
                self.char.sleep.reset_mock()
                self.char.sleep.side_effect = (RuntimeError("cancelled"), None)
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    self.perform(action, "o6_yangyang_burst")
                self.char.task.mouse_up.assert_called_once()
                self.assertEqual(self.char.sleep.call_args_list[-1], call(0.1, check_combat=False))

    def test_yangyang_three_normals_honors_min_duration_even_when_concerto_full(self):
        self.elapsed = 0.0
        self.char.is_con_full.return_value = True
        result = self.perform("3A", "l5_yangyang_burst")
        self.assertTrue(result.verified)
        self.assertTrue(result.cv_metrics["con_full"])
        self.assertAlmostEqual(self.elapsed, 0.9)
        self.assertEqual(self.char.click.call_count, 9)

    def test_yangyang_e_confirms_concerto_without_cooldown(self):
        self.char.resonance_available.return_value = True
        self.char.get_current_con.side_effect = (0.0, 0.06)
        with patch.object(BaseChar, "click_resonance") as repeat_cast:
            result = self.perform("E", "o1_yangyang_e")
        self.assertTrue(result.verified)
        self.assertTrue(result.cv_metrics["ready_before"])
        repeat_cast.assert_not_called()
        self.char.send_resonance_key.assert_called_once_with()
        self.char.record_resonance_use.assert_called_once_with()
        self.assertEqual(self.char.task.wait_until.call_count, 1)

    def test_yangyang_enhanced_e_sends_once_after_readiness_timeout(self):
        self.char.resonance_available.return_value = False
        result = self.perform("ENHANCED_E", "o6_yangyang_burst")
        self.assertFalse(result.verified)
        self.assertFalse(result.cv_metrics["ready_before"])
        self.assertEqual(result.cv_metrics["presses"], 2)
        self.assertEqual(self.char.send_resonance_key.call_count, 2)
        self.char.record_resonance_use.assert_called_once_with()
        self.assertEqual([c.kwargs for c in self.char.task.wait_until.call_args_list], [
            {"time_out": 0.45, "settle_time": 0},
            {"time_out": 0.20, "settle_time": 0},
            {"time_out": 0.22, "settle_time": 0},
        ])

    def test_yangyang_e_ignores_state_change_without_team_hud(self):
        self.char.resonance_available.return_value = True
        self.char.task.in_team.return_value = (False, None, None)
        self.char.get_current_con.side_effect = (0.0, 0.06)
        result = self.perform("E", "o1_yangyang_e")
        self.assertFalse(result.verified)
        self.assertEqual(self.char.get_current_con.call_count, 1)

    def test_suisui_liberation_waits_for_transient_readiness_before_cast(self):
        self.char.has_cd.return_value = False
        self.char.liberation_available.side_effect = (None, True, True)
        with patch.object(BaseChar, "click_liberation", side_effect=lambda char, **kw: char.liberation_available()):
            result = self.perform("R", "l3_suisui_4aqr")
        self.assertTrue(result.verified)
        self.assertIsNone(result.recovery_used)
        self.char.task.wait_until.assert_called_once_with(self.char.liberation_available, time_out=0.5, settle_time=0)
        self.char.click.assert_not_called()
        self.char.task.send_key.assert_not_called()

    def test_liberation_retries_once_when_still_available_after_failed_cast(self):
        self.char.flying.return_value = False
        self.char.has_cd.return_value = False
        self.char.liberation_available.return_value = True
        with patch.object(BaseChar, "click_liberation", side_effect=(False, True)) as cast:
            result = self.perform("R", "l2_chisa_era", MODE_STRICT_TRACE)
        self.assertTrue(result.verified)
        self.assertEqual(cast.call_count, 2)
        self.char.sleep.assert_called_once_with(0.25)

    def test_all_liberations_attempt_in_strict_mode_without_topup(self):
        self.char.liberation_available.return_value = False
        with patch.object(BaseChar, "click_liberation", return_value=False) as cast:
            for actions, role in ((SUISUI_ACTIONS, "Suisui"), (CHISA_ACTIONS, "Chisa"),
                                  (YANGYANG_SP_ACTIONS, "YangYangSp")):
                with self.subTest(role=role):
                    result = actions[role, "R"](self.char, stage=None, mode=MODE_STRICT_TRACE,
                                                recovery_policy=SPEC.recovery_policy)
                    self.assertFalse(result.verified)
                    self.assertIsNone(result.recovery_used)
            self.assertEqual(cast.call_args_list, [call(self.char, send_click=False, click_f=False)] * 3)
        self.char.click.assert_not_called()
        self.char.continues_normal_attack.assert_not_called()

    def test_bounded_recovery_tops_up_until_ready(self):
        self.char.task.in_liberation = False
        self.char.has_cd.return_value = False
        self.char.liberation_available.side_effect = (False, False, True, True)
        with patch.object(BaseChar, "click_liberation", return_value=True) as cast:
            result = self.perform("R", "l2_chisa_era", MODE_BOUNDED_RECOVERY)
        self.char.click.assert_called_once_with()
        cast.assert_called_once_with(self.char, send_click=False, click_f=False)
        self.assertTrue(result.verified)
        self.assertEqual(result.recovery_used, "liberation_low_energy")

    def test_bounded_recovery_respects_policy_and_timeout(self):
        self.char.task.in_liberation = False
        self.char.has_cd.return_value = False
        self.char.liberation_available.return_value = False
        with patch.object(BaseChar, "click_liberation", return_value=False):
            denied = self.perform("R", "l3_suisui_4aqr", MODE_BOUNDED_RECOVERY, RecoveryPolicy())
            self.char.click.assert_not_called()
            self.assertIsNone(denied.recovery_used)
            allowed = self.perform("R", "l3_suisui_4aqr", MODE_BOUNDED_RECOVERY)
        self.assertAlmostEqual(self.elapsed, 5.0)
        self.assertFalse(allowed.verified)
        self.assertEqual(allowed.recovery_used, "liberation_low_energy")


class TestYqsHandoff(unittest.TestCase):
    def setUp(self):
        self.elapsed = 0.0
        self.active = 0
        self.inputs = Mock()
        self.current = SimpleNamespace(name="Suisui", index=0, click=self.inputs.click,
                                       sleep=self.advance_time, switch_out=Mock())
        self.target = SimpleNamespace(name="Chisa", index=1, intro_motion_freeze_duration=0.5)
        self.task = Mock()
        self.task.chars = [self.current, self.target]
        self.task.in_team.side_effect = lambda: (True, self.active, 2)
        self.task.is_con_full.return_value = False
        self.task.send_key = self.inputs.send_key
        self.inputs.send_key.side_effect = self.switch_slot
        self.io = LiveAxisIO(self.task)
        self.io.now = lambda: self.elapsed

    def advance_time(self, seconds):
        self.elapsed += seconds

    def switch_slot(self, key):
        self.active = key - 1

    def handoff(self, engine_mode=MODE_BOUNDED_RECOVERY, policy=SPEC.recovery_policy, *, mode="outro"):
        return self.io.handoff("Suisui", "Chisa", mode, engine_mode=engine_mode,
                               recovery_policy=policy, stage=STAGES["o4_suisui_4aqr"])

    def test_bounded_outro_tops_up_then_switches_to_requested_slot(self):
        self.task.is_con_full.side_effect = lambda: self.elapsed >= 0.2
        result = self.handoff()
        self.assertEqual(self.inputs.mock_calls, [call.click(), call.click(), call.send_key(2)])
        self.assertTrue(result.verified)
        self.assertTrue(result.outro_confirmed)
        self.assertEqual(result.recovery_used, "outro_missing_concerto")

    def test_bounded_outro_timeout_still_switches_and_records_recovery(self):
        policy = RecoveryPolicy({"outro_missing_concerto": {
            "action": "topup_normal", "preserve_order": True, "max_seconds": 0.25,
        }})
        result = self.handoff(policy=policy)
        self.assertAlmostEqual(self.elapsed, 0.25)
        self.assertEqual(self.inputs.mock_calls, [call.click()] * 3 + [call.send_key(2)])
        self.assertFalse(result.verified)
        self.assertFalse(result.outro_confirmed)
        self.assertEqual(result.recovery_used, "outro_missing_concerto")

    def test_strict_outro_and_bounded_short_swap_keep_declared_inputs(self):
        for engine_mode, mode in ((MODE_STRICT_TRACE, "outro"), (MODE_BOUNDED_RECOVERY, "short_swap")):
            with self.subTest(engine_mode=engine_mode, mode=mode):
                self.active = 0
                self.inputs.reset_mock()
                result = self.handoff(engine_mode, mode=mode)
                self.assertEqual(self.inputs.mock_calls, [call.send_key(2)])
                self.assertIsNone(result.recovery_used)

    def test_bounded_outro_rejects_unauthorized_recovery(self):
        valid = {"action": "topup_normal", "preserve_order": True, "max_seconds": 0.25}
        for override in ({"action": "other"}, {"preserve_order": 1}, {"max_seconds": float("inf")},
                         {"max_seconds": 0}, {"max_seconds": True}):
            with self.subTest(override=override):
                self.active = 0
                self.inputs.reset_mock()
                result = self.handoff(policy=RecoveryPolicy({"outro_missing_concerto": valid | override}))
                self.assertEqual(self.inputs.mock_calls, [call.send_key(2)])
                self.assertFalse(result.verified)
                self.assertIsNone(result.recovery_used)


class TestYqsImport(unittest.TestCase):
    def test_import_routes_all_slot_orders_and_falls_back_outside_team(self):
        self.addCleanup(clear_team_cache)
        with TemporaryDirectory() as tmp:
            result = import_team_source(TEAM_DIR, root=tmp)
            self.assertTrue(result["active"])
            self.assertTrue(result["has_axis_spec"])
            self.assertEqual(result["team_key"], "Chisa__Suisui__YangYangSp")
            folder = Path(result["target_dir"])
            self.assertEqual((folder / SPEC_PATH.name).read_bytes(), SPEC_PATH.read_bytes())
            imported = load_team_classes(SPEC.team, folder)
            for labels in permutations(TEAM_LABELS):
                with self.subTest(labels=labels):
                    task = FakeTask()
                    builtins = [type(c) for c in _make_builtin_party(task, labels)]
                    apply_team_char_classes(task, root=tmp, enabled=True)
                    for index, (char, native) in enumerate(zip(task.chars, builtins)):
                        self.assertIs(type(char), imported[native.__name__])
                        self.assertIsInstance(char, native)
                        self.assertIsNot(type(char), native)
                        self.assertEqual((char.index, char.is_current_char), (index, index == 0))
                        self.assertEqual(char.axis_spec.sha256, FROZEN_SHA)

            task = FakeTask()
            _make_builtin_party(task, TEAM_LABELS)
            apply_team_char_classes(task, root=tmp, enabled=True)
            custom = task.chars[0]
            outside_task = FakeTask()
            _make_builtin_party(outside_task, TEAM_LABELS[:2] + (Labels.char_carlotta,))
            task.chars[-1] = outside_task.chars[-1]
            with patch.object(NativeYangYangSp, "do_perform") as fallback:
                custom.do_perform()
                fallback.assert_called_once_with()
            apply_team_char_classes(task, root=tmp, enabled=True)
            self.assertIs(type(task.chars[0]), NativeYangYangSp)

    def test_imported_runtime_reads_local_toml_and_honors_mode_override(self):
        self.addCleanup(clear_team_cache)
        with TemporaryDirectory() as tmp:
            folder = Path(import_team_source(TEAM_DIR, root=tmp)["target_dir"])
            local_spec = folder / SPEC_PATH.name
            local_spec.write_text(local_spec.read_text(encoding="utf-8") + "\n# hot reload\n", encoding="utf-8")
            task = FakeTask()
            _make_builtin_party(task, TEAM_LABELS)
            apply_team_char_classes(task, root=tmp, enabled=True)
            char = task.chars[0]
            self.assertNotEqual(char.axis_spec.sha256, FROZEN_SHA)
            with patch.dict("os.environ", {"OKWW_YQS_ENGINE_MODE": MODE_STRICT_TRACE}):
                self.assertEqual(char._axis_runtime().engine.mode, MODE_STRICT_TRACE)
                char.reset_state()
                task._yqs_engine_mode = MODE_BOUNDED_RECOVERY
                runtime = char._axis_runtime()
                self.assertEqual(runtime.engine.mode, MODE_BOUNDED_RECOVERY)
                self.assertEqual(runtime.io._actions, ACTIONS)
                self.assertIs(runtime, task.chars[1]._axis_runtime())
            char.reset_state()
            del task._yqs_engine_mode
            with patch.dict("os.environ", {"OKWW_YQS_ENGINE_MODE": MODE_BOUNDED_RECOVERY}):
                self.assertEqual(char._axis_runtime().engine.mode, MODE_BOUNDED_RECOVERY)


if __name__ == "__main__":
    unittest.main()
