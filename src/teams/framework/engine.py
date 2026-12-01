"""Deterministic stage execution independent of game and GUI dependencies."""

from __future__ import annotations

from dataclasses import dataclass, replace
from time import monotonic
from typing import Any, Protocol

from .spec import AxisSpec, RecoveryPolicy, StageSpec
from .telemetry import TelemetryCollector


MODE_STRICT_TRACE = "strict_trace"
MODE_BOUNDED_RECOVERY = "bounded_recovery"
_NO_RECOVERY = RecoveryPolicy()


@dataclass(frozen=True)
class ActionResult:
    verified: bool
    reason: str = ""
    recovery_used: str | None = None
    cv_metrics: dict | None = None
    frame: Any = None


@dataclass(frozen=True)
class HandoffResult:
    verified: bool
    outro_confirmed: bool = False
    reason: str = ""
    recovery_used: str | None = None
    frame: Any = None


class AxisIO(Protocol):
    def select_actor(self, actor: str) -> bool: ...

    def execute_action(self, actor: str, action: str, *, mode: str,
                       recovery_policy: RecoveryPolicy, stage: StageSpec) -> ActionResult: ...

    def handoff(self, from_actor: str, to_actor: str, mode: str, *, engine_mode: str,
                recovery_policy: RecoveryPolicy, stage: StageSpec) -> HandoffResult: ...

    def sample_state(self, actor: str) -> dict: ...

    def release_inputs(self) -> None: ...

    def now(self) -> float:
        return monotonic()


class AxisEngine:
    def __init__(self, spec: AxisSpec, telemetry: TelemetryCollector | None = None, *,
                 mode: str = MODE_STRICT_TRACE, scope: str = "full",
                 cycle_limit: int | None = None, target_stage_id: str | None = None):
        if mode not in (MODE_STRICT_TRACE, MODE_BOUNDED_RECOVERY):
            raise ValueError(f"Unsupported engine mode: {mode!r}")
        if scope not in ("full", "opener_only", "single_stage"):
            raise ValueError(f"Unsupported scope: {scope!r}")
        if cycle_limit is not None and (type(cycle_limit) is not int or cycle_limit < 0):
            raise ValueError("cycle_limit must be a non-negative integer or None")
        self.spec = spec
        self.mode = mode
        self.scope = scope
        self.cycle_limit = cycle_limit
        self.target_stage_id = target_stage_id
        self.telemetry = telemetry if telemetry is not None else TelemetryCollector("__".join(spec.team))
        self._target = None
        if scope == "single_stage":
            for phase in ("opener", "loop"):
                for stage in getattr(spec, phase):
                    if stage.id == target_stage_id:
                        self._target = (phase, stage)
            if self._target is None:
                raise ValueError(f"Unknown target stage: {target_stage_id!r}")
        self._started = False
        self.reset()

    def reset(self):
        """Clear engine state and start fresh evidence on the next step."""
        if self._started:
            self.telemetry.reset()
        self._started = False
        self._phase = "opener"
        self._index = 0
        self.finished = False
        self.completed_cycles = 0
        self.unverified_count = 0
        self.failure_categories: dict[str, int] = {}

    @property
    def _stage(self):
        if self._target is not None:
            return self._target[1]
        return getattr(self.spec, self._phase)[self._index]

    @property
    def expected_actor(self) -> str | None:
        return None if self.finished else self._stage.actor

    def _advance(self):
        if self.scope == "single_stage":
            self.finished = True
            return
        self._index += 1
        if self._index < len(getattr(self.spec, self._phase)):
            return
        self._index = 0
        if self._phase == "opener":
            self.finished = self.scope == "opener_only" or self.cycle_limit == 0
            self._phase = "loop"
        else:
            self.completed_cycles += 1
            self.finished = self.completed_cycles == self.cycle_limit

    def _end(self, status):
        self.telemetry.emit("run_end", status=status, completed_cycles=self.completed_cycles,
                            unverified_count=self.unverified_count,
                            failure_categories=dict(self.failure_categories))

    def _unverified(self, category, reason, context, *, frame=None, cv_metrics=None, **details):
        self.unverified_count += 1
        self.failure_categories[category] = self.failure_categories.get(category, 0) + 1
        self.telemetry.emit("unverified", **context, **details, category=category, reason=reason)
        if frame is not None:
            self.telemetry.save_failure_roi(frame, category, context["stage_id"], cv_metrics)

    def _check_policy(self, result, policy, context, **details):
        if result.recovery_used and policy.get(result.recovery_used) is None:
            reason = f"recovery {result.recovery_used!r} is unauthorized in {self.mode}"
            self.telemetry.emit("policy_violation", **context, **details, mode=self.mode,
                                recovery_used=result.recovery_used, reason=reason)
            return replace(result, verified=False, reason=reason), True
        return result, False

    @staticmethod
    def _sample(io, actor):
        try:
            return dict(io.sample_state(actor))
        except Exception:
            return {}

    def step(self, io: AxisIO):
        """Execute exactly one stage, including its declared handoff."""
        if self.finished:
            return
        stage = self._stage
        phase = self._target[0] if self._target is not None else self._phase
        cycle = self.completed_cycles + 1 if phase == "loop" else 0
        context = dict(stage_id=stage.id, actor=stage.actor, phase=phase, cycle=cycle)
        emit = self.telemetry.emit
        now = getattr(io, "now", monotonic)
        policy = self.spec.recovery_policy if self.mode == MODE_BOUNDED_RECOVERY else _NO_RECOVERY
        initial_failures = self.unverified_count
        try:
            if not self._started:
                self._started = True
                emit("run_start", team=self.spec.team, spec_version=self.spec.spec_version,
                     spec_sha256=self.spec.sha256, mode=self.mode, scope=self.scope,
                     cycle_limit=self.cycle_limit, target_stage_id=self.target_stage_id)
            start = now()
            emit("stage_begin", **context, timing_budget_s=stage.timing_budget_s)
            if not io.select_actor(stage.actor):
                self._unverified("select_actor", "stage actor not confirmed", context)

            policy_violation = False
            for action in stage.actions:
                before = self._sample(io, stage.actor)
                action_start = now()
                result = io.execute_action(stage.actor, action, mode=self.mode,
                                           recovery_policy=policy, stage=stage)
                elapsed = now() - action_start
                after = self._sample(io, stage.actor)
                result, violated = self._check_policy(result, policy, context, action=action)
                policy_violation |= violated
                emit("action_exec", **context, action=action, elapsed_s=elapsed,
                     verified=result.verified, reason=result.reason, recovery_used=result.recovery_used,
                     cv_metrics=result.cv_metrics, telemetry_before=before, telemetry_after=after)
                if not result.verified:
                    self._unverified("policy_violation" if violated else f"action:{action}",
                                     result.reason, context, action=action,
                                     frame=result.frame, cv_metrics=result.cv_metrics)

            before = self._sample(io, stage.actor)
            handoff_start = now()
            handoff = io.handoff(stage.actor, stage.next_actor, stage.handoff,
                                 engine_mode=self.mode, recovery_policy=policy, stage=stage)
            handoff, violated = self._check_policy(handoff, policy, context, handoff=stage.handoff)
            policy_violation |= violated
            if stage.handoff == "outro" and handoff.verified and not handoff.outro_confirmed:
                handoff = replace(handoff, verified=False, reason="outro not confirmed")
            emit("handoff_exec", **context, from_actor=stage.actor, to_actor=stage.next_actor,
                 mode=stage.handoff, verified=handoff.verified, outro_confirmed=handoff.outro_confirmed,
                 reason=handoff.reason, recovery_used=handoff.recovery_used,
                 concerto_before=before.get("concerto"), elapsed_s=now() - handoff_start)
            if not handoff.verified:
                self._unverified("policy_violation" if violated else f"handoff:{stage.handoff}",
                                 handoff.reason, context, handoff=stage.handoff, frame=handoff.frame)

            elapsed = now() - start
            budget = stage.timing_budget_s
            under = budget is not None and elapsed < budget[0]
            over = budget is not None and elapsed > budget[1]
            verdict = "UNVERIFIED" if self.unverified_count > initial_failures else "PASS"
            if under or over or policy_violation:
                verdict = "FAIL"
            emit("stage_end", **context, elapsed_s=elapsed, timing_budget_s=budget,
                 under_budget=under, over_budget=over, verdict=verdict)
            self._advance()
            if self.finished:
                self._end("completed")
        except BaseException as exc:
            self.finished = True
            for cleanup in (
                io.release_inputs,
                lambda: emit("stage_fault", **context, reason=f"{type(exc).__name__}: {exc}"),
                lambda: self._end("faulted"),
            ):
                try:
                    cleanup()
                except BaseException as cleanup_error:
                    exc.add_note(f"Axis fault cleanup failed: {cleanup_error!r}")
            raise

