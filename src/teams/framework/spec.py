"""Immutable, versioned contracts for custom team axes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from math import isfinite
from pathlib import Path
from types import MappingProxyType
import tomllib


class AxisSpecError(ValueError):
    """The TOML document does not describe a valid axis."""


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(map(_freeze, value))
    return value


@dataclass(frozen=True)
class StageSpec:
    id: str
    actor: str
    actions: tuple[str, ...]
    next_actor: str
    handoff: str
    timing_budget_s: tuple[float, float] | None = None
    preconditions: Mapping | None = None
    postconditions: Mapping | None = None
    note: str = ""

    def __post_init__(self):
        for name in ("actions", "timing_budget_s", "preconditions", "postconditions"):
            object.__setattr__(self, name, _freeze(getattr(self, name)))


@dataclass(frozen=True)
class RecoveryPolicy:
    rules: Mapping[str, Mapping] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "rules", _freeze(self.rules))

    def get(self, key: str, default=None):
        return self.rules.get(key, default)


@dataclass(frozen=True)
class AxisSpec:
    schema_version: int
    team: tuple[str, str, str]
    spec_version: str
    locked: bool
    opener: tuple[StageSpec, ...]
    loop: tuple[StageSpec, ...]
    source: str = ""
    recovery_policy: RecoveryPolicy = field(default_factory=RecoveryPolicy)
    sha256: str = ""

    def __post_init__(self):
        for name in ("team", "opener", "loop"):
            object.__setattr__(self, name, tuple(getattr(self, name)))

    @property
    def short_sha(self) -> str:
        return self.sha256[:12]


def _string(value, where, *, required=True):
    if not isinstance(value, str) or (required and not value.strip()):
        raise AxisSpecError(f"{where} must be {'a non-empty' if required else 'a'} string")
    return value


def _stages(rows, phase, canonical, team, seen):
    if not isinstance(rows, list) or not rows:
        raise AxisSpecError(f"{phase} must be a non-empty stage array")
    for index, row in enumerate(rows):
        where = f"{phase}[{index}]"
        if not isinstance(row, dict):
            raise AxisSpecError(f"{where} must be a table")
        stage_id = _string(row.get("id"), f"{where}.id")
        if stage_id in seen:
            raise AxisSpecError(f"duplicate stage id {stage_id!r}")
        seen.add(stage_id)
        actor = canonical(row.get("actor"), f"{where}.actor")
        next_actor = canonical(row.get("next_actor"), f"{where}.next_actor")
        if actor not in team or next_actor not in team:
            raise AxisSpecError(f"{where} actor and next_actor must belong to team")
        actions = row.get("actions")
        if not isinstance(actions, list) or not actions:
            raise AxisSpecError(f"{where}.actions must be a non-empty string array")
        actions = tuple(_string(action, f"{where}.actions") for action in actions)
        handoff = row.get("handoff")
        if handoff not in ("short_swap", "outro"):
            raise AxisSpecError(f"{where}.handoff must be short_swap or outro")
        budget = row.get("timing_budget_s")
        if budget is not None:
            if (
                not isinstance(budget, list) or len(budget) != 2
                or any(type(n) not in (int, float) or not isfinite(n) for n in budget)
                or not 0 <= budget[0] <= budget[1]
            ):
                raise AxisSpecError(f"{where}.timing_budget_s must satisfy 0 <= min_s <= max_s")
            budget = tuple(map(float, budget))
        for name in ("preconditions", "postconditions"):
            if name in row and not isinstance(row[name], dict):
                raise AxisSpecError(f"{where}.{name} must be a table")
        yield StageSpec(stage_id, actor, actions, next_actor, handoff, budget,
                        row.get("preconditions"), row.get("postconditions"),
                        _string(row.get("note", ""), f"{where}.note", required=False))


def parse_axis_spec(toml_text: str, resolve_names: bool = True) -> AxisSpec:
    """Parse a contract, hashing its UTF-8 text with normalized line endings."""
    normalized = toml_text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    try:
        data = tomllib.loads(normalized)
    except tomllib.TOMLDecodeError as exc:
        raise AxisSpecError(str(exc)) from exc
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise AxisSpecError("schema_version must be 1")
    if not isinstance(data.get("locked"), bool):
        raise AxisSpecError("locked must be a boolean")
    spec_version = _string(data.get("spec_version"), "spec_version")
    source = _string(data.get("source", ""), "source", required=False)
    team = data.get("team")
    if not isinstance(team, list) or len(team) != 3:
        raise AxisSpecError("team must contain three distinct character names")
    if resolve_names:
        from src.teams.loader import resolve_char_name

    def canonical(value, where):
        name = _string(value, where).strip()
        if resolve_names:
            try:
                return resolve_char_name(name)
            except ValueError as exc:
                raise AxisSpecError(f"{where}: {exc}") from exc
        return name

    team = tuple(canonical(value, "team") for value in team)
    if len(set(team)) != 3:
        raise AxisSpecError("team must contain three distinct character names")
    seen = set()
    opener = tuple(_stages(data.get("opener"), "opener", canonical, team, seen))
    loop = tuple(_stages(data.get("loop"), "loop", canonical, team, seen))
    chain = opener + loop + (loop[0],)
    for prev, curr in zip(chain, chain[1:]):
        if prev.next_actor != curr.actor:
            raise AxisSpecError(
                f"discontinuous handoff {prev.id!r} -> {curr.id!r}: "
                f"next_actor={prev.next_actor!r}, actor={curr.actor!r}"
            )
    rules = data.get("recovery_policy", {})
    if not isinstance(rules, dict) or any(not isinstance(rule, dict) for rule in rules.values()):
        raise AxisSpecError("recovery_policy must be a table of rule tables")
    return AxisSpec(1, team, spec_version, data["locked"], opener, loop, source,
                    RecoveryPolicy(rules), sha256(normalized.encode("utf-8")).hexdigest())


def load_axis_spec(path: str | Path, resolve_names: bool = True) -> AxisSpec:
    return parse_axis_spec(Path(path).read_text(encoding="utf-8"), resolve_names)

