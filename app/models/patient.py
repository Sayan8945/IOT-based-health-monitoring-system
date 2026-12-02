"""MongoDB document dataclass and builders for lightweight clinical patient registration."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from uuid import uuid4

from app.models.base import BaseDocumentModel


def generate_patient_id() -> str:
    """Generate a unique clinical patient identifier (e.g. PT-A1B2C3)."""
    return f"PT-{uuid4().hex[:6].upper()}"


def generate_session_id(now: datetime | None = None) -> str:
    """Generate a monitoring session identifier scoping a patient-device assignment."""
    ts = now or datetime.now(timezone.utc)
    return f"SES-{ts.strftime('%Y%m%d')}-{uuid4().hex[:6].upper()}"


@dataclass
class PatientDocument(BaseDocumentModel):
    """MongoDB document representation for a registered patient record."""

    patient_id: str
    name: str
    age: int
    ward: str
    bed: str
    device_id: Optional[str] = None
    active_session_id: Optional[str] = None
    status: str = "active"
    registered_at: str = ""
    discharged_at: Optional[str] = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> Dict[str, Any]:
        """Serialize this patient document into a MongoDB-ready dictionary."""
        return asdict(self)


def build_patient_document(
    patient_id: str,
    name: str,
    age: int,
    ward: str,
    bed: str,
    device_id: str | None = None,
    active_session_id: str | None = None,
    status: str = "active",
    discharged_at: str | None = None,
    now: datetime | None = None,
) -> Dict[str, Any]:
    """Construct a patient document dictionary suitable for MongoDB insertion."""
    ts = now or datetime.now(timezone.utc)
    iso_ts = ts.isoformat()
    effective_session = active_session_id
    if device_id and not effective_session and status == "active":
        effective_session = generate_session_id(now=ts)

    return PatientDocument(
        patient_id=patient_id,
        name=name,
        age=age,
        ward=ward,
        bed=bed,
        device_id=device_id,
        active_session_id=effective_session,
        status=status,
        registered_at=iso_ts,
        discharged_at=discharged_at,
        updated_at=ts,
    ).to_dict()
