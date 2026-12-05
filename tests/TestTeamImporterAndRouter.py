"""Offline tests for custom team import, multi-file packages, variants, and runtime routing."""

from __future__ import annotations

from itertools import permutations
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch
import zipfile

from ok import og
from ok.core.events import communicate
from ok.util.config import Config
from ok_tasks.TeamRouterTask import TeamRouterTask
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
    is_team_router_enabled,
    list_imported_teams,
    load_team_classes,
    normalize_team,
    resolve_char_name,
    set_active_team,
    set_team_router_enabled,
)
from src.teams.router_task import KEY_USE_CUSTOM_TEAMS
from tools.import_team import import_team_source, remove_imported_team

REPO_ROOT = Path(__file__).resolve().parents[1]

FRAMEWORK_ROLES = ("YangYangSp", "Chisa", "Suisui")
FRAMEWORK_AXIS = """\
schema_version = 1
spec_version = "1.0"
team = ["秧秧·玄翎", "千咲", "穗穗"]
locked = true

[[opener]]
id = "opening"
actor = "YangYangSp"
actions = ["E"]
next_actor = "Chisa"
handoff = "short_swap"

[[loop]]
id = "chisa"
actor = "Chisa"
actions = ["E"]
next_actor = "Suisui"
handoff = "short_swap"

[[loop]]
id = "suisui"
actor = "Suisui"
actions = ["E"]
next_actor = "YangYangSp"
handoff = "short_swap"

[[loop]]
id = "yangyang"
actor = "YangYangSp"
actions = ["E"]
next_actor = "Chisa"
handoff = "short_swap"
"""


def _write_framework_team(folder, manifest, axis=FRAMEWORK_AXIS):
    folder.mkdir()
    (folder / "team.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "axis_spec.toml").write_text(axis, encoding="utf-8")
    helpers = folder / "helpers"
    helpers.mkdir()
    (helpers / "__init__.py").write_text(
        "from pathlib import Path\n"
        "from src.teams.framework import load_axis_spec\n"
        "SPEC = load_axis_spec(Path(__file__).parents[1] / 'axis_spec.toml')\n",
        encoding="utf-8",
    )
    for role in FRAMEWORK_ROLES:
        (folder / f"{role}.py").write_text(
            f"from src.char.{role} import {role} as BuiltinRole\n"
            "from src.teams.framework.role_adapter import AxisRoleMixin\n"
            "from .helpers import SPEC\n"
            f"class {role}(AxisRoleMixin, BuiltinRole):\n"
            "    axis_spec = SPEC\n",
            encoding="utf-8",
        )


class FakeTask:
    def __init__(self):
        self.chars = [None, None, None]
        self.char_config = {}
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

    def _create_router(self, saved_config=None, *, no_executor=False):
        config_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Config, "config_folder", str(config_dir)))
        self.enterContext(patch.object(BaseCombatTask, "load_chars", BaseCombatTask.load_chars))
        config_path = config_dir / "TeamRouterTask.json"
        if saved_config is not None:
            config_path.write_text(json.dumps(saved_config), encoding="utf-8")
        executor = Mock(scene=None, interaction=None)
        executor.get_all_tasks.return_value = []
        executor.global_config.get_config.return_value = {}
        router = TeamRouterTask(executor, Mock())
        if no_executor:
            router._executor = None
        self.addCleanup(router.on_destroy)
        router.after_init()
        return router, config_path

    def _add_live_team(self, router):
        root = Path(router.config.config_file).parent / "custom_teams"
        result = import_team_source(REPO_ROOT / "src" / "teams" / "kzs", root=root)
        task = BaseCombatTask(router.executor, Mock())
        _make_builtin_party(task, [Labels.char_carlotta, Labels.char_shorekeeper, Labels.char_zhezhi])
        router.executor.get_all_tasks.return_value = [task]

        apply_team_char_classes(task)
        self._assert_live_classes(task, custom=True)
        return task, Path(result["target_dir"])

    def _assert_router_state(self, router, config_path, enabled):
        self.assertIs(router.enabled, enabled)
        self.assertIs(router.config["_enabled"], enabled)
        self.assertIs(router.config[KEY_USE_CUSTOM_TEAMS], enabled)
        self.assertIs(is_team_router_enabled(), enabled)
        saved = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertIs(saved["_enabled"], enabled)
        self.assertIs(saved[KEY_USE_CUSTOM_TEAMS], enabled)
        self.assertEqual(router.info["当前模式"], "已导入自定义队伍" if enabled else "OK-WW 默认队伍流程")
        self.assertEqual(router.info["路由状态"], "已启用" if enabled else "已停用")

    def _assert_live_classes(self, task, *, custom):
        for char, builtin in zip(task.chars, (BuiltinCarlotta, BuiltinShoreKeeper, BuiltinZhezhi)):
            if custom:
                self.assertIsInstance(char, builtin)
                self.assertIsNot(type(char), builtin)
            else:
                self.assertIs(type(char), builtin)

    def test_router_initializes_default_and_reconciles_saved_switches(self):
        for saved_config, enabled in (
            (None, True),
            ({"_enabled": False}, False),
            ({"_enabled": True, KEY_USE_CUSTOM_TEAMS: False}, False),
        ):
            with self.subTest(saved_config=saved_config):
                set_team_router_enabled(not enabled)
                router, config_path = self._create_router(saved_config)
                self._assert_router_state(router, config_path, enabled)
                visible_keys = [key for key in router.config if not key.startswith("_")]
                self.assertEqual(visible_keys[0], KEY_USE_CUSTOM_TEAMS)
                with patch.object(router.config, "save_file") as save_file:
                    router.on_create()
                save_file.assert_not_called()

    def test_settings_switch_refreshes_live_team_and_preserves_import(self):
        router, config_path = self._create_router()
        task, team_dir = self._add_live_team(router)
        active_path = team_dir.parent / "active_teams.json"
        active_selection = active_path.read_bytes()
        event = Mock()
        with communicate.task.subscribed(event):
            router.config[KEY_USE_CUSTOM_TEAMS] = False
            self._assert_router_state(router, config_path, False)
            self._assert_live_classes(task, custom=False)
            self.assertEqual(router.info["已导入队伍数"], 1)
            self.assertEqual(router.info["当前激活队伍轴"], ["已暂停（使用 OK-WW 默认流程）"])
            self.assertIn("刷新任务: 1", router.info["Log"])
            self.assertTrue(team_dir.is_dir())
            self.assertEqual(active_path.read_bytes(), active_selection)
            router.config[KEY_USE_CUSTOM_TEAMS] = True

        self._assert_router_state(router, config_path, True)
        self._assert_live_classes(task, custom=True)
        self.assertIn(team_dir.name, router.info["当前激活队伍轴"][0])
        self.assertEqual(active_path.read_bytes(), active_selection)
        self.assertEqual(event.call_args_list, [call(router), call(router)])

    def test_trigger_switch_refreshes_live_team_without_interaction(self):
        router, config_path = self._create_router()
        task, _ = self._add_live_team(router)
        self.assertIsNone(router.executor.interaction)
        editor = Mock()
        detail = Mock(task=router, form=Mock(config_widget_by_key={KEY_USE_CUSTOM_TEAMS: editor}))
        window = Mock(tasks_page=Mock(detail=detail))
        with patch.object(og, "main_window", window):
            router.disable()
            self._assert_router_state(router, config_path, False)
            self._assert_live_classes(task, custom=False)
            editor.update_value.assert_called()
            editor.reset_mock()
            router.enable()
            editor.update_value.assert_called_once_with()
        self._assert_router_state(router, config_path, True)
        self._assert_live_classes(task, custom=True)
        router.executor.enqueue_onetime_task.assert_not_called()

    def test_trigger_switch_works_without_executor(self):
        router, config_path = self._create_router(no_executor=True)
        event = Mock()
        with communicate.task.subscribed(event):
            router.disable()
            self._assert_router_state(router, config_path, False)
            router.enable()
            self._assert_router_state(router, config_path, True)
        self.assertEqual(event.call_args_list, [call(router), call(router)])

    def test_trigger_enable_calls_base_task_with_interaction(self):
        router, config_path = self._create_router({"_enabled": False})
        router.executor.interaction = Mock()
        router.enable()
        router.executor.interaction.on_run.assert_called_once_with()
        router.executor.enqueue_onetime_task.assert_called_once_with(router)
        self._assert_router_state(router, config_path, True)

    def test_config_reset_restores_router_and_live_team(self):
        router, config_path = self._create_router()
        task, _ = self._add_live_team(router)
        router.config[KEY_USE_CUSTOM_TEAMS] = False
        self._assert_router_state(router, config_path, False)
        self._assert_live_classes(task, custom=False)
        reset = router.config.reset_to_default
        router.on_create()
        self.assertIs(router.config.reset_to_default, reset)
        event = Mock()
        with communicate.task.subscribed(event):
            router.config.reset_to_default()
        self._assert_router_state(router, config_path, True)
        self._assert_live_classes(task, custom=True)
        event.assert_called_once_with(router)

    def test_alias_and_slot_order_normalization(self):
        self.assertEqual(resolve_char_name("Shorekeeper"), "ShoreKeeper")
        self.assertEqual(resolve_char_name("Buling"), "Douling")
        self.assertEqual(resolve_char_name("Sigrika"), "Xigelika")
        self.assertEqual(resolve_char_name("Lynae"), "Linnai")
        for alias in ("yangyangsp", "yangyang_sp", "秧秧·玄翎", "秧秧·玄灵"):
            self.assertEqual(resolve_char_name(alias), "YangYangSp")
        self.assertEqual(resolve_char_name("千咲"), "Chisa")
        self.assertEqual(resolve_char_name("穗穗"), "Suisui")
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
            self.assertFalse(res["has_axis_spec"])
            self.assertIsNone(list_imported_teams(root=root)[0]["spec_file"])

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

    def test_framework_team_import_routes_all_slot_orders_and_reloads_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            root = Path(tmp) / "custom_teams"
            _write_framework_team(source, {"team": ["穗穗", "yangyang_sp", "千咲"], "version": ""})
            for name in ("__pycache__", ".backups", "_private"):
                ignored = source / "helpers" / name
                ignored.mkdir()
                (ignored / "broken.py").write_text("class :", encoding="utf-8")
            (source / "helpers" / "options.toml").write_text("enabled = true\n", encoding="utf-8")

            result = import_team_source(source, root=root)
            target = Path(result["target_dir"])
            spec_path = target / "axis_spec.toml"
            self.assertTrue(result["has_axis_spec"])
            self.assertEqual(result["version"], "1.0")
            self.assertEqual(list_imported_teams(root=root)[0]["spec_file"], str(spec_path))
            self.assertEqual(spec_path.read_bytes(), (source / spec_path.name).read_bytes())
            self.assertTrue((target / "helpers" / "options.toml").is_file())
            for name in (".backups", "_private"):
                self.assertFalse((target / "helpers" / name).exists())

            labels = (Labels.yangyang_sp, Labels.char_chisa, Labels.char_suisui)
            tasks = []
            for order in permutations(labels):
                with self.subTest(order=order):
                    task = FakeTask()
                    builtins = tuple(map(type, _make_builtin_party(task, order)))
                    apply_team_char_classes(task, root=root)
                    for index, (char, builtin) in enumerate(zip(task.chars, builtins)):
                        self.assertIsNot(type(char), builtin)
                        self.assertIsInstance(char, builtin)
                        self.assertEqual(char.index, index)
                        self.assertEqual(char.axis_spec.spec_version, "1.0")
                    tasks.append(task)

            original = load_team_classes(FRAMEWORK_ROLES, target)
            spec_path.write_text(FRAMEWORK_AXIS.replace('"1.0"', '"1.1"'), encoding="utf-8")
            reloaded = load_team_classes(FRAMEWORK_ROLES, target)
            for role, cls in reloaded.items():
                self.assertIsNot(cls, original[role])
                self.assertEqual(cls.axis_spec.spec_version, "1.1")
            for task in tasks:
                apply_team_char_classes(task, root=root)
                for char in task.chars:
                    self.assertIs(type(char), reloaded[type(char).__name__])

    def test_framework_import_rejects_discontinuous_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            root = Path(tmp) / "custom_teams"
            invalid_axis = FRAMEWORK_AXIS.removesuffix(
                'next_actor = "Chisa"\nhandoff = "short_swap"\n'
            ) + 'next_actor = "Suisui"\nhandoff = "short_swap"\n'
            _write_framework_team(source, {"team": FRAMEWORK_ROLES}, invalid_axis)
            with self.assertRaisesRegex(ValueError, r"axis_spec\.toml.*discontinuous handoff"):
                import_team_source(source, root=root)
            self.assertFalse(root.exists())

    def test_framework_import_rejects_manifest_team_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            root = Path(tmp) / "custom_teams"
            _write_framework_team(source, {"team": ["Carlotta", "Chisa", "Suisui"]})
            with self.assertRaisesRegex(ValueError, r"axis_spec\.toml.*does not match team\.json"):
                import_team_source(source, root=root)
            self.assertFalse(root.exists())

    def test_framework_import_infers_team_from_spec(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            root = Path(tmp) / "custom_teams"
            _write_framework_team(source, {"version": "release"})
            # With just one role file, legacy filename inference cannot supply the roster.
            for role in ("Chisa", "Suisui"):
                (source / f"{role}.py").unlink()
            result = import_team_source(source, root=root)
            self.assertEqual(result["team"], ["Chisa", "Suisui", "YangYangSp"])
            self.assertEqual(result["version"], "release")
            self.assertEqual(list_imported_teams(root=root)[0]["builtin_fallback_roles"], ["Chisa", "Suisui"])

    def test_import_checks_nested_helper_python_syntax(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            root = Path(tmp) / "custom_teams"
            _write_framework_team(source, {"team": FRAMEWORK_ROLES})
            nested = source / "helpers" / "nested"
            nested.mkdir()
            invalid = nested / "broken.py"
            invalid.write_text("class :", encoding="utf-8")
            with self.assertRaises(SyntaxError) as error:
                import_team_source(source, root=root)
            self.assertEqual(error.exception.filename, str(invalid))
            self.assertFalse(root.exists())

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
