"""Offline acceptance tests for the shared custom-team axis framework."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.char.BaseChar import BaseChar, SwitchPriority
from src.teams.chars import LiveAxisIO
from src.teams.framework import (
    MODE_BOUNDED_RECOVERY,
    MODE_STRICT_TRACE,
    ActionResult,
    AxisEngine,
    AxisSpecError,
    HandoffResult,
    TelemetryCollector,
    load_axis_spec,
    parse_axis_spec,
    sample_hud_state,
)
from src.teams.framework.role_adapter import TeamAxisRuntime, build_priority_guard, make_axis_role_mixin
from src.teams.framework.verifier import AxisDriftError, RecordedTraceIO, assert_no_axis_drift, verify_run_events


AXIS = """\
schema_version = 1
team = ["Carlotta", "Zhezhi", "ShoreKeeper"]
spec_version = "1.0"
locked = true
source = "测试轴"

[recovery_policy.confirm_e]
attempts = 1

[[opener]]
id = "opening"
actor = "Carlotta"
actions = ["A1", "E"]
next_actor = "Zhezhi"
handoff = "short_swap"
timing_budget_s = [0.5, 2.0]
preconditions = { tags = ["ready"] }

[[loop]]
id = "builder"
actor = "Zhezhi"
actions = ["Q", "E"]
next_actor = "ShoreKeeper"
handoff = "outro"

[[loop]]
id = "support"
actor = "ShoreKeeper"
actions = ["R"]
next_actor = "Carlotta"
handoff = "short_swap"

[[loop]]
id = "damage"
actor = "Carlotta"
actions = ["Z", "E"]
next_actor = "Zhezhi"
handoff = "outro"
"""


def events_of(events, kind):
    return [event for event in events if event["event"] == kind]


class TestAxisSpec(unittest.TestCase):
    def test_load_normalizes_all_roles_and_hashes_utf8_with_lf(self):
        alias = AXIS.replace("ShoreKeeper", "shorekeeper")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "axis_spec.toml"
            path.write_bytes(alias.replace("\n", "\r\n").encode("utf-8"))
            spec = load_axis_spec(path)
        self.assertEqual(spec.team, ("Carlotta", "Zhezhi", "ShoreKeeper"))
        self.assertEqual(spec.loop[0].next_actor, spec.loop[1].actor)
        self.assertEqual(spec.loop[1].actor, "ShoreKeeper")
        self.assertEqual(spec.sha256, sha256(alias.encode("utf-8")).hexdigest())
        self.assertEqual(spec.short_sha, spec.sha256[:12])

    def test_metadata_is_immutable_and_missing_recovery_is_safe(self):
        spec = parse_axis_spec(AXIS, resolve_names=False)
        self.assertEqual(spec.opener[0].preconditions["tags"], ("ready",))
        with self.assertRaises(TypeError):
            spec.opener[0].preconditions["tags"] = []
        with self.assertRaises(TypeError):
            spec.recovery_policy.get("confirm_e")["attempts"] = 5
        self.assertIsNone(spec.recovery_policy.get("missing"))

    def test_parser_can_run_with_only_standard_library(self):
        path = Path(__file__).resolve().parents[1] / "src/teams/framework/spec.py"
        with patch.dict("sys.modules", {"src.teams.loader": None}):
            standalone = runpy.run_path(str(path))
            spec = standalone["parse_axis_spec"](AXIS, resolve_names=False)
        self.assertEqual(spec.opener[0].id, "opening")

    def test_invalid_contracts(self):
        for old, new, error in (
            ('["Carlotta", "Zhezhi", "ShoreKeeper"]', '["Carlotta", "Zhezhi"]', "three distinct"),
            ('["Carlotta", "Zhezhi", "ShoreKeeper"]', '["Carlotta", "Zhezhi", "Carlotta"]', "three distinct"),
            ('next_actor = "Zhezhi"', 'next_actor = "Carlotta"', "discontinuous"),
            ('next_actor = "ShoreKeeper"', 'next_actor = "Guest"', "belong"),
            ('handoff = "short_swap"', 'handoff = "invalid"', "short_swap or outro"),
            ('id = "builder"', 'id = "opening"', "duplicate stage"),
            ('[0.5, 2.0]', '[3.0, 2.0]', "timing_budget_s"),
            ('[0.5, 2.0]', '[0.5, inf]', "timing_budget_s"),
            ('[0.5, 2.0]', '[false, 2.0]', "timing_budget_s"),
            ('["A1", "E"]', '[""]', "actions"),
            ('schema_version = 1', 'schema_version = true', "schema_version"),
        ):
            with self.subTest(new=new), self.assertRaisesRegex(AxisSpecError, error):
                parse_axis_spec(AXIS.replace(old, new, 1), resolve_names=False)

    def test_loop_must_close(self):
        with self.assertRaisesRegex(AxisSpecError, "'damage' -> 'builder'"):
            parse_axis_spec(AXIS.rsplit('next_actor = "Zhezhi"', 1)[0]
                            + 'next_actor = "Carlotta"\nhandoff = "outro"\n', resolve_names=False)


class TestAxisEngine(unittest.TestCase):
    def setUp(self):
        self.spec = parse_axis_spec(AXIS, resolve_names=False)
        self.telemetry = TelemetryCollector(run_dir=None)

    def run_engine(self, io=None, **options):
        io = RecordedTraceIO(durations={("opening", "Carlotta", "A1"): 1.0}) if io is None else io
        engine = AxisEngine(self.spec, self.telemetry, **options)
        for _ in range(10):
            if engine.finished:
                break
            engine.step(io)
        self.assertTrue(engine.finished)
        return engine, io

    def test_strict_trace_runs_opener_then_two_cycles(self):
        engine, io = self.run_engine(cycle_limit=2)
        events = self.telemetry.events
        self.assertEqual(events[0]["mode"], MODE_STRICT_TRACE)
        self.assertEqual([e["stage_id"] for e in events_of(events, "stage_begin")],
                         ["opening", "builder", "support", "damage", "builder", "support", "damage"])
        self.assertEqual(events[-1]["completed_cycles"], 2)
        self.assertEqual(events[-1]["status"], "completed")
        self.assertEqual(events_of(events, "action_exec")[0]["telemetry_before"], {"actor": "Carlotta"})
        self.assertEqual(len(io.handoffs), 7)
        self.assertIsNone(engine.expected_actor)
        self.assertTrue(verify_run_events(self.spec, events)["passed"])

    def test_strict_records_failure_and_rejects_both_recovery_claims_without_reordering(self):
        io = RecordedTraceIO(
            action_results={
                ("opening", "Carlotta", "A1"): ActionResult(False, "resource insufficient"),
                ("opening", "Carlotta", "E"): ActionResult(True, recovery_used="confirm_e"),
            },
            handoff_results={
                ("opening", "Carlotta", "Zhezhi", "short_swap"): HandoffResult(True, recovery_used="confirm_e"),
            },
        )
        engine, _ = self.run_engine(io, scope="opener_only")
        self.assertEqual(io.actions, [("opening", "Carlotta", "A1"), ("opening", "Carlotta", "E")])
        self.assertEqual(io.handoffs, [("opening", "Carlotta", "Zhezhi", "short_swap")])
        self.assertEqual(engine.unverified_count, 3)
        self.assertEqual(engine.failure_categories, {"action:A1": 1, "policy_violation": 2})
        self.assertEqual(len(events_of(self.telemetry.events, "policy_violation")), 2)
        self.assertFalse(verify_run_events(self.spec, self.telemetry.events, require_all_verified=False)["passed"])

    def test_bounded_recovery_allows_only_declared_keys(self):
        class PolicyAwareIO(RecordedTraceIO):
            def execute_action(self, actor, action, *, mode, recovery_policy, stage):
                if action == "E":
                    key = "confirm_e" if recovery_policy.get("confirm_e") else None
                    self.action_results[stage.id, actor, action] = ActionResult(True, recovery_used=key)
                return super().execute_action(actor, action, mode=mode, recovery_policy=recovery_policy, stage=stage)

        io = PolicyAwareIO(action_results={
            ("opening", "Carlotta", "A1"): ActionResult(True, recovery_used="extra_attack"),
        })
        engine, _ = self.run_engine(io, mode=MODE_BOUNDED_RECOVERY, scope="opener_only")
        unlisted, listed = events_of(self.telemetry.events, "action_exec")
        self.assertFalse(unlisted["verified"])
        self.assertTrue(listed["verified"])
        self.assertEqual(listed["recovery_used"], "confirm_e")
        self.assertEqual(engine.unverified_count, 1)

    def test_scopes_and_reset(self):
        for options, expected_phase, expected in (
            ({"scope": "opener_only"}, "opener", "opening"),
            ({"cycle_limit": 0}, "opener", "opening"),
            ({"scope": "single_stage", "target_stage_id": "support"}, "loop", "support"),
        ):
            with self.subTest(options=options):
                self.telemetry = TelemetryCollector(run_dir=None)
                engine, io = self.run_engine(**options)
                engine.step(io)
                begin, = events_of(self.telemetry.events, "stage_begin")
                self.assertEqual((begin["phase"], begin["stage_id"]), (expected_phase, expected))
                self.assertEqual(engine.completed_cycles, 0)
                self.assertTrue(verify_run_events(self.spec, self.telemetry.events)["passed"])
                engine.reset()
                self.assertEqual(self.telemetry.events, [])
                self.assertIsNotNone(engine.expected_actor)
                self.assertFalse(engine.finished)

    def test_over_budget_is_reported(self):
        io = RecordedTraceIO(durations={("opening", "Carlotta", "E"): 3.0})
        self.run_engine(io, scope="opener_only")
        end, = events_of(self.telemetry.events, "stage_end")
        self.assertTrue(end["over_budget"])
        self.assertEqual(end["verdict"], "FAIL")

    def test_missing_or_faulting_samples_do_not_interrupt_dispatch(self):
        class BrokenHUD(RecordedTraceIO):
            def sample_state(self, actor):
                if not self.actions:
                    raise RuntimeError("HUD missing")
                return None

        _, io = self.run_engine(BrokenHUD(), scope="opener_only")
        self.assertEqual(len(io.actions), 2)
        self.assertEqual(len(io.handoffs), 1)
        action, _ = events_of(self.telemetry.events, "action_exec")
        self.assertEqual((action["telemetry_before"], action["telemetry_after"]), ({}, {}))

    def test_fault_releases_inputs_preserves_exception_and_terminates(self):
        class FaultIO(RecordedTraceIO):
            def execute_action(self, *args, **kwargs):
                raise RuntimeError("dispatch failure")

            def release_inputs(self):
                super().release_inputs()
                raise RuntimeError("release failure")

        io = FaultIO()
        engine = AxisEngine(self.spec, self.telemetry)
        with self.assertRaisesRegex(RuntimeError, "dispatch failure"):
            engine.step(io)
        self.assertTrue(engine.finished)
        self.assertTrue(io.released)
        self.assertEqual(self.telemetry.events[-2]["event"], "stage_fault")
        self.assertEqual(self.telemetry.events[-1]["status"], "faulted")

    def test_drift_guard_detects_reordering_missing_extra_and_wrong_handoff(self):
        self.assertTrue(assert_no_axis_drift(self.spec, loops=2))
        stage = self.spec.opener[0]
        for changed in (
            replace(stage, actions=stage.actions[::-1]),
            replace(stage, actions=stage.actions[:1]),
            replace(stage, actions=stage.actions + ("Q",)),
            replace(stage, handoff="outro"),
        ):
            def factory(spec, **kwargs):
                return AxisEngine(replace(spec, opener=(changed,)), **kwargs)

            with self.subTest(changed=changed), self.assertRaisesRegex(AxisDriftError, "dispatch #"):
                assert_no_axis_drift(self.spec, engine_factory=factory)

    def test_audit_distinguishes_unverified_from_drift_and_detects_truncation(self):
        io = RecordedTraceIO(
            action_results={("opening", "Carlotta", "E"): ActionResult(False)},
            durations={("opening", "Carlotta", "E"): 1.0},
        )
        self.run_engine(io, cycle_limit=2)
        events = json.loads(json.dumps(self.telemetry.events))
        proof = verify_run_events(self.spec, events)
        self.assertFalse(proof["passed"])
        self.assertEqual(proof["drift_errors"], [])
        self.assertEqual(proof["unverified"][0]["action"], "E")
        self.assertEqual(proof["completed_cycles"], 2)
        self.assertTrue(verify_run_events(self.spec, events, require_all_verified=False)["passed"])
        self.assertFalse(verify_run_events(self.spec, events[:-1], require_all_verified=False)["passed"])
        handoff = events_of(events, "handoff_exec")[-1]
        handoff["mode"] = "short_swap"
        changed = verify_run_events(self.spec, events, require_all_verified=False)
        self.assertTrue(changed["drift_errors"])
        self.assertEqual(changed["completed_cycles"], 1)


class TestTelemetry(unittest.TestCase):
    def test_hud_reads_missing_and_failing_properties_independently(self):
        class Char:
            name, index = "Carlotta", 2

            def get_current_con(self):
                raise RuntimeError("unreadable")

            def liberation_available(self):
                return False

        state = sample_hud_state(Char())
        self.assertEqual((state["actor"], state["slot"]), ("Carlotta", 2))
        self.assertIsNone(state["concerto"])
        self.assertIsNone(state["e_cd"])
        self.assertIs(state["r_ready"], False)

    def test_writes_jsonl_and_limits_roi_by_category_and_total(self):
        import cv2
        import numpy as np

        with TemporaryDirectory() as folder:
            path = Path(folder)
            collector = TelemetryCollector("offline", run_dir=path)
            collector.emit("run_start", source="测试")
            frame = np.zeros((720, 1280, 3), np.uint8)
            frame[570:, 744:, 2] = 255
            shot = collector.save_failure_roi(frame, "first", "opening", {"confidence": 0.4})
            self.assertIsNotNone(shot)
            self.assertEqual(shot["cv_metrics"], {"confidence": 0.4})
            self.assertTrue((path / shot["full_path"]).is_file())
            roi = cv2.imdecode(np.frombuffer((path / shot["roi_path"]).read_bytes(), dtype=np.uint8),
                               cv2.IMREAD_COLOR)
            self.assertLess(roi.shape[0] * roi.shape[1], frame.shape[0] * frame.shape[1])
            self.assertGreater(int(roi[:, :, 2].max()), 0)
            self.assertIsNone(collector.save_failure_roi(frame, "first", "builder"))
            for index in range(3):
                self.assertIsNotNone(collector.save_failure_roi(frame[:1, :1], str(index),
                                                                "support", save_full=False))
            self.assertIsNone(collector.save_failure_roi(frame, "fifth", "support"))
            self.assertEqual(len(list(path.glob("*_roi.png"))), 4)
            self.assertEqual([r["reason"] for r in events_of(collector.events, "roi_skipped")],
                             ["duplicate_category", "capture_limit"])
            rows = [json.loads(line) for line in (path / "axis-events.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows, collector.events)
            self.assertEqual([r["seq"] for r in rows], list(range(1, len(rows) + 1)))

    def test_missing_cv_or_frame_records_skip(self):
        with TemporaryDirectory() as folder:
            collector = TelemetryCollector(run_dir=Path(folder))
            with patch.dict("sys.modules", {"cv2": None}):
                self.assertIsNone(collector.save_failure_roi(object(), "missing_cv", "opening"))
            self.assertIsNone(collector.save_failure_roi(None, "missing_frame", "opening"))
            self.assertEqual(len(events_of(collector.events, "roi_skipped")), 2)
            self.assertEqual(list(Path(folder).glob("*.png")), [])


class NativeRole:
    def __init__(self, task, name):
        self.task, self.name = task, name
        self.calls = []

    def get_switch_priority(self, **kwargs):
        self.calls.append(("priority", kwargs))
        return SwitchPriority.HIGH

    def do_perform(self):
        return "native"

    def reset_state(self):
        self.calls.append("reset")

    def on_combat_end(self, chars):
        self.calls.append("end")


class TestRoleAdapter(unittest.TestCase):
    def setUp(self):
        self.spec = parse_axis_spec(AXIS, resolve_names=False)
        self.mixin = make_axis_role_mixin(self.spec, io_factory=lambda task: RecordedTraceIO(),
                                          telemetry_factory=lambda: TelemetryCollector(run_dir=None),
                                          cycle_limit=1)

        class Role(self.mixin, NativeRole):
            pass

        self.role = Role
        self.task = SimpleNamespace(chars=[])
        self.task.chars = [Role(self.task, name) for name in self.spec.team]

    def test_switch_priorities_use_axis_only_when_target_team_matches(self):
        first, next_role, third = self.task.chars
        self.assertEqual(build_priority_guard(first, first.name, self.spec.team), SwitchPriority.MUST)
        self.assertEqual(build_priority_guard(next_role, first.name, self.spec.team), SwitchPriority.NO)
        self.assertEqual(first.get_switch_priority(), SwitchPriority.MUST)
        first.do_perform()
        self.assertEqual(next_role.get_switch_priority(), SwitchPriority.MUST)
        self.task.chars = [first, next_role, NativeRole(self.task, "Guest")]
        self.assertEqual(third.get_switch_priority(current_char=first, has_intro=True), SwitchPriority.HIGH)
        self.assertEqual(third.calls[-1], ("priority", dict(current_char=first, has_intro=True, target_low_con=False)))
        self.assertEqual(first.do_perform(), "native")

    def test_roster_identity_and_native_lifecycle_reset_the_runtime(self):
        first, second, _ = self.task.chars
        original = first._axis_runtime()
        self.assertIs(original, second._axis_runtime())
        first.do_perform()
        self.task.chars[1] = self.role(self.task, second.name)
        refreshed = first._axis_runtime()
        self.assertIsNot(refreshed, original)
        self.assertEqual(refreshed.expected_actor, first.name)
        first.on_combat_end(self.task.chars)
        self.assertEqual(first.calls[-1], "end")
        self.assertIsNot(first._axis_runtime(), refreshed)
        active = first._axis_runtime()
        first.reset_state()
        self.assertEqual(first.calls[-1], "reset")
        self.assertIsNot(first._axis_runtime(), active)

    def test_two_tasks_keep_separate_engine_and_evidence_state(self):
        other = SimpleNamespace(chars=[])
        other.chars = [self.role(other, name) for name in self.spec.team]
        first = self.task.chars[0]
        first.do_perform()
        original = first._axis_runtime()
        separate = other.chars[0]._axis_runtime()
        self.assertIsNot(original.io, separate.io)
        self.assertTrue(original.engine.telemetry.events)
        self.assertEqual(separate.engine.telemetry.events, [])
        self.assertEqual(separate.expected_actor, first.name)


class TestLiveAxisIO(unittest.TestCase):
    def setUp(self):
        self.spec = parse_axis_spec(AXIS, resolve_names=False)
        self.task = SimpleNamespace(active=0, inputs=[])
        self.task.chars = [SimpleNamespace(name=name, index=index, is_current_char=index == 0,
                                           is_con_full=lambda: False, get_current_con=lambda: .4,
                                           switch_out=lambda **kwargs: None,
                                           intro_motion_freeze_duration=.5)
                           for index, name in enumerate(self.spec.team)]
        self.task.in_team = lambda: (True, self.task.active, 3)

        def send_key(key):
            self.task.inputs.append(key)
            self.task.active = key - 1

        self.task.send_key = send_key
        self.task.next_frame = lambda: None
        self.task._apply_intro_flags = lambda current, target, intro: setattr(target, "has_intro", intro)
        self.task._record_switch_chain = lambda *args: None
        self.task.add_freeze_duration = lambda *args: None
        self.io = LiveAxisIO(self.task)

    def test_handoff_uses_only_requested_slot_and_requires_outro_evidence(self):
        stage = self.spec.opener[0]
        result = self.io.handoff("Carlotta", "Zhezhi", "outro", engine_mode=MODE_STRICT_TRACE,
                                 recovery_policy=self.spec.recovery_policy, stage=stage)
        self.assertEqual(self.task.inputs, [2])
        self.assertEqual([char.is_current_char for char in self.task.chars], [False, True, False])
        self.assertFalse(result.verified)
        self.assertFalse(result.outro_confirmed)
        self.task.chars[1].is_con_full = lambda: True
        result = self.io.handoff("Zhezhi", "ShoreKeeper", "outro", engine_mode=MODE_STRICT_TRACE,
                                 recovery_policy=self.spec.recovery_policy, stage=self.spec.loop[0])
        self.assertTrue(result.verified)
        self.assertTrue(result.outro_confirmed)
        self.assertEqual(self.task.inputs, [2, 3])

    def test_registered_override_and_wrong_actor_gate(self):
        stage = self.spec.opener[0]
        received = []

        def custom(char, *, mode, recovery_policy, stage):
            received.append((char.name, mode, stage.id))
            return ActionResult(True)

        self.io.register_action("Carlotta", "E", custom)
        policy = self.spec.recovery_policy
        sent = self.io.execute_action("Carlotta", "E", mode=MODE_STRICT_TRACE, recovery_policy=policy, stage=stage)
        self.assertTrue(sent.verified)
        self.task.active = 1
        refused = self.io.execute_action("Carlotta", "E", mode=MODE_STRICT_TRACE, recovery_policy=policy, stage=stage)
        self.assertFalse(refused.verified)
        self.assertEqual(received, [("Carlotta", MODE_STRICT_TRACE, "opening")])

    def test_ee_attempts_both_declared_presses_and_disables_extra_inputs(self):
        stage = self.spec.opener[0]
        self.task.chars[0].resonance_available = lambda: False
        with patch.object(BaseChar, "click_resonance",
                          side_effect=[(False, 0, False), (True, .1, False)]) as skill:
            result = self.io.execute_action("Carlotta", "EE", mode=MODE_STRICT_TRACE,
                                            recovery_policy=self.spec.recovery_policy, stage=stage)
        self.assertFalse(result.verified)
        self.assertIn("E #1", result.reason)
        self.assertEqual(skill.call_count, 2)
        self.assertTrue(all(call.kwargs == {"send_click": False, "click_f": False}
                            for call in skill.call_args_list))

