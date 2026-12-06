"""Persist the observed inputs and decisions from each CYB turn."""

import hashlib
import json
import logging
import os
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from .profiles import select_profile


def summary_path(task):
    return (getattr(task, '_cyb_summary_path', None)
            or getattr(task, '_custom_team_summary_path', None)
            or os.getenv('OKWW_CYB_SUMMARY_PATH'))


@lru_cache(maxsize=1)
def source_fingerprint():
    folder = Path(__file__).parent
    manifest = json.loads((folder / 'team.json').read_text(encoding='utf-8-sig'))
    # Hash a canonical manifest so the importer's JSON formatting does not change the digest.
    digest = hashlib.sha256(b'team.json\0' + json.dumps(manifest, sort_keys=True).encode() + b'\0')
    for path in sorted(folder.glob('*.py')):
        if not path.name.endswith(('.import.py', '.builtin.py')):
            digest.update(path.name.encode() + b'\0')
            digest.update(path.read_text(encoding='utf-8-sig').encode() + b'\0')
    return digest.hexdigest()


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as stream:
            pending = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


@contextmanager
def record_turn(char, path=None):
    task = char.task
    path = path or summary_path(task)
    if not path:
        yield None
        return

    started = time.monotonic()
    turn = dict(idx=None, t_s=None, char=char.__class__.__name__, node=None, entry=None,
                intro=None, source=None, con_before=char.current_con, con_after=None, elapsed_s=None,
                next_target=None, next_mode=None, handoff_intro=None, death_messengers=0,
                timed_death_messengers=0, f_breaks=0, error=None)
    try:
        yield turn
    except BaseException as exc:
        turn['error'] = type(exc).__name__
        raise
    finally:
        try:
            path = Path(path)
            state = getattr(task, '_cyb_turn_log', None)
            if state is None or state[0] != path:
                state = task._cyb_turn_log = (path, started, [])
            _, origin, turns = state
            turn.update(idx=len(turns) + 1, t_s=round(started - origin, 3),
                        con_after=char.current_con, elapsed_s=round(time.monotonic() - started, 3))
            turns.append(turn)
            atomic_json(path, {
                'profile': select_profile(task),
                'source_sha256': source_fingerprint(),
                'slots': {member.__class__.__name__: member.index + 1 for member in task.chars},
                'input_backend': 'postmessage',
                'turns': turns,
                'timeline': ' | '.join(f"{row['idx']} {row['char']}.{row['node']} @{row['t_s']:.3f}s"
                                       for row in turns),
                'f_breaks': sum(row['f_breaks'] for row in turns),
                'death_messengers': sum(row['death_messengers'] for row in turns),
                'timed_death_messengers': sum(row['timed_death_messengers'] for row in turns),
            })
        except Exception:
            logging.getLogger(__name__).warning('Could not write CYB telemetry to %s', path, exc_info=True)
