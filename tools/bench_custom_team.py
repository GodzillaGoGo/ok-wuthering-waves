"""One bounded Echo Key challenge. Load Task through the OK-WW task runner."""

import ctypes
import importlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time

from ok import TaskDisabledException
from src.task.BaseCombatTask import BaseCombatTask, NotInCombatException
from src.teams.loader import normalize_team, reload_live_tasks


DEFAULT_REQUEST = Path(__file__).resolve().parents[2] / 'plans' / 'bench_request.json'
DEFAULT_TEAM = ['Chisa', 'Suisui', 'YangYangSp']
FLS_TEAM = ('Hiyuki', 'Lucilla', 'Suisui')
QDM_TEAM = ('Denia', 'Mornye', 'Qingxiao')
CSV_TEAM = ('Camellya', 'Sanhua', 'Verina')
KZS_TEAM = ('Carlotta', 'ShoreKeeper', 'Zhezhi')
CYB_TEAM = ('Baizhi', 'Calcharo', 'Yangyang')
FKW_TEAM = ('Cantarella', 'Phrolova', 'Verina')
KXF_TEAM = ('Cartethyia', 'Ciaccona', 'Rover')
ALM_TEAM = ('Aemeath', 'Linnai', 'Mornye')
KEY_PROMPT = re.compile(r'回音之钥|回音之玥|开启挑战|开始挑战')


def load_request():
    path = Path(os.getenv('OKWW_BENCH_REQUEST') or DEFAULT_REQUEST)
    req = {'expected_team': DEFAULT_TEAM, 'timeout_s': 260}
    if path.exists():
        req.update(json.loads(path.read_text(encoding='utf-8-sig')))
    timeout = float(req['timeout_s'])
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('timeout_s must be finite and positive')
    team = normalize_team(req['expected_team'])
    profiles = ('baseline',)
    default_profile = 'baseline'
    if team == tuple(DEFAULT_TEAM):
        req.setdefault('expected_variant', 'yqs-2yu1cang')
        profiles = ('baseline', 'yanlan_tune')
        default_profile = 'yanlan_tune'
    elif team == FLS_TEAM:
        import src.teams.fls_4r22ju.rotation as fls_rot

        fls_rot = importlib.reload(fls_rot)
        req.setdefault('expected_variant', 'fls-4r22ju')
        profiles = tuple(fls_rot.PROFILES)
        default_profile = 'sig_tune'
    elif team == QDM_TEAM:
        import src.teams.qdm_5r5z.macro_tables as qdm_tables
        import src.teams.qdm_5r5z.rotation as qdm_rot

        importlib.reload(qdm_tables)
        qdm_rot = importlib.reload(qdm_rot)
        req.setdefault('expected_variant', 'qdm-5r5z')
        profiles = tuple(qdm_rot.PROFILES)
    elif team == CSV_TEAM:
        import src.teams.csv_double_intro.profiles as csv_profiles

        csv_profiles = importlib.reload(csv_profiles)

        req.setdefault('expected_variant', 'csv-double-intro')
        profiles = tuple(csv_profiles.PROFILES)
        default_profile = 'matrix_tune'
    elif team == KZS_TEAM:
        import src.teams.kzs_matrix.profiles as kzs_profiles

        kzs_profiles = importlib.reload(kzs_profiles)
        req.setdefault('expected_variant', 'kzs-matrix')
        profiles = tuple(kzs_profiles.PROFILES)
        default_profile = kzs_profiles.DEFAULT_PROFILE
    elif team == CYB_TEAM:
        import src.teams.cyb_wheelchair.profiles as cyb_profiles

        cyb_profiles = importlib.reload(cyb_profiles)
        req.setdefault('expected_variant', 'cyb-wheelchair')
        profiles = tuple(cyb_profiles.PROFILES)
        default_profile = cyb_profiles.DEFAULT_PROFILE
    elif team == FKW_TEAM:
        import src.teams.fkw_wheelchair.profiles as fkw_profiles

        fkw_profiles = importlib.reload(fkw_profiles)
        req.setdefault('expected_variant', 'fkw-wheelchair')
        profiles = tuple(fkw_profiles.PROFILES)
        default_profile = fkw_profiles.DEFAULT_PROFILE
    elif team == KXF_TEAM:
        import src.teams.kxf_4r2.profiles as kxf_profiles

        kxf_profiles = importlib.reload(kxf_profiles)
        req.setdefault('expected_variant', 'kxf-4r2')
        profiles = tuple(kxf_profiles.PROFILES)
        default_profile = kxf_profiles.DEFAULT_PROFILE
    elif team == ALM_TEAM:
        if req.get('expected_variant') == 'alm-lshan-5r2':
            import src.teams.alm_lshan_5r2.profiles as alm_profiles
        else:
            import src.teams.alm_fengmian.profiles as alm_profiles

        alm_profiles = importlib.reload(alm_profiles)
        req.setdefault('expected_variant', 'alm-fengmian')
        profiles = tuple(alm_profiles.PROFILES)
        default_profile = alm_profiles.DEFAULT_PROFILE
    req.setdefault('profile', default_profile)
    if req['profile'] not in profiles:
        raise ValueError(f"Unknown profile {req['profile']!r}")
    return req


def parse_settlement(words):
    """Read the team score adjacent to its own label, never the account total."""
    result = dict(score=None, rank=None, progress=None, boss_hp=None)
    for i, word in enumerate(words):
        if word.startswith('队伍得分'):
            value = word.removeprefix('队伍得分').strip(' ：:')
            candidates = [value] if value else words[i + 1:i + 3]
            for cand in candidates:
                if '当前总积分' in cand or '挑战进度' in cand:
                    break
                if re.fullmatch(r'\d{1,6}', cand):
                    result['score'] = int(cand)
                    break
        if re.fullmatch(r'S{1,3}|[ABCD]', word):
            result['rank'] = word
        if re.fullmatch(r'第\s*\d+\s*轮(?:[（(][\d\s/]+[）)])?', word):
            result['progress'] = word
        if re.fullmatch(r'\d+(?:\.\d+)?%', word):
            result['boss_hp'] = word
    return result


def _ensure_foreground(task, wait_s=0.0, activate=True):
    try:
        win = task.executor.interaction.hwnd_window
        if win.is_foreground():
            return True
        if not activate:
            return False
        hwnd = getattr(win, 'hwnd', 0)
        if isinstance(hwnd, int) and hwnd > 0:
            user32 = ctypes.windll.user32
            user32.ShowWindow(hwnd, 9)
            user32.SwitchToThisWindow(hwnd, True)
            time.sleep(0.15)
        deadline = time.monotonic() + max(0.0, float(wait_s))
        while not win.is_foreground() and time.monotonic() < deadline:
            time.sleep(0.2)
        return bool(win.is_foreground())
    except Exception:
        return False


class Task(BaseCombatTask):
    _fighting = False
    _yqs2_benchmark = True
    _yqs2_deadline = None

    def reset_to_start(self):
        self.req = load_request()
        self._settled = False
        self._check_settlement_at = 0.0
        self._fighting = False

    def verify_start_state(self):
        self.next_frame()
        if self.frame is None or not self.frame.size:
            raise RuntimeError('Game capture unavailable')
        if not self.in_team_and_world() and not self.ocr(match=re.compile(r'重新挑战|继续挑战|确认|前往')):
            raise RuntimeError('Expected preparation room, challenge menu, or settlement')

    def next_frame(self):
        if self._yqs2_deadline is not None and time.monotonic() >= self._yqs2_deadline:
            raise TimeoutError('Custom team challenge timed out')
        return super().next_frame()

    def _prep(self, *, allow_pause):
        """Drive only recognized retry/confirmation dialogs. Escape active combat once."""
        deadline = time.monotonic() + 25
        retry = False
        while time.monotonic() < deadline:
            self.next_frame()
            boxes = self.ocr()
            labels = {str(b.name).strip(): b for b in boxes}
            button = None
            if '确认' in labels and (retry or any('重新' in w and '挑战' in w for w in labels)):
                button = '确认'
            elif '重新挑战' in labels:
                button = '重新挑战'
                retry = True
            elif '前往' in labels:
                button = '前往'
            elif self.in_team_and_world():
                if not self.in_combat():
                    return True
                if allow_pause:
                    self.send_key('esc', after_sleep=0)
                    allow_pause = False
            if button:
                self.click(labels[button], after_sleep=0)
                allow_pause = False
            time.sleep(0.6)
        return False

    def _verify_party(self):
        active = getattr(self, '_active_custom_team', None)
        chars = self.chars or []
        actual = [c.name for c in chars if c]
        if len(actual) != 3 or normalize_team(actual) != normalize_team(self.req['expected_team']) or not active:
            raise RuntimeError(f'Unexpected routed party {actual}, active={active}')
        folder = Path(active['folder']).resolve()
        variant = self.req.get('expected_variant')
        if variant and folder.name != f"{active['team_key']}__{variant}":
            raise RuntimeError(f'Expected variant {variant}, active={folder.name}')
        for char in chars:
            origin = Path(sys.modules[type(char).__module__].__file__).resolve()
            if origin.parent != folder:
                raise RuntimeError(f'{char.name} came from {origin}, expected {folder}')
        return active

    def _release(self):
        errors = []
        for char in self.chars or []:
            for name in ('release_all', 'release_attack'):
                try:
                    release = getattr(char, name, None)
                    if release is not None:
                        release()
                except Exception as exc:
                    errors.append(str(exc))
        for release, args in [(self.mouse_up, ())] + [(self.send_key_up, (k,)) for k in 'wasde']:
            try:
                release(*args)
            except Exception as exc:
                errors.append(str(exc))
        return errors

    def _settlement(self):
        deadline = time.monotonic() + 7
        best = None
        while time.monotonic() < deadline:
            self.next_frame()
            words = [str(b.name).strip() for b in self.ocr()]
            if any('队伍得分' in w for w in words):
                parsed = parse_settlement(words)
                if parsed['score'] is not None:
                    best = parsed
                    if parsed['rank'] is not None:
                        return best
            time.sleep(0.3)
        return best

    def run(self):
        artifacts = Path(self.artifact_directory)
        auto = next((t for t in self.executor.get_all_tasks() if type(t).__name__ == 'AutoCombatTask'), None)
        enabled = bool(auto and auto.enabled)
        started = time.monotonic()
        result = dict(status='starting', request=self.req, auto_combat_before=enabled,
                      auto_combat_restored=False, returned_to_prep=False, combat_confirmed=False,
                      **parse_settlement([]))
        try:
            if enabled:
                auto.disable()
            if not self._prep(allow_pause=False):
                raise RuntimeError('Could not verify preparation room')
            reload_live_tasks(self.executor)
            self.load_chars()
            result['active_team'] = self._verify_party()
            fg_wait = float(self.req.get('foreground_wait_s', 0.0) or 0.0)
            passive_foreground = self.req.get('require_foreground') is False and fg_wait <= 0
            if not passive_foreground:
                fg_ready = _ensure_foreground(self, wait_s=fg_wait)
                if self.req.get('require_foreground') and not fg_ready:
                    raise RuntimeError('Game window is not in foreground (required for SendInput)')
            self._yqs2_deadline = time.monotonic() + float(self.req['timeout_s'])
            if not self.walk_until_f(time_out=14, raise_if_not_found=False, target_text=KEY_PROMPT):
                raise RuntimeError('Echo Key prompt missing')
            if not self.pick_f(handle_claim=False):
                raise RuntimeError('Echo Key interaction failed')
            if not self.wait_combat(target=True, time_out=25, raise_if_not_found=False):
                raise RuntimeError('Challenge did not enter combat')
            result['combat_confirmed'] = True
            result['foreground_before_combat'] = _ensure_foreground(self, activate=not passive_foreground)
            self.use_liberation = True
            team = normalize_team(self.req.get('expected_team', DEFAULT_TEAM))
            if team == tuple(DEFAULT_TEAM):
                stem = 'yqs_2yu1cang'
                self._yqs2_summary_path = artifacts / f'{stem}_summary.json'
                self._yqs2_profile = self.req['profile']
            elif team == FLS_TEAM:
                stem = 'fls_4r22ju'
                self._fls_summary_path = artifacts / f'{stem}_summary.json'
                self._fls_profile = self.req['profile']
            elif team == QDM_TEAM:
                stem = 'qdm_5r5z'
                self._qdm_summary_path = artifacts / f'{stem}_summary.json'
                self._qdm_profile = self.req['profile']
            elif team == CSV_TEAM:
                stem = 'csv_double_intro'
                self._csv_summary_path = artifacts / f'{stem}_summary.json'
                self._csv_profile = self.req['profile']
            elif team == KZS_TEAM:
                stem = 'kzs_matrix'
                self._kzs_summary_path = artifacts / f'{stem}_summary.json'
                self._kzs_profile = self.req['profile']
            elif team == CYB_TEAM:
                stem = 'cyb_wheelchair'
                self._cyb_summary_path = artifacts / f'{stem}_summary.json'
                self._cyb_profile = self.req['profile']
            elif team == FKW_TEAM:
                stem = 'fkw_wheelchair'
                self._fkw_summary_path = artifacts / f'{stem}_summary.json'
                self._fkw_profile = self.req['profile']
            elif team == KXF_TEAM:
                stem = 'kxf_4r2'
                self._kxf_summary_path = artifacts / f'{stem}_summary.json'
                self._kxf_profile = self.req['profile']
            elif team == ALM_TEAM and self.req.get('expected_variant') == 'alm-lshan-5r2':
                stem = 'alm_lshan_5r2'
                self._alm_lshan_summary_path = artifacts / f'{stem}_summary.json'
                self._alm_lshan_profile = self.req['profile']
            elif team == ALM_TEAM:
                stem = 'alm_fengmian'
                self._alm_summary_path = artifacts / f'{stem}_summary.json'
                self._alm_profile = self.req['profile']
            else:
                stem = '_'.join(team).lower()
            self._custom_team_profile = self.req['profile']
            self._custom_team_summary_path = artifacts / f'{stem}_summary.json'
            self.load_chars()
            self._verify_party()
            self._fighting = True
            try:
                self.switch_healer()
                while self.in_combat():
                    self.next_frame()
                    self.get_current_char(raise_exception=True).perform()
            except NotInCombatException:
                pass
            finally:
                self._fighting = False
                self._yqs2_deadline = None
                result['release_errors'] = self._release()
            settlement = self._settlement()
            if settlement is None:
                result['status'] = 'left_combat'
            else:
                result.update(settlement)
                result['status'] = 'completed' if settlement.get('score') is not None else 'partial_ocr'
        except TaskDisabledException:
            result['status'] = 'cancelled'
            raise
        except Exception as exc:
            result.update(status='timeout' if isinstance(exc, TimeoutError) else 'failed',
                          error=f'{type(exc).__name__}: {exc}')
            raise
        finally:
            self._yqs2_deadline = None
            self._fighting = False
            try:
                result.setdefault('release_errors', []).extend(self._release())
                if result['status'] != 'cancelled':
                    result['returned_to_prep'] = self._prep(allow_pause=True)
                if enabled and result['returned_to_prep'] and not result['release_errors']:
                    auto.enable()
                    result['auto_combat_restored'] = True
            except Exception as exc:
                result['cleanup_error'] = f'{type(exc).__name__}: {exc}'
            finally:
                result['wall_s'] = round(time.monotonic() - started, 3)
                (artifacts / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
        if result['status'] != 'completed' or not result['returned_to_prep'] or result['release_errors']:
            raise RuntimeError(f"Benchmark {result['status']}, returned_to_prep={result['returned_to_prep']}")
        return result
