"""Structured unittest results shared by the existing entry point and runner."""
import json
import time
import unittest
from pathlib import Path


class EvidenceResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cases = []

    def startTest(self, test):
        self.started = time.perf_counter()
        super().startTest(test)

    def record(self, test, status, detail=None):
        self.cases.append(dict(test=test.id(), status=status, detail=detail,
                               duration_ms=round((time.perf_counter()-self.started)*1000, 3)))

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, 'passed')

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, 'failed', self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, 'error', self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, 'skipped', reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.record(test, 'expected_failure', self._exc_info_to_string(err, test))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.record(test, 'unexpected_success')

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self.record(subtest, 'failed', self._exc_info_to_string(err, test))


class EvidenceRunner(unittest.TextTestRunner):
    resultclass = EvidenceResult

    def __init__(self, report, **kwargs):
        super().__init__(**kwargs)
        self.report = Path(report)

    def run(self, test):
        result = super().run(test)
        self.report.parent.mkdir(parents=True, exist_ok=True)
        self.report.write_text(json.dumps(dict(tests_run=result.testsRun,
            successful=result.wasSuccessful(), cases=result.cases), ensure_ascii=False, indent=2), encoding='utf-8')
        return result
