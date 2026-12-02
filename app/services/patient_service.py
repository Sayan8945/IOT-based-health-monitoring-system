"""Patient registration, ESP32 device assignment, and longitudinal context resolution."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status

from app.database.collections import get_devices_collection, get_patients_collection
from app.database.connection import DatabaseManager, get_db_manager
from app.models.device import build_device_document
from app.models.health_reading import serialize_mongo_doc
from app.models.patient import (
    build_patient_document,
    generate_patient_id,
    generate_session_id,
)
from app.schemas.patient import PatientRegisterIn, PatientUpdateIn

logger = logging.getLogger(__name__)


class PatientService:
    """Manages lightweight clinical patient records and active device bindings."""

    _instance: Optional["PatientService"] = None

    def __init__(self, db_manager: Optional[DatabaseManager] = None) -> None:
        self._db_manager = db_manager or get_db_manager()
        self._memory_patients: Dict[str, Dict[str, Any]] = {}
        self._device_context_cache: Dict[str, Tuple[Optional[str], Optional[str], Optional[str]]] = {}
        self._cached_db_identity: Optional[int] = None

    @classmethod
    def get_instance(cls) -> "PatientService":
        """Return the singleton PatientService instance."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def clear_state(self) -> None:
        """Clear in-memory patient records and cached device-to-patient mappings."""
        self._memory_patients.clear()
        self._device_context_cache.clear()
        self._cached_db_identity = None

    def _sync_db_cache_epoch(self, db: Any) -> None:
        db_ident = id(db) if db is not None else None
        if db_ident != self._cached_db_identity:
            self._device_context_cache.clear()
            self._cached_db_identity = db_ident

    def list_memory_patients(self) -> List[Dict[str, Any]]:
        """Return serialized copies of in-memory patient records newest-updated first."""
        docs = [serialize_mongo_doc(doc) for doc in self._memory_patients.values()]
        docs.sort(key=lambda d: str(d.get("updated_at") or d.get("registered_at") or ""), reverse=True)
        return docs

    @staticmethod
    def _format_location(ward: str, bed: str) -> str:
        return f"{ward} · Bed {bed}"

    async def _sync_device_record(
        self,
        db: Any,
        device_id: str,
        patient_id: Optional[str],
        patient_name: Optional[str],
        location: Optional[str],
        active_session_id: Optional[str],
        now: datetime,
    ) -> None:
        """Update device assignment fields in MongoDB and in-memory device registry."""
        from app.api.devices import upsert_memory_device_assignment

        now_iso = now.isoformat()
        if db is not None:
            col = get_devices_collection(db)
            set_fields: Dict[str, Any] = {
                "patient_id": patient_id,
                "patient_name": patient_name,
                "active_session_id": active_session_id,
                "updated_at": now,
            }
            if location is not None:
                set_fields["location"] = location

            default_device_doc = build_device_document(
                device_id=device_id,
                patient_id=patient_id,
                patient_name=patient_name,
                active_session_id=active_session_id,
                location=location,
                status="registered",
                now=now,
            )
            set_on_insert = {
                k: v for k, v in default_device_doc.items() if k not in set_fields
            }

            await col.update_one(
                {"device_id": device_id},
                {
                    "$set": set_fields,
                    "$setOnInsert": set_on_insert,
                },
                upsert=True,
            )

        upsert_memory_device_assignment(
            device_id=device_id,
            patient_id=patient_id,
            patient_name=patient_name,
            location=location,
            active_session_id=active_session_id,
            now_iso=now_iso,
            now=now,
        )

        if patient_id is not None:
            self._device_context_cache[device_id] = (patient_id, patient_name, active_session_id)
        else:
            self._device_context_cache[device_id] = (None, None, None)

    async def _unbind_device_from_other_patients(
        self,
        db: Any,
        device_id: str,
        keep_patient_id: Optional[str],
        now: datetime,
    ) -> None:
        """Ensure at most one active patient owns a given ESP32 hardware device."""
        if db is not None:
            col = get_patients_collection(db)
            cursor = col.find({"device_id": device_id, "status": "active"})
            existing = await cursor.to_list(length=50)
            for doc in existing:
                other_id = doc.get("patient_id")
                if other_id and other_id != keep_patient_id:
                    await col.update_one(
                        {"patient_id": other_id},
                        {
                            "$set": {
                                "device_id": None,
                                "active_session_id": None,
                                "updated_at": now,
                            }
                        },
                    )

        for other_id, doc in self._memory_patients.items():
            if other_id != keep_patient_id and doc.get("device_id") == device_id and doc.get("status") == "active":
                doc["device_id"] = None
                doc["active_session_id"] = None
                doc["updated_at"] = now

    async def _generate_next_bed(self, db: Any, ward: str) -> str:
        """Pick the lowest unused B-XX bed number within the target ward."""
        if db is not None:
            cursor = get_patients_collection(db).find({"status": "active"})
            docs = await cursor.to_list(length=500)
        else:
            docs = [d for d in self._memory_patients.values() if d.get("status") == "active"]

        used_beds = {
            str(d.get("bed") or "").strip().upper()
            for d in docs
            if str(d.get("ward") or "").strip().lower() == ward.strip().lower()
        }
        for idx in range(1, 1000):
            candidate = f"B-{idx:02d}"
            if candidate not in used_beds:
                return candidate
        return f"B-{len(used_beds) + 1:02d}"

    async def register_patient(self, payload: PatientRegisterIn) -> Dict[str, Any]:
        """Create a new patient record and optionally bind an ESP32 hardware node."""
        db = self._db_manager.database
        self._sync_db_cache_epoch(db)
        now = datetime.now(timezone.utc)

        patient_id = payload.patient_id or generate_patient_id()
        existing = await self._find_patient_raw(patient_id, db=db)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Patient '{patient_id}' already exists",
            )

        ward = payload.ward or "Ward 1"
        bed = payload.bed or await self._generate_next_bed(db=db, ward=ward)
        session_id = generate_session_id(now=now) if payload.device_id else None
        doc = build_patient_document(
            patient_id=patient_id,
            name=payload.name,
            age=payload.age,
            ward=ward,
            bed=bed,
            device_id=payload.device_id,
            active_session_id=session_id,
            status="active",
            now=now,
        )

        if payload.device_id:
            await self._unbind_device_from_other_patients(
                db=db,
                device_id=payload.device_id,
                keep_patient_id=patient_id,
                now=now,
            )

        if db is not None:
            await get_patients_collection(db).insert_one(dict(doc))
        self._memory_patients[patient_id] = dict(doc)

        if payload.device_id:
            await self._sync_device_record(
                db=db,
                device_id=payload.device_id,
                patient_id=patient_id,
                patient_name=payload.name,
                location=self._format_location(ward, bed),
                active_session_id=session_id,
                now=now,
            )

        stored = await self._find_patient_raw(patient_id, db=db) or doc
        return serialize_mongo_doc(stored)

    async def list_patients(
        self,
        status_filter: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """List registered patients sorted with active patients and most recent updates first."""
        db = self._db_manager.database
        self._sync_db_cache_epoch(db)

        if db is not None:
            query: Dict[str, Any] = {}
            if status_filter and status_filter != "all":
                query["status"] = status_filter
            cursor = get_patients_collection(db).find(query).sort("updated_at", -1)
            raw_docs = await cursor.to_list(length=500)
            docs = [serialize_mongo_doc(d) for d in raw_docs]
        else:
            docs = self.list_memory_patients()
            if status_filter and status_filter != "all":
                docs = [d for d in docs if d.get("status") == status_filter]

        if search and search.strip():
            tokens = search.strip().lower().split()
            filtered: List[Dict[str, Any]] = []
            for d in docs:
                haystack = " ".join(
                    str(d.get(k) or "")
                    for k in (
                        "patient_id",
                        "name",
                        "ward",
                        "bed",
                        "device_id",
                        "active_session_id",
                        "status",
                    )
                ).lower()
                if all(tok in haystack for tok in tokens):
                    filtered.append(d)
            docs = filtered

        docs.sort(
            key=lambda d: (
                0 if d.get("status") == "active" else 1,
                -(datetime.fromisoformat(d["updated_at"]).timestamp() if d.get("updated_at") else 0.0),
            )
        )
        return docs

    async def _find_patient_raw(self, patient_id: str, db: Any = None) -> Optional[Dict[str, Any]]:
        target_db = db if db is not None else self._db_manager.database
        if target_db is not None:
            return await get_patients_collection(target_db).find_one({"patient_id": patient_id})
        return self._memory_patients.get(patient_id)

    async def get_patient(self, patient_id: str) -> Dict[str, Any]:
        """Fetch a single patient by patient_id or raise 404."""
        db = self._db_manager.database
        self._sync_db_cache_epoch(db)
        doc = await self._find_patient_raw(patient_id, db=db)
        if doc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Patient '{patient_id}' not found",
            )
        return serialize_mongo_doc(doc)

    async def update_patient(self, patient_id: str, payload: PatientUpdateIn) -> Dict[str, Any]:
        """Update demographic/ward/bed fields and optional device assignment cleanly."""
        db = self._db_manager.database
        self._sync_db_cache_epoch(db)
        existing = await self._find_patient_raw(patient_id, db=db)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Patient '{patient_id}' not found",
            )

        now = datetime.now(timezone.utc)
        updates: Dict[str, Any] = {"updated_at": now}
        if payload.name is not None:
            updates["name"] = payload.name
        if payload.age is not None:
            updates["age"] = payload.age
        if payload.ward is not None:
            updates["ward"] = payload.ward
        if payload.bed is not None:
            updates["bed"] = payload.bed

        next_name = updates.get("name", existing.get("name"))
        next_ward = updates.get("ward", existing.get("ward"))
        next_bed = updates.get("bed", existing.get("bed"))
        current_device = existing.get("device_id")

        if "device_id" in payload.model_fields_set and payload.device_id != current_device:
            if existing.get("status") == "discharged" and payload.device_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot assign a hardware node to a discharged patient",
                )
            return await self._apply_updates_and_assignment(
                db=db,
                existing=existing,
                updates=updates,
                new_device_id=payload.device_id,
                now=now,
            )

        if db is not None:
            await get_patients_collection(db).update_one({"patient_id": patient_id}, {"$set": updates})
        if patient_id in self._memory_patients:
            self._memory_patients[patient_id].update(updates)

        if current_device and existing.get("status") == "active":
            await self._sync_device_record(
                db=db,
                device_id=current_device,
                patient_id=patient_id,
                patient_name=next_name,
                location=self._format_location(next_ward, next_bed),
                active_session_id=existing.get("active_session_id"),
                now=now,
            )

        stored = await self._find_patient_raw(patient_id, db=db) or existing
        return serialize_mongo_doc(stored)

    async def _apply_updates_and_assignment(
        self,
        db: Any,
        existing: Dict[str, Any],
        updates: Dict[str, Any],
        new_device_id: Optional[str],
        now: datetime,
    ) -> Dict[str, Any]:
        patient_id = existing["patient_id"]
        old_device_id = existing.get("device_id")
        next_name = updates.get("name", existing.get("name"))
        next_ward = updates.get("ward", existing.get("ward"))
        next_bed = updates.get("bed", existing.get("bed"))

        if old_device_id and old_device_id != new_device_id:
            await self._sync_device_record(
                db=db,
                device_id=old_device_id,
                patient_id=None,
                patient_name=None,
                location=None,
                active_session_id=None,
                now=now,
            )

        if new_device_id:
            await self._unbind_device_from_other_patients(
                db=db,
                device_id=new_device_id,
                keep_patient_id=patient_id,
                now=now,
            )
            new_session_id = (
                existing.get("active_session_id")
                if new_device_id == old_device_id and existing.get("active_session_id")
                else generate_session_id(now=now)
            )
            updates["device_id"] = new_device_id
            updates["active_session_id"] = new_session_id
        else:
            new_session_id = None
            updates["device_id"] = None
            updates["active_session_id"] = None

        if db is not None:
            await get_patients_collection(db).update_one({"patient_id": patient_id}, {"$set": updates})
        if patient_id in self._memory_patients:
            self._memory_patients[patient_id].update(updates)

        if new_device_id:
            await self._sync_device_record(
                db=db,
                device_id=new_device_id,
                patient_id=patient_id,
                patient_name=next_name,
                location=self._format_location(next_ward, next_bed),
                active_session_id=new_session_id,
                now=now,
            )

        stored = await self._find_patient_raw(patient_id, db=db) or {**existing, **updates}
        return serialize_mongo_doc(stored)

    async def assign_device(self, patient_id: str, device_id: Optional[str]) -> Dict[str, Any]:
        """Bind, re-assign, or unbind an ESP32 hardware node for an active patient."""
        db = self._db_manager.database
        self._sync_db_cache_epoch(db)
        existing = await self._find_patient_raw(patient_id, db=db)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Patient '{patient_id}' not found",
            )
        if existing.get("status") == "discharged" and device_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot assign a hardware node to a discharged patient",
            )

        now = datetime.now(timezone.utc)
        return await self._apply_updates_and_assignment(
            db=db,
            existing=existing,
            updates={"updated_at": now},
            new_device_id=device_id,
            now=now,
        )

    async def discharge_patient(self, patient_id: str) -> Dict[str, Any]:
        """Mark a patient discharged and release any assigned ESP32 device."""
        db = self._db_manager.database
        self._sync_db_cache_epoch(db)
        existing = await self._find_patient_raw(patient_id, db=db)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Patient '{patient_id}' not found",
            )

        now = datetime.now(timezone.utc)
        old_device_id = existing.get("device_id")
        if old_device_id:
            await self._sync_device_record(
                db=db,
                device_id=old_device_id,
                patient_id=None,
                patient_name=None,
                location=None,
                active_session_id=None,
                now=now,
            )

        updates: Dict[str, Any] = {
            "status": "discharged",
            "discharged_at": existing.get("discharged_at") or now.isoformat(),
            "device_id": None,
            "active_session_id": None,
            "updated_at": now,
        }
        if db is not None:
            await get_patients_collection(db).update_one({"patient_id": patient_id}, {"$set": updates})
        if patient_id in self._memory_patients:
            self._memory_patients[patient_id].update(updates)

        stored = await self._find_patient_raw(patient_id, db=db) or {**existing, **updates}
        return serialize_mongo_doc(stored)

    async def has_active_patient_for_device(self, device_id: str) -> bool:
        """Check whether an active patient is currently bound to device_id."""
        pid, _, _ = await self.resolve_device_context(device_id)
        return pid is not None

    async def resolve_device_context(
        self, device_id: str
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """Resolve (patient_id, patient_name, session_id) for incoming telemetry."""
        db = self._db_manager.database
        self._sync_db_cache_epoch(db)

        if device_id in self._device_context_cache:
            return self._device_context_cache[device_id]

        if db is not None:
            patient_doc = await get_patients_collection(db).find_one(
                {"device_id": device_id, "status": "active"}
            )
            if patient_doc is not None:
                ctx = (
                    patient_doc.get("patient_id"),
                    patient_doc.get("name"),
                    patient_doc.get("active_session_id"),
                )
                self._device_context_cache[device_id] = ctx
                return ctx

            device_doc = await get_devices_collection(db).find_one({"device_id": device_id})
            if device_doc is not None and device_doc.get("patient_id"):
                ctx = (
                    device_doc.get("patient_id"),
                    device_doc.get("patient_name"),
                    device_doc.get("active_session_id"),
                )
                self._device_context_cache[device_id] = ctx
                return ctx

            self._device_context_cache[device_id] = (None, None, None)
            return (None, None, None)

        for doc in self._memory_patients.values():
            if doc.get("device_id") == device_id and doc.get("status") == "active":
                ctx = (
                    doc.get("patient_id"),
                    doc.get("name"),
                    doc.get("active_session_id"),
                )
                self._device_context_cache[device_id] = ctx
                return ctx

        return (None, None, None)
