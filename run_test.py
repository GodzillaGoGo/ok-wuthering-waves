"""Run one unittest module without racing OCR warmup against Python shutdown."""

import faulthandler
import os
import unittest
from contextlib import nullcontext
from unittest.mock import patch


def translate_for_test(task, message):
    # Isolated fixtures and TaskTestCase construct tasks without an app.
    app = getattr(task, '_app', None)
    return app.tr(message) if app is not None else message


def main():
    # Windows CI hosts can advertise AMX instructions that the VM cannot execute.
    # Keep real OCR inference on a portable oneDNN path, before OpenVINO loads.
    os.environ.setdefault('ONEDNN_MAX_CPU_ISA', 'AVX2')
    faulthandler.enable()
    faulthandler.dump_traceback_later(120, repeat=True)
    # TaskExecutor.ocr_lib still loads real models synchronously when a test
    # needs OCR. Template-only tests never start the native model loader.
    context = (nullcontext() if os.environ.get('OK_WW_STDLIB_TEST') == '1' else
               patch('ok.task.TaskExecutor.TaskExecutor.init_default_ocr', lambda self: None))
    kwargs = {}
    if report := os.environ.get('OK_WW_TEST_REPORT'):
        from tools.regression_support import EvidenceRunner
        kwargs['testRunner'] = EvidenceRunner(report, verbosity=2)
    with context, patch('ok.task.task.BaseTask.tr', translate_for_test):
        unittest.main(module=None, verbosity=2, **kwargs)


if __name__ == '__main__':
    main()
