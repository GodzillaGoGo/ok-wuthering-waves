"""Offline tests for custom team import, multi-file packages, variants, and runtime routing."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
import zipfile

from src.Labels import Labels
from src.char.Carlotta import Carlotta as BuiltinCarlotta
from src.char.CharFactory import char_dict
from src.char.Hiyuki import Hiyuki as BuiltinHiyuki
from src.char.Lucilla import Lucilla as BuiltinLucilla
from src.char.ShoreKeeper import ShoreKeeper as BuiltinShoreKeeper
from src.char.Suisui import Suisui as BuiltinSuisui
from src.char.Zhezhi import Zhezhi as BuiltinZhezhi
from src.task.BaseCombatTask import BaseCombatTask
from src.teams.loader import (
    apply_team_char_classes,
    clear_team_cache,
    get_team_key,
    install_team_router,
    list_imported_teams,
    normalize_team,
    resolve_char_name,
    set_active_team,
    set_team_router_enabled,
)
from tools.import_team import import_team_source, remove_imported_team

REPO_ROOT = Path(__file__).resolve().parents[1]


class FakeTask:
    def __init__(self):
        self.chars = [None, None, None]
        self.info = {}
        self.combat_start = 0

    def info_set(self, key, value):
        self.info[key] = value


def _make_builtin_party(task, labels_and_slots):
    chars = []
    for idx, label in enumerate(labels_and_slots):
        info = char_dict[label]
        cls = info["cls"]
        char = cls(
            task,
            idx,
            char_name=info["canonical_name"],
            confidence=0.98,
            ring_index=info.get("ring_index", -1),
            char_type=info["char_type"],
            buff_time=info["buff_time"],
        )
        char.is_current_char = idx == 0
        chars.append(char)
    task.chars = chars
    return chars


class TestTeamImporterAndRouter(unittest.TestCase):
    def tearDown(self):
        set_team_router_enabled(True)
        clear_team_cache()

    def test_alias_and_slot_order_normalization(self):
        self.assertEqual(resolve_char_name("Shorekeeper"), "ShoreKeeper")
        self.assertEqual(resolve_char_name("Buling"), "Douling")
        self.assertEqual(resolve_char_name("Sigrika"), "Xigelika")
        self.assertEqual(resolve_char_name("Lynae"), "Linnai")
        self.assertEqual(
            normalize_team(["Zhezhi", "Shorekeeper", "Carlotta"]),
            ("Carlotta", "ShoreKeeper", "Zhezhi"),
        )
        self.assertEqual(
            get_team_key(["Shorekeeper", "Carlotta", "Zhezhi"]),
            "Carlotta__ShoreKeeper__Zhezhi",
        )

    def test_import_multifile_kzs_directory_and_apply_across_slot_orders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "custom_teams"
            res = import_team_source(REPO_ROOT / "src" / "teams" / "kzs", root=root)
            self.assertEqual(res["folder_name"], "Carlotta__ShoreKeeper__Zhezhi")
            target = Path(res["target_dir"])
            self.assertTrue((target / "axis.py").is_file())
            self.assertTrue((target / "hud.py").is_file())

            # Reversed slot order in game: Zhezhi (1), ShoreKeeper (2), Carlotta (3)
            task = FakeTask()
            _make_builtin_party(task, [Labels.char_zhezhi, Labels.char_shorekeeper, Labels.char_carlotta])
            apply_team_char_classes(task, task.chars, root=root)

            zhezhi, shorekeeper, carlotta = task.chars
            self.assertIsNot(type(carlotta), BuiltinCarlotta)
            self.assertIsNot(type(shorekeeper), BuiltinShoreKeeper)
            self.assertIsNot(type(zhezhi), BuiltinZhezhi)
            self.assertIn("Carlotta__ShoreKeeper__Zhezhi", carlotta.do_perform.__code__.co_filename)
            self.assertTrue(hasattr(carlotta.do_perform.__globals__.get("AxisDriver"), "for_task"))
            self.assertTrue(zhezhi.is_current_char)
            self.assertFalse(carlotta.is_current_char)

            # Unregistered party stays untouched on builtin classes
            other_task = FakeTask()
            _make_builtin_party(other_task, [Labels.char_hiyuki, Labels.char_lucilla, Labels.char_suisui])
            apply_team_char_classes(other_task, other_task.chars, root=root)
            self.assertIs(type(other_task.chars[0]), BuiltinHiyuki)
            self.assertIs(type(other_task.chars[1]), BuiltinLucilla)
            self.assertIs(type(other_task.chars[2]), BuiltinSuisui)

            # Disabling router cleanly restores builtin classes on existing task
            apply_team_char_classes(task, task.chars, root=root, enabled=False)
            self.assertIs(type(task.chars[0]), BuiltinZhezhi)
            self.assertIs(type(task.chars[1]), BuiltinShoreKeeper)
            self.assertIs(type(task.chars[2]), BuiltinCarlotta)

    def test_import_zip_variants_backup_and_partial_role_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "custom_teams"
            zip_v1 = tmp_path / "hls_v1.zip"
            with zipfile.ZipFile(zip_v1, "w") as zf:
                zf.writestr("team.json", json.dumps({
                    "name": "HLS v1",
                    "version": "1.0",
                    "team": "Hiyuki, Lucilla, Suisui",
                }))
                # Only customize Hiyuki; Lucilla and Suisui should fall back to builtin!
                zf.writestr(
                    "hiyuki.py",
                    "from src.char.Hiyuki import Hiyuki as NativeHiyuki\n"
                    "class Hiyuki(NativeHiyuki):\n"
                    "    MARKER = 'v1'\n",
                )

            r1 = import_team_source(zip_v1, root=root)
            self.assertIsNone(r1["backup_dir"])
            self.assertEqual(r1["folder_name"], "Hiyuki__Lucilla__Suisui")

            # Re-importing creates a timestamped backup automatically
            r1_update = import_team_source(zip_v1, root=root)
            self.assertIsNotNone(r1_update["backup_dir"])
            self.assertTrue(Path(r1_update["backup_dir"]).is_dir())

            # Import a second variant for the same 3 characters
            zip_v2 = tmp_path / "hls_tower.zip"
            with zipfile.ZipFile(zip_v2, "w") as zf:
                zf.writestr("team.json", json.dumps({
                    "name": "HLS Tower",
                    "version": "2.0",
                    "team": "Hiyuki, Lucilla, Suisui",
                }))
                zf.writestr(
                    "Hiyuki.py",
                    "from src.char.Hiyuki import Hiyuki as NativeHiyuki\n"
                    "class Hiyuki(NativeHiyuki):\n"
                    "    MARKER = 'tower'\n",
                )
            import_team_source(zip_v2, root=root, variant="tower", activate=True)

            teams = list_imported_teams(root=root)
            self.assertEqual(len(teams), 2)

            task = FakeTask()
            _make_builtin_party(task, [Labels.char_hiyuki, Labels.char_lucilla, Labels.char_suisui])
            apply_team_char_classes(task, task.chars, root=root)
            self.assertEqual(getattr(task.chars[0], "MARKER", None), "tower")
            self.assertIs(type(task.chars[1]), BuiltinLucilla)
            self.assertIs(type(task.chars[2]), BuiltinSuisui)

            # Switch back to default variant
            set_active_team("Hiyuki, Lucilla, Suisui", "Hiyuki__Lucilla__Suisui", root=root)
            apply_team_char_classes(task, task.chars, root=root)
            self.assertEqual(getattr(task.chars[0], "MARKER", None), "v1")

            # Temporarily switch to builtin without deleting imported folders
            set_active_team("Hiyuki, Lucilla, Suisui", "builtin", root=root)
            apply_team_char_classes(task, task.chars, root=root)
            self.assertIs(type(task.chars[0]), BuiltinHiyuki)

            removed = remove_imported_team("Hiyuki__Lucilla__Suisui__tower", root=root)
            self.assertEqual(removed["status"], "removed")

    def test_broken_runtime_file_atomically_falls_back_to_builtin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "custom_teams"
            folder = root / "Hiyuki__Lucilla__Suisui"
            folder.mkdir(parents=True)
            (folder / "team.json").write_text(json.dumps({"team": "Hiyuki, Lucilla, Suisui"}), encoding="utf-8")
            (folder / "Hiyuki.py").write_text(
                "from src.char.Hiyuki import Hiyuki as Native\nclass Hiyuki(Native):\n    OK = True\n",
                encoding="utf-8",
            )
            # Broken second role file
            (folder / "Lucilla.py").write_text("raise RuntimeError('boom on import')\n", encoding="utf-8")

            task = FakeTask()
            _make_builtin_party(task, [Labels.char_hiyuki, Labels.char_lucilla, Labels.char_suisui])
            apply_team_char_classes(task, task.chars, root=root)
            # Whole team falls back atomically so Hiyuki is NOT left half-custom
            self.assertIs(type(task.chars[0]), BuiltinHiyuki)
            self.assertIs(type(task.chars[1]), BuiltinLucilla)

    def test_base_combat_task_hook_reports_only_when_custom_team_label_changes(self):
        def fake_orig_load(task):
            return True

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(BaseCombatTask, "load_chars", fake_orig_load),
            patch("ok.util.config.Config.config_folder", tmp),
        ):
            set_team_router_enabled(True)
            self.assertTrue(install_team_router())
            self.assertFalse(install_team_router())
            folder_name = import_team_source(
                REPO_ROOT / "src" / "teams" / "kzs", root=Path(tmp) / "custom_teams"
            )["folder_name"]

            task = FakeTask()
            with patch.object(task, "info_set", wraps=task.info_set) as info_set:
                _make_builtin_party(task, [Labels.char_hiyuki, Labels.char_lucilla, Labels.char_suisui])
                self.assertTrue(BaseCombatTask.load_chars(task))
                self.assertTrue(BaseCombatTask.load_chars(task))
                info_set.assert_not_called()

                _make_builtin_party(task, [Labels.char_carlotta, Labels.char_shorekeeper, Labels.char_zhezhi])
                self.assertTrue(BaseCombatTask.load_chars(task))
                self.assertIsNot(type(task.chars[0]), BuiltinCarlotta)
                info_set.assert_called_once_with("Custom Team", folder_name)
                self.assertTrue(BaseCombatTask.load_chars(task))
                info_set.assert_called_once_with("Custom Team", folder_name)

                set_team_router_enabled(False)
                expected_calls = [call("Custom Team", folder_name), call("Custom Team", "Builtin")]
                self.assertTrue(BaseCombatTask.load_chars(task))
                self.assertIs(type(task.chars[0]), BuiltinCarlotta)
                self.assertEqual(info_set.call_args_list, expected_calls)
                self.assertTrue(BaseCombatTask.load_chars(task))
                self.assertEqual(info_set.call_args_list, expected_calls)


if __name__ == "__main__":
    unittest.main()
