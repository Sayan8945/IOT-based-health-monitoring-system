"""FastAPI endpoints for clinical patient registration and device assignment."""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status

from app.core.security import verify_admin_token
from app.schemas.patient import (
    PatientAssignDeviceIn,
    PatientOut,
    PatientRegisterIn,
    PatientUpdateIn,
)
from app.services.patient_service import PatientService

router = APIRouter(prefix="/api/patients", tags=["Patients"])


def get_patient_service() -> PatientService:
    """Dependency provider for singleton PatientService."""
    return PatientService.get_instance()


@router.get(
    "",
    response_model=List[PatientOut],
    summary="List registered patients",
)
async def list_patients(
    status_filter: Optional[str] = Query(
        default=None,
        alias="status",
        description="Filter by patient status (active, discharged, or all)",
    ),
    search: Optional[str] = Query(
        default=None,
        description="Case-insensitive filter matching patient ID, name, ward, bed, or device ID",
    ),
    service: PatientService = Depends(get_patient_service),
) -> List[PatientOut]:
    """List registered clinical patients from MongoDB or in-memory store."""
    docs = await service.list_patients(status_filter=status_filter, search=search)
    return [PatientOut(**doc) for doc in docs]


@router.post(
    "",
    response_model=PatientOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_admin_token)],
    summary="Register a new patient",
)
async def register_patient(
    payload: PatientRegisterIn,
    service: PatientService = Depends(get_patient_service),
) -> PatientOut:
    """Register a patient record and optionally bind an ESP32 telemetry device."""
    doc = await service.register_patient(payload)
    return PatientOut(**doc)


@router.get(
    "/{patient_id}",
    response_model=PatientOut,
    summary="Get patient record by ID",
)
async def get_patient(
    patient_id: str,
    service: PatientService = Depends(get_patient_service),
) -> PatientOut:
    """Fetch a single registered patient by patient_id."""
    doc = await service.get_patient(patient_id)
    return PatientOut(**doc)


@router.patch(
    "/{patient_id}",
    response_model=PatientOut,
    dependencies=[Depends(verify_admin_token)],
    summary="Update patient details",
)
async def update_patient(
    patient_id: str,
    payload: PatientUpdateIn,
    service: PatientService = Depends(get_patient_service),
) -> PatientOut:
    """Partially update patient demographic, ward/bed, or device assignment fields."""
    doc = await service.update_patient(patient_id, payload)
    return PatientOut(**doc)


@router.post(
    "/{patient_id}/assign",
    response_model=PatientOut,
    dependencies=[Depends(verify_admin_token)],
    summary="Assign or unassign an ESP32 node for a patient",
)
async def assign_patient_device(
    patient_id: str,
    payload: PatientAssignDeviceIn,
    service: PatientService = Depends(get_patient_service),
) -> PatientOut:
    """Bind a patient to an ESP32 device (or pass null device_id to unbind)."""
    doc = await service.assign_device(patient_id, payload.device_id)
    return PatientOut(**doc)


@router.post(
    "/{patient_id}/discharge",
    response_model=PatientOut,
    dependencies=[Depends(verify_admin_token)],
    summary="Discharge a patient and release assigned ESP32 node",
)
async def discharge_patient(
    patient_id: str,
    service: PatientService = Depends(get_patient_service),
) -> PatientOut:
    """Mark a patient discharged and clear active device binding."""
    doc = await service.discharge_patient(patient_id)
    return PatientOut(**doc)
