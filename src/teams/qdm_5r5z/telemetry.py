"""In-memory round evidence with optional atomic persistence after cleanup."""

import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile


@lru_cache(maxsize=1)
def source_fingerprint():
    folder = Path(__file__).parent
    # The importer normalizes line endings and augments the manifest.
    manifest = json.loads((folder / 'team.json').read_text(encoding='utf-8-sig'))
    manifest.pop('builtin_fallback_roles', None)
    digest = hashlib.sha256()
    digest.update(b'team.json\0' + json.dumps(manifest, sort_keys=True).encode() + b'\0')
    for path in sorted(folder.glob('*.py')):
        if path.name.endswith(('.import.py', '.builtin.py')):
            continue
        digest.update(path.name.encode() + b'\0' + path.read_text(encoding='utf-8-sig').encode() + b'\0')
    return digest.hexdigest()


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf8') as tmp:
            pending = Path(tmp.name)
            json.dump(data, tmp, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


METRIC_MARKS = {
    'switch_timeouts': re.compile(r'>[^(@]*FAIL(?:\(|$)'),
    'den_r1_fired': re.compile(r'denR1_fired\('),
    'den_r2_fired': re.compile(r'(?:denEER|denR2(?:r\d+)?)_fired\('),
    'mor_r_fired': re.compile(r'morR(?:r\d+)?_fired\('),
    'qing_r_fired': re.compile(r'qingR_fired\('),
    'qing_h1': re.compile(r'qingHold\d*Z1\('),
    'qing_h2': re.compile(r'qingHold\d*Z2\('),
    'con_not_full': re.compile(r'con\(timeout\)'),
}
QING_R_NOFIRE_BACK0_RE = re.compile(r'qingR_NOFIRE\([^)]*back0[^)]*\)')
QING_R_ANIM_OK_RE = re.compile(r'qingRanim\(ok,anim,[^,]+,([0-9.]+)s\)')


class RoundSummary:
    def __init__(self, task, name, profile, started):
        self.task = task
        self.name = name
        self.profile = profile
        self.started = started
        self.broken_reason = None
        self.timelines = {}

    def segment(self, phase, tag, timeline):
        key = f'{phase.upper()}-{tag}' if tag in self.timelines else tag
        self.timelines[key] = timeline

    def finish(self, marks, game_s, ended):
        task = self.task
        interaction = getattr(getattr(task, 'executor', None), 'interaction', None)
        backend = type(interaction).__name__.lower() if interaction is not None else 'unknown'
        if 'postmessage' in backend:
            backend = 'postmessage'
        metrics = dict.fromkeys(METRIC_MARKS, 0)
        metrics['qing_r_anim_ok'] = 0
        metrics['qing_r_early_in_z2af'] = 0
        saw_qing_r_nofire_back0 = False
        for mark in marks:
            event = mark.rsplit('@', 1)[0]
            for name, pattern in METRIC_MARKS.items():
                metrics[name] += bool(pattern.match(event))
            if QING_R_NOFIRE_BACK0_RE.match(event):
                saw_qing_r_nofire_back0 = True
            anim_match = QING_R_ANIM_OK_RE.match(event)
            if anim_match and float(anim_match.group(1)) >= 0.80:
                metrics['qing_r_anim_ok'] += 1
                if saw_qing_r_nofire_back0:
                    metrics['qing_r_early_in_z2af'] += 1
                    metrics['qing_r_fired'] += 1
                    saw_qing_r_nofire_back0 = False
        data = dict(
            round=self.name, profile=self.profile,
            slots={char.name: char.index + 1 for char in task.chars if char is not None},
            input_backend=backend, completed=self.broken_reason is None,
            broken_reason=self.broken_reason, wall_s=round(max(0, ended - self.started), 3),
            game_s=round(max(0, game_s), 3), source_sha256=source_fingerprint(),
            timelines=self.timelines, metrics=metrics,
        )
        if self.name == 'opener' or not hasattr(task, '_qdm_rounds'):
            task._qdm_rounds = []
        task._qdm_rounds.append(data)
        path = (getattr(task, '_qdm_summary_path', None)
                or getattr(task, '_custom_team_summary_path', None)
                or os.getenv('OKWW_QDM_SUMMARY_PATH'))
        if path:
            atomic_json(path, {'rounds': task._qdm_rounds})


