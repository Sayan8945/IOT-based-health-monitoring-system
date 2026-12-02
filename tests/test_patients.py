"""Tests for Patient registration, device assignment lifecycle, and longitudinal isolation."""

from __future__ import annotations

from typing import Any, Dict, List
import pytest
from fastapi.testclient import TestClient

from app.api.devices import clear_memory_devices
from app.database.collections import (
    ALERTS_COLLECTION,
    DEVICES_COLLECTION,
    PATIENTS_COLLECTION,
    VITALS_COLLECTION,
)
from app.database.connection import get_db_manager
from app.main import app
from app.services.patient_service import PatientService
from app.services.reading_service import ReadingService


class _FakeAsyncCursor:
    def __init__(self, docs: List[Dict[str, Any]]) -> None:
        self._docs = list(docs)

    def sort(self, key: str, direction: int) -> "_FakeAsyncCursor":
        self._docs.sort(key=lambda d: str(d.get(key, "")), reverse=(direction < 0))
        return self

    def limit(self, count: int) -> "_FakeAsyncCursor":
        self._docs = self._docs[:count]
        return self

    async def to_list(self, length: int = 100) -> List[Dict[str, Any]]:
        return self._docs[:length]


class _FakeAsyncCollection:
    def __init__(self) -> None:
        self.docs: List[Dict[str, Any]] = []
        self.indexes: List[Dict[str, Any]] = []

    async def create_index(self, keys: Any, **kwargs: Any) -> str:
        name = kwargs.get("name", "idx")
        self.indexes.append({"keys": keys, **kwargs})
        return name

    async def count_documents(self, query: Dict[str, Any]) -> int:
        return sum(1 for d in self.docs if self._matches(d, query))

    async def insert_one(self, doc: Dict[str, Any]) -> None:
        stored = dict(doc)
        stored.setdefault("_id", f"oid-{len(self.docs) + 1}")
        self.docs.append(stored)

    async def insert_many(self, docs: List[Dict[str, Any]]) -> None:
        for doc in docs:
            await self.insert_one(doc)

    @staticmethod
    def _matches(doc: Dict[str, Any], query: Dict[str, Any]) -> bool:
        return all(doc.get(k) == v for k, v in query.items())

    async def find_one(self, query: Dict[str, Any], sort: List[tuple] | None = None) -> Dict[str, Any] | None:
        matches = [d for d in self.docs if self._matches(d, query)]
        if not matches:
            return None
        if sort:
            key, direction = sort[0]
            matches.sort(key=lambda d: str(d.get(key, "")), reverse=(direction < 0))
        return dict(matches[0])

    def find(self, query: Dict[str, Any]) -> _FakeAsyncCursor:
        matches = [dict(d) for d in self.docs if self._matches(d, query)]
        return _FakeAsyncCursor(matches)

    async def update_one(self, query: Dict[str, Any], update: Dict[str, Any], upsert: bool = False) -> None:
        set_fields = update.get("$set", {})
        insert_fields = update.get("$setOnInsert", {})
        overlap = set(set_fields.keys()) & set(insert_fields.keys())
        if overlap:
            raise ValueError(f"MongoDB $set/$setOnInsert conflict on keys: {sorted(overlap)}")

        target = next((d for d in self.docs if self._matches(d, query)), None)
        if target is None:
            if not upsert:
                return
            target = {"_id": f"oid-{len(self.docs) + 1}", **query}
            for k, v in insert_fields.items():
                target.setdefault(k, v)
            self.docs.append(target)
        for k, v in set_fields.items():
            target[k] = v


class _FakeAsyncDatabase:
    def __init__(self) -> None:
        self._collections: Dict[str, _FakeAsyncCollection] = {
            PATIENTS_COLLECTION: _FakeAsyncCollection(),
            DEVICES_COLLECTION: _FakeAsyncCollection(),
            VITALS_COLLECTION: _FakeAsyncCollection(),
            ALERTS_COLLECTION: _FakeAsyncCollection(),
        }

    def __getitem__(self, name: str) -> _FakeAsyncCollection:
        if name not in self._collections:
            self._collections[name] = _FakeAsyncCollection()
        return self._collections[name]


@pytest.fixture(autouse=True)
def reset_all_state():
    clear_memory_devices()
    PatientService.get_instance().clear_state()
    ReadingService.get_instance().clear_history()
    get_db_manager().attach_database(None)
    yield
    clear_memory_devices()
    PatientService.get_instance().clear_state()
    ReadingService.get_instance().clear_history()
    get_db_manager().attach_database(None)


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_patient_registration_reassignment_and_discharge_in_memory(client):
    """Patient lifecycle maintains single-active-patient-per-device invariant."""
    res_a = client.post(
        "/api/patients",
        json={
            "patient_id": "PT-1001",
            "name": "Aarav Sen",
            "age": 54,
            "ward": "Cardiology",
            "bed": "C-04",
            "device_id": "ESP32_001",
        },
    )
    assert res_a.status_code == 201
    pat_a = res_a.json()
    assert pat_a["patient_id"] == "PT-1001"
    assert pat_a["device_id"] == "ESP32_001"
    assert pat_a["active_session_id"].startswith("SES-")

    dup = client.post(
        "/api/patients",
        json={"patient_id": "PT-1001", "name": "Dup", "age": 30, "ward": "ICU", "bed": "1"},
    )
    assert dup.status_code == 409

    # Register second patient with auto-generated ID and take over ESP32_001
    res_b = client.post(
        "/api/patients",
        json={"name": "Meera Das", "age": 42, "ward": "General", "bed": "G-12", "device_id": "ESP32_001"},
    )
    assert res_b.status_code == 201
    pat_b = res_b.json()
    assert pat_b["patient_id"].startswith("PT-")
    assert pat_b["device_id"] == "ESP32_001"

    # Patient A must be unbound automatically
    refreshed_a = client.get("/api/patients/PT-1001").json()
    assert refreshed_a["device_id"] is None
    assert refreshed_a["active_session_id"] is None

    # Device listing reflects Patient B
    dev = client.get("/api/devices/ESP32_001").json()
    assert dev["patient_id"] == pat_b["patient_id"]
    assert dev["patient_name"] == "Meera Das"
    assert dev["location"] == "General · Bed G-12"

    # Discharge Patient B frees ESP32_001
    discharged_b = client.post(f"/api/patients/{pat_b['patient_id']}/discharge").json()
    assert discharged_b["status"] == "discharged"
    assert discharged_b["device_id"] is None
    assert client.get("/api/devices/ESP32_001").json()["patient_id"] is None

    # Assigning to discharged patient fails cleanly
    bad_assign = client.post(
        f"/api/patients/{pat_b['patient_id']}/assign",
        json={"device_id": "ESP32_001"},
    )
    assert bad_assign.status_code == 409


    # Register patient omitting Ward and Bed -> defaults to Ward 1 + sequential B-01 / B-02
    res_auto_1 = client.post(
        "/api/patients",
        json={"name": "Auto One", "age": 33},
    )
    assert res_auto_1.status_code == 201
    assert res_auto_1.json()["ward"] == "Ward 1"
    assert res_auto_1.json()["bed"] == "B-01"

    res_auto_2 = client.post(
        "/api/patients",
        json={"name": "Auto Two", "age": 29},
    )
    assert res_auto_2.status_code == 201
    assert res_auto_2.json()["ward"] == "Ward 1"
    assert res_auto_2.json()["bed"] == "B-02"


def test_longitudinal_patient_isolation_with_mongodb_and_websocket(client):
    """Vitals and alerts stamp patient_id/session_id and isolate cleanly across reassignments."""
    fake_db = _FakeAsyncDatabase()
    get_db_manager().attach_database(fake_db)

    client.post(
        "/api/patients",
        json={"patient_id": "PT-A", "name": "Patient Alpha", "age": 61, "ward": "ICU", "bed": "1", "device_id": "ESP32_001"},
    )
    client.post(
        "/api/patients",
        json={"patient_id": "PT-B", "name": "Patient Beta", "age": 38, "ward": "Ward 2", "bed": "4"},
    )

    with client.websocket_connect("/ws/health") as websocket:
        ingest_a = client.post(
            "/api/readings",
            json={
                "device_id": "ESP32_001",
                "heart_rate": 132.0,
                "spo2": 89.0,
                "temperature": 38.1,
                "ecg_samples": [0.0, 0.5, -0.2] * 10,
            },
        )
        assert ingest_a.status_code == 200
        body_a = ingest_a.json()
        assert body_a["patient_id"] == "PT-A"
        assert body_a["session_id"].startswith("SES-")

        ws_a = websocket.receive_json()
        assert ws_a["patient_id"] == "PT-A"
        assert ws_a["patient_name"] == "Patient Alpha"

        # Non-destructive ESP32 boot re-registration must NOT erase patient_id
        rereg = client.post(
            "/api/devices/register",
            json={"device_id": "ESP32_001", "firmware_version": "1.2.0"},
        )
        assert rereg.status_code == 200
        assert rereg.json()["patient_id"] == "PT-A"
        assert rereg.json()["firmware_version"] == "1.2.0"

        # Reassign ESP32_001 to Patient Beta
        client.post("/api/patients/PT-B/assign", json={"device_id": "ESP32_001"})

        ingest_b = client.post(
            "/api/readings",
            json={
                "device_id": "ESP32_001",
                "heart_rate": 72.0,
                "spo2": 99.0,
                "temperature": 36.7,
                "ecg_samples": [0.0, 0.4, -0.1] * 10,
            },
        )
        assert ingest_b.status_code == 200
        assert ingest_b.json()["patient_id"] == "PT-B"
        assert ingest_b.json()["session_id"] != body_a["session_id"]

        ws_b = websocket.receive_json()
        assert ws_b["patient_id"] == "PT-B"

    hist_a = client.get("/api/readings/history?patient_id=PT-A").json()
    assert hist_a["count"] == 1
    assert hist_a["readings"][0]["heart_rate"] == 132.0

    hist_b = client.get("/api/readings/history?patient_id=PT-B").json()
    assert hist_b["count"] == 1
    assert hist_b["readings"][0]["heart_rate"] == 72.0

    alerts_a = client.get("/api/alerts?patient_id=PT-A").json()
    alerts_b = client.get("/api/alerts?patient_id=PT-B").json()
    assert alerts_a["count"] >= 3
    assert alerts_b["count"] == 0 or all(a.get("patient_id") == "PT-B" for a in alerts_b["alerts"])


def test_admin_token_guards_patient_write_endpoints(client, monkeypatch):
    """When ADMIN_API_TOKEN is configured, X-Admin-Token header is required on patient writes."""
    monkeypatch.setenv("ADMIN_API_TOKEN", "ops-secret")
    payload = {"patient_id": "PT-SEC", "name": "Secure Test", "age": 45, "ward": "OPD", "bed": "2"}

    assert client.post("/api/patients", json=payload).status_code == 401
    assert client.post("/api/patients", json=payload, headers={"X-Admin-Token": "wrong"}).status_code == 401
    assert client.post("/api/patients", json=payload, headers={"X-Admin-Token": "ops-secret"}).status_code == 201
