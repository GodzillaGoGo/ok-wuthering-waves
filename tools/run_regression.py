"""Bounded offline test orchestration. No game launch or model calls."""
import argparse
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]


def select_tests(files, rules, changed=(), suite=None):
    available = {p.name for p in files if p.suffix == '.py' and p.name != '__init__.py'}
    if suite == 'all':
        return sorted(available)
    selected = set(rules['suites'].get(suite, [])) if suite else set()
    for path in changed:
        path = path.replace('\\', '/').removeprefix('./')
        if path.startswith('tests/') and Path(path).name in available:
            selected.add(Path(path).name)
        matches = [r for r in rules['changes'] if fnmatch.fnmatchcase(path, r['pattern'])]
        for rule in matches:
            selected.update(rule['tests'])
        if not matches and path.endswith('.py') and not path.startswith('tests/'):
            # Unknown production changes must not silently receive zero coverage.
            selected.update(available)
    if not suite and not changed:
        selected.update(rules['suites']['baseline'])
    missing = selected - available
    if missing:
        raise ValueError('Configured tests missing: ' + ', '.join(sorted(missing)))
    return sorted(selected)


def git(*args):
    p = subprocess.run(['git', '-c', 'safe.directory='+str(ROOT), *args], cwd=ROOT,
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    if p.returncode:
        raise RuntimeError(p.stderr.strip())
    return p.stdout.rstrip('\r\n')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--suite', choices=['baseline', 'vision', 'replay', 'all'])
    p.add_argument('--changed', nargs='+', help='Repo-relative changed paths (otherwise use git status)')
    p.add_argument('--test', action='append', default=[], help='Explicit tests/*.py filename')
    p.add_argument('--timeout', type=float, default=180, help='Seconds per module')
    p.add_argument('--list', action='store_true', help='Select tests without executing')
    p.add_argument('--output', type=Path)
    args = p.parse_args()
    if args.timeout <= 0:
        p.error('--timeout must be positive')
    rules = json.loads((ROOT/'tests/regression.json').read_text(encoding='utf-8'))
    changed = args.changed or []
    if not (args.suite or args.test or args.changed):
        # NUL format preserves filenames with spaces and non-ASCII characters.
        changed = sorted(set(git('diff', '--name-only', '-z', 'HEAD').split('\0') +
                             git('ls-files', '--others', '--exclude-standard', '-z').split('\0')) - {''})
    tests = sorted(set(args.test)) if args.test else select_tests((ROOT/'tests').glob('*.py'), rules, changed, args.suite)
    for name in tests:
        if Path(name).name != name or not (ROOT/'tests'/name).is_file():
            p.error('Invalid test filename: '+name)
    if args.list:
        print(json.dumps(dict(tests=tests, changed=changed), ensure_ascii=False, indent=2))
        return 0
    out = (args.output or ROOT/'tests/artifacts'/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8])).resolve()
    out.mkdir(parents=True, exist_ok=False)
    try:
        commit = git('rev-parse', 'HEAD')
    except (RuntimeError, FileNotFoundError):
        commit = None
    summary = dict(schema_version=1, status='running', commit=commit, changed=changed,
        python=sys.executable, started_at=datetime.now(timezone.utc).isoformat(), modules=[], failures=[])
    summary['source_hashes'] = {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
        for name in changed if (ROOT/name).is_file() and (ROOT/name).resolve().is_relative_to(ROOT.resolve())}
    env = dict(os.environ, PYTHONIOENCODING='utf-8', ONEDNN_MAX_CPU_ISA='AVX2')
    started = time.perf_counter()
    try:
        for name in tests:
            report = out/(name+'.json')
            child_env = dict(env, OK_WW_TEST_REPORT=str(report),
                OK_WW_STDLIB_TEST='1' if name in rules['stdlib_tests'] else '0')
            row = dict(module=name, log=name+'.log')
            before = time.perf_counter()
            with (out/row['log']).open('wb') as log:
                child = subprocess.Popen([sys.executable, '-u', 'run_test.py', 'tests/'+name],
                    cwd=ROOT, env=child_env, stdout=log, stderr=subprocess.STDOUT)
                try:
                    row['exit_code'] = child.wait(timeout=args.timeout)
                    row['status'] = 'passed' if row['exit_code'] == 0 else 'failed'
                except subprocess.TimeoutExpired:
                    child.kill(); child.wait()
                    row.update(status='timeout', exit_code=None)
                except BaseException:
                    child.kill(); child.wait()
                    raise
            row['duration_ms'] = round((time.perf_counter()-before)*1000, 3)
            if report.exists():
                row['result'] = json.loads(report.read_text(encoding='utf-8'))
                if not row['result']['successful'] or row['result']['tests_run'] == 0:
                    row['status'] = 'failed'
            elif row['status'] == 'passed':
                row['status'] = 'failed'  # Exit zero without test evidence is not a pass.
            bad = [c for c in row.get('result', {}).get('cases', []) if c['status'] in ('failed', 'error', 'unexpected_success')]
            if row['status'] != 'passed' and not bad:
                bad = [dict(test=name, status=row['status'], detail=(out/row['log']).read_text(encoding='utf-8', errors='replace')[-6000:])]
            for case in bad:
                detail = case.get('detail') or case['status']
                summary['failures'].append(dict(case, module=name, commit=commit, log=row['log'],
                    fingerprint=hashlib.sha256(detail.strip().splitlines()[-1].encode()).hexdigest()[:16]))
            summary['modules'].append(row)
            print(f"{name}: {row['status']}", flush=True)
    finally:
        summary['duration_ms'] = round((time.perf_counter()-started)*1000, 3)
        summary['status'] = ('passed' if tests and len(summary['modules']) == len(tests)
            and all(m['status'] == 'passed' for m in summary['modules']) else 'failed')
        summary['finished_at'] = datetime.now(timezone.utc).isoformat()
        summary['screenshots'] = [str(p.relative_to(out)) for p in (out/'screenshots').glob('*') if p.suffix.lower() in ('.png', '.jpg')]
        (out/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        (out/'failures.jsonl').write_text(''.join(json.dumps(f, ensure_ascii=False)+'\n' for f in summary['failures']), encoding='utf-8')
        (out/'metrics.json').write_text(json.dumps(dict(modules=len(summary['modules']),
            tests_run=sum(m.get('result', {}).get('tests_run', 0) for m in summary['modules']),
            failed_modules=sum(m['status'] != 'passed' for m in summary['modules']), duration_ms=summary['duration_ms']), indent=2), encoding='utf-8')
    print(json.dumps(dict(status=summary['status'], artifacts=str(out)), ensure_ascii=False))
    return 0 if summary['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
