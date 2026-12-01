"""Summarize persisted axis events without opening image evidence."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path
import sys


if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

EVENT_FILE = "axis-events.jsonl"
RUNS_ROOT = Path("logs/axis_runs")
MAX_LINES = 35
HUD_FIELDS = ("slot", "concerto", "forte_full", "e_cd", "r_cd", "q_cd", "r_ready")


def find_latest_run(runs_root=RUNS_ROOT) -> Path:
    """Return the directory whose event log was written most recently."""
    files = Path(runs_root).rglob(EVENT_FILE)
    latest = max((path for path in files if path.is_file()),
                 key=lambda path: (path.stat().st_mtime_ns, path), default=None)
    if latest is None:
        raise FileNotFoundError(f"No {EVENT_FILE} under {runs_root}")
    return latest.parent


def _read_events(path):
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("expected a JSON object")
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: {exc}") from exc
            yield row


def _value(value):
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value)


def _one_line(value):
    return " ".join(str(value).splitlines())


def _timing(row, fallback=None):
    budget = row.get("timing_budget_s", fallback)
    limits = "..".join(map(_value, budget)) if budget else "-"
    return f"{_value(row.get('elapsed_s'))}s ({limits})"


@dataclass
class Stage:
    begin: dict
    end: dict = field(default_factory=dict)
    first_action: dict = field(default_factory=dict)
    last_action: dict = field(default_factory=dict)
    handoff: dict = field(default_factory=dict)
    total: int = 0
    verified: int = 0
    fault: bool = False

    @property
    def verdict(self):
        return "FAIL" if self.fault else self.end.get("verdict", "INCOMPLETE")

    def line(self):
        before = (self.first_action.get("telemetry_before") or {}).get("concerto")
        after = (self.last_action.get("telemetry_after") or {}).get("concerto")
        after = self.handoff.get("concerto_before") if after is None else after
        handoff = "-"
        if self.handoff:
            mode = self.handoff["mode"]
            flags = ["verified" if self.handoff.get("verified") else "unverified"]
            if mode == "outro":
                flags.append("outro=" + _value(self.handoff.get("outro_confirmed")))
            handoff = f"{mode}->{self.handoff.get('to_actor')} ({', '.join(flags)})"
        verdict = self.verdict
        if self.end.get("over_budget"):
            verdict += " (over budget)"
        elif self.end.get("under_budget"):
            verdict += " (under budget)"
        return (f"{self.begin.get('cycle')}/{self.begin.get('phase')} | {self.begin.get('stage_id')} | "
                f"{self.begin.get('actor')} | {self.verified}/{self.total} | "
                f"{_timing(self.end, self.begin.get('timing_budget_s'))} | "
                f"{_value(before)}->{_value(after)} | {handoff} | {verdict}")


def _category_line(category, count, row, dispatch, metrics):
    before = dispatch.get("telemetry_before") or {}
    after = dispatch.get("telemetry_after") or {}
    fields = [f"{name}={_value(before.get(name))}->{_value(after.get(name))}"
              for name in HUD_FIELDS if name in before or name in after]
    if "concerto_before" in dispatch:
        fields.append(f"concerto={_value(dispatch['concerto_before'])}->-")
    if metrics is not None:
        compact = json.dumps(metrics, ensure_ascii=False, separators=(",", ":"))
        fields.append(f"cv_metrics={compact[:180]}{'…' if len(compact) > 180 else ''}")
    if row.get("event") == "stage_end":
        fields.append(f"elapsed/budget={_timing(row)}")
    if reason := row.get("reason"):
        fields.append(f"reason={_one_line(reason)[:180]}")
    return f"  {category} x{count} [{row.get('stage_id')}] " + " ".join(fields)


def _collect(events):
    stages, samples, roi_paths = [], {}, {}
    counts = Counter()
    start, end, active, pending_policy = {}, {}, None, None
    for row in events:
        kind = row.get("event")
        if kind == "run_start":
            start = row
        elif kind == "run_end":
            end = row
        elif kind == "stage_begin":
            stages.append(Stage(row))
            active = stages[-1]
            pending_policy = None
        elif kind == "roi_saved" and row.get("roi_path"):
            roi_paths.setdefault(row["roi_path"], None)

        if active is None:
            continue
        if kind == "action_exec":
            if not active.total:
                active.first_action = row
            active.last_action = row
            active.total += 1
            active.verified += row.get("verified") is True
        elif kind == "handoff_exec":
            active.handoff = row
        elif kind == "unverified":
            category = row["category"]
            dispatch = active.last_action if "action" in row else active.handoff if "handoff" in row else {}
            if category == "policy_violation" and pending_policy is not None:
                if samples[category][0] is pending_policy:
                    samples[category] = (row, dispatch, None)
                pending_policy = None
            else:
                counts[category] += 1
                samples.setdefault(category, (row, dispatch, None))
        elif kind == "policy_violation":
            pending_policy = row
            counts[kind] += 1
            samples.setdefault(kind, (row, {}, None))
        elif kind == "roi_saved" and row.get("category") in samples:
            category = row["category"]
            issue, dispatch, _ = samples[category]
            if issue.get("stage_id") == row.get("stage_id") and row.get("seq") == issue.get("seq", 0) + 1:
                samples[category] = (issue, dispatch, row.get("cv_metrics"))
        elif kind == "stage_end":
            active.end = row
            for category in ("over_budget", "under_budget"):
                if row.get(category):
                    counts[category] += 1
                    samples.setdefault(category, (row, active.last_action, None))
            active = None
        elif kind == "stage_fault":
            active.fault = True
            counts[kind] += 1
            samples.setdefault(kind, (row, active.last_action, None))
    details = [_category_line(category, counts[category], row, dispatch,
                              dispatch.get("cv_metrics") if dispatch.get("cv_metrics") is not None else metrics)
               for category, (row, dispatch, metrics) in list(samples.items())[:6]]
    return start, end, stages, details, list(roi_paths)


def _stage_lines(stages, limit):
    passed = [index for index, stage in enumerate(stages) if stage.verdict == "PASS"]
    abnormal = [index for index, stage in enumerate(stages) if stage.verdict != "PASS"]
    if limit == 1 and abnormal:
        return [stages[abnormal[0]].line()]
    overview = {}
    for index in passed:
        phase = stages[index].begin.get("phase")
        overview.setdefault(phase, [index, index])[1] = index
    anchors = list(dict.fromkeys(index for edges in overview.values() for index in edges))
    candidates = abnormal + (passed if abnormal and len(stages) <= limit else anchors)
    needs_notice = len(candidates) < len(stages) or len(candidates) > limit
    # If all rows are abnormal, use the last row for the omitted count only when necessary.
    shown = set(candidates[:max(0, limit - needs_notice)])
    lines = [stages[index].line() for index in sorted(shown)]
    omitted_passed = len(passed) - sum(index in shown for index in passed)
    omitted_abnormal = len(abnormal) - sum(index in shown for index in abnormal)
    if limit and (omitted_passed or omitted_abnormal):
        omitted = []
        if omitted_passed:
            omitted.append(f"+{omitted_passed} passed stages omitted")
        if omitted_abnormal:
            omitted.append(f"+{omitted_abnormal} abnormal stages omitted")
        lines.append(f"... ({', '.join(omitted)})")
    return lines


def summarize_run(run_dir_or_jsonl, *, spec_path=None, max_lines=MAX_LINES) -> str:
    """Return a hard-capped plain text summary of the recorded axis run."""
    if max_lines < 0:
        raise ValueError("max_lines must be non-negative")
    limit = min(max_lines, MAX_LINES)
    path = Path(run_dir_or_jsonl)
    event_path = path / EVENT_FILE if path.is_dir() else path
    run_dir = event_path.parent.resolve()
    events = list(_read_events(event_path))
    start, end, stages, details, roi_paths = _collect(events)
    drift, drift_detail = "not checked", []
    if spec_path is not None:
        from src.teams.framework import load_axis_spec, verify_run_events

        audit = verify_run_events(load_axis_spec(spec_path), events, require_all_verified=False)
        errors = audit["drift_errors"]
        drift = "YES" if errors else "no"
        if errors:
            drift_detail.append(f"  Drift ({len(errors)}): {errors[0][:220]}")
    team = ", ".join(start.get("team") or ()) or "-"
    headers = [
        f"Run {run_dir.name} | Team {team} | Spec {start.get('spec_version', '-')} "
        f"/ {(start.get('spec_sha256') or '-')[:12]} | "
        f"Mode/Scope {start.get('mode', '-')}/{start.get('scope', '-')}",
        f"status={end.get('status', 'incomplete')} | completed_cycles={end.get('completed_cycles', '-')} | "
        f"unverified_count={end.get('unverified_count', '-')} | drift={drift}",
    ]
    footer = [f"Raw events: {event_path.resolve()}"]
    if roi_paths:
        evidence = ", ".join(str(run_dir / name) for name in roi_paths[:3])
        footer.insert(0, f"ROI (not loaded): {evidence}" +
                      (f" (+{len(roi_paths) - 3} more)" if len(roi_paths) > 3 else ""))
    table = "Cycle/Phase | Stage | Actor | Actions(verified/total) | Elapsed(Budget) | Concerto(before->after) | Handoff | Verdict"
    # Keep the terminal state even at tiny budgets. Reserve a stage row before category details.
    body_limit = max(0, limit - len(headers) - len(footer))
    table_lines = [table] if stages and body_limit >= 2 else []
    abnormal_count = sum(stage.verdict != "PASS" for stage in stages)
    if table_lines:
        # Give abnormal rows first claim on space, including an omission notice if needed.
        reserve = max(1, abnormal_count + (abnormal_count < len(stages)))
        note_limit = max(0, body_limit - len(table_lines) - reserve)
    else:
        note_limit = body_limit
    notes = (drift_detail + details)[:note_limit]
    rows = _stage_lines(stages, body_limit - len(table_lines) - len(notes)) if table_lines else []
    return "\n".join(map(_one_line, (headers + table_lines + rows + notes + footer)[:limit]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("run", nargs="?", type=Path, metavar="run_dir_or_jsonl")
    selection.add_argument("--latest", action="store_true")
    parser.add_argument("--runs-root", type=Path, default=RUNS_ROOT)
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--max-lines", type=int, default=MAX_LINES)
    args = parser.parse_args(argv)
    try:
        path = find_latest_run(args.runs_root) if args.latest else args.run
        summary = summarize_run(path, spec_path=args.spec, max_lines=args.max_lines)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if summary:
        print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
