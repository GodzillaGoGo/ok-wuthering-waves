"""Build a Stage 0 reference card from workshop metadata and local Python source."""

from __future__ import annotations

import argparse
import ast
from collections.abc import Iterable
from dataclasses import dataclass
from http.client import HTTPException
import json
from pathlib import Path
import re
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
WORKSHOP_INDEX = "https://cfokwwchar.ok-script.com/teams.json"
WORKSHOP_UNAVAILABLE = "工坊在线索引未连通，已仅执行本地角色能力审计"
PRIMITIVE_HINTS = (
    "forte", "con", "check", "is_", "has_", "available", "priority", "perform",
    "heavy", "resonance", "liberation", "echo", "break", "outro", "intro",
)
METHOD_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)
SEPARATORS = re.compile(r"[,，、/;+；|]+|__")


def _parse(path):
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


def _assignments(nodes):
    for node in nodes:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = (node.target,)
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and node.value is not None:
                yield target.id, node.value


def _class_node(tree, name):
    return next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == name), None)


def _mapping(node):
    return {ast.unparse(key): value for key, value in zip(node.keys, node.values)}


def _display_value(node):
    return node.value if isinstance(node, ast.Constant) else ast.unparse(node)


class CharacterCatalog:
    """Read the factory registry and loader aliases without importing character classes."""

    def __init__(self, root=ROOT):
        self.root = Path(root)
        char_root = self.root / "src/char"
        factory = dict(_assignments(_parse(char_root / "CharFactory.py").body))
        labels_class = _class_node(_parse(self.root / "src/Labels.py"), "Labels")
        labels = {f"Labels.{key}": _display_value(value)
                  for key, value in _assignments(labels_class.body)}
        base_tree = _parse(char_root / "BaseChar.py")
        self.default_buffs = _mapping(dict(_assignments(base_tree.body))["DEFAULT_BUFF_TIME_BY_TYPE"])
        self.aliases = {}
        self.metadata = {}
        registry = factory["_char_dict_raw"]
        for keys, value in zip(registry.keys, registry.values):
            info = {ast.literal_eval(key): _display_value(item) for key, item in zip(value.keys, value.values)}
            name = info["cls"]
            if not isinstance(name, str) or not name.isidentifier():
                continue
            keys = keys.elts if isinstance(keys, ast.Tuple) else (keys,)
            templates = tuple(labels.get(ast.unparse(key), _display_value(key)) for key in keys)
            char_type = info.get("char_type", "CharType.MAIN_DPS")
            buff_time = info.get("buff_time")
            if "buff_time" not in info and char_type in self.default_buffs:
                buff_time = _display_value(self.default_buffs[char_type])
            self.metadata[name] = (char_type, info.get("ring_index"), buff_time, templates)
            self.aliases.update((alias.casefold(), name) for alias in (name, *templates))
        loader = dict(_assignments(_parse(self.root / "src/teams/loader.py").body))
        for alias, target in ast.literal_eval(loader["CHARACTER_ALIASES"]).items():
            if target in self.metadata:
                self.aliases[alias.casefold()] = target

    def resolve(self, name: str) -> str:
        canonical = self.aliases.get(name.strip().casefold())
        if canonical is None:
            raise ValueError(f"Unknown character: {name!r}")
        return canonical

    def audit(self, name: str) -> RoleAudit:
        char_type, ring_index, buff_time, templates = self.metadata[name]
        source = self.root / "src/char" / f"{name}.py"
        role = _class_node(_parse(source), name) if source.is_file() else None
        methods = tuple(node.name for node in role.body if isinstance(node, METHOD_NODES)) if role else ()
        constants = tuple((key, _display_value(value)) for key, value in _assignments(role.body)
                          if key.isupper()) if role else ()
        bases = tuple(map(ast.unparse, role.bases)) if role else ()
        shared = tuple(path.stem for path in sorted((self.root / "src/teams/chars").glob("*.py"))
                       if re.sub(r"[_-]", "", path.stem).casefold() == name.casefold())
        return RoleAudit(name, char_type, ring_index, buff_time, templates, methods, constants,
                         bases, shared, role is not None)


@dataclass(frozen=True)
class RoleAudit:
    name: str
    char_type: str
    ring_index: str | int | None
    buff_time: int | float | None
    templates: tuple[str, ...]
    methods: tuple[str, ...]
    constants: tuple[tuple[str, object], ...]
    bases: tuple[str, ...]
    shared_modules: tuple[str, ...]
    source_found: bool


def _workshop_rows(data):
    if isinstance(data, dict):
        data = next((data[key] for key in ("teams", "items") if key in data), None)
    if isinstance(data, dict):
        data = [dict(row, team=row.get("team") or row.get("chars") or key)
                for key, row in data.items() if isinstance(row, dict)]
    if not isinstance(data, list):
        raise ValueError("Expected a workshop list or a teams/items collection")
    return [row for row in data if isinstance(row, dict)]


def _is_url(location):
    return str(location).lower().startswith(("https://", "http://"))


def _load_workshop(location, offline):
    if isinstance(location, Path) or not _is_url(location):
        try:
            return _workshop_rows(json.loads(Path(location).read_text(encoding="utf-8-sig"))), "已读取本地工坊索引。"
        except (OSError, ValueError) as exc:
            return [], f"本地工坊索引无法读取（{type(exc).__name__}），已仅执行本地角色能力审计。"
    if offline:
        return [], f"{WORKSHOP_UNAVAILABLE}（离线模式）。"
    try:
        with urlopen(location, timeout=8) as response:
            return _workshop_rows(json.load(response)), "已读取在线工坊索引。"
    except (OSError, HTTPException, ValueError) as exc:
        return [], f"{WORKSHOP_UNAVAILABLE}（{type(exc).__name__}）。"


def _members(raw):
    if isinstance(raw, str):
        return SEPARATORS.split(raw)
    if isinstance(raw, list):
        return [item.get("role") or item.get("name") or item.get("class") if isinstance(item, dict)
                else item for item in raw]
    return []


def _matches(rows, team, catalog):
    exact, related = [], []
    targets = set(team)
    for row in rows:
        raw_members = _members(row.get("team") or row.get("chars") or row.get("team_key"))
        names = {catalog.aliases.get(member.strip().casefold()) for member in raw_members
                 if isinstance(member, str)}
        overlap = targets & names
        if len(raw_members) == 3 and names == targets:
            exact.append((overlap, row))
        elif 1 <= len(overlap) <= 2:
            related.append((overlap, row))

    def sort_key(match):
        overlap, row = match
        return (-len(overlap), str(row.get("name", "")).casefold(), str(row.get("author", "")).casefold())

    return sorted(exact, key=sort_key), sorted(related, key=sort_key)


def _text(value, limit=180):
    text = " ".join(str(value).split())
    text = text[:limit - 1] + "…" if len(text) > limit else text
    return re.sub(r"([\\<>&|\x60*_\[\]])", r"\\\1", text)


def _links(row, location):
    seen = set()
    for label, keys in (
        ("下载", ("zip", "zip_url", "download_url", "download")),
        ("源码", ("source_url", "source", "repo_url", "repository")),
        ("条目", ("url",)),
    ):
        raw = next((row[key] for key in keys if isinstance(row.get(key), str) and row[key].strip()), "")
        if not raw:
            continue
        raw = raw.strip()
        try:
            url = urljoin(location, raw) if _is_url(location) else raw
            parsed = urlsplit(url)
        except ValueError:
            continue
        if url in seen or (parsed.scheme and not _is_url(url)) or (_is_url(url) and not parsed.netloc):
            continue
        seen.add(url)
        yield f"[{label}](<{quote(url, safe=':/?#[]@!$&()*+,;=%-._~')}>)"


def _match_line(match, location):
    overlap, row = match
    versions = row.get("versions")
    if isinstance(versions, list) and versions and isinstance(versions[0], dict):
        row = {**row, **versions[0]}
    name = row.get("name") or ", ".join(sorted(overlap, key=str.casefold))
    attribution = " · ".join(_text(row[key], 55) for key in ("author", "version") if row.get(key))
    desc = f" · {_text(row['description'])}" if row.get("description") else ""
    links = " ".join(_links(row, location))
    return (f"- **{_text(name, 80)}** · 重合 {', '.join(sorted(overlap, key=str.casefold))}"
            f"{' · ' + attribution if attribution else ''}{desc}{' · ' + links if links else ''}")


def _code_list(items: Iterable[str]):
    return ", ".join(f"`{item}`" for item in items) or "—"


def _role_lines(audits, common_found):
    lines = [
        "## 内置角色能力盘点",
        "",
        "| 角色 | char_type | ring_index | buff_time | template_names | 角色原语 | 缺失与继承 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    details = []
    for audit in audits:
        relevant = [name for name in audit.methods if any(hint in name for hint in PRIMITIVE_HINTS)]
        status = [f"`{name}` {'已覆写' if name in audit.methods else '未覆写'}"
                  for name in ("do_perform", "get_switch_priority")]
        if not audit.source_found:
            status.append("未找到内置角色类定义")
        elif not any(any(word in name for word in ("available", "check", "is_", "has_", "get_current_con"))
                     for name in relevant):
            status.append("未定义专属检测方法")
        ring = audit.ring_index if audit.ring_index is not None else "未配置"
        buff = f"{audit.buff_time}s" if audit.buff_time is not None else "未解析"
        lines.append(f"| {audit.name} | `{audit.char_type}` | {ring} | {buff} | {_code_list(audit.templates)} | "
                     f"{_code_list(relevant)} | {'；'.join(status)} |")
        others = _code_list(name for name in audit.methods if name not in relevant)
        constants = ", ".join(f"`{name}` = {_text(repr(value), 70)}" for name, value in audit.constants) or "—"
        shared = _code_list(f"src/teams/chars/{name}.py" for name in audit.shared_modules)
        details.append(f"- **{audit.name}** · 基类 {_code_list(audit.bases)} · 其余方法 {others} · "
                       f"类常量 {constants} · 角色专属原子模块 {shared}")
    lines.extend(["", *details])
    if common_found:
        lines.append("- 共用原子模块 `src/teams/chars/common.py` 提供 `LiveAxisIO` 和 HUD 采样。")
    return lines


def scout_team(team, *, workshop_index=WORKSHOP_INDEX, offline=False, root=ROOT) -> str:
    """Return a concise Markdown card. Offline mode still reads a supplied local index."""
    catalog = CharacterCatalog(root)
    team = tuple(catalog.resolve(name) for name in (_members(team) if isinstance(team, str) else team))
    if len(team) != 3 or len(set(team)) != 3:
        raise ValueError("Team must contain three distinct registered characters")
    team_key = "__".join(sorted(team, key=str.casefold))
    rows, workshop_status = _load_workshop(workshop_index, offline)
    exact, related = _matches(rows, team, catalog)
    role_lines = _role_lines([catalog.audit(name) for name in team],
                             (catalog.root / "src/teams/chars/common.py").is_file())
    top = [
        "# 参考情报卡", "", f"- 阵容 {_code_list(team)}", f"- TeamKey `{team_key}`", "",
        "## 工坊参考", "", f"- {workshop_status}",
        "- 条目说明及角色复用条件待核实。对照源码与录像确认检测方法、动作先后和交接条件。",
        "", "### 精确同队匹配", "",
    ]
    related_lines = ["", "### 同角色关联匹配", "",
                     *([_match_line(match, workshop_index) for match in related[:8]] or ["- 无可列出条目。"])]
    bottom = [
        "", *role_lines, "", "## 下一步", "",
        "- 按工作区两级视频拆轴流程，先提取启动、循环及交接时间锚点，再逐段复核技能与 HUD 证据。",
        "- 复核后冻结 `axis_spec.toml`，记录动作、交接、时序预算及参考来源。",
    ]
    exact_limit = 100 - len(top) - len(related_lines) - len(bottom)
    shown = exact_limit - (len(exact) > exact_limit)
    exact_lines = [_match_line(match, workshop_index) for match in exact[:shown]] or ["- 无可列出条目。"]
    if len(exact) > shown:
        exact_lines.append(f"- 另有 {len(exact) - shown} 条精确匹配，请查阅索引。")
    return "\n".join(top + exact_lines + related_lines + bottom) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", required=True, help="Three comma-separated character names")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workshop-index", default=WORKSHOP_INDEX, help="HTTP(S) URL or local JSON file")
    parser.add_argument("--offline", action="store_true", help="Skip HTTP(S) requests")
    args = parser.parse_args(argv)
    try:
        card = scout_team(args.team, workshop_index=args.workshop_index, offline=args.offline)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(card, encoding="utf-8")
        else:
            print(card, end="")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
