"""Compare actual dispatches and persisted evidence with the axis contract."""

from __future__ import annotations

from collections import Counter
from itertools import zip_longest

from .engine import MODE_BOUNDED_RECOVERY, MODE_STRICT_TRACE, ActionResult, AxisEngine, HandoffResult
from .spec import AxisSpec
from .telemetry import TelemetryCollector


class AxisDriftError(AssertionError):
    """The observed dispatch order differs from the axis contract."""


class RecordedTraceIO:
    """Virtual-clock IO with per-dispatch result and duration overrides.

    Action and handoff overrides use their recorded tuples as keys.
    """

    def __init__(self, *, action_results=None, handoff_results=None, durations=None, selection=None):
        self.actions: list[tuple[str, str, str]] = []
        self.handoffs: list[tuple[str, str, str, str]] = []
        self.trace: list[tuple] = []
        self.action_results = dict(action_results or {})
        self.handoff_results = dict(handoff_results or {})
        self.durations = dict(durations or {})
        self.selection = dict(selection or {})
        self._time = 0.0
        self.released = False

    def select_actor(self, actor):
        self.trace.append(("select", actor))
        return self.selection.get(actor, True)

    def execute_action(self, actor, action, *, mode, recovery_policy, stage):
        record = (stage.id, actor, action)
        self.actions.append(record)
        self.trace.append(("action", *record))
        self._time += self.durations.get(record, 0)
        return self.action_results.get(record, ActionResult(True))

    def handoff(self, from_actor, to_actor, mode, *, engine_mode, recovery_policy, stage):
        record = (stage.id, from_actor, to_actor, mode)
        self.handoffs.append(record)
        self.trace.append(("handoff", *record))
        self._time += self.durations.get(record, 0)
        return self.handoff_results.get(record, HandoffResult(True, outro_confirmed=mode == "outro"))

    def sample_state(self, actor):
        return {"actor": actor}

    def now(self):
        return self._time

    def release_inputs(self):
        self.released = True


def _expected_stages(spec, cycles):
    yield from ((stage, "opener", 0) for stage in spec.opener)
    for cycle in range(1, cycles + 1):
        yield from ((stage, "loop", cycle) for stage in spec.loop)


def _dispatches(stages):
    for stage, _, _ in stages:
        yield ("select", stage.actor)
        for action in stage.actions:
            yield ("action", stage.id, stage.actor, action)
        yield ("handoff", stage.id, stage.actor, stage.next_actor, stage.handoff)


def _first_diff(expected, actual, label):
    for index, (want, got) in enumerate(zip_longest(expected, actual), 1):
        if want != got:
            return f"{label} #{index}: expected {want!r}, got {got!r}"
    return None


def assert_no_axis_drift(spec: AxisSpec, engine_factory=None, loops: int = 2) -> list[dict]:
    """Run a bounded strict trace. The factory takes AxisEngine constructor arguments."""
    if type(loops) is not int or loops < 0:
        raise ValueError("loops must be a non-negative integer")
    telemetry = TelemetryCollector(run_dir=None)
    engine = (engine_factory or AxisEngine)(spec, telemetry=telemetry, cycle_limit=loops)
    io = RecordedTraceIO()
    for _ in range(len(spec.opener) + loops * len(spec.loop)):
        engine.step(io)
    diff = _first_diff(_dispatches(_expected_stages(spec, loops)), io.trace, "dispatch")
    if diff:
        raise AxisDriftError(diff)
    audit = verify_run_events(spec, telemetry.events, require_all_verified=False)
    if not engine.finished or engine.completed_cycles != loops:
        raise AxisDriftError(f"expected completed run with {loops} loops, got {engine.completed_cycles}")
    if audit["drift_errors"]:
        raise AxisDriftError(audit["drift_errors"][0])
    if telemetry.events[0].get("mode") != MODE_STRICT_TRACE:
        raise AxisDriftError("drift guard requires strict_trace mode")
    return telemetry.events


def _axis_events(stages):
    for stage, phase, cycle in stages:
        context = (stage.id, stage.actor, phase, cycle)
        yield ("stage_begin", *context)
        for action in stage.actions:
            yield ("action_exec", *context, action)
        yield ("handoff_exec", *context, stage.actor, stage.next_actor, stage.handoff)
        yield ("stage_end", *context)


def _observed_axis_events(events):
    for row in events:
        kind = row.get("event")
        if kind in ("stage_begin", "stage_end", "action_exec", "handoff_exec"):
            record = (kind, row.get("stage_id"), row.get("actor"), row.get("phase"), row.get("cycle"))
            if kind == "action_exec":
                record += (row.get("action"),)
            elif kind == "handoff_exec":
                record += (row.get("from_actor"), row.get("to_actor"), row.get("mode"))
            yield record


def _run_scope(spec, start, end, event_count, errors):
    scope = start.get("scope")
    if scope == "single_stage":
        target = start.get("target_stage_id")
        for stage, phase, cycle in _expected_stages(spec, 1):
            if stage.id == target:
                return ((stage, phase, cycle),), 0
        errors.append(f"unknown target stage: {target!r}")
    elif scope == "opener_only":
        return _expected_stages(spec, 0), 0
    elif scope == "full":
        limit = start.get("cycle_limit")
        cycles = end.get("completed_cycles") if limit is None else limit
        if type(cycles) is int and 0 <= cycles <= event_count:
            return _expected_stages(spec, cycles), cycles
        errors.append(f"invalid loop count for trace: {cycles!r}")
    else:
        errors.append(f"unknown run scope: {scope!r}")
    return (), 0


def _completed_cycles(spec, observed):
    """Count complete loop groups in the ordered, matching prefix."""
    cycles = 0
    for expected, actual in zip(_axis_events(_expected_stages(spec, len(observed))), observed):
        if expected != actual:
            break
        kind, stage_id, _, phase, cycle = actual[:5]
        if kind == "stage_end" and phase == "loop" and stage_id == spec.loop[-1].id:
            cycles = cycle
    return cycles


def verify_run_events(spec: AxisSpec, events: list[dict], *, require_all_verified: bool = True) -> dict:
    errors = []
    unresolved = []
    starts = [row for row in events if row.get("event") == "run_start"]
    ends = [row for row in events if row.get("event") == "run_end"]
    if len(starts) != 1 or events[0] is not starts[0]:
        errors.append("expected a single run_start at the start of the trace")
    if len(ends) != 1 or events[-1] is not ends[0]:
        errors.append("expected a single run_end at the end of the trace")
    start = starts[0] if starts else {}
    end = ends[0] if ends else {}
    if (start.get("team") not in (list(spec.team), spec.team)
        or start.get("spec_version") != spec.spec_version
        or start.get("spec_sha256") != spec.sha256):
        errors.append("run_start does not match axis team, version, or SHA-256")
    mode = start.get("mode")
    if mode not in (MODE_STRICT_TRACE, MODE_BOUNDED_RECOVERY):
        errors.append(f"unknown engine mode: {mode!r}")
    if end.get("status") != "completed":
        errors.append(f"run did not complete: {end.get('status')!r}")

    observed = list(_observed_axis_events(events))
    stages, expected_cycles = _run_scope(spec, start, end, len(observed), errors)
    if diff := _first_diff(_axis_events(stages), observed, "axis event"):
        errors.append(diff)
    completed_cycles = _completed_cycles(spec, observed) if start.get("scope") == "full" else 0
    if (type(end.get("completed_cycles")) is not int
        or end["completed_cycles"] != completed_cycles or completed_cycles != expected_cycles):
        errors.append(f"loop count mismatch: expected {expected_cycles}, observed {completed_cycles}, "
                      f"reported {end.get('completed_cycles')!r}")

    if any(type(row.get("seq")) is not int or row["seq"] != index
           for index, row in enumerate(events, 1)):
        errors.append("event sequence is not contiguous")

    categories = Counter()
    failed_dispatches = 0
    marked_dispatches = 0
    for row in events:
        kind = row.get("event")
        if kind in ("policy_violation", "stage_fault"):
            errors.append(f"{kind} at {row.get('stage_id')!r}: {row.get('reason')}")
        if kind in ("action_exec", "handoff_exec"):
            recovery = row.get("recovery_used")
            if recovery and (not isinstance(recovery, str) or mode != MODE_BOUNDED_RECOVERY
                             or spec.recovery_policy.get(recovery) is None):
                errors.append(f"unauthorized recovery at {row.get('stage_id')!r}: {recovery!r}")
            if (row.get("verified") is not True
                or kind == "handoff_exec" and row.get("mode") == "outro"
                and row.get("outro_confirmed") is not True):
                failed_dispatches += 1
                unresolved.append(row)
        elif kind == "unverified":
            category = row.get("category")
            if not isinstance(category, str) or not category:
                errors.append(f"invalid unverified category at {row.get('stage_id')!r}")
                continue
            categories[category] += 1
            if category == "select_actor":
                unresolved.append(row)
            else:
                marked_dispatches += 1
        elif kind == "stage_end" and (row.get("under_budget") or row.get("over_budget")):
            unresolved.append(row)
    if failed_dispatches != marked_dispatches:
        errors.append("unverified dispatches do not match unverified events")
    if (end.get("unverified_count") != categories.total()
        or end.get("failure_categories") != dict(categories)):
        errors.append("run_end failure counts do not match unverified events")
    return dict(passed=not errors and (not require_all_verified or not unresolved),
                drift_errors=errors, unverified=unresolved, completed_cycles=completed_cycles)

