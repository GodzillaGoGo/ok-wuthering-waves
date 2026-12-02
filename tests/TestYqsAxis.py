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
from src.teams.chars import CHISA_ACTIONS, SUISUI_ACTIONS, YANGYANG_SP_ACTIONS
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
        for module in ("suisui", "chisa"):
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
        self.char.continues_normal_attack.assert_called_once_with(1.1)
        self.assertFalse(result.verified)
        self.assertEqual(result.cv_metrics, {"forte2": True, "forte3": False})

    def test_suisui_four_normals_stop_when_forte3_lights(self):
        self.char.forte3_available.side_effect = (False, True)
        result = self.perform("4A", "o4_suisui_4aqr")
        self.char.click.assert_called_once_with()
        self.assertEqual(self.char.forte3_available.call_count, 2)
        self.assertTrue(result.verified)
        self.assertEqual(result.cv_metrics, {"forte3": True})

    def test_suisui_four_normals_timeout(self):
        self.char.forte3_available.return_value = False
        result = self.perform("4A", "l3_suisui_4aqr")
        self.assertFalse(result.verified)
        self.assertEqual(result.reason, "suisui forte3 not confirmed")
        self.assertEqual(result.cv_metrics, {"forte3": False})
        self.assertAlmostEqual(self.elapsed, 3.2)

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

    def test_chisa_burst_two_normals_stop_at_forte(self):
        self.char.is_forte_full.side_effect = (False, True)
        self.assertTrue(self.perform("2A", "l4_chisa_burst").verified)
        self.char.click.assert_called_once_with()

    def test_chisa_enhanced_e_lands_holds_and_confirms_transition(self):
        self.char.flying.return_value = True
        self.char.is_forte_full.side_effect = (True, False)
        self.char.resonance_available.return_value = True
        self.char.task.in_team.return_value = (True, 0, None)
        self.char.task.wait_until.side_effect = lambda predicate, **kwargs: predicate()
        result = self.perform("ENHANCED_E", "o5_chisa_burst")
        self.assertTrue(result.verified)
        self.assertFalse(result.cv_metrics["forte_full"])
        self.char.wait_down.assert_called_once_with(click=False)
        self.char.send_resonance_key.assert_called_once_with(down_time=1.2)
        self.char.click.assert_not_called()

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
        self.assertAlmostEqual(result.cv_metrics["hold_s"], 2.2)
        self.char.task.mouse_up.assert_called_once()

    def test_chisa_chainsaw_does_not_treat_already_empty_forte_as_finisher(self):
        self.char.is_con_full.return_value = False
        self.char.is_forte_full.return_value = False
        result = self.perform("CHAINSAW_HOLD", "l4_chisa_burst")
        self.assertFalse(result.verified)
        self.assertAlmostEqual(result.cv_metrics["hold_s"], 3.8)
        self.char.task.mouse_up.assert_called_once()

    def test_yangyang_heavies_release_and_settle(self):
        for action, duration in (("CANG_HEAVY", 1.2), ("YU_HEAVY", 1.3)):
            with self.subTest(action=action):
                self.char.reset_mock()
                self.assertFalse(self.perform(action, "o6_yangyang_burst").verified)
                self.assertEqual(self.char.mock_calls, [
                    call.task.mouse_down(), call.sleep(duration), call.task.mouse_up(),
                    call.sleep(0.1, check_combat=False),
                ])

    def test_yangyang_heavies_release_and_settle_on_exception(self):
        for action in ("CANG_HEAVY", "YU_HEAVY"):
            with self.subTest(action=action):
                self.char.reset_mock()
                self.char.sleep.side_effect = (RuntimeError("cancelled"), None)
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    self.perform(action, "o6_yangyang_burst")
                self.char.task.mouse_up.assert_called_once()
                self.assertEqual(self.char.mock_calls[-1], call.sleep(0.1, check_combat=False))

    def test_yangyang_enhanced_e_requires_ready_and_cooldown_evidence(self):
        self.char.task.wait_until.side_effect = lambda predicate, **kwargs: predicate()
        self.char.resonance_available.side_effect = (False, True, False)
        with patch.object(BaseChar, "click_resonance", return_value=(True, 0.2, False)) as cast:
            self.assertFalse(self.perform("ENHANCED_E", "o6_yangyang_burst").verified)
            cast.assert_not_called()
            self.assertTrue(self.perform("ENHANCED_E", "o6_yangyang_burst").verified)
            cast.assert_called_once_with(self.char, send_click=False, click_f=False)
        self.assertEqual(self.char.task.wait_until.call_args.kwargs["time_out"], 0.6)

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
        self.char.liberation_available.side_effect = (False, False, True)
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
