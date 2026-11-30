"""Dataclass model for normalized telemetry extracted from an ESP32 serial line."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class SerialSample:
    """Normalized reading extracted from one serial line."""

    ecg_values: List[float] = field(default_factory=list)
    leads_off_marker: bool = False
    explicit_leads_connected: Optional[bool] = None
    explicit_ecg_connected: Optional[bool] = None
    heart_rate: Optional[float] = None
    spo2: Optional[float] = None
    temperature: Optional[float] = None
    pulse_ox_connected: Optional[bool] = None
    temp_probe_connected: Optional[bool] = None
    device_id: Optional[str] = None
