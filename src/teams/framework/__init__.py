"""Public contract and execution interfaces for custom team axes."""

from .engine import (
    MODE_BOUNDED_RECOVERY,
    MODE_STRICT_TRACE,
    ActionResult,
    AxisEngine,
    AxisIO,
    HandoffResult,
)
from .spec import AxisSpec, AxisSpecError, RecoveryPolicy, StageSpec, load_axis_spec, parse_axis_spec
from .telemetry import TelemetryCollector, sample_hud_state
from .role_adapter import AxisRoleMixin, TeamAxisRuntime, build_priority_guard, make_axis_role_mixin
from .verifier import AxisDriftError, RecordedTraceIO, assert_no_axis_drift, verify_run_events

__all__ = [
    "MODE_BOUNDED_RECOVERY", "MODE_STRICT_TRACE", "ActionResult", "AxisEngine", "AxisIO",
    "AxisDriftError", "AxisRoleMixin", "AxisSpec", "AxisSpecError", "HandoffResult",
    "RecordedTraceIO", "RecoveryPolicy", "StageSpec", "TeamAxisRuntime", "TelemetryCollector",
    "assert_no_axis_drift", "build_priority_guard", "load_axis_spec", "make_axis_role_mixin",
    "parse_axis_spec", "sample_hud_state", "verify_run_events",
]

