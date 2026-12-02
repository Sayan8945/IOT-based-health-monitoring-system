"""Pydantic schemas for lightweight clinical patient registration and device assignment."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator


def _clean_optional_str(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


class PatientRegisterIn(BaseModel):
    """Payload to register a patient and optionally bind an ESP32 telemetry node."""

    patient_id: Optional[str] = Field(
        default=None,
        max_length=32,
        description="Optional patient MRN / identifier (auto-generated if omitted)",
    )
    name: str = Field(..., min_length=1, max_length=120, description="Patient full name")
    age: int = Field(..., ge=0, le=130, description="Patient age in years")
    ward: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Optional hospital ward / unit (auto-assigned if omitted)",
    )
    bed: Optional[str] = Field(
        default=None,
        max_length=32,
        description="Optional bed number / bay (auto-generated if omitted)",
    )
    device_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Optional ESP32 hardware node to bind immediately",
    )

    @field_validator("patient_id", "ward", "bed", "device_id", mode="before")
    @classmethod
    def normalize_optional_ids(cls, value: Optional[str]) -> Optional[str]:
        return _clean_optional_str(value)

    @field_validator("name", mode="before")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip()
        return value


class PatientUpdateIn(BaseModel):
    """Partial update payload for an existing registered patient."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    age: Optional[int] = Field(default=None, ge=0, le=130)
    ward: Optional[str] = Field(default=None, min_length=1, max_length=64)
    bed: Optional[str] = Field(default=None, min_length=1, max_length=32)
    device_id: Optional[str] = Field(default=None, max_length=64)

    @field_validator("name", "ward", "bed", "device_id", mode="before")
    @classmethod
    def normalize_fields(cls, value: Optional[str]) -> Optional[str]:
        return _clean_optional_str(value)


class PatientAssignDeviceIn(BaseModel):
    """Payload to bind, re-assign, or unbind an ESP32 hardware node for a patient."""

    device_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Target ESP32 device ID (omit or null to unbind)",
    )

    @field_validator("device_id", mode="before")
    @classmethod
    def normalize_device_id(cls, value: Optional[str]) -> Optional[str]:
        return _clean_optional_str(value)


class PatientOut(BaseModel):
    """Registered patient representation returned by REST APIs."""

    patient_id: str
    name: str
    age: int
    ward: str
    bed: str
    device_id: Optional[str] = None
    active_session_id: Optional[str] = None
    status: Literal["active", "discharged"] = "active"
    registered_at: str
    discharged_at: Optional[str] = None
    updated_at: Optional[str] = None
