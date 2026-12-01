"""JSONL evidence and deduplicated HUD captures for one axis run."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from threading import RLock
from time import time
from uuid import uuid4


_DEFAULT_RUN_DIR = object()
_HUD_FIELDS = {
    "slot": "index", "actor": "name", "concerto": "get_current_con",
    "forte_full": "is_forte_full", "e_cd": "current_resonance",
    "r_cd": "current_liberation", "q_cd": "current_echo",
    "r_ready": "liberation_available",
}


def sample_hud_state(char) -> dict:
    def read(name):
        try:
            value = getattr(char, name)
            return value() if callable(value) else value
        except Exception:
            return None

    return {field: read(name) for field, name in _HUD_FIELDS.items()}


class TelemetryCollector:
    """Omit run_dir for disk logs or pass None for memory-only collection."""

    def __init__(self, team_slug: str = "team", run_dir=_DEFAULT_RUN_DIR):
        self._team_slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in team_slug)
        self._directory = run_dir
        self._lock = RLock()
        self.events: list[dict] = []
        self._failure_categories: set[str] = set()
        self.run_dir = self._new_directory()

    def _new_directory(self):
        stamp = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}"
        if self._directory is _DEFAULT_RUN_DIR:
            return Path("logs/axis_runs") / f"{self._team_slug}_{stamp}"
        if self._directory is not None:
            directory = Path(self._directory)
            if (directory / "axis-events.jsonl").exists():
                return directory / f"run_{stamp}"
            return directory
        return None

    def reset(self):
        with self._lock:
            self.events.clear()
            self._failure_categories.clear()
            self.run_dir = self._new_directory()

    def emit(self, event_type: str, **payload) -> dict:
        with self._lock:
            event = {**payload, "event": event_type, "ts": time(), "seq": len(self.events) + 1}
            if self.run_dir is not None:
                self.run_dir.mkdir(parents=True, exist_ok=True)
                with (self.run_dir / "axis-events.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
            self.events.append(event)
            return event

    sample_hud_state = staticmethod(sample_hud_state)

    def save_failure_roi(self, frame, category: str, stage_id: str, cv_metrics: dict | None = None,
                         max_failure_shots: int = 4, save_full: bool = True) -> dict | None:
        with self._lock:
            fields = dict(category=category, stage_id=stage_id, cv_metrics=cv_metrics)
            if category in self._failure_categories:
                reason = "duplicate_category"
            elif len(self._failure_categories) >= max_failure_shots:
                reason = "capture_limit"
            elif frame is None or self.run_dir is None:
                reason = "missing_frame" if frame is None else "memory_only"
            else:
                try:
                    return self._write_roi(frame, fields, save_full)
                except Exception as exc:
                    reason = f"{type(exc).__name__}: {exc}"
            self.emit("roi_skipped", **fields, reason=reason)
            return None

    def _write_roi(self, frame, fields, save_full):
        import cv2
        import numpy as np

        height, width = frame.shape[:2]
        if not frame.size or height == 0 or width == 0:
            raise ValueError("empty frame")

        def crop(x1, y1, x2, y2):
            left, top = int(x1 * width), int(y1 * height)
            return frame[top:max(top + 1, int(y2 * height)), left:max(left + 1, int(x2 * width))]

        regions = [crop(.58, .79, 1, 1), crop(.25, .76, .65, 1), crop(.77, .16, 1, .75)]
        # Preserve aspect ratios and group the HUD regions into a compact strip.
        panel_height = min(128, max(region.shape[0] for region in regions))
        panels = [cv2.resize(region, (min(384, max(1, round(region.shape[1] * panel_height /
                                                          region.shape[0]))), panel_height))
                  for region in regions]
        images = [("roi", np.concatenate(panels, axis=1))]
        if save_full:
            images.append(("full", frame))

        self.run_dir.mkdir(parents=True, exist_ok=True)
        number = len(self._failure_categories) + 1
        paths = {}
        written = []
        try:
            for kind, image in images:
                name = f"failure_{number:02}_{kind}.png"
                path = self.run_dir / name
                ok, encoded = cv2.imencode(".png", image)
                if not ok:
                    raise ValueError(f"could not encode {kind} image")
                written.append(path)
                path.write_bytes(encoded.tobytes())
                paths.update({f"{kind}_path": name, f"{kind}_absolute_path": str(path.resolve())})
        except Exception:
            for path in written:
                path.unlink(missing_ok=True)
            raise
        self._failure_categories.add(fields["category"])
        return self.emit("roi_saved", full_path=paths.pop("full_path", None), **paths, **fields)

