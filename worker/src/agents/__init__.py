"""Multi-agent pipeline stages for NightWatch (Phase 3, Step 3.1)."""

from src.agents.deep_diver import (
    DeepDiverError,
    build_deep_diver_user_prompt,
    run_deep_diver,
)
from src.agents.scriptwriter import (
    ScriptwriterError,
    build_scriptwriter_user_prompt,
    run_scriptwriter,
)
from src.agents.signal_filter import (
    SignalFilterError,
    build_signal_filter_user_prompt,
    format_articles_for_triage,
    run_signal_filter,
)

__all__ = [
    "DeepDiverError",
    "ScriptwriterError",
    "SignalFilterError",
    "build_deep_diver_user_prompt",
    "build_scriptwriter_user_prompt",
    "build_signal_filter_user_prompt",
    "format_articles_for_triage",
    "run_deep_diver",
    "run_scriptwriter",
    "run_signal_filter",
]
