"""Read-only database storage inspection endpoints for live MongoDB & fallback auditing."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from fastapi import APIRouter, Depends, Query

from app.api.devices import get_memory_devices
from app.core.config import get_settings
from app.database.collections import (
    ALERTS_COLLECTION,
    DEVICES_COLLECTION,
    PATIENTS_COLLECTION,
    VITALS_COLLECTION,
)
from app.database.connection import DatabaseManager, get_db_manager
from app.models.health_reading import serialize_mongo_doc
from app.services.patient_service import PatientService
from app.services.reading_service import ReadingService

router = APIRouter(prefix="/api/database", tags=["Database Audit"])

CollectionName = Literal["patients", "devices", "vitals_records", "alerts"]

_COLLECTION_SORT_FIELD: Dict[str, str] = {
    PATIENTS_COLLECTION: "updated_at",
    DEVICES_COLLECTION: "last_seen",
    VITALS_COLLECTION: "created_at",
    ALERTS_COLLECTION: "created_at",
}

_COLLECTION_TIME_KEY: Dict[str, str] = {
    PATIENTS_COLLECTION: "updated_at",
    DEVICES_COLLECTION: "last_seen",
    VITALS_COLLECTION: "timestamp",
    ALERTS_COLLECTION: "timestamp",
}

_PATIENT_MATCH_FIELDS: Dict[str, Tuple[str, ...]] = {
    PATIENTS_COLLECTION: ("patient_id", "name", "ward", "bed", "active_session_id"),
    DEVICES_COLLECTION: ("patient_id", "patient_name", "location", "active_session_id"),
    VITALS_COLLECTION: ("patient_id", "patient_name", "session_id"),
    ALERTS_COLLECTION: ("patient_id", "patient_name", "session_id"),
}

_DEVICE_MATCH_FIELDS: Dict[str, Tuple[str, ...]] = {
    PATIENTS_COLLECTION: ("device_id", "ward", "bed"),
    DEVICES_COLLECTION: ("device_id", "location", "firmware_version", "status", "patient_name"),
    VITALS_COLLECTION: ("device_id", "ecg_signal_quality", "device_status"),
    ALERTS_COLLECTION: ("device_id", "category", "severity"),
}

_SEARCH_MATCH_FIELDS: Dict[str, Tuple[str, ...]] = {
    PATIENTS_COLLECTION: (
        "patient_id",
        "name",
        "ward",
        "bed",
        "device_id",
        "active_session_id",
        "status",
    ),
    DEVICES_COLLECTION: (
        "device_id",
        "patient_id",
        "patient_name",
        "location",
        "firmware_version",
        "active_session_id",
        "status",
    ),
    VITALS_COLLECTION: (
        "device_id",
        "patient_id",
        "patient_name",
        "session_id",
        "ecg_signal_quality",
        "device_status",
    ),
    ALERTS_COLLECTION: (
        "device_id",
        "patient_id",
        "patient_name",
        "session_id",
        "severity",
        "category",
        "message",
    ),
}


def _token_clauses(raw: Optional[str], fields: Sequence[str]) -> List[Dict[str, Any]]:
    if not raw or not raw.strip():
        return []
    clauses: List[Dict[str, Any]] = []
    for token in raw.strip().split():
        escaped = re.escape(token)
        clauses.append(
            {
                "$or": [
                    {field: {"$regex": escaped, "$options": "i"}}
                    for field in fields
                ]
            }
        )
    return clauses


def _build_mongo_audit_query(
    collection: str,
    device_id: Optional[str],
    patient_id: Optional[str],
    search: Optional[str],
) -> Dict[str, Any]:
    clauses: List[Dict[str, Any]] = []
    clauses.extend(_token_clauses(device_id, _DEVICE_MATCH_FIELDS[collection]))
    clauses.extend(_token_clauses(patient_id, _PATIENT_MATCH_FIELDS[collection]))
    clauses.extend(_token_clauses(search, _SEARCH_MATCH_FIELDS[collection]))
    if not clauses:
        return {}
    if len(clauses) == 1:
        return clauses[0]
    return {"$and": clauses}


def _matches_tokens(doc: Dict[str, Any], raw: Optional[str], fields: Sequence[str]) -> bool:
    if not raw or not raw.strip():
        return True
    haystack = " ".join(str(doc.get(f) or "") for f in fields).lower()
    return all(tok in haystack for tok in raw.strip().lower().split())


def _matches_memory_audit(
    collection: str,
    doc: Dict[str, Any],
    device_id: Optional[str],
    patient_id: Optional[str],
    search: Optional[str],
) -> bool:
    return (
        _matches_tokens(doc, device_id, _DEVICE_MATCH_FIELDS[collection])
        and _matches_tokens(doc, patient_id, _PATIENT_MATCH_FIELDS[collection])
        and _matches_tokens(doc, search, _SEARCH_MATCH_FIELDS[collection])
    )


async def _count_collection_docs(col: Any) -> int:
    if hasattr(col, "count_documents"):
        return int(await col.count_documents({}))
    docs = await col.find({}).to_list(length=5000)
    return len(docs)


async def _extract_index_names(col: Any) -> List[str]:
    if hasattr(col, "index_information"):
        try:
            info = await col.index_information()
            if isinstance(info, dict):
                return sorted(str(k) for k in info.keys())
        except Exception:
            pass
    raw_indexes = getattr(col, "indexes", None)
    if isinstance(raw_indexes, list):
        return sorted(str(idx.get("name", "idx")) for idx in raw_indexes if isinstance(idx, dict))
    return []


def _sanitize_audit_doc(collection: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    clean = serialize_mongo_doc(doc)
    if collection == VITALS_COLLECTION:
        raw_samples = clean.pop("ecg_samples", None)
        if isinstance(raw_samples, list):
            clean["ecg_sample_count"] = len(raw_samples)
            clean["ecg_preview_mv"] = [round(float(v), 3) for v in raw_samples[:5]]
        else:
            clean["ecg_sample_count"] = 0
            clean["ecg_preview_mv"] = []
    return clean


@router.get(
    "/summary",
    summary="Inspect database connectivity, collections, counts, and index metadata",
)
async def get_database_summary(
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> Dict[str, Any]:
    """Return live storage counts and index metadata across MongoDB or in-memory state."""
    settings = get_settings()
    db = db_manager.database

    if db is not None:
        collections_summary: Dict[str, Dict[str, Any]] = {}
        for col_name in (
            PATIENTS_COLLECTION,
            DEVICES_COLLECTION,
            VITALS_COLLECTION,
            ALERTS_COLLECTION,
        ):
            col = db[col_name]
            sort_key = _COLLECTION_SORT_FIELD[col_name]
            time_key = _COLLECTION_TIME_KEY[col_name]
            latest_doc = await col.find_one({}, sort=[(sort_key, -1)])
            latest_ts: Optional[str] = None
            if latest_doc is not None:
                serialized = serialize_mongo_doc(latest_doc)
                raw_ts = serialized.get(time_key) or serialized.get("registered_at")
                latest_ts = str(raw_ts) if raw_ts else None

            collections_summary[col_name] = {
                "count": await _count_collection_docs(col),
                "latest_timestamp": latest_ts,
                "indexes": await _extract_index_names(col),
            }

        return {
            "database_mode": "mongodb",
            "connected": True,
            "database_name": settings.mongodb_db_name,
            "ttl_days": settings.mongodb_ttl_days,
            "collections": collections_summary,
        }

    reading_service = ReadingService.get_instance()
    patients = PatientService.get_instance().list_memory_patients()
    devices = [serialize_mongo_doc(d) for d in get_memory_devices().values()]
    vitals = reading_service.get_history(limit=settings.telemetry_history_maxlen)
    alerts = await reading_service.fetch_alerts(limit=settings.telemetry_history_maxlen)

    return {
        "database_mode": "in-memory",
        "connected": False,
        "database_name": settings.mongodb_db_name,
        "ttl_days": settings.mongodb_ttl_days,
        "collections": {
            PATIENTS_COLLECTION: {
                "count": len(patients),
                "latest_timestamp": patients[0].get("updated_at") if patients else None,
                "indexes": ["memory"],
            },
            DEVICES_COLLECTION: {
                "count": len(devices),
                "latest_timestamp": max((str(d.get("last_seen") or "") for d in devices), default=None) or None,
                "indexes": ["memory"],
            },
            VITALS_COLLECTION: {
                "count": len(vitals),
                "latest_timestamp": vitals[0].get("timestamp") if vitals else None,
                "indexes": ["memory"],
            },
            ALERTS_COLLECTION: {
                "count": len(alerts),
                "latest_timestamp": alerts[0].get("timestamp") if alerts else None,
                "indexes": ["memory"],
            },
        },
    }


@router.get(
    "/records/{collection}",
    summary="Browse sanitized latest stored records for a database collection",
)
async def get_database_records(
    collection: CollectionName,
    limit: int = Query(default=25, ge=1, le=200),
    device_id: Optional[str] = Query(default=None),
    patient_id: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> Dict[str, Any]:
    """Return newest records from MongoDB or in-memory fallback with partial/relatable filters."""
    db = db_manager.database
    if db is not None:
        query = _build_mongo_audit_query(
            collection=collection,
            device_id=device_id,
            patient_id=patient_id,
            search=search,
        )

        sort_key = _COLLECTION_SORT_FIELD[collection]
        cursor = db[collection].find(query).sort(sort_key, -1).limit(limit)
        raw_docs = await cursor.to_list(length=limit)
        records = [_sanitize_audit_doc(collection, doc) for doc in raw_docs]
        return {
            "collection": collection,
            "database_mode": "mongodb",
            "count": len(records),
            "records": records,
        }

    reading_service = ReadingService.get_instance()
    if collection == PATIENTS_COLLECTION:
        raw_records = PatientService.get_instance().list_memory_patients()
    elif collection == DEVICES_COLLECTION:
        raw_records = [serialize_mongo_doc(d) for d in get_memory_devices().values()]
        raw_records.sort(key=lambda d: str(d.get("last_seen") or ""), reverse=True)
    elif collection == VITALS_COLLECTION:
        raw_records = reading_service.get_history(limit=max(limit, 100))
    else:
        raw_records = await reading_service.fetch_alerts(limit=max(limit, 100))

    raw_records = [
        r
        for r in raw_records
        if _matches_memory_audit(collection, r, device_id, patient_id, search)
    ]

    records = [_sanitize_audit_doc(collection, doc) for doc in raw_records[:limit]]
    return {
        "collection": collection,
        "database_mode": "in-memory",
        "count": len(records),
        "records": records,
    }
