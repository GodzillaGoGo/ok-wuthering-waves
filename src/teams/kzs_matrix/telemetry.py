"""Write per-turn evidence from cached state and the rotation's own decisions."""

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


logger = logging.getLogger(__name__)


def summary_path(task):
    return (getattr(task, '_kzs_summary_path', None)
            or getattr(task, '_custom_team_summary_path', None)
            or os.getenv('OKWW_KZS_SUMMARY_PATH'))


@lru_cache(maxsize=1)
def source_fingerprint():
    folder = Path(__file__).parent
    manifest = json.loads((folder / 'team.json').read_text(encoding='utf-8-sig'))
    manifest.pop('builtin_fallback_roles', None)
    # The importer canonicalizes display-name spelling (e.g. Shorekeeper).
    manifest['team'] = [name.strip().casefold() for name in manifest['team'].split(',')]
    digest = hashlib.sha256()
    digest.update(b'team.json\0' + json.dumps(manifest, sort_keys=True).encode() + b'\0')
    for path in sorted(folder.glob('*.py')):
        if not path.name.endswith(('.import.py', '.builtin.py')):
            digest.update(path.name.encode() + b'\0' + path.read_text(encoding='utf-8-sig').encode() + b'\0')
    return digest.hexdigest()


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as tmp:
            pending = Path(tmp.name)
            json.dump(data, tmp, ensure_ascii=False, indent=2, allow_nan=False)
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
                intro=None, source=None, con_before=getattr(char, 'current_con', 0.0),
                con_after=None, elapsed_s=None, next_target=None, next_mode=None,
                handoff_intro=None, error=None)
    try:
        yield turn
    except BaseException as exc:
        turn['error'] = type(exc).__name__
        raise
    finally:
        try:
            path = Path(path)
            state = getattr(task, '_kzs_turn_log', None)
            if state is None or state[0] != path:
                state = task._kzs_turn_log = (path, started, [], [])
            _, origin, turns, f_breaks = state
            turn.update(idx=len(turns) + 1, t_s=round(started - origin, 3),
                        con_after=getattr(char, 'current_con', 0.0),
                        elapsed_s=round(time.monotonic() - started, 3))
            f_breaks.append(turn.pop('f_breaks', 0))
            turns.append(turn)
            timeline = ' | '.join(
                f"{item['idx']} {item['char']}.{item['node'] or '-'} @{item['t_s']:.3f}s"
                + (f" !{item['error']}" if item['error'] else '')
                + (f' +Fx{count}' if count else '')
                for item, count in zip(turns, f_breaks)
            )
            atomic_json(path, {
                'profile': select_profile(task),
                'source_sha256': source_fingerprint(),
                'slots': {member.__class__.__name__: member.index + 1
                          for member in task.chars if member is not None},
                'input_backend': 'postmessage',
                'turns': turns,
                'timeline': timeline,
                'f_breaks': sum(f_breaks),
            })
        except Exception:
            logger.warning('Could not write KZS turn telemetry to %s', path, exc_info=True)
