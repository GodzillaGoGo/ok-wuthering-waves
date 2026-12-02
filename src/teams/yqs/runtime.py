"""Bind the imported rotation contract to the shared axis engine."""

import os
from pathlib import Path

from src.teams.chars import CHISA_ACTIONS, SUISUI_ACTIONS, YANGYANG_SP_ACTIONS
from src.teams.framework import MODE_STRICT_TRACE, load_axis_spec, make_axis_role_mixin


SPEC = load_axis_spec(Path(__file__).resolve().parent / "axis_spec.toml")
ACTIONS = SUISUI_ACTIONS | CHISA_ACTIONS | YANGYANG_SP_ACTIONS


class YqsAxisMixin(make_axis_role_mixin(SPEC, actions=ACTIONS, mode=MODE_STRICT_TRACE)):
    @property
    def axis_engine_options(self):
        # The framework shares engine options for the lifetime of a combat runtime.
        mode = getattr(self.task, "_yqs_engine_mode", None) or os.getenv(
            "OKWW_YQS_ENGINE_MODE", MODE_STRICT_TRACE
        )
        return {"mode": mode}
