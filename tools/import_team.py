"""Import, list, switch, or remove OK-WW custom teams under configs/custom_teams/.

Supports:
  - Workshop / packaged .zip archives (team.json + 3 <Role>.py files, flat or single root folder)
  - Multi-file source directories (e.g. src/teams/kzs or deliverables/<run>/team with helper .py files)

Examples:
  .\\.venv\\Scripts\\python.exe tools/import_team.py src/teams/kzs
  .\\.venv\\Scripts\\python.exe tools/import_team.py deliverables/HLS-axis-20261119
  .\\.venv\\Scripts\\python.exe tools/import_team.py path/to/workshop_team.zip
  .\\.venv\\Scripts\\python.exe tools/import_team.py path/to/team_dir --variant sea-ruins
  .\\.venv\\Scripts\\python.exe tools/import_team.py --list
  .\\.venv\\Scripts\\python.exe tools/import_team.py --builtin "Carlotta, ShoreKeeper, Zhezhi"
"""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.teams.loader import (  # noqa: E402
    AXIS_SPEC_FILE,
    TEAM_MANIFEST_FILE,
    clear_team_cache,
    get_builtin_char_classes,
    get_custom_team_root,
    get_team_key,
    list_imported_teams,
    load_team_classes,
    normalize_team,
    resolve_char_name,
    set_active_team,
)

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024


def _sanitize_variant(variant: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_\-]+", "-", variant.strip()).strip("-_")
    if not cleaned:
        raise ValueError(f"Invalid variant tag: {variant!r}")
    return cleaned


def _locate_source_team_dir(folder: Path) -> Path:
    if (folder / TEAM_MANIFEST_FILE).is_file():
        return folder
    nested = folder / "team"
    if (nested / TEAM_MANIFEST_FILE).is_file():
        return nested
    py_files = [p for p in folder.glob("*.py") if p.name != "__init__.py"]
    if py_files:
        return folder
    if nested.is_dir() and any(nested.glob("*.py")):
        return nested
    raise ValueError(f"Could not find {TEAM_MANIFEST_FILE} or role .py files in {folder}")


def _extract_zip_to_temp(zip_path: Path, temp_dir: Path) -> Path:
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if not members:
            raise ValueError(f"Empty archive: {zip_path}")
        total = 0
        for info in members:
            rel = PurePosixPath(info.filename.replace("\\", "/"))
            if rel.is_absolute() or any(part in {"..", ""} or ":" in part for part in rel.parts):
                raise ValueError(f"Unsafe path in archive: {info.filename}")
            total += max(0, info.file_size)
            if total > MAX_ARCHIVE_BYTES:
                raise ValueError("Team archive exceeds 20 MB safety limit")
            target = temp_dir / Path(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info))

    top_entries = [p for p in temp_dir.iterdir()]
    if len(top_entries) == 1 and top_entries[0].is_dir():
        return _locate_source_team_dir(top_entries[0])
    return _locate_source_team_dir(temp_dir)


def _validate_and_stage(source_dir: Path, staging_dir: Path) -> tuple[tuple[str, str, str], dict]:
    manifest_file = source_dir / TEAM_MANIFEST_FILE
    manifest: dict = {}
    if manifest_file.is_file():
        loaded = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
        if not isinstance(loaded, dict):
            raise ValueError(f"{manifest_file} must contain a JSON object")
        manifest = dict(loaded)

    py_files = [p for p in sorted(source_dir.glob("*.py")) if p.name != "__init__.py"]
    if not py_files:
        raise ValueError(f"No Python files found in {source_dir}")

    staging_dir.mkdir(parents=True, exist_ok=True)
    for directory, subdirs, filenames in os.walk(source_dir):
        subdirs[:] = [name for name in subdirs if not name.startswith((".", "_"))]
        parent = Path(directory)
        for name in filenames:
            path = parent / name
            if path.suffix == ".py" and parent != source_dir:
                ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
            elif path.suffix != ".toml":
                continue
            target = staging_dir / path.relative_to(source_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)

    spec = None
    spec_path = staging_dir / AXIS_SPEC_FILE
    if spec_path.is_file():
        from src.teams.framework.spec import load_axis_spec

        try:
            spec = load_axis_spec(spec_path, resolve_names=True)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Invalid {source_dir / AXIS_SPEC_FILE}: {exc}") from exc
        if not manifest.get("version"):
            manifest["version"] = spec.spec_version

    raw_team = manifest.get("team")
    if isinstance(raw_team, str) and raw_team.strip():
        members = [p.strip() for p in raw_team.split(",") if p.strip()]
    elif isinstance(raw_team, list) and raw_team:
        members = [str(p).strip() for p in raw_team if str(p).strip()]
    elif spec is not None:
        if raw_team and not isinstance(raw_team, str):
            raise ValueError("team.json 'team' must be a comma-separated string or a list")
        members = spec.team
    else:
        inferred = []
        for p in py_files:
            try:
                inferred.append(resolve_char_name(p.stem))
            except ValueError:
                continue
        if len(inferred) != 3:
            raise ValueError("team.json is missing 'team' and could not uniquely infer 3 registered characters")
        members = inferred

    team_tuple = normalize_team(members)
    if spec is not None and normalize_team(spec.team) != team_tuple:
        raise ValueError(f"{AXIS_SPEC_FILE} team {spec.team} does not match team.json team {team_tuple}")
    builtin_classes = get_builtin_char_classes()

    matched_roles: list[str] = []

    for py_path in py_files:
        code = py_path.read_text(encoding="utf-8-sig")
        tree = ast.parse(code, filename=str(py_path))

        canonical_role = None
        try:
            resolved = resolve_char_name(py_path.stem)
            if resolved in team_tuple:
                canonical_role = resolved
        except ValueError:
            canonical_role = None

        if canonical_role is not None:
            class_defs = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
            if canonical_role not in class_defs:
                raise ValueError(
                    f"Role file {py_path.name} must define 'class {canonical_role}', found: {sorted(class_defs)}"
                )
            target_name = f"{canonical_role}.py"
            matched_roles.append(canonical_role)
        else:
            target_name = py_path.name

        (staging_dir / target_name).write_text(code, encoding="utf-8")

    if not matched_roles:
        raise ValueError(f"None of the .py files in {source_dir} matched team roles {team_tuple}")

    manifest.setdefault("name", ", ".join(team_tuple))
    manifest.setdefault("description", "")
    manifest.setdefault("author", "")
    manifest.setdefault("version", "")
    manifest["team"] = ", ".join(team_tuple)
    manifest["builtin_fallback_roles"] = [r for r in team_tuple if r not in matched_roles and r in builtin_classes]

    (staging_dir / TEAM_MANIFEST_FILE).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return team_tuple, manifest


def _backup_existing(target_dir: Path, team_root: Path) -> Path | None:
    if not target_dir.exists():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = team_root / ".backups"
    backup_root.mkdir(parents=True, exist_ok=True)
    backup_dir = backup_root / f"{stamp}-{target_dir.name}"
    counter = 1
    while backup_dir.exists():
        backup_dir = backup_root / f"{stamp}-{counter}-{target_dir.name}"
        counter += 1
    shutil.copytree(target_dir, backup_dir)
    return backup_dir


def import_team_source(
    source: str | Path,
    *,
    root: str | Path | None = None,
    variant: str | None = None,
    activate: bool = True,
    verify_load: bool = True,
) -> dict:
    source_path = Path(source).expanduser()
    if not source_path.is_absolute():
        candidate_repo = REPO_ROOT / source_path
        if candidate_repo.exists():
            source_path = candidate_repo
    if not source_path.exists():
        raise FileNotFoundError(f"Team source does not exist: {source_path}")

    team_root = get_custom_team_root(root=root or (REPO_ROOT / "configs" / "custom_teams"))

    with tempfile.TemporaryDirectory(prefix="ok_ww_team_import_") as tmp_str:
        tmp_path = Path(tmp_str)
        if source_path.is_file():
            if source_path.suffix.casefold() not in {".zip", ".okteam"}:
                raise ValueError(f"Unsupported archive format: {source_path.name} (expected .zip or directory)")
            extracted = _extract_zip_to_temp(source_path, tmp_path / "extracted")
        elif source_path.is_dir():
            extracted = _locate_source_team_dir(source_path)
        else:
            raise ValueError(f"Unsupported source path: {source_path}")

        staging = tmp_path / "staged"
        team_tuple, manifest = _validate_and_stage(extracted, staging)
        team_key = "__".join(team_tuple)
        folder_name = f"{team_key}__{_sanitize_variant(variant)}" if variant else team_key
        target_dir = team_root / folder_name

        if verify_load:
            loaded = load_team_classes(team_tuple, staging)
            builtin_map = get_builtin_char_classes()
            custom_loaded = [r for r in team_tuple if loaded[r] is not builtin_map[r]]
            if not custom_loaded:
                raise RuntimeError("Validation failed: no custom role class could be imported from staged files")
            clear_team_cache()

        backup_dir = _backup_existing(target_dir, team_root)
        if target_dir.exists():
            shutil.rmtree(target_dir)
        shutil.copytree(staging, target_dir)

    clear_team_cache()
    if activate:
        set_active_team(team_tuple, folder_name, root=team_root)

    return {
        "status": "imported",
        "team": list(team_tuple),
        "team_key": team_key,
        "folder_name": folder_name,
        "target_dir": str(target_dir.resolve()),
        "name": manifest.get("name", ""),
        "version": manifest.get("version", ""),
        "has_axis_spec": (target_dir / AXIS_SPEC_FILE).is_file(),
        "active": activate,
        "backup_dir": str(backup_dir.resolve()) if backup_dir else None,
    }


def remove_imported_team(folder_or_key: str, *, root: str | Path | None = None) -> dict:
    team_root = get_custom_team_root(root=root or (REPO_ROOT / "configs" / "custom_teams"), create=False)
    target = team_root / folder_or_key
    if not target.is_dir():
        try:
            key = get_team_key([p.strip() for p in folder_or_key.replace("__", ",").split(",") if p.strip()])
            target = team_root / key
        except ValueError:
            pass
    if not target.is_dir():
        raise FileNotFoundError(f"Imported team folder not found: {folder_or_key}")

    backup_dir = _backup_existing(target, team_root)
    shutil.rmtree(target)
    clear_team_cache()
    return {
        "status": "removed",
        "folder_name": target.name,
        "backup_dir": str(backup_dir.resolve()) if backup_dir else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import and manage OK-WW custom teams.")
    parser.add_argument("source", nargs="?", help="Path to a team .zip archive or directory to import")
    parser.add_argument("--root", type=Path, default=REPO_ROOT / "configs" / "custom_teams",
                        help="Custom teams root directory (default: configs/custom_teams)")
    parser.add_argument("--variant", help="Optional variant suffix when keeping multiple axes for the same 3 chars")
    parser.add_argument("--no-activate", action="store_true", help="Import without changing the active variant")
    parser.add_argument("--no-verify", action="store_true", help="Skip importing role classes during validation")
    parser.add_argument("--list", action="store_true", help="List all imported teams and active status")
    parser.add_argument("--activate", metavar="FOLDER", help="Set the active folder for its 3-character lineup")
    parser.add_argument("--builtin", metavar="TEAM", help="Temporarily use builtin classes for a 3-char lineup")
    parser.add_argument("--remove", metavar="FOLDER", help="Remove an imported team folder (creates a backup first)")

    args = parser.parse_args(argv)

    if args.list:
        teams = list_imported_teams(root=args.root)
        output = [
            {
                "folder_name": t["folder_name"],
                "team": list(t["team"]),
                "name": t["name"],
                "version": t["version"],
                "active": t["active"],
                "roles": sorted(t["role_files"].keys()),
                "helpers": t["helper_files"],
            }
            for t in teams
        ]
        print(json.dumps({"root": str(args.root), "count": len(output), "teams": output}, ensure_ascii=False, indent=2))
        return 0

    if args.activate:
        target = args.root / args.activate
        if not target.is_dir():
            raise SystemExit(f"Team folder does not exist: {target}")
        teams = [t for t in list_imported_teams(root=args.root) if t["folder_name"] == args.activate]
        if not teams:
            raise SystemExit(f"Not a valid custom team folder: {target}")
        mapping = set_active_team(teams[0]["team"], args.activate, root=args.root)
        print(json.dumps({"status": "activated", "folder_name": args.activate, "active_teams": mapping},
                         ensure_ascii=False, indent=2))
        return 0

    if args.builtin:
        mapping = set_active_team(args.builtin, "builtin", root=args.root)
        print(json.dumps({"status": "builtin", "active_teams": mapping}, ensure_ascii=False, indent=2))
        return 0

    if args.remove:
        result = remove_imported_team(args.remove, root=args.root)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if not args.source:
        parser.print_help()
        return 1

    result = import_team_source(
        args.source,
        root=args.root,
        variant=args.variant,
        activate=not args.no_activate,
        verify_load=not args.no_verify,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
