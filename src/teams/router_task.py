"""GUI TriggerTask for automatic custom team routing, instant import, and hot reload."""

from __future__ import annotations

from pathlib import Path

from ok import TriggerTask, og
from ok.core.events import communicate
from ok.util.explorer import reveal_in_explorer

from src.teams.loader import (
    get_custom_team_root,
    install_team_router,
    list_imported_teams,
    reload_live_tasks,
    set_team_router_enabled,
)
from tools.import_team import import_team_source

KEY_USE_CUSTOM_TEAMS = "使用已导入的自定义队伍"
KEY_IMPORT_PATH = "导入队伍路径 (ZIP或目录)"
KEY_VARIANT = "多轴变体后缀 (可选)"
KEY_RELOAD_TOGGLE = "切换以热重载队伍代码"
KEY_OPEN_FOLDER = "切换以打开队伍目录"


class CustomTeamRouterTask(TriggerTask):
    """Zero-intrusion custom team router and importer exposed in the OK-WW Trigger Tasks tab."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._ready = False
        self.name = "🧩 自定义队伍轴路由"
        self.description = "自动按出场三人阵容匹配 configs/custom_teams 下的专属轴；支持粘贴 ZIP/目录路径直接导入与热重载"
        self.trigger_interval = 2.0
        self.default_config.update({
            "_enabled": True,
            KEY_USE_CUSTOM_TEAMS: True,
            KEY_IMPORT_PATH: "",
            KEY_VARIANT: "",
            KEY_RELOAD_TOGGLE: False,
            KEY_OPEN_FOLDER: False,
        })
        self.config_description = {
            KEY_USE_CUSTOM_TEAMS: "关闭时使用 OK-WW 默认队伍流程，重新开启即可恢复已激活的自定义队伍轴",
            KEY_IMPORT_PATH: "粘贴工坊 .zip 或队伍文件夹路径后回车，即可立即校验并导入到 configs/custom_teams/",
            KEY_VARIANT: "同一三人队保留多套轴时填写后缀（如 tower / sea-ruins），留空则覆盖默认轴",
            KEY_RELOAD_TOGGLE: "修改 configs/custom_teams 下的代码后，点一下开关即可清空缓存并热重载，无需重启软件",
            KEY_OPEN_FOLDER: "点一下开关在资源管理器中打开 configs/custom_teams 目录",
        }

    def on_create(self):
        super().on_create()
        effective = bool(self.enabled) and bool(self.config.get(KEY_USE_CUSTOM_TEAMS, True))
        self._sync_enabled_config(effective)
        # Clear transient action fields left from any previous session before arming validator.
        if self.config.get(KEY_IMPORT_PATH):
            dict.__setitem__(self.config, KEY_IMPORT_PATH, "")
            self.config.save_file()
        install_team_router()
        set_team_router_enabled(effective)
        self._wrap_config_reset()
        self._ready = True
        communicate.task.connect(self._refresh_settings_switch)
        self.refresh_summary_info()

    def on_destroy(self):
        communicate.task.disconnect(self._refresh_settings_switch)
        super().on_destroy()

    def enable(self):
        if getattr(self._executor, "interaction", None) is not None:
            super().enable()
        self._apply_enabled(True)

    def disable(self):
        if self._executor is not None:
            super().disable()
        self._apply_enabled(False)

    def _sync_enabled_config(self, enabled):
        self._enabled = enabled
        keys = ("_enabled", KEY_USE_CUSTOM_TEAMS)
        if any(self.config.get(key) is not enabled for key in keys):
            # The settings validator runs before Config writes the edited value.
            # Persist both values together without calling the validator again.
            dict.update(self.config, dict.fromkeys(keys, enabled))
            self.config.save_file()

    def _apply_enabled(self, enabled):
        self._sync_enabled_config(enabled)
        set_team_router_enabled(enabled)
        updated = reload_live_tasks(self._executor)
        self.refresh_summary_info()
        communicate.task.emit(self)
        return updated

    def _wrap_config_reset(self):
        reset = self.config.reset_to_default
        if getattr(reset, "_custom_team_router_wrapped", False):
            return

        def reset_and_sync():
            reset()
            self._apply_enabled(bool(self.config.get(KEY_USE_CUSTOM_TEAMS, True)))

        reset_and_sync._custom_team_router_wrapped = True
        self.config.reset_to_default = reset_and_sync

    def _refresh_settings_switch(self, task):
        if task is not self:
            return
        # The task event refreshes the list and header switches. Refresh this
        # settings editor too when its form is already open.
        page = getattr(getattr(og, "main_window", None), "tasks_page", None)
        detail = getattr(page, "detail", None)
        if detail is not None and detail.task is self and detail.form is not None:
            editor = detail.form.config_widget_by_key.get(KEY_USE_CUSTOM_TEAMS)
            if editor is not None:
                editor.update_value()

    def refresh_summary_info(self):
        teams = list_imported_teams()
        active_labels = [
            f"{t['folder_name']} ({t['version']})" if t["version"] else t["folder_name"]
            for t in teams if t.get("active")
        ]
        if not self.enabled:
            active_labels = ["已暂停（使用 OK-WW 默认流程）"]
        self.info_set("当前模式", "已导入自定义队伍" if self.enabled else "OK-WW 默认队伍流程")
        self.info_set("路由状态", "已启用" if self.enabled else "已停用")
        self.info_set("已导入队伍数", len(teams))
        self.info_set("当前激活队伍轴", active_labels or ["无"])

    def validate_config(self, key, value):
        if not getattr(self, "_ready", False):
            return None

        if key == KEY_USE_CUSTOM_TEAMS:
            enabled = bool(value)
            if self.enabled != enabled or self.config.get(key) is not enabled:
                updated = self._apply_enabled(enabled)
                mode = self.info["当前模式"]
                self.log_info(f"已切换至{mode}（刷新任务: {len(updated)}）", notify=True)
            return None

        if key == KEY_OPEN_FOLDER:
            folder = get_custom_team_root(create=True).resolve()
            reveal_in_explorer(str(folder))
            return None

        if key == KEY_RELOAD_TOGGLE:
            updated = reload_live_tasks(getattr(self, "_executor", None))
            self.refresh_summary_info()
            msg = f"已重新扫描并热重载队伍代码（刷新任务: {len(updated)}）"
            self.log_info(msg, notify=True)
            return None

        if key == KEY_IMPORT_PATH:
            cleaned = str(value or "").strip().strip('"').strip("'")
            if not cleaned:
                return None
            variant = str(self.config.get(KEY_VARIANT) or "").strip() or None
            try:
                result = import_team_source(cleaned, variant=variant, activate=True, verify_load=True)
            except Exception as exc:
                return f"导入队伍失败: {exc}"
            reload_live_tasks(getattr(self, "_executor", None))
            self.refresh_summary_info()
            ver = f" v{result['version']}" if result.get("version") else ""
            self.log_info(
                f"成功导入队伍轴: {result['name']}{ver} -> {result['folder_name']}",
                notify=True,
            )
            return None

        return None

    def run(self):
        if getattr(self, "_ready", False) and self.config.get(KEY_IMPORT_PATH):
            dict.__setitem__(self.config, KEY_IMPORT_PATH, "")
            self.config.save_file()
        self.refresh_summary_info()
        return False
