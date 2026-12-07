"""Persist the timeline and observed signals from each KXF rotation."""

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


SUMMARY_NAME = 'kxf_4r2_summary.json'


def summary_path(task):
    return (getattr(task, '_kxf_summary_path', None)
            or getattr(task, '_custom_team_summary_path', None)
            or os.getenv('OKWW_KXF_SUMMARY_PATH')
            or Path(getattr(task, 'artifact_directory', None) or '.') / SUMMARY_NAME)


@lru_cache(maxsize=1)
def source_fingerprint():
    folder = Path(__file__).parent
    manifest = json.loads((folder / 'team.json').read_text(encoding='utf-8-sig'))
    digest = hashlib.sha256(b'team.json\0' + json.dumps(manifest, sort_keys=True).encode() + b'\0')
    for path in sorted(folder.glob('*.py')):
        # The importer skips the package initializer and generates role snapshots.
        if path.name == '__init__.py' or path.name.endswith(('.import.py', '.builtin.py')):
            continue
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
    try:
        yield cycle
    except BaseException as exc:
        cycle['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        try:
            state = getattr(task, '_kxf_cycle_log', None)
            if state is None or state[:2] != (path, profile):
                state = task._kxf_cycle_log = (path, profile, started, [])
            _, _, origin, cycles = state
            timeline = char.macro_timeline()
            cycle.update(
                idx=len(cycles) + 1,
                t_s=round(started - origin, 3),
                elapsed_s=round(time.monotonic() - started, 3),
                timeline=timeline,
                hud_lost_abort='HUD消失中止' in timeline,
                rover_r_fired='风主R_fired' in timeline or '风主R2_fired' in timeline,
                ciac_r_fired='夏空R_fired' in timeline or '夏空R2_fired' in timeline,
                fleur_r2_fired='R芙大招_fired' in timeline,
                cart_transform_fired='R变身_fired' in timeline or 'R变身2_fired' in timeline,
                f_break_triggered=any(mark.startswith('R2后处决(') and '触发' in mark
                                      for mark in timeline.split()),
                switch_fails=timeline.count('FAIL@'),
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
                'rover_r_cycles': sum(row['rover_r_fired'] for row in cycles),
                'ciac_r_cycles': sum(row['ciac_r_fired'] for row in cycles),
                'fleur_r2_cycles': sum(row['fleur_r2_fired'] for row in cycles),
                'cart_transform_cycles': sum(row['cart_transform_fired'] for row in cycles),
                'f_break_cycles': sum(row['f_break_triggered'] for row in cycles),
                'switch_fail_total': sum(row['switch_fails'] for row in cycles),
                'hud_lost_aborts': sum(row['hud_lost_abort'] for row in cycles),
            })
        except Exception:
            logging.getLogger(__name__).warning('Could not write KXF telemetry to %s', path, exc_info=True)
