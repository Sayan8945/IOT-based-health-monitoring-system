"""Abstract base class for host-side hardware telemetry bridges."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional


class BaseTelemetryBridge(ABC):
    """Contract for hardware transport bridges (USB Serial, MQTT, BLE) feeding FastAPI."""

    @property
    @abstractmethod
    def active_device_id(self) -> str:
        """Return the identifier of the active hardware node."""

    @abstractmethod
    def feed_line(self, raw_line: str) -> Optional[Dict[str, Any]]:
        """Consume one hardware telemetry line/message and emit a batch payload when ready."""
