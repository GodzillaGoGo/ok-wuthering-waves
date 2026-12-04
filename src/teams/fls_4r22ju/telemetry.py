"""In-memory round evidence with optional atomic persistence after cleanup."""

import hashlib
import json
import os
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


class RoundSummary:
    def __init__(self, task, name, profile, use_si, started):
        self.path = (getattr(task, '_fls_summary_path', None)
                     or getattr(task, '_custom_team_summary_path', None)
                     or os.getenv('OKWW_FLS_SUMMARY_PATH'))
        if name == 'opener' or not hasattr(task, '_fls_rounds'):
            task._fls_rounds = []
        self.rounds = task._fls_rounds
        self.started = started
        self.freezes = []
        self.intro_at = None
        self.incomplete_reason = None
        self.data = {
            'round': name,
            'profile': profile,
            'slots': {c.name: c.index + 1 for c in task.chars if c is not None},
            'input_backend': 'sendinput' if use_si else 'postmessage',
            'skills': {
                key: {'confirmed': None, 'elapsed_s': None, 'attempts': 0}
                for key in ('R1', 'Suisui.R', 'Lucilla.R', 'R2')
            },
            'iai_records': [],
            'gates': [],
            'segments': [],
            'yanlan_est_s': None,
        }

    def gate(self, name, **evidence):
        self.data['gates'].append({'gate': name, **evidence})

    def skill(self, name, confirmed, elapsed, attempts, **evidence):
        self.data['skills'][name] = dict(confirmed=confirmed, elapsed_s=round(elapsed, 3),
                                         attempts=attempts, **evidence)

    def r2(self, recovery, confirmed, elapsed, attempts, hold):
        if recovery:
            self.gate('r2_form_recovery', confirmed=confirmed, elapsed_s=round(elapsed, 3),
                      attempts=attempts, hold_s=hold)
        else:
            self.skill('R2', confirmed, elapsed, attempts, hold_s=hold)

    def segment(self, tag, anchor, shift):
        self.data['segments'].append({
            'segment': tag, 'anchor_s': round(anchor - self.started, 3), 'shift_s': round(shift, 3),
        })

    def yanlan(self, press_at):
        self.data['yanlan_est_s'] = round(self.game_time(self.intro_at, press_at), 3)

    def iai(self, watch, count, blue, now):
        self.data['iai_records'].append({
            'number': watch['k'], 'segment': watch['tag'],
            'before': watch['pre'], 'after': count,
            'blue_before': watch['blue'], 'blue_after': blue,
            'elapsed_s': round(max(0.0, now - watch['t']), 3),
        })

    def game_time(self, start, end):
        frozen = sum(max(0.0, min(end, back) - max(start, gone)) for gone, back in self.freezes)
        return max(0.0, end - start - frozen)

    def finish(self, broken_reason, ended, shift, timeline):
        reason = broken_reason or self.incomplete_reason
        self.data.update(
            completed=reason is None, broken_reason=reason,
            source_sha256=source_fingerprint(),
            wall_s=round(ended - self.started, 3),
            game_s=round(self.game_time(self.started, ended), 3),
            shift_s=round(shift, 3), timeline=timeline,
        )
        self.rounds.append(self.data)
        if self.path:
            atomic_json(self.path, {'rounds': self.rounds})
