# SmartHealth IoT Health Monitoring — Workflow & Task Tracker

**Last Updated:** 2026-12-01  
**Project Folder:** `IOT-based-health-monitoring-system/`

This folder tracks what has already been completed and what still needs to be built across the hardware, machine learning, and FastAPI backend.

---

## Files in This Folder

- [`update_tracker.py`](update_tracker.py) — Python script that automatically scans the codebase and updates the CSV, Excel, and TXT tracker files. Run with:
  ```bash
  python tools/workflow/update_tracker.py
  ```
- [`things_to_be_done.xlsx`](things_to_be_done.xlsx) — Styled Excel tracker with `Checklist` and `Overview` sheets (powered by `openpyxl`).
- [`things_to_be_done.csv`](things_to_be_done.csv) — CSV export of the `Checklist` table.
- [`things_to_be_done.txt`](things_to_be_done.txt) — Plain-text checklist version.
- [`README.md`](README.md) — This workflow overview document.

---

## 1. Already Completed (18 Items)

### Hardware & Real Data
1. **ECG hardware setup** — Built and tested the ECG sensor circuit (`ESP32` + `AD8232`).
2. **Collect 4 people's ECG samples** — Collected real ECG sample recordings and plots in `tools/ecg_analysis/` (`txt_data/`, `csv_data/`, `plots/`).

### Setup, Security & Database
3. **Environment config & database packages** — Populated `.env.example`, implemented `app/core/config.py` + `app/models/settings.py`, and added `pymongo[srv]` + `certifi` to `requirements.txt`.
4. **API security with device keys** — Implemented token checks (`verify_device_token`, `verify_ws_token`) in `app/core/security.py`.
5. **MongoDB connection & collections** — Implemented `app/database/connection.py` (with `certifi` TLS), `app/database/collections.py`, and `app/database/__init__.py`.
6. **Data models & API schemas** — Consolidated `@dataclass` models + `BaseDocumentModel` ABC in `app/models/` and Pydantic schemas in `app/schemas/`.

### Backend APIs, ML, WebSockets, Bridge & Deployment
7. **Anomaly detection model & prediction API** — Built `ml/` (`train.py`, `evaluate.py`, `src/*`, `saved_models/*`) and `/api/predictions` endpoints (`app/api/predictions.py`, `app/services/prediction_service.py`, `app/schemas/prediction.py`).
8. **Device registration & status APIs** — Implemented `app/api/devices.py`.
9. **Readings ingestion & history APIs** — Implemented `app/api/readings.py` and `app/services/reading_service.py`.
10. **Health Alert system** — Implemented `app/services/alert_service.py`.
11. **Live WebSocket updates** — Implemented `app/websocket/manager.py` and mounted WebSocket streaming (`/ws/health`, `/ws/live`) in `app/api/readings.py`.
12. **Main server wiring** — Wired MongoDB lifecycle, `devices` / `readings` / `predictions` routers, WebSockets, and config-based CORS into `app/main.py`.
13. **ESP32 USB serial-to-FastAPI bridge** — Implemented `bridge/serial_bridge.py` + `BaseTelemetryBridge` ABC in `bridge/base.py`.
14. **Railway production container & CORS/TLS** — Added `Dockerfile`, `.dockerignore`, `railway.json`, `Procfile`, `.python-version`, and production config tests.
15. **Dataclass, ABC & test isolation consolidation** — Centralized all `@dataclass` definitions in `app/models/` and added `tests/conftest.py` isolation.
16. **Automated test suite** — Implemented `tests/test_predictions.py`, `tests/test_devices.py`, `tests/test_readings.py`, `tests/test_models.py`, `tests/test_production_config.py`, and `tests/test_serial_bridge.py`.
17. **Server README documentation** — Updated `README.md` with `.env`, Railway/Vercel deployment, API endpoints, and directory layout.

*(18 items auto-verified as Done in `things_to_be_done.txt` — item numbers correspond to `#1–4, #8–14, #16–22` in the tracker.)*

---

## 2. Still To Be Done (4 Items)

### Hardware & Real Data
- **#5. Connect remaining vital sensors** — Wire and test Heart Rate/`SpO2` (`MAX30102`) and Body Temperature (`DS18B20`) sensors with the ESP32.
- **#6. Send live ESP32 data over Wi-Fi** — Program the ESP32 to send JSON sensor batches directly to `POST /api/readings`.
- **#7. Test ML model with 4 people's ECG samples** — Run the real ECG recordings in `tools/ecg_analysis/csv_data/` through `ml/src/feature_extraction.py` and `ml/evaluate.py`.

### Backend Refinement
- **#15. Support multiple devices at once** — Update `app/services/prediction_service.py` so each ESP32 `device_id` maintains its own 30-sample rolling buffer instead of sharing one global `deque`.
