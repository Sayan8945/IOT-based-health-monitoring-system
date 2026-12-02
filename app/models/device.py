"""MongoDB document dataclass and builder for ESP32 device registration records."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from app.models.base import BaseDocumentModel


@dataclass
class DeviceDocument(BaseDocumentModel):
    """MongoDB document representation for a registered ESP32 hardware node."""

    device_id: str
    patient_name: Optional[str] = None
    patient_id: Optional[str] = None
    active_session_id: Optional[str] = None
    location: Optional[str] = None
    firmware_version: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    status: str = "registered"
    registered_at: str = ""
    last_seen: str = ""
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> Dict[str, Any]:
        """Serialize this device document into a MongoDB-ready dictionary."""
        return asdict(self)


def build_device_document(
    device_id: str,
    patient_name: str | None = None,
    patient_id: str | None = None,
    active_session_id: str | None = None,
    location: str | None = None,
    firmware_version: str | None = None,
    metadata: Dict[str, Any] | None = None,
    status: str = "registered",
    now: datetime | None = None,
) -> Dict[str, Any]:
    """Construct a device document suitable for MongoDB upsert."""
    ts = now or datetime.now(timezone.utc)
    iso_ts = ts.isoformat()
    return DeviceDocument(
        device_id=device_id,
        patient_name=patient_name,
        patient_id=patient_id,
        active_session_id=active_session_id,
        location=location,
        firmware_version=firmware_version,
        metadata=dict(metadata) if metadata else {},
        status=status,
        registered_at=iso_ts,
        last_seen=iso_ts,
        updated_at=ts,
    ).to_dict()
