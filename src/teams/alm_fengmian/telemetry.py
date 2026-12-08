"""Persist ALM phase outcomes and the reference timeline."""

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


SUMMARY_NAME = 'alm_fengmian_summary.json'


def summary_path(task):
    return (getattr(task, '_alm_summary_path', None)
            or getattr(task, '_custom_team_summary_path', None)
            or os.getenv('OKWW_ALM_SUMMARY_PATH')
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


def stage_counts(row, marks):
    return {
        'stage_count': 1,
        'opener_aem_count': int(row['phase'] == 'OP_AEM'),
        'loop_aem_count': int(row['phase'] == 'LP_AEM'),
        'mor_r_ok_count': marks.count('R(ok)') if row['actor'] == 'Mornye' else 0,
        'lin_r_ok_count': marks.count('R(ok)') if row['actor'] == 'Linnai' else 0,
        'lin_r_late_ok_count': marks.count('R_late(ok)'),
        'aem_r1_ok_count': marks.count('R1(ok)'),
        'aem_r2_ok_count': marks.count('R2(ok)'),
        'aem_r2_recover_total': sum(mark.startswith('R2_recover') for mark in marks),
        'aem_f_ok_count': marks.count('F(ok)') + marks.count('F_retry(ok)'),
        'con_timeout_total': marks.count('con_wait(TIMEOUT)'),
        'abort_total': int(row['aborted']),
        'switch_retry_total': row['switch_retries'],
        'wave_wait_total': row['wave_waits'],
    }


@contextmanager
def record_stage(char, phase):
    task = char.task
    started = time.monotonic()
    stage = dict(tl=None, aborted=False, error=None, buff_reports=[], wave_waits=0)
    intro = bool(char.has_intro)
    char._alm_stage = stage
    try:
        yield stage
    except BaseException as exc:
        stage.update(aborted=True, error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        del char._alm_stage
        path = None
        try:
            path = Path(summary_path(task))
            profile = select_profile(task)
            state = getattr(task, '_alm_stage_log', None)
            if state is None or state[:2] != (path, profile):
                state = task._alm_stage_log = (path, profile, started, [], {})
            _, _, origin, stages, counts = state
            tl = stage['tl']
            timeline = list(tl.marks) if tl is not None else []
            row = dict(
                idx=len(stages) + 1,
                t_s=round(started - origin, 3),
                elapsed_s=round(time.monotonic() - started, 3),
                phase=phase,
                next_phase=getattr(task, '_alm_phase', phase),
                actor=char.name,
                intro=intro,
                timeline=timeline,
                aborted=stage['aborted'],
                error=stage['error'],
                buff_reports=stage['buff_reports'],
                switch_retries=tl.switch_retries if tl is not None else 0,
                wave_waits=stage['wave_waits'],
            )
            marks = [mark.rsplit('@', 1)[0] for mark in timeline]
            for key, value in stage_counts(row, marks).items():
                counts[key] = counts.get(key, 0) + value
            stages.append(row)
            atomic_json(path, {
                'profile': profile,
                'source_sha256': source_fingerprint(),
                'slots': {member.name: member.index + 1 for member in task.chars if member is not None},
                'input_backend': 'postmessage',
                'stages': stages,
                **counts,
            })
        except Exception:
            logging.getLogger(__name__).warning('Could not write ALM telemetry to %s', path, exc_info=True)
