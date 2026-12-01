"""Offline acceptance tests for the axis summary and Stage 0 reference card."""

from contextlib import redirect_stdout
from dataclasses import replace
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError

import numpy as np

from src.teams.framework import ActionResult, AxisEngine, RecordedTraceIO, TelemetryCollector, load_axis_spec
from tools import scout_team_refs, summarize_axis_run


TEAM = "Yangyang: Xuanling,Chisa,char_suisui"
AXIS = """\
schema_version = 1
team = ["YangYangSp", "Chisa", "Suisui"]
spec_version = "fixture-1"
locked = true

[[opener]]
id = "open_yangyang"
actor = "YangYangSp"
actions = ["E"]
next_actor = "Chisa"
handoff = "short_swap"
timing_budget_s = [0, 1]

[[opener]]
id = "open_chisa"
actor = "Chisa"
actions = ["R"]
next_actor = "Suisui"
handoff = "outro"

[[opener]]
id = "open_suisui"
actor = "Suisui"
actions = ["Q"]
next_actor = "YangYangSp"
handoff = "short_swap"

[[loop]]
id = "loop_yangyang"
actor = "YangYangSp"
actions = ["E"]
next_actor = "Chisa"
handoff = "short_swap"

[[loop]]
id = "loop_chisa"
actor = "Chisa"
actions = ["R"]
next_actor = "Suisui"
handoff = "short_swap"

[[loop]]
id = "loop_suisui"
actor = "Suisui"
actions = ["Q"]
next_actor = "YangYangSp"
handoff = "short_swap"
"""


class HudTraceIO(RecordedTraceIO):
    def sample_state(self, actor):
        dispatched = bool(self.actions and self.actions[-1][1] == actor)
        return {"slot": 1, "concerto": 0.6 if dispatched else 0.2,
                "e_cd": 4.5 if dispatched else 0, "forte_full": dispatched, "r_ready": True}


class TestSummarizeAxisRun(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.spec_path = self.root / "axis_spec.toml"
        self.spec_path.write_text(AXIS, encoding="utf-8")
        self.spec = load_axis_spec(self.spec_path)

    def run_axis(self, name, io=None, cycles=0):
        collector = TelemetryCollector(run_dir=self.root / name)
        engine = AxisEngine(self.spec, telemetry=collector, cycle_limit=cycles)
        io = io or HudTraceIO()
        while not engine.finished:
            engine.step(io)
        return collector

    def test_real_events_include_verdicts_deltas_and_roi_without_loading_image(self):
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        io = HudTraceIO(action_results={
            ("open_yangyang", "YangYangSp", "E"):
                ActionResult(False, "cooldown unconfirmed", cv_metrics={"score": 0.42}, frame=frame),
            ("open_chisa", "Chisa", "R"):
                ActionResult(True, recovery_used="retry_r"),
        })
        collector = self.run_axis("mixed", io)
        roi = next(row for row in collector.events if row["event"] == "roi_saved")
        path = collector.run_dir / roi["roi_path"]
        self.assertTrue(path.is_file())
        path.write_bytes(b"intentionally invalid image")
        with patch("cv2.imread", side_effect=AssertionError("image opened")), \
                patch("cv2.imdecode", side_effect=AssertionError("image decoded")):
            result = summarize_axis_run.summarize_run(collector.run_dir)
        self.assertLessEqual(len(result.splitlines()), 35)
        for expected in ("PASS", "UNVERIFIED", "FAIL", "policy_violation x1", "unverified_count=2",
                         "concerto=0.2->0.6", "e_cd=0->4.5", 'cv_metrics={"score":0.42}',
                         "(not loaded)", str(path), "outro->Suisui (verified, outro=True)"):
            self.assertIn(expected, result)

    def test_sixty_stage_run_folds_passes_and_keeps_late_timeout(self):
        io = HudTraceIO(action_results={
            ("loop_suisui", "Suisui", "Q"): ActionResult(False, "no echo evidence"),
        }, durations={("open_yangyang", "YangYangSp", "E"): 2})
        collector = self.run_axis("sixty", io, cycles=19)
        stage_count = sum(row["event"] == "stage_end" for row in collector.events)
        self.assertEqual(stage_count, 60)
        result = summarize_axis_run.summarize_run(collector.run_dir)
        self.assertIn("FAIL (over budget)", result)
        self.assertIn("19/loop | loop_suisui", result)
        self.assertIn("action:Q x19", result)
        self.assertIn("passed stages omitted)", result)
        self.assertLessEqual(len(result.splitlines()), 35)
        for limit in (0, 1, 4, 8, 15, 100):
            with self.subTest(limit=limit):
                summary = summarize_axis_run.summarize_run(collector.run_dir, max_lines=limit)
                self.assertLessEqual(len(summary.splitlines()), min(limit, 35))
        passed = self.run_axis("passed", cycles=19)
        overview = summarize_axis_run.summarize_run(passed.run_dir)
        self.assertIn("+56 passed stages omitted", overview)
        self.assertIn("0/opener | open_yangyang", overview)
        self.assertIn("19/loop | loop_suisui", overview)

    def test_spec_marks_actual_dispatch_drift(self):
        collector = self.run_axis("drift")
        event_path = collector.run_dir / summarize_axis_run.EVENT_FILE
        clean = summarize_axis_run.summarize_run(event_path, spec_path=self.spec_path)
        self.assertIn("drift=no", clean)
        events = collector.events
        next(row for row in events if row["event"] == "action_exec")["action"] = "unexpected"
        event_path.write_text("".join(json.dumps(row) + "\n" for row in events), encoding="utf-8")
        stdout = StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(summarize_axis_run.main([str(event_path), "--spec", str(self.spec_path)]), 0)
        self.assertIn("drift=YES", stdout.getvalue())
        self.assertIn("expected", stdout.getvalue())
        self.assertIn("unexpected", stdout.getvalue())

    def test_latest_uses_log_mtime_even_when_directory_looks_newer(self):
        old = self.run_axis("old")
        new = self.run_axis("nested/latest")
        for collector, mtime in ((old, 1000), (new, 2000)):
            os.utime(collector.run_dir / summarize_axis_run.EVENT_FILE, (mtime, mtime))
        os.utime(old.run_dir, (3000, 3000))
        (self.root / "empty").mkdir()
        self.assertEqual(summarize_axis_run.find_latest_run(self.root), new.run_dir)
        stdout = StringIO()
        with redirect_stdout(stdout):
            result = summarize_axis_run.main(["--latest", "--runs-root", str(self.root), "--max-lines", "7"])
        self.assertEqual(result, 0)
        self.assertIn("Run latest", stdout.getvalue())
        self.assertLessEqual(len(stdout.getvalue().splitlines()), 7)

    def test_fault_without_stage_end_still_reports_failed_stage(self):
        class FaultIO(HudTraceIO):
            def execute_action(self, *args, **kwargs):
                raise RuntimeError("fixture fault")

        collector = TelemetryCollector(run_dir=self.root / "fault")
        engine = AxisEngine(self.spec, telemetry=collector, cycle_limit=0)
        with self.assertRaisesRegex(RuntimeError, "fixture fault"):
            engine.step(FaultIO())
        result = summarize_axis_run.summarize_run(collector.run_dir)
        self.assertIn("status=faulted", result)
        self.assertIn("stage_fault x1 [open_yangyang] reason=RuntimeError: fixture fault", result)
        self.assertIn("| FAIL", result)

    def test_category_and_roi_display_limits(self):
        actions = tuple(f"action_{index}" for index in range(8))
        opener = self.spec.opener
        self.spec = replace(self.spec, opener=(replace(opener[0], actions=actions), *opener[1:]))
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        io = HudTraceIO(action_results={
            ("open_yangyang", "YangYangSp", action): ActionResult(False, "unconfirmed", frame=frame)
            for action in actions
        })
        collector = self.run_axis("caps", io)
        self.assertEqual(sum(row["event"] == "roi_saved" for row in collector.events), 4)
        result = summarize_axis_run.summarize_run(collector.run_dir)
        categories = [line for line in result.splitlines() if line.startswith("  action:")]
        self.assertEqual(len(categories), 6)
        self.assertIn("action:action_5", categories[-1])
        evidence = next(line for line in result.splitlines() if line.startswith("ROI "))
        self.assertEqual(evidence.count("_roi.png"), 3)
        self.assertIn("(+1 more)", evidence)


class TestScoutTeamRefs(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        network = patch.object(scout_team_refs, "urlopen", side_effect=AssertionError("network forbidden"))
        self.urlopen = network.start()
        self.addCleanup(network.stop)

    def write_index(self, data):
        path = self.root / "teams.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def test_local_index_matches_any_slot_order_and_ranks_two_roles_first(self):
        rows = [
            {"name": "Exact fixture", "team": ["Suisui", "char_chisa2", "YangYangSp"], "author": "Fixture",
             "version": "v2", "description": "Metadata only\nverify the handoff",
             "zip": "https://example.test/exact.zip", "source_url": "https://example.test/repo"},
            {"name": "Z pair", "chars": "Chisa, Yangyang: Xuanling, Zhezhi", "url": "https://example.test/z"},
            {"name": "A single", "chars": ["YangYangSp", "Verina", "Carlotta"]},
            {"name": "Wrong crew", "team": ["Zhezhi", "Verina", "Carlotta"]},
        ]
        for payload in (rows, {"teams": rows}, {"items": rows}):
            with self.subTest(kind=type(payload)):
                card = scout_team_refs.scout_team(TEAM, workshop_index=self.write_index(payload), offline=True)
                self.assertIn("已读取本地工坊索引", card)
                self.assertIn("TeamKey `Chisa__Suisui__YangYangSp`", card)
                self.assertIn("Exact fixture** · 重合 Chisa, Suisui, YangYangSp", card)
                self.assertIn("Fixture · v2 · Metadata only verify the handoff", card)
                self.assertIn("[下载](<https://example.test/exact.zip>)", card)
                self.assertIn("[源码](<https://example.test/repo>)", card)
                self.assertLess(card.index("Z pair** · 重合 Chisa, YangYangSp"), card.index("A single"))
                self.assertNotIn("Wrong crew", card)
        self.urlopen.assert_not_called()

    def test_real_character_audit_reads_methods_defaults_and_aliases(self):
        catalog = scout_team_refs.CharacterCatalog()
        self.assertEqual(catalog.resolve("Yangyang: Xuanling"), "YangYangSp")
        yangyang, chisa, suisui = map(catalog.audit, ("YangYangSp", "Chisa", "Suisui"))
        self.assertEqual((yangyang.char_type, chisa.char_type, suisui.char_type),
                         ("CharType.MAIN_DPS", "CharType.HEALER", "CharType.HEALER"))
        self.assertEqual((yangyang.buff_time, chisa.buff_time, suisui.buff_time), (14, 20, 28))
        self.assertEqual((chisa.ring_index, chisa.templates), ("Elements.HAVOC", ("char_chisa", "char_chisa2")))
        self.assertIn("perform_forte", chisa.methods)
        self.assertIn("get_switch_priority", suisui.methods)
        self.assertIn("forte3_available", suisui.methods)
        self.assertIn(("INTRO_PERFORM_DURATION", 8.0), yangyang.constants)
        self.assertNotIn("get_switch_priority", yangyang.methods)

    def test_offline_and_network_failure_still_print_complete_cards(self):
        for flags in (("--offline",), ()):
            with self.subTest(flags=flags), redirect_stdout(StringIO()) as stdout:
                self.urlopen.reset_mock()
                self.urlopen.side_effect = URLError("fixture unavailable")
                self.assertEqual(scout_team_refs.main(["--team", TEAM, *flags]), 0)
                card = stdout.getvalue()
                self.assertIn(scout_team_refs.WORKSHOP_UNAVAILABLE, card)
                self.assertIn("# 参考情报卡", card)
                self.assertIn("forte3_available", card)
                self.assertIn("src/teams/chars/common.py", card)
                self.assertIn("axis_spec.toml", card)
                if flags:
                    self.urlopen.assert_not_called()
                else:
                    self.urlopen.assert_called_once_with(scout_team_refs.WORKSHOP_INDEX, timeout=8)

    def test_mock_online_catalog_resolves_relative_download_links(self):
        body = {"teams": {"Suisui__Chisa__YangYangSp": {
            "name": "Online fixture", "versions": [{"version": "v1", "zip": "./teams/example.zip"}],
        }}}
        self.urlopen.side_effect = None
        self.urlopen.return_value = BytesIO(json.dumps(body).encode())
        card = scout_team_refs.scout_team(TEAM)
        self.assertIn("已读取在线工坊索引", card)
        self.assertIn("Online fixture", card)
        self.assertIn("[下载](<https://cfokwwchar.ok-script.com/teams/example.zip>)", card)

    def test_output_file_bounds_exact_and_related_matches(self):
        rows = [{"name": f"Exact {i:03}", "team": "Suisui, Chisa, YangYangSp"} for i in range(130)]
        rows += [{"name": f"Pair {i:02}", "team": "Suisui, Chisa, Zhezhi"} for i in range(12)]
        output = self.root / "refs" / "card.md"
        self.assertEqual(scout_team_refs.main([
            "--team", TEAM, "--offline", "--workshop-index", str(self.write_index(rows)), "--output", str(output),
        ]), 0)
        card = output.read_text(encoding="utf-8")
        self.assertLessEqual(len(card.splitlines()), 100)
        self.assertIn("条精确匹配，请查阅索引", card)
        self.assertIn("Pair 07", card)
        self.assertNotIn("Pair 08", card)


if __name__ == "__main__":
    unittest.main()
