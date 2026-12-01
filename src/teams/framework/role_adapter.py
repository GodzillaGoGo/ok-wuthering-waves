"""Bind a team axis to the existing task and BaseChar entry points."""

from __future__ import annotations

from .engine import AxisEngine
from .spec import AxisSpec


_RUNTIME_ATTR = "_team_axis_runtimes"


def _roster(task):
    return tuple(getattr(task, "chars", ()) or ())


def _matches(roster, team_members):
    return len(roster) == len(team_members) and {getattr(char, "name", None) for char in roster} == set(team_members)


class TeamAxisRuntime:
    """Keep one engine and one action registry per team on a combat task."""

    def __init__(self, task, spec: AxisSpec, *, io_factory=None, engine_options=None,
                 telemetry_factory=None):
        if io_factory is None:
            from ..chars import LiveAxisIO
            io_factory = LiveAxisIO
        self.spec = spec
        self._roster = _roster(task)
        self.io = io_factory(task)
        options = dict(engine_options or {})
        if telemetry_factory is not None:
            options["telemetry"] = telemetry_factory()
        self.engine = AxisEngine(spec, **options)

    @classmethod
    def for_task(cls, task, spec: AxisSpec, *, io_factory=None, engine_options=None,
                 telemetry_factory=None):
        runtimes = getattr(task, _RUNTIME_ATTR, None)
        if runtimes is None:
            runtimes = {}
            setattr(task, _RUNTIME_ATTR, runtimes)
        key = tuple(sorted(spec.team))
        runtime = runtimes.get(key)
        if runtime is not None and (runtime.spec != spec or not runtime.matches(task)):
            runtime.reset()
            runtime = None
        if runtime is None:
            runtime = cls(task, spec, io_factory=io_factory, engine_options=engine_options,
                          telemetry_factory=telemetry_factory)
            runtimes[key] = runtime
        return runtime

    def matches(self, task):
        roster = _roster(task)
        return (len(roster) == len(self._roster)
                and all(old is new for old, new in zip(self._roster, roster))
                and _matches(roster, self.spec.team))

    @classmethod
    def invalidate(cls, task, members):
        runtimes = getattr(task, _RUNTIME_ATTR, {})
        runtime = runtimes.pop(tuple(sorted(members)), None)
        if runtime is not None:
            runtime.reset()

    @property
    def expected_actor(self):
        return self.engine.expected_actor

    def step(self):
        self.engine.step(self.io)

    def reset(self):
        self.engine.reset()


def build_priority_guard(char, expected_actor: str | None, team_members: tuple[str, str, str],
                         *, current_char=None, has_intro=False, target_low_con=False) -> int:
    if expected_actor is not None and _matches(_roster(char.task), team_members):
        from src.char.BaseChar import SwitchPriority
        return SwitchPriority.MUST if char.name == expected_actor else SwitchPriority.NO
    if isinstance(char, AxisRoleMixin):
        fallback = super(AxisRoleMixin, char).get_switch_priority
    else:
        fallback = getattr(super(type(char), char), "get_switch_priority", char.get_switch_priority)
    return fallback(current_char=current_char, has_intro=has_intro, target_low_con=target_low_con)


class AxisRoleMixin:
    """Place before the built-in role in the MRO and share one spec across the team."""

    axis_spec: AxisSpec
    axis_io_factory = None
    axis_engine_options = None
    axis_telemetry_factory = None

    def _axis_runtime(self):
        spec = self.axis_spec
        if not _matches(_roster(self.task), spec.team):
            TeamAxisRuntime.invalidate(self.task, spec.team)
            return None
        return TeamAxisRuntime.for_task(self.task, spec, io_factory=type(self).axis_io_factory,
                                        engine_options=self.axis_engine_options,
                                        telemetry_factory=type(self).axis_telemetry_factory)

    def do_perform(self):
        runtime = self._axis_runtime()
        if runtime is None:
            return super().do_perform()
        runtime.step()

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        runtime = self._axis_runtime()
        return build_priority_guard(self, runtime.expected_actor if runtime else None, self.axis_spec.team,
                                    current_char=current_char, has_intro=has_intro, target_low_con=target_low_con)

    def reset_state(self):
        TeamAxisRuntime.invalidate(self.task, self.axis_spec.team)
        return super().reset_state()

    def on_combat_end(self, chars):
        TeamAxisRuntime.invalidate(self.task, self.axis_spec.team)
        return super().on_combat_end(chars)


def make_axis_role_mixin(spec: AxisSpec, *, actions=None, io_factory=None, telemetry_factory=None,
                         **engine_options):
    """Create a shared mixin configured with {(actor, action): handler} overrides."""
    from ..chars import LiveAxisIO
    create_io = io_factory or LiveAxisIO
    registry = dict(actions or {})

    def configured_io(task):
        io = create_io(task)
        for (actor, action), handler in registry.items():
            io.register_action(actor, action, handler)
        return io

    class ConfiguredAxisRole(AxisRoleMixin):
        axis_spec = spec
        axis_io_factory = staticmethod(configured_io)
        axis_engine_options = engine_options
        axis_telemetry_factory = staticmethod(telemetry_factory) if telemetry_factory is not None else None

    return ConfiguredAxisRole

