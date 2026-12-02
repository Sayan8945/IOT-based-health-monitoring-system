"""Pydantic schemas for ESP32 telemetry ingestion and WebSocket payloads."""

from __future__ import annotations

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, model_validator


class SensorStatusIn(BaseModel):
    """Per-sensor connectivity flags reported by ESP32 hardware."""

    pulse_oximeter: bool = True
    temp_probe: bool = True
    ecg: bool = True


class HealthReadingIn(BaseModel):
    """Incoming telemetry batch sent by ESP32 over HTTP POST."""

    device_id: str = Field(
        default="ESP32_001",
        min_length=1,
        max_length=64,
        description="Unique hardware node identifier",
    )
    heart_rate: Optional[float] = Field(
        default=None, description="Heart rate in BPM (None when sensor disconnected)"
    )
    spo2: Optional[float] = Field(
        default=None,
        description="Oxygen saturation percentage (None when sensor disconnected)",
    )
    temperature: Optional[float] = Field(
        default=None,
        description="Body temperature in Celsius (None when sensor disconnected)",
    )
    ecg_samples: List[float] = Field(
        default_factory=list,
        description="Batched 100 Hz Lead-I ECG samples (raw ADC counts or mV floats)",
    )
    leads_off: Optional[bool] = Field(
        default=None,
        description="Hardware AD8232 LO+/LO- flag (true when electrodes are disconnected)",
    )
    leads_connected: Optional[bool] = Field(
        default=None,
        description="Explicit electrode connectivity flag (takes precedence over leads_off)",
    )
    sensors: Optional[SensorStatusIn] = Field(
        default=None,
        description="Optional per-module hardware connectivity states",
    )
    timestamp: Optional[str] = Field(
        default=None,
        description="Optional ISO-8601 timestamp from device",
    )

    @model_validator(mode="after")
    def validate_and_normalize_vitals(self) -> "HealthReadingIn":
        """Validate connected vital ranges and normalize disconnected sensor values to None."""
        sensors = self.sensors

        if self.heart_rate is not None:
            hr_source_connected = (
                sensors is None or sensors.pulse_oximeter or sensors.ecg
            )
            if not hr_source_connected and self.heart_rate <= 0.0:
                self.heart_rate = None
            elif not (20.0 <= self.heart_rate <= 250.0):
                raise ValueError("heart_rate must be between 20.0 and 250.0 BPM")

        if self.spo2 is not None:
            if sensors is not None and not sensors.pulse_oximeter and self.spo2 <= 0.0:
                self.spo2 = None
            elif not (50.0 <= self.spo2 <= 100.0):
                raise ValueError("spo2 must be between 50.0 and 100.0 %")

        if self.temperature is not None:
            if (
                sensors is not None
                and not sensors.temp_probe
                and (self.temperature <= -50.0 or self.temperature == 85.0 or self.temperature == 0.0)
            ):
                self.temperature = None
            elif not (30.0 <= self.temperature <= 45.0):
                raise ValueError("temperature must be between 30.0 and 45.0 °C")

        return self

    @property
    def resolved_leads_connected(self) -> bool:
        """Resolve electrode connection state from either leads_connected or leads_off."""
        if self.leads_connected is not None:
            return self.leads_connected
        if self.leads_off is not None:
            return not self.leads_off
        return True

    @property
    def resolved_sensors(self) -> SensorStatusIn:
        """Return explicit sensor flags or default all modules to connected."""
        if self.sensors is not None:
            return self.sensors
        return SensorStatusIn()


class DeviceStatusUpdateIn(BaseModel):
    """Real-time hardware connectivity / offline status update from ESP32 or USB bridge."""

    status: Literal["online", "offline"] = "offline"
    sensors: SensorStatusIn = Field(
        default_factory=lambda: SensorStatusIn(
            pulse_oximeter=False, temp_probe=False, ecg=False
        )
    )
    leads_connected: bool = False
    reason: Optional[str] = Field(default=None, max_length=200)
    timestamp: Optional[str] = None


class ReadingIngestResponse(BaseModel):
    """HTTP response returned to the ESP32 after telemetry ingestion and broadcast."""

    status: str = "success"
    device_id: str
    patient_id: Optional[str] = None
    session_id: Optional[str] = None
    timestamp: str
    clients_notified: int
    persisted: bool = False
    anomaly_score: float
    is_anomaly: bool
    alerts: List[Dict[str, str]] = Field(default_factory=list)
