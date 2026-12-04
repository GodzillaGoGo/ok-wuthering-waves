"""Compact per-combat evidence, written only to an explicitly configured path."""

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile


@lru_cache(maxsize=1)
def source_fingerprint():
    # Each loader generation imports a fresh copy of this module.
    folder = Path(__file__).parent
    digest = hashlib.sha256()
    for path in sorted([folder / 'team.json', *folder.glob('*.py')]):
        if path.name.endswith(('.import.py', '.builtin.py')):
            continue
        digest.update(path.name.encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        pending.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


class RoundSummary:
    def __init__(self, task, name, profile):
        self.path = getattr(task, '_yqs2_summary_path', None) or os.getenv('OKWW_YQS2_SUMMARY_PATH')
        if name == 'opener' or not hasattr(task, '_yqs2_rounds'):
            task._yqs2_rounds = []
        self.rounds = task._yqs2_rounds
        self.data = {
            'round': name, 'profile': profile, 'source_sha256': source_fingerprint(),
            'slots': {c.name: c.index + 1 for c in task.chars if c},
            'last_completed_row': 0, 'interrupted': True, 'yanlan': None,
            'desync_events': [], 'first_failed_row': None, 'abort_row': None,
            'last_chisa_press_game_s': None, 'last_chisa_confirm_game_s': None,
            'gates': [], 'actions': {
                key: {'status': 'unknown', 'backend': None}
                for key in ('cang', 'yu1', 'yu2', 'Q', 'Suisui.R', 'Chisa.R', 'YangYangSp.R', 'F')
            },
        }
        self.rounds.append(self.data)

    def gate(self, name, **evidence):
        self.data['gates'].append({'gate': name, **evidence})

    def action(self, key, status, backend=None, **evidence):
        action = self.data['actions'][key]
        action.update(status=status, **evidence)
        if backend is not None:
            action['backend'] = backend

    def switch_timeout(self, row, **evidence):
        self.data['desync_events'].append({
            'phase': 'entry' if row is None else 'macro', 'row': row, **evidence,
        })
        if row is not None and self.data['first_failed_row'] is None:
            self.data['first_failed_row'] = row

    def finish(self, completed, wall, game):
        self.data.update(interrupted=not completed, wall_s=round(wall, 3), game_s=round(game, 3))
        if self.path:
            atomic_json(self.path, {'rounds': self.rounds})
