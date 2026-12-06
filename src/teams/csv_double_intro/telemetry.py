"""Write per-turn evidence using the combat state already held by the character."""

import hashlib
import json
import logging
import os
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from .profiles import incoming_outro, select_profile


logger = logging.getLogger(__name__)
SKILL_TIMESTAMPS = {'lib': 'last_liberation', 'skill': 'last_res', 'echo': 'last_echo'}


@lru_cache(maxsize=1)
def source_fingerprint():
    folder = Path(__file__).parent
    manifest = json.loads((folder / 'team.json').read_text(encoding='utf-8-sig'))
    manifest.pop('builtin_fallback_roles', None)
    digest = hashlib.sha256()
    digest.update(b'team.json\0' + json.dumps(manifest, sort_keys=True).encode() + b'\0')
    for path in sorted(folder.glob('*.py')):
        if not path.name.endswith(('.import.py', '.builtin.py')):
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


@contextmanager
def record_turn(char, *, cached_skill_events=False):
    """Record turns using cached concerto, which may reset on switch-out."""
    task = char.task
    events = []
    path = (getattr(task, '_csv_summary_path', None)
            or getattr(task, '_custom_team_summary_path', None)
            or os.getenv('OKWW_CSV_SUMMARY_PATH'))
    if not path:
        yield events
        return

    started = time.monotonic()
    has_intro = char.has_intro
    outro_from = incoming_outro(char)
    con_before = char.current_con
    skill_before = ({event: getattr(char, attr) for event, attr in SKILL_TIMESTAMPS.items()}
                    if cached_skill_events else {})
    error = None
    try:
        yield events
    except BaseException as exc:
        error = type(exc).__name__
        raise
    finally:
        elapsed = time.monotonic() - started
        try:
            changed = [(getattr(char, SKILL_TIMESTAMPS[event]), event)
                       for event, before in skill_before.items()
                       if getattr(char, SKILL_TIMESTAMPS[event]) != before]
            events.extend(event for _, event in sorted(changed))
            path = Path(path)
            state = getattr(task, '_csv_turn_log', None)
            if state is None or state[0] != path:
                state = task._csv_turn_log = (path, started, [])
            _, origin, turns = state
            turns.append({
                'idx': len(turns) + 1,
                't_s': round(started - origin, 3),
                'char': char.name,
                'has_intro': has_intro,
                'outro_from': outro_from,
                'con_before': float(con_before),
                'con_after': float(char.current_con),
                'elapsed_s': round(elapsed, 3),
                'events': events,
                'error': error,
            })
            timeline = ' | '.join(
                f"{turn['idx']} {turn['char']} @{turn['t_s']:.3f}s "
                f"{','.join(turn['events']) or '-'}"
                + (f" !{turn['error']}" if turn['error'] else '')
                for turn in turns
            )
            atomic_json(path, {
                'profile': select_profile(task),
                'source_sha256': source_fingerprint(),
                'slots': {member.name: member.index + 1 for member in task.chars if member is not None},
                'input_backend': 'postmessage',
                'turns': turns,
                'timeline': timeline,
            })
        except Exception:
            logger.warning('Could not write CSV turn telemetry to %s', path, exc_info=True)
