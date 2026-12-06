"""Persist the observed handoffs and timeline from each FKW cycle."""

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


SUMMARY_NAME = 'fkw_wheelchair_summary.json'


def summary_path(task):
    return (getattr(task, '_fkw_summary_path', None)
            or getattr(task, '_custom_team_summary_path', None)
            or os.getenv('OKWW_FKW_SUMMARY_PATH')
            or Path(getattr(task, 'artifact_directory', None) or '.') / SUMMARY_NAME)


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
def record_cycle(char, kind):
    task = char.task
    path = Path(summary_path(task))
    started = time.monotonic()
    profile = select_profile(task)
    cycle = dict(kind=kind, error=None)
    char.macro_marks = []
    char._verina_intro_air = False
    char._verina_con_full = False
    char._can_con_full = False
    try:
        yield cycle
    except BaseException as exc:
        cycle['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        try:
            state = getattr(task, '_fkw_cycle_log', None)
            if state is None or state[:2] != (path, profile):
                state = task._fkw_cycle_log = (path, profile, started, [])
            _, _, origin, cycles = state
            cycle.update(
                idx=len(cycles) + 1,
                t_s=round(started - origin, 3),
                elapsed_s=round(time.monotonic() - started, 3),
                verina_intro_air=char._verina_intro_air,
                verina_con_full=char._verina_con_full,
                can_con_full=char._can_con_full,
                timeline=char.macro_timeline(),
            )
            cycles.append(cycle)
            atomic_json(path, {
                'profile': profile,
                'source_sha256': source_fingerprint(),
                'slots': {member.name: member.index + 1 for member in task.chars if member is not None},
                'input_backend': 'postmessage',
                'cycles': cycles,
                'opener_count': sum(row['kind'] == 'opener' for row in cycles),
                'loop_count': sum(row['kind'] == 'loop' for row in cycles),
                'verina_intro_air_cycles': sum(row['verina_intro_air'] for row in cycles),
                'verina_con_full_cycles': sum(row['verina_con_full'] for row in cycles),
                'can_con_full_cycles': sum(row['can_con_full'] for row in cycles),
            })
        except Exception:
            logging.getLogger(__name__).warning('Could not write FKW telemetry to %s', path, exc_info=True)
