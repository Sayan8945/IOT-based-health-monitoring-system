"""FastAPI endpoints for ESP32 device registration, status lookup, and cleanup."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.security import verify_admin_token, verify_device_token
from app.database.collections import (
    get_alerts_collection,
    get_devices_collection,
    get_vitals_collection,
)
from app.database.connection import DatabaseManager, get_db_manager
from app.models.device import build_device_document
from app.models.health_reading import serialize_mongo_doc
from app.schemas.device import DeviceOut, DeviceRegisterIn
from app.schemas.health_reading import DeviceStatusUpdateIn
from app.services.patient_service import PatientService
from app.services.reading_service import ReadingService

router = APIRouter(prefix="/api/devices", tags=["Devices"])

_memory_devices: Dict[str, Dict[str, Any]] = {}


def get_memory_devices() -> Dict[str, Dict[str, Any]]:
    """Return the in-memory device registry dictionary."""
    return _memory_devices


def upsert_memory_device_assignment(
    device_id: str,
    patient_id: Optional[str],
    patient_name: Optional[str],
    location: Optional[str],
    active_session_id: Optional[str],
    now_iso: str,
    now: datetime,
) -> None:
    """Keep the in-memory device registry synchronized with patient assignments."""
    existing = _memory_devices.get(device_id)
    if existing is None:
        _memory_devices[device_id] = build_device_document(
            device_id=device_id,
            patient_id=patient_id,
            patient_name=patient_name,
            active_session_id=active_session_id,
            location=location,
            status="registered",
            now=now,
        )
        return

    existing["patient_id"] = patient_id
    existing["patient_name"] = patient_name
    existing["active_session_id"] = active_session_id
    if location is not None:
        existing["location"] = location
    existing["updated_at"] = now
    if not existing.get("last_seen"):
        existing["last_seen"] = now_iso


def clear_memory_devices() -> None:
    """Clear in-memory device registry (primarily for isolated tests)."""
    _memory_devices.clear()


async def _upsert_device_record(
    payload: DeviceRegisterIn,
    db_manager: DatabaseManager,
) -> DeviceOut:
    """Shared device upsert helper preserving bound patient metadata on omitted fields."""
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    doc = build_device_document(
        device_id=payload.device_id,
        patient_name=payload.patient_name,
        patient_id=payload.patient_id,
        location=payload.location,
        firmware_version=payload.firmware_version,
        metadata=payload.metadata,
        now=now,
    )

    update_fields: Dict[str, Any] = {
        "status": "registered",
        "last_seen": now_iso,
        "updated_at": now,
    }
    if payload.patient_name is not None:
        update_fields["patient_name"] = payload.patient_name
    if payload.patient_id is not None:
        update_fields["patient_id"] = payload.patient_id
    if payload.location is not None:
        update_fields["location"] = payload.location
    if payload.firmware_version is not None:
        update_fields["firmware_version"] = payload.firmware_version
    if payload.metadata:
        update_fields["metadata"] = payload.metadata

    db = db_manager.database
    if db is not None:
        col = get_devices_collection(db)
        set_on_insert = {
            k: v for k, v in doc.items() if k not in update_fields
        }
        await col.update_one(
            {"device_id": payload.device_id},
            {
                "$set": update_fields,
                "$setOnInsert": set_on_insert,
            },
            upsert=True,
        )
        stored = await col.find_one({"device_id": payload.device_id})
        if stored is not None:
            return DeviceOut(**serialize_mongo_doc(stored))

    existing = _memory_devices.get(payload.device_id)
    if existing is None:
        _memory_devices[payload.device_id] = doc
    else:
        existing.update(update_fields)
    return DeviceOut(**serialize_mongo_doc(_memory_devices[payload.device_id]))


@router.post(
    "",
    response_model=DeviceOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_admin_token)],
    summary="Add or update a hardware node from the dashboard UI",
)
async def add_device_from_dashboard(
    payload: DeviceRegisterIn,
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> DeviceOut:
    """Register or update an ESP32 hardware node from the web console."""
    return await _upsert_device_record(payload, db_manager)


@router.post(
    "/register",
    response_model=DeviceOut,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(verify_device_token)],
    summary="Register or update an ESP32 hardware node",
)
async def register_device(
    payload: DeviceRegisterIn,
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> DeviceOut:
    """Register a device in MongoDB (or in-memory fallback) without erasing bound fields."""
    return await _upsert_device_record(payload, db_manager)


@router.get(
    "",
    response_model=List[DeviceOut],
    summary="List registered ESP32 devices",
)
async def list_devices(
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> List[DeviceOut]:
    """List all registered devices from MongoDB or in-memory registry."""
    db = db_manager.database
    if db is not None:
        cursor = get_devices_collection(db).find({}).sort("last_seen", -1)
        docs = await cursor.to_list(length=200)
        return [DeviceOut(**serialize_mongo_doc(doc)) for doc in docs]

    return [DeviceOut(**serialize_mongo_doc(doc)) for doc in _memory_devices.values()]


@router.get(
    "/{device_id}",
    response_model=DeviceOut,
    summary="Get device details by ID",
)
async def get_device(
    device_id: str,
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> DeviceOut:
    """Fetch a single device record by device_id."""
    db = db_manager.database
    if db is not None:
        doc = await get_devices_collection(db).find_one({"device_id": device_id})
        if doc is not None:
            return DeviceOut(**serialize_mongo_doc(doc))
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{device_id}' not found",
        )

    doc = _memory_devices.get(device_id)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{device_id}' not found",
        )
    return DeviceOut(**serialize_mongo_doc(doc))


@router.delete(
    "/{device_id}",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(verify_admin_token)],
    summary="Delete an unbound hardware device record",
)
async def delete_device(
    device_id: str,
    purge_telemetry: bool = Query(
        default=False,
        description="Also remove historical vitals_records and alerts tagged with this device_id",
    ),
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> Dict[str, Any]:
    """Remove a registered device if no active patient is assigned to it."""
    if await PatientService.get_instance().has_active_patient_for_device(device_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Device '{device_id}' is assigned to an active patient; unbind or discharge first",
        )

    deleted_telemetry = 0
    deleted_alerts = 0
    db = db_manager.database
    if db is not None:
        col = get_devices_collection(db)
        existing = await col.find_one({"device_id": device_id})
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Device '{device_id}' not found",
            )
        await col.delete_one({"device_id": device_id})
        if purge_telemetry:
            res_v = await get_vitals_collection(db).delete_many({"device_id": device_id})
            res_a = await get_alerts_collection(db).delete_many({"device_id": device_id})
            deleted_telemetry = getattr(res_v, "deleted_count", 0)
            deleted_alerts = getattr(res_a, "deleted_count", 0)
    else:
        if device_id not in _memory_devices:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Device '{device_id}' not found",
            )
        _memory_devices.pop(device_id, None)

    return {
        "status": "deleted",
        "device_id": device_id,
        "purged_telemetry": purge_telemetry,
        "deleted_vitals_count": deleted_telemetry,
        "deleted_alerts_count": deleted_alerts,
    }


@router.post(
    "/{device_id}/status",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(verify_device_token)],
    summary="Update device online/offline and real-time sensor connectivity",
)
async def update_device_status(
    device_id: str,
    payload: DeviceStatusUpdateIn,
) -> Dict[str, Any]:
    """Broadcast immediate hardware disconnect/sensor-state update over WebSockets."""
    if device_id in _memory_devices:
        _memory_devices[device_id]["status"] = payload.status
        _memory_devices[device_id]["last_seen"] = (
            payload.timestamp or datetime.now(timezone.utc).isoformat()
        )
    return await ReadingService.get_instance().broadcast_device_status(
        device_id=device_id,
        status_update=payload,
    )
