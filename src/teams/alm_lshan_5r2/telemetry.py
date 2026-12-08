"""Persist each attempted ALM rotation with its original macro markers."""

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


SUMMARY_NAME = 'alm_lshan_5r2_summary.json'


def summary_path(task):
    return (getattr(task, '_alm_lshan_summary_path', None)
            or getattr(task, '_custom_team_summary_path', None)
            or os.getenv('OKWW_ALM_LSHAN_SUMMARY_PATH')
            or Path(getattr(task, 'artifact_directory', None) or '.') / SUMMARY_NAME)


@lru_cache(maxsize=1)
def source_fingerprint():
    folder = Path(__file__).parent
    manifest = json.loads((folder / 'team.json').read_text(encoding='utf-8-sig'))
    digest = hashlib.sha256(b'team.json\0' + json.dumps(manifest, sort_keys=True).encode() + b'\0')
    for path in sorted(folder.glob('*.py')):
        # Importer omits the initializer and generates role snapshots.
        if path.name == '__init__.py' or path.name.endswith(('.import.py', '.builtin.py')):
            continue
        digest.update(path.name.encode() + b'\0')
        digest.update(path.read_text(encoding='utf-8-sig').encode() + b'\0')
    return digest.hexdigest()


def atomic_json(path, data):
    path = Path(path)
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
def record_cycle(mornye, kind):
    task = mornye.task
    path = Path(summary_path(task))
    profile = select_profile(task)
    started = time.monotonic()
    mornye.macro_marks = []
    error = None
    try:
        yield
    except BaseException as exc:
        error = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        try:
            state = getattr(task, '_alm_lshan_cycle_log', None)
            if state is None or state[:2] != (path, profile):
                state = task._alm_lshan_cycle_log = (path, profile, started, [])
            _, _, origin, cycles = state
            timeline = mornye.macro_timeline()
            cycles.append(dict(
                idx=len(cycles) + 1,
                kind=kind,
                t_s=round(started - origin, 3),
                elapsed_s=round(time.monotonic() - started, 3),
                timeline=timeline,
                r2_fired='R2_fired(' in timeline or 'R2_fired@' in timeline,
                lin_r_skipped='linR_SKIP(' in timeline or 'linR_SKIP@' in timeline,
                switch_fails=timeline.count('FAIL@'),
                error=error,
            ))
            atomic_json(path, {
                'profile': profile,
                'source_sha256': source_fingerprint(),
                'slots': {char.name: char.index + 1 for char in task.chars if char is not None},
                'input_backend': 'postmessage',
                'cycles': cycles,
                'opener_count': sum(row['kind'] == 'opener' for row in cycles),
                'loop_count': sum(row['kind'] == 'loop' for row in cycles),
                'r2_ok_count': sum(row['r2_fired'] for row in cycles),
                'lin_r_skip_count': sum(row['lin_r_skipped'] for row in cycles),
                'switch_fail_total': sum(row['switch_fails'] for row in cycles),
            })
        except Exception:
            logging.getLogger(__name__).warning('Could not write ALM Lshan telemetry to %s', path, exc_info=True)
