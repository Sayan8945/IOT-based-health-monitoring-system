"""Pytest configuration isolating unit/integration tests from local .env secrets."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolate_test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure local .env credentials (MONGODB_URI, tokens) do not alter test runs."""
    monkeypatch.setenv("MONGODB_URI", "")
    monkeypatch.setenv("DEVICE_AUTH_TOKEN", "")
    monkeypatch.setenv("WS_AUTH_TOKEN", "")
