import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from tools.frame_replay import replay
from tools import run_regression as runner
from tools.summarize_failures import summarize


class TestRegressionInfrastructure(unittest.TestCase):
    def test_mapping_and_unknown_source_fallback(self):
        rules = dict(suites={'baseline': ['A.py']}, changes=[{'pattern': 'src/char/*', 'tests': ['B.py']}])
        files = [Path('A.py'), Path('B.py')]
        self.assertEqual(['B.py'], runner.select_tests(files, rules, ['src\\char\\New.py']))
        self.assertEqual(['A.py', 'B.py'], runner.select_tests(files, rules, ['src/new.py']))
        self.assertEqual(['A.py'], runner.select_tests(files, rules))
        with self.assertRaises(ValueError):
            runner.select_tests(files, dict(suites={'baseline': ['Missing.py']}, changes=[]))

    def test_replay_keeps_adapter_state_and_detects_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root/'frame.png').write_bytes(b'fixture')
            path = root/'sequence.json'
            path.write_text(json.dumps({'frames': [dict(timestamp_ms=i, image='frame.png', expected=i) for i in range(3)]}))
            state = []
            events = replay(path, root, lambda p: state.append(p), lambda step: len(state)-1)
            self.assertEqual(3, len(events))
            with self.assertRaises(AssertionError):
                replay(path, root, lambda p: None, lambda step: -1)

    def test_runner_success_failure_timeout_and_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root/'tests').mkdir(); (root/'tools').mkdir()
            shutil.copy(runner.ROOT/'run_test.py', root/'run_test.py')
            shutil.copy(runner.ROOT/'tools/regression_support.py', root/'tools/regression_support.py')
            sources = {
                'Pass.py': 'import unittest\nclass Case(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n',
                'Fail.py': 'import unittest\nclass Case(unittest.TestCase):\n def test_bad(self): self.fail("expected failure fixture")\n',
                'Hang.py': 'import time\ntime.sleep(30)\n'}
            sources['Empty.py'] = '# No test cases: must not count as a successful module.\n'
            for name, source in sources.items(): (root/'tests'/name).write_text(source)
            (root/'tests/regression.json').write_text(json.dumps(dict(stdlib_tests=list(sources), suites={}, changes=[])))
            with patch.object(runner, 'ROOT', root), patch.object(runner, 'git', return_value='fixture'), contextlib.redirect_stdout(io.StringIO()):
                for name, limit in [('Pass.py', '10'), ('Fail.py', '10'), ('Hang.py', '0.1'), ('Empty.py', '10')]:
                    out = root/name
                    with patch.object(sys, 'argv', ['runner', '--test', name, '--output', str(out), '--timeout', limit]):
                        code = runner.main()
                    self.assertEqual(0 if name == 'Pass.py' else 1, code)
                    report = json.loads((out/'summary.json').read_text())
                    self.assertEqual('passed' if code == 0 else 'failed', report['status'])
                    if code:
                        self.assertEqual(1, len(summarize(out)['groups']))


if __name__ == '__main__':
    unittest.main()
