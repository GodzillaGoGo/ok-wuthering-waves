"""Offline replay through the production detector and TaskTestCase capture."""
from pathlib import Path
from unittest.mock import patch
from config import config
from ok.test.TaskTestCase import TaskTestCase
from src.task.AutoCombatTask import AutoCombatTask
from src.char.BaseChar import BaseChar
from tools.frame_replay import replay


class TestTaskReplay(TaskTestCase):
    task_class = AutoCombatTask
    config = config

    def test_target_appears_and_disappears_without_stale_result(self):
        root = Path(__file__).resolve().parents[1]
        self.task.chars = [BaseChar(self.task, 0)]
        self.task.chars[0].is_current_char = True
        # Any attempt to issue input from this read-only detector is a regression.
        with patch.object(self.task, 'send_key', side_effect=AssertionError('Offline replay issued key input')), \
             patch.object(self.task, 'click', side_effect=AssertionError('Offline replay issued click')):
            events = replay(root/'tests/replay/combat_target.json', root, self.set_image,
                            lambda step: bool(self.task.has_target()))
        self.assertEqual([False, True, False], [e['actual'] for e in events])
