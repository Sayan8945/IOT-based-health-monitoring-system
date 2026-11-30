"""Pytest session isolation to prevent local .env credentials from affecting tests."""

from __future__ import annotations

import os
import pytest

_ISOLATED_ENV_KEYS = (
    "MONGODB_URI",
    "API_URL",
    "DEVICE_AUTH_TOKEN",
    "WS_AUTH_TOKEN",
    "CORS_ORIGINS",
    "CORS_ORIGIN_REGEX",
)

# Clear local .env overrides before any test module imports app.main / app.core.config
for _key in _ISOLATED_ENV_KEYS:
    os.environ[_key] = ""


@pytest.fixture(autouse=True)
def _isolate_test_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure every test starts isolated from local .env credentials."""
    for key in _ISOLATED_ENV_KEYS:
        monkeypatch.setenv(key, "")
