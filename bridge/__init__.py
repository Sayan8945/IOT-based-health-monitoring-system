"""Host-side hardware telemetry bridges for streaming local ESP32 readings to FastAPI."""

from __future__ import annotations

from importlib import import_module
from typing import Any

from bridge.base import BaseTelemetryBridge

_SERIAL_BRIDGE_EXPORTS = {
    "DEFAULT_API_URL",
    "SerialSample",
    "SerialTelemetryBridge",
    "derive_status_url",
    "detect_leads_connected",
    "estimate_heart_rate_from_ecg",
    "get_default_api_url",
    "normalize_readings_url",
    "parse_serial_line",
}

__all__ = ["BaseTelemetryBridge", *sorted(_SERIAL_BRIDGE_EXPORTS)]


def __getattr__(name: str) -> Any:
    """Lazily resolve serial_bridge exports so `python -m bridge.serial_bridge` runs cleanly."""
    if name in _SERIAL_BRIDGE_EXPORTS:
        module = import_module("bridge.serial_bridge")
        return getattr(module, name)
    raise AttributeError(f"module 'bridge' has no attribute {name!r}")
