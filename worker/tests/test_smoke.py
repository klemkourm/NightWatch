"""Baseline smoke test verifying worker package setup."""

from src import __version__


def test_worker_version_is_defined() -> None:
    assert __version__ == "0.1.0"
