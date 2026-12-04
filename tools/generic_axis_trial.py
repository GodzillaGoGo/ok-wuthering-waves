"""Generic bounded MCP trial task for any axis_spec.toml-backed custom team.

Handles:
1. Exiting a pause menu (clicking 继续挑战 or 重新挑战 + 确认 if needed) so the
   trial can run repeatedly from a clean preparation state.
2. Verifying the 3-character lineup and active custom team router.
3. Walking up to the Echo Key (回音之钥/回音之玥/开启挑战) with ``walk_until_f``,
   pressing F with ``pick_f``, and waiting for real combat via ``wait_combat``.
4. Running bounded opener/loop stages under single-controller protection
   (AutoCombat paused during trial), writing JSONL telemetry + capped ROI shots,
   and safely pausing via ESC before restoring AutoCombat.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback

from src.task.BaseCombatTask import BaseCombatTask, NotInCombatException
from src.teams.framework import (
    MODE_STRICT_TRACE,
    TeamAxisRuntime,
    TelemetryCollector,
    load_axis_spec,
)
from src.teams.loader import normalize_team, reload_live_tasks

DEFAULT_REQUEST_PATH = Path(__file__).resolve().parents[2] / "plans" / "trial_request.json"
CRYSTAL_PROMPT_RE = re.compile(r"回音之钥|回音之玥|开启挑战|开始挑战")
RETRY_CONFIRM_RE = re.compile(r"是否以当前队伍配置重新进行挑战|重新挑战并保存挑战结果后将重置当前队伍")
PAUSE_MENU_RE = re.compile(r"重新挑战|放弃挑战|离开挑战|继续挑战|暂离|队伍得分|当前总积分")


class Task(BaseCombatTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "Generic Axis Bounded Trial"
        self.req: dict = {}
        self._auto_combat = None
        self._auto_combat_before: bool | None = None
        self.result: dict = {}

    def _load_request(self) -> dict:
        path = Path(os.environ.get("OKWW_AXIS_TRIAL_REQUEST") or DEFAULT_REQUEST_PATH)
        if not path.is_file():
            raise FileNotFoundError(f"Trial request JSON not found: {path}")
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def _find_auto_combat(self):
        for task in self.executor.get_all_tasks():
            if type(task).__name__ == "AutoCombatTask":
                return task
        return None

    def _release_inputs(self):
        for fn in (
            lambda: self.mouse_up(),
            lambda: self.send_key_up("w"),
            lambda: self.send_key_up("a"),
            lambda: self.send_key_up("s"),
            lambda: self.send_key_up("d"),
            lambda: self.send_key_up("e"),
        ):
            try:
                fn()
            except Exception:
                pass

    def _write_result(self):
        out = Path(self.artifact_directory) / "result.json"
        out.write_text(json.dumps(self.result, ensure_ascii=False, indent=2), encoding="utf-8")

    def reset_to_start(self):
        self._release_inputs()

    def _click_text_button(self, pattern: re.Pattern, *, sleep_s: float = 0.8) -> bool:
        boxes = self.ocr(match=pattern)
        if not boxes:
            return False
        self.click(boxes[0], after_sleep=0)
        time.sleep(sleep_s)
        self.next_frame()
        return True

    def _drive_menus_to_prep_room(self, *, prefer_retry: bool = True, time_out: float = 25.0) -> bool:
        """Handle pause dialogs, confirmation popups, and settlement screens until in prep room.

        Follows the real in-game flow:
        - Pause/quit dialog -> click 重新挑战 (or 确认 if a confirm modal is up), then confirm.
        - Settlement screen -> click 重新挑战 (and 确认 if prompted) to return to the prep room.
        - Outer roster screen -> click 前往 if present.
        Never sends extra ESC keys once a transition has been clicked.
        """
        retry_re = re.compile(r"^重新挑战$")
        confirm_re = re.compile(r"^确认$")
        resume_re = re.compile(r"^继续挑战$")
        go_re = re.compile(r"^前往$")
        sys_menu_re = re.compile(r"恢复默认|系统设置|退出游戏|返回登录")
        modal_hint_re = re.compile(r"是否|将清空|确认退出|放弃挑战|离开挑战|退出挑战|重新挑战")

        deadline = time.monotonic() + time_out
        clicked_retry = False
        while time.monotonic() < deadline:
            try:
                self.next_frame()
                if self.in_team_and_world() and not self.ocr(match=confirm_re) and not self.ocr(match=retry_re):
                    return True

                if self.ocr(match=RETRY_CONFIRM_RE) or (self.ocr(match=confirm_re) and self.ocr(match=modal_hint_re)):
                    if self._click_text_button(confirm_re, sleep_s=1.0):
                        self.log_info("Clicked 确认 on confirmation dialog")
                        continue

                if prefer_retry and self.ocr(match=retry_re):
                    if self._click_text_button(retry_re, sleep_s=1.0):
                        clicked_retry = True
                        self.log_info("Clicked 重新挑战 from pause/settlement screen")
                        continue

                if not prefer_retry and not clicked_retry and self.ocr(match=resume_re):
                    if self._click_text_button(resume_re, sleep_s=0.8):
                        self.log_info("Clicked 继续挑战 to resume preparation room")
                        continue

                if self.ocr(match=go_re):
                    if self._click_text_button(go_re, sleep_s=1.2):
                        self.log_info("Clicked 前往 to enter preparation room")
                        continue

                if not clicked_retry and self.ocr(match=sys_menu_re):
                    self.log_info("Closing ESC system menu")
                    self.send_key("esc", after_sleep=0)
                    time.sleep(0.8)
                    continue
            except NotInCombatException:
                pass

            time.sleep(0.5)

        try:
            self.next_frame()
            return bool(self.in_team_and_world())
        except NotInCombatException:
            return False

    def _prepare_world_from_menu(self):
        """If parked on pause/settlement/confirm menu, enter a clean preparation room."""
        self.next_frame()
        if self.in_team_and_world() and not self.ocr(match=re.compile(r"^重新挑战$|^确认$")):
            return
        ok = self._drive_menus_to_prep_room(
            prefer_retry=bool(self.req.get("prefer_retry_from_menu", True)),
            time_out=25.0,
        )
        if not ok:
            raise RuntimeError("Could not reach clean preparation room HUD from current menu")

    def _reload_shared_team_modules(self):
        """Reload reusable char atomic modules so the live OK-WW process picks up edits."""
        ordered = [
            "src.teams.chars.common",
            "src.teams.chars.suisui",
            "src.teams.chars.chisa",
            "src.teams.chars.yangyang_sp",
            "src.teams.chars",
        ]
        reloaded = []
        for mod_name in ordered:
            mod = sys.modules.get(mod_name)
            if mod is not None:
                importlib.reload(mod)
                reloaded.append(mod_name)
        if reloaded:
            self.log_info(f"Reloaded live char modules: {reloaded}")

    def verify_start_state(self):
        self.req = self._load_request()
        self.next_frame()
        if self.frame is None or self.frame.size == 0:
            raise RuntimeError("Game capture frame is unavailable")

        # Disable AutoCombat before exiting menu so it never steals control.
        self._auto_combat = self._find_auto_combat()
        if self._auto_combat is not None:
            self._auto_combat_before = bool(self._auto_combat.enabled)
            if self._auto_combat_before:
                self._auto_combat.disable()

        self._prepare_world_from_menu()
        self._reload_shared_team_modules()
        reload_live_tasks(self.executor)
        self.load_chars()

        expected = normalize_team(self.req["expected_team"])
        actual_names = [getattr(c, "name", None) for c in (self.chars or []) if c is not None]
        if len(actual_names) != 3 or tuple(sorted(actual_names, key=str.casefold)) != expected:
            if self._auto_combat is not None and self._auto_combat_before:
                self._auto_combat.enable()
            raise RuntimeError(
                f"Expected team {expected}, but detected {actual_names} on field. "
                "Please switch to the target party before starting the trial."
            )
        if not getattr(self, "_active_custom_team", None):
            if self._auto_combat is not None and self._auto_combat_before:
                self._auto_combat.enable()
            raise RuntimeError(
                f"Custom team router did not activate a custom team for {expected}. "
                "Import the team via tools/import_team.py first."
            )

    def _enter_pause_safely(self) -> bool:
        """Exit active combat or settlement cleanly back to the preparation room.

        1. If still in combat, press ESC once to open the pause/quit dialog.
        2. Click 重新挑战 (and 确认 on any confirmation modal) — works for both
           mid-combat ESC dialogs and post-combat settlement screens.
        3. Wait until back in the clean preparation room (in_team_and_world,
           not in combat) so the next iteration can start immediately.
        """
        self._release_inputs()
        menu_visible = False
        for _ in range(3):
            try:
                self.next_frame()
                if self.ocr(match=PAUSE_MENU_RE) or self.ocr(match=re.compile(r"^确认$")):
                    menu_visible = True
                    break
                if self.in_team_and_world() and not self.in_combat():
                    # Already safely back in preparation room (not in combat).
                    return True
                self.send_key("esc", after_sleep=0)
                time.sleep(0.9)
            except NotInCombatException:
                time.sleep(0.6)
                self.next_frame()
                if self.ocr(match=PAUSE_MENU_RE) or self.ocr(match=re.compile(r"^确认$")):
                    menu_visible = True
                    break

        if not menu_visible:
            self.next_frame()
            menu_visible = bool(self.ocr(match=PAUSE_MENU_RE) or self.ocr(match=re.compile(r"^确认$")))

        if not menu_visible:
            return bool(self.in_team_and_world() and not self.in_combat())

        # Drive pause/settlement/confirm dialogs cleanly back to the preparation room.
        returned_to_prep = self._drive_menus_to_prep_room(prefer_retry=True, time_out=25.0)
        self.result["returned_to_prep"] = returned_to_prep
        if returned_to_prep:
            return True
        # Fallback: at least verify we are safely parked on a pause/settlement menu.
        self.next_frame()
        return bool(self.ocr(match=PAUSE_MENU_RE))

    def _approach_crystal_and_start_combat(self):
        if not self.req.get("approach_crystal", True):
            return
        if self.in_combat() and not self.find_f_with_text(target_text=CRYSTAL_PROMPT_RE):
            self.log_info("Already in combat; starting axis immediately")
            return

        if not self.find_f_with_text(target_text=CRYSTAL_PROMPT_RE):
            self.log_info("Walking toward Echo Key until F interaction prompt appears")
            reached = self.walk_until_f(
                time_out=float(self.req.get("walk_timeout_s", 14.0)),
                raise_if_not_found=False,
                target_text=CRYSTAL_PROMPT_RE,
                check_combat=False,
            )
            if not reached and not self.find_f_with_text(target_text=CRYSTAL_PROMPT_RE):
                raise RuntimeError("Could not reach Echo Key (回音之钥/开启挑战) interaction prompt")

        self.log_info("Echo Key prompt detected; interacting with F")
        if not self.pick_f(handle_claim=False):
            # Fallback direct F press if pick_f returned False on custom prompt text
            self.send_key("f")
            self.executor.sleep(0.6)

        if not self.wait_combat(target=True, time_out=25, raise_if_not_found=False):
            raise RuntimeError("Combat did not start after interacting with Echo Key")

        self.load_chars()
        self.log_info("Combat confirmed active; launching axis engine")

    def run(self):
        artifacts = Path(self.artifact_directory)
        self.result = {
            "status": "starting",
            "request": self.req,
            "active_custom_team": getattr(self, "_active_custom_team", None),
            "auto_combat_before": self._auto_combat_before,
            "auto_combat_restored": False,
            "safe_pause": False,
            "combat_confirmed": False,
            "stages_executed": 0,
            "completed_cycles": 0,
            "unverified_count": 0,
            "error": None,
        }

        spec_path = Path(self.req["spec_path"])
        if not spec_path.is_absolute():
            spec_path = Path(__file__).resolve().parents[1] / spec_path
        spec = load_axis_spec(spec_path)

        mode = str(self.req.get("mode", MODE_STRICT_TRACE))
        scope = str(self.req.get("scope", "full"))
        cycle_limit = self.req.get("cycle_limit", 1)
        target_stage_id = self.req.get("target_stage_id")
        timeout_s = float(self.req.get("timeout_s", 120.0))

        started_at = time.monotonic()
        try:
            self._approach_crystal_and_start_combat()
            self.result["combat_confirmed"] = True

            telemetry = TelemetryCollector("__".join(spec.team), run_dir=artifacts)
            io_factory = getattr(type(self.chars[0]), "axis_io_factory", None)
            TeamAxisRuntime.invalidate(self, spec.team)
            runtime = TeamAxisRuntime.for_task(
                self,
                spec,
                io_factory=io_factory,
                engine_options={
                    "mode": mode,
                    "scope": scope,
                    "cycle_limit": cycle_limit,
                    "target_stage_id": target_stage_id,
                },
                telemetry_factory=lambda: telemetry,
            )

            self.combat_start = time.time()
            self.in_combat_check_time = time.time()
            self.result["status"] = "running"
            self._write_result()

            while not runtime.engine.finished:
                if time.monotonic() - started_at > timeout_s:
                    raise TimeoutError(f"Axis trial exceeded timeout of {timeout_s:.1f}s")
                runtime.step()
                self.result["stages_executed"] += 1
                self.result["completed_cycles"] = runtime.engine.completed_cycles
                self.result["unverified_count"] = runtime.engine.unverified_count
                self._write_result()

            self.result["status"] = "completed"
        except NotInCombatException as exc:
            self.result["status"] = "left_combat"
            self.result["error"] = f"{type(exc).__name__}: {exc}"
        except Exception as exc:
            self.result["status"] = "failed"
            self.result["error"] = f"{type(exc).__name__}: {exc}"
            self.result["traceback"] = traceback.format_exc()
            raise
        finally:
            self._release_inputs()
            if self.req.get("pause_on_finish", True):
                try:
                    self.result["safe_pause"] = self._enter_pause_safely()
                except Exception as exc:
                    self.result["pause_error"] = f"{type(exc).__name__}: {exc}"
            if self._auto_combat is not None and self._auto_combat_before:
                if self.result["safe_pause"] or not self.req.get("pause_on_finish", True):
                    self._auto_combat.enable()
                    self.result["auto_combat_restored"] = True
            self.result["elapsed_s"] = round(time.monotonic() - started_at, 2)
            self._write_result()
