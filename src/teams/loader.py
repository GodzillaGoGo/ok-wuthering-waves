"""Custom three-character team loader and runtime router for OK-WW.

Stores imported teams under ``configs/custom_teams/<RoleA>__<RoleB>__<RoleC>[__variant]/``
(ignored by Git) and hooks ``BaseCombatTask.load_chars`` at runtime without modifying
upstream tracked files.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from types import ModuleType
from typing import Iterable

from ok import Logger
from ok.util.config import Config

from src.char.BaseChar import BaseChar
from src.char.CharFactory import char_dict

logger = Logger.get_logger(__name__)

CUSTOM_TEAM_FOLDER = "custom_teams"
TEAM_MANIFEST_FILE = "team.json"
AXIS_SPEC_FILE = "axis_spec.toml"
ACTIVE_TEAMS_FILE = "active_teams.json"
SYNTHETIC_ROOT_PKG = "_ok_ww_custom_teams"

CHARACTER_ALIASES = {
    "buling": "Douling",
    "sigrika": "Xigelika",
    "lynae": "Linnai",
    "luuk herssen": "Luhesi",
    "xiangli yao": "Xiangliyao",
    "shorekeeper": "ShoreKeeper",
    "havocrover": "Rover",
    "yangyang: xuanling": "YangYangSp",
    "yangyangsp": "YangYangSp",
    "yangyang_sp": "YangYangSp",
    "秧秧·玄翎": "YangYangSp",
    "秧秧·玄灵": "YangYangSp",
    "千咲": "Chisa",
    "穗穗": "Suisui",
    "绯雪": "Hiyuki",
    "洛瑟菈": "Lucilla",
    "洛瑟拉": "Lucilla",
    "清霄": "Qingxiao",
    "清宵": "Qingxiao",
    "达妮娅": "Denia",
    "达尼亚": "Denia",
    "达尼娅": "Denia",
    "莫宁": "Mornye",
    "椿": "Camellya",
    "散华": "Sanhua",
    "维里奈": "Verina",
    "维利奈": "Verina",
}

_TEAM_CLASS_CACHE: dict[tuple[str, str], dict[str, type[BaseChar]]] = {}
_ROUTER_ENABLED = True


def _build_char_maps() -> tuple[dict[str, type[BaseChar]], dict[str, str]]:
    builtin_classes: dict[str, type[BaseChar]] = {}
    alias_map: dict[str, str] = {}
    for label_name, info in char_dict.items():
        cls = info.get("cls")
        if cls is None or not isinstance(cls, type) or not issubclass(cls, BaseChar):
            continue
        cls_name = cls.__name__
        builtin_classes[cls_name] = cls
        alias_map[cls_name.casefold()] = cls_name
        alias_map[str(label_name).casefold()] = cls_name
        canonical = info.get("canonical_name")
        if canonical:
            alias_map[str(canonical).casefold()] = cls_name
    for alias, target in CHARACTER_ALIASES.items():
        if target in builtin_classes:
            alias_map[alias.casefold()] = target
    return builtin_classes, alias_map


def get_builtin_char_classes() -> dict[str, type[BaseChar]]:
    classes, _ = _build_char_maps()
    return classes


def resolve_char_name(char_or_name) -> str:
    """Resolve a BaseChar instance, class, display alias, or label to canonical builtin class name."""
    classes, aliases = _build_char_maps()
    if isinstance(char_or_name, BaseChar):
        if char_or_name.char_name and str(char_or_name.char_name).casefold() in aliases:
            return aliases[str(char_or_name.char_name).casefold()]
        raw = char_or_name.name
    elif isinstance(char_or_name, type) and issubclass(char_or_name, BaseChar):
        raw = char_or_name.__name__
    elif isinstance(char_or_name, str):
        raw = char_or_name.strip()
    else:
        raise ValueError(f"Unsupported character identifier: {char_or_name!r}")

    if raw in classes:
        return raw
    key = raw.casefold()
    if key in aliases:
        return aliases[key]
    raise ValueError(f"Unknown character: {raw!r}")


def normalize_team(members: Iterable) -> tuple[str, str, str]:
    """Normalize 3 team members into a slot-order-independent sorted tuple of builtin class names."""
    resolved = sorted({resolve_char_name(item) for item in members}, key=str.casefold)
    if len(resolved) != 3:
        raise ValueError(f"A custom team must contain 3 distinct registered characters, got: {resolved}")
    return (resolved[0], resolved[1], resolved[2])


def get_team_key(members: Iterable) -> str:
    return "__".join(normalize_team(members))


def get_custom_team_root(root: str | Path | None = None, create: bool = False) -> Path:
    if root is not None:
        folder = Path(root)
    else:
        config_folder = getattr(Config, "config_folder", None) or "configs"
        folder = Path(config_folder) / CUSTOM_TEAM_FOLDER
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def _active_teams_path(root: str | Path | None = None, create: bool = False) -> Path:
    return get_custom_team_root(root=root, create=create) / ACTIVE_TEAMS_FILE


def load_active_teams(root: str | Path | None = None) -> dict[str, str]:
    path = _active_teams_path(root=root, create=False)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}
    except (OSError, ValueError) as exc:
        logger.warning(f"Failed to read {path}: {exc}")
    return {}


def set_active_team(team_or_key, folder_name_or_builtin: str | None, root: str | Path | None = None) -> dict[str, str]:
    if isinstance(team_or_key, str) and "__" in team_or_key:
        parts = team_or_key.split("__")[:3]
        team_key = get_team_key(parts)
    elif isinstance(team_or_key, str) and "," in team_or_key:
        team_key = get_team_key([p.strip() for p in team_or_key.split(",") if p.strip()])
    else:
        team_key = get_team_key(team_or_key)

    mapping = load_active_teams(root=root)
    if folder_name_or_builtin is None or folder_name_or_builtin == "":
        mapping.pop(team_key, None)
    else:
        mapping[team_key] = folder_name_or_builtin
    path = _active_teams_path(root=root, create=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return mapping


def inspect_team_folder(folder: Path) -> dict | None:
    """Inspect a candidate team directory and return normalized metadata, or None if not a team dir."""
    if not folder.is_dir() or folder.name.startswith((".", "_")):
        return None

    manifest_path = folder / TEAM_MANIFEST_FILE
    manifest: dict = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                manifest = loaded
        except (OSError, ValueError) as exc:
            logger.warning(f"Ignoring invalid {manifest_path}: {exc}")
            return None

    classes = get_builtin_char_classes()
    py_files = {p.stem.casefold(): p for p in folder.glob("*.py") if p.name != "__init__.py"}

    raw_team = manifest.get("team")
    members: list[str] = []
    if isinstance(raw_team, str) and raw_team.strip():
        members = [part.strip() for part in raw_team.split(",") if part.strip()]
    elif isinstance(raw_team, list) and raw_team:
        members = [str(part).strip() for part in raw_team if str(part).strip()]
    elif "__" in folder.name:
        parts = folder.name.split("__")[:3]
        if len(parts) == 3:
            members = parts
    else:
        matched_roles = []
        for stem in py_files:
            try:
                matched_roles.append(resolve_char_name(stem))
            except ValueError:
                continue
        if len(matched_roles) == 3:
            members = matched_roles

    if not members:
        return None
    try:
        team_tuple = normalize_team(members)
    except ValueError as exc:
        logger.warning(f"Skipping custom team folder {folder}: {exc}")
        return None

    team_key = "__".join(team_tuple)
    role_files: dict[str, Path] = {}
    for role_name in team_tuple:
        candidate = folder / f"{role_name}.py"
        if candidate.is_file():
            role_files[role_name] = candidate
        elif role_name.casefold() in py_files:
            role_files[role_name] = py_files[role_name.casefold()]

    if not role_files:
        return None

    role_file_paths = set(role_files.values())
    helper_files = sorted(
        p.name for p in folder.glob("*.py")
        if p not in role_file_paths and p.name != "__init__.py"
    )
    enabled = (
        manifest.get("enabled", True) is not False
        and str(manifest.get("code_mode", "import")).casefold() != "builtin"
    )
    spec_path = folder / AXIS_SPEC_FILE

    return {
        "folder": folder,
        "folder_name": folder.name,
        "team": team_tuple,
        "team_key": team_key,
        "name": str(manifest.get("name") or folder.name),
        "version": str(manifest.get("version") or ""),
        "author": str(manifest.get("author") or ""),
        "description": str(manifest.get("description") or ""),
        "enabled": enabled,
        "role_files": {k: str(v) for k, v in role_files.items()},
        "helper_files": helper_files,
        "spec_file": str(spec_path) if spec_path.is_file() else None,
        "builtin_fallback_roles": [r for r in team_tuple if r not in role_files and r in classes],
    }


def list_imported_teams(root: str | Path | None = None) -> list[dict]:
    team_root = get_custom_team_root(root=root, create=False)
    if not team_root.is_dir():
        return []
    active_map = load_active_teams(root=root)
    teams: list[dict] = []
    for child in sorted(team_root.iterdir(), key=lambda p: p.name.casefold()):
        info = inspect_team_folder(child)
        if info is not None:
            teams.append(info)

    by_key: dict[str, list[dict]] = {}
    for item in teams:
        by_key.setdefault(item["team_key"], []).append(item)

    for team_key, group in by_key.items():
        configured = active_map.get(team_key)
        chosen_name = None
        if configured == "builtin":
            chosen_name = None
        elif configured and any(g["folder_name"] == configured and g["enabled"] for g in group):
            chosen_name = configured
        else:
            exact = next((g["folder_name"] for g in group if g["folder_name"] == team_key and g["enabled"]), None)
            chosen_name = exact or next((g["folder_name"] for g in group if g["enabled"]), None)
        for item in group:
            item["active"] = item["folder_name"] == chosen_name
    return teams


def resolve_active_team_folder(members: Iterable, root: str | Path | None = None) -> Path | None:
    try:
        team_key = get_team_key(members)
    except ValueError:
        return None
    team_root = get_custom_team_root(root=root, create=False)
    if not team_root.is_dir():
        return None

    active_map = load_active_teams(root=root)
    configured = active_map.get(team_key)
    if configured == "builtin":
        return None
    if configured:
        candidate = team_root / configured
        info = inspect_team_folder(candidate)
        if info and info["team_key"] == team_key and info["enabled"]:
            return candidate

    exact = team_root / team_key
    info = inspect_team_folder(exact)
    if info and info["team_key"] == team_key and info["enabled"]:
        return exact

    for item in list_imported_teams(root=root):
        if item["team_key"] == team_key and item["active"]:
            return item["folder"]
    return None


def _folder_fingerprint(folder: Path) -> str:
    digest = hashlib.sha256()
    files = {}
    for directory, subdirs, filenames in os.walk(folder):
        subdirs[:] = [name for name in subdirs if name != "__pycache__" and not name.startswith(".")]
        parent = Path(directory)
        for name in filenames:
            path = parent / name
            if path.suffix in {".py", ".toml"} or path == folder / TEAM_MANIFEST_FILE:
                files[path.relative_to(folder).as_posix()] = path

    for relative_path, path in sorted(files.items()):
        try:
            content = path.read_bytes()
        except OSError:
            continue
        digest.update(relative_path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    return digest.hexdigest()[:12]


def _ensure_synthetic_package(pkg_name: str, folder: Path) -> None:
    if SYNTHETIC_ROOT_PKG not in sys.modules:
        root_pkg = ModuleType(SYNTHETIC_ROOT_PKG)
        root_pkg.__path__ = []
        root_pkg.__package__ = SYNTHETIC_ROOT_PKG
        sys.modules[SYNTHETIC_ROOT_PKG] = root_pkg

    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(folder.resolve())]
        pkg.__package__ = pkg_name
        pkg.__file__ = str((folder / "__init__.py").resolve())
        sys.modules[pkg_name] = pkg


def load_team_classes(members: Iterable, folder: Path) -> dict[str, type[BaseChar]]:
    """Load the 3 role classes for ``members`` from ``folder``, supporting relative helper imports."""
    team_tuple = normalize_team(members)
    builtin_classes = get_builtin_char_classes()
    fallback = {role: builtin_classes[role] for role in team_tuple}

    info = inspect_team_folder(folder)
    if info is None or not info["enabled"]:
        return fallback

    fingerprint = _folder_fingerprint(folder)
    cache_key = (str(folder.resolve()), fingerprint)
    if cache_key in _TEAM_CLASS_CACHE:
        return dict(_TEAM_CLASS_CACHE[cache_key])

    safe_stem = re.sub(r"[^0-9A-Za-z_]", "_", folder.name)
    pkg_name = f"{SYNTHETIC_ROOT_PKG}.{safe_stem}_{fingerprint}"
    _ensure_synthetic_package(pkg_name, folder)

    loaded: dict[str, type[BaseChar]] = {}
    created_modules: list[str] = []
    try:
        for role_name in team_tuple:
            role_file_str = info["role_files"].get(role_name)
            if not role_file_str:
                loaded[role_name] = builtin_classes[role_name]
                continue
            role_path = Path(role_file_str)
            # Validate syntax before executing module code.
            source_text = role_path.read_text(encoding="utf-8-sig")
            ast.parse(source_text, filename=str(role_path))

            mod_name = f"{pkg_name}.{role_name}"
            spec = importlib.util.spec_from_file_location(mod_name, role_path)
            if spec is None or spec.loader is None:
                raise ImportError(f"Cannot create module spec for {role_path}")
            module = importlib.util.module_from_spec(spec)
            module.__package__ = pkg_name
            sys.modules[mod_name] = module
            created_modules.append(mod_name)
            spec.loader.exec_module(module)

            cls_obj = getattr(module, role_name, None)
            if not isinstance(cls_obj, type) or not issubclass(cls_obj, BaseChar):
                raise TypeError(f"{role_path} must define class {role_name}(BaseChar)")
            loaded[role_name] = cls_obj
    except Exception as exc:
        logger.error(f"Failed to load custom team from {folder}; falling back to builtin classes: {exc}")
        for mod_name in list(sys.modules):
            if mod_name == pkg_name or mod_name.startswith(pkg_name + "."):
                sys.modules.pop(mod_name, None)
        return fallback

    _TEAM_CLASS_CACHE[cache_key] = dict(loaded)
    logger.info(f"Loaded custom team '{info['name']}' ({info['version'] or 'unversioned'}) from {folder}")
    return loaded


def clear_team_cache() -> None:
    _TEAM_CLASS_CACHE.clear()
    for mod_name in list(sys.modules):
        if mod_name == SYNTHETIC_ROOT_PKG or mod_name.startswith(SYNTHETIC_ROOT_PKG + "."):
            sys.modules.pop(mod_name, None)


def apply_team_char_classes(task, chars=None, root: str | Path | None = None, enabled: bool | None = None):
    """Replace or restore ``chars`` in-place according to the active custom team for this 3-char lineup."""
    if chars is None:
        chars = getattr(task, "chars", None)
    if not chars or len(chars) != 3 or any(char is None for char in chars):
        return chars

    infos = [char_dict.get(char.char_name) for char in chars]
    if any(info is None for info in infos):
        return chars

    builtin_classes = [info["cls"] for info in infos]
    try:
        team_tuple = normalize_team(builtin_classes)
    except ValueError:
        return chars

    use_router = _ROUTER_ENABLED if enabled is None else bool(enabled)
    folder = resolve_active_team_folder(team_tuple, root=root) if use_router else None

    if folder is not None:
        desired_map = load_team_classes(team_tuple, folder)
        using_custom = any(desired_map[cls.__name__] is not cls for cls in builtin_classes)
    else:
        desired_map = {cls.__name__: cls for cls in builtin_classes}
        using_custom = False

    for index, (char, builtin_cls) in enumerate(zip(chars, builtin_classes)):
        desired_cls = desired_map[builtin_cls.__name__]
        if type(char) is desired_cls:
            continue
        is_current = bool(getattr(char, "is_current_char", False))
        has_intro = bool(getattr(char, "has_intro", False))
        has_sub_intro = bool(getattr(char, "has_sub_dps_intro", False))
        short_check = bool(getattr(char, "target_box_short_combat_check", False))

        replacement = desired_cls(
            task,
            char.index,
            char_name=char.char_name,
            confidence=char.confidence,
            ring_index=char.ring_index,
            char_type=char.char_type,
            buff_time=char.buff_time,
        )
        replacement.reset_state()
        replacement.is_current_char = is_current
        replacement.has_intro = has_intro
        replacement.has_sub_dps_intro = has_sub_intro
        replacement.target_box_short_combat_check = short_check
        chars[index] = replacement

    if using_custom and folder is not None:
        task._active_custom_team = {
            "team_key": "__".join(team_tuple),
            "folder": str(folder),
            "folder_name": folder.name,
        }
    else:
        task._active_custom_team = None
    return chars


def is_team_router_enabled() -> bool:
    return _ROUTER_ENABLED


def set_team_router_enabled(enabled: bool) -> None:
    global _ROUTER_ENABLED
    _ROUTER_ENABLED = bool(enabled)


def _sync_custom_team_info(task) -> None:
    if not hasattr(task, "info_set"):
        return

    active = getattr(task, "_active_custom_team", None)
    prev = getattr(task, "_reported_custom_team_label", None)
    next_label = active["folder_name"] if active else None
    if next_label is None:
        if prev in (None, "Builtin"):
            return
        next_label = "Builtin"

    if next_label != prev:
        task.info_set("Custom Team", next_label)
        task._reported_custom_team_label = next_label


def reload_live_tasks(executor=None, root: str | Path | None = None) -> list[str]:
    """Clear team module cache and re-apply team classes to any live BaseCombatTask instances."""
    clear_team_cache()
    if executor is None:
        return []
    from src.task.BaseCombatTask import BaseCombatTask

    updated: list[str] = []
    all_tasks = []
    if hasattr(executor, "get_all_tasks"):
        all_tasks = list(executor.get_all_tasks())
    else:
        all_tasks = list(getattr(executor, "trigger_tasks", [])) + list(getattr(executor, "onetime_tasks", []))

    for task in all_tasks:
        if isinstance(task, BaseCombatTask) and getattr(task, "chars", None):
            if len(task.chars) == 3 and all(c is not None for c in task.chars):
                apply_team_char_classes(task, task.chars, root=root)
                _sync_custom_team_info(task)
                updated.append(getattr(task, "name", type(task).__name__))
    return updated


def install_team_router() -> bool:
    """Idempotently wrap ``BaseCombatTask.load_chars`` so custom teams apply automatically."""
    from src.task.BaseCombatTask import BaseCombatTask

    if getattr(BaseCombatTask.load_chars, "_ok_ww_team_router_wrapped", False):
        return False

    orig_load_chars = BaseCombatTask.load_chars

    def _wrapped_load_chars(self, *args, **kwargs):
        result = orig_load_chars(self, *args, **kwargs)
        if getattr(self, "chars", None) and len(self.chars) == 3 and all(c is not None for c in self.chars):
            apply_team_char_classes(self, self.chars)
            _sync_custom_team_info(self)
        return result

    _wrapped_load_chars._ok_ww_team_router_wrapped = True
    _wrapped_load_chars._ok_ww_orig_load_chars = orig_load_chars
    BaseCombatTask.load_chars = _wrapped_load_chars
    logger.info("Installed zero-intrusion custom team router on BaseCombatTask.load_chars")
    return True
