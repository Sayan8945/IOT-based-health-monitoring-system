# SmartHealth IoT Telemetry & Machine Learning Backend

An asynchronous, real-time IoT health monitoring backend built with **Python 3.11**, **FastAPI**, and **Scikit-Learn**. 

This service receives batched physiological sensor telemetry from an ESP32 edge node, runs an in-memory multivariate **Isolation Forest** anomaly detection and vital trend projection pipeline, and serves the clinical data to the React dashboard via REST and WebSockets.

---

## 1. System Architecture & ML Pipeline

```
Patient ──> Sensors (MAX30102, DS18B20, AD8232)
                 │
                 ▼
         ESP32 Microcontroller (100 Hz ADC, 50-sample batches)
                 │  Wi-Fi / JSON
                 ▼
     FastAPI Backend Ingestion Loop
                 │
        ┌────────┴───────────────────────────┐
        ▼                                    ▼
  In-Memory ML Inference             Persistent Storage
  (Isolation Forest + SciPy)           (MongoDB Atlas)
        │                                    │
        └────────┬───────────────────────────┘
                 │  REST / WebSockets
                 ▼
         React Dashboard (vitalmonitor.vercel.app)
```

### Decoupled ML Workflow

* **Offline Training (`ml/train.py`):**
  * Synthesizes physiological baseline telemetry and clinical anomaly episodes (`ml/src/data_generator.py`).
  * Extracts 6-dimensional rolling feature vectors ($\mathbf{x} = [\mu_{\text{HR}}, \sigma_{\text{HR}}, \mu_{\text{SpO}_2}, \mu_{\text{Temp}}, \Delta \text{Temp}, \text{RMS}_{\text{ECG}}]$).
  * Fits a `RobustScaler` and an `IsolationForest(n_estimators=50, contamination=0.03)`.
  * Serializes model binaries and metadata into `ml/saved_models/`.

* **Online In-Memory Inference (`app/services/prediction_service.py`):**
  * Preloads model artifacts into RAM on FastAPI startup via application `lifespan`.
  * Maintains a thread-safe 30-sample rolling buffer for incoming telemetry packets.
  * Computes anomaly scores, OLS vital slopes, and ECG rhythm patterns in **$< 5\text{ ms}$**.

---

## 2. Machine Learning Features & Capabilities

| ML Capability | Algorithm / Technique | Output Parameters |
| :--- | :--- | :--- |
| **Multivariate Anomaly Detection** | Scikit-learn `IsolationForest` + `RobustScaler` | Normalized Anomaly Score `[0.00 - 1.00]`, Threshold (`0.65`), Status (`Normal` / `Borderline` / `Elevated`) |
| **Multi-Vital Trend Projection** | Rolling Ordinary Least Squares (OLS) Linear Regression | Slopes & Directions for Heart Rate ($\text{bpm/min}$), $\text{SpO}_2$ ($\%/\text{min}$), and Body Temperature ($^\circ\text{C/hr}$) |
| **Lead-I ECG Rhythm Analysis** | SciPy `find_peaks` Signal Processing | R-R interval ($\text{ms}$), R-R variance, Rhythm Classification (*Normal Sinus Rhythm*, *Sinus Tachycardia*, *Sinus Bradycardia*) |
| **Feature Extraction** | Rolling window statistical aggregation | $\mu_{\text{HR}}$, $\sigma_{\text{HR}}$, $\mu_{\text{SpO}_2}$, $\mu_{\text{Temp}}$, $\Delta \text{Temp}$, $\text{RMS}_{\text{ECG}}$ ($\mu\text{V}$) |

### Validation & Benchmark Performance

* **ROC-AUC Score:** `0.9743`
* **Anomaly Event Recall:** `0.99` (99% sensitivity to acute hypoxia, arrhythmia, and fever events)
* **Classification Accuracy:** `95%`
* **Inference Latency:** `4.86 ms` average per batch (benchmarked across 1,000 iterations)

---

## 3. Repository Structure

```
server/
├── app/                              # Production FastAPI Server (Railway)
│   ├── api/
│   │   ├── devices.py                # Device registration & online/offline status APIs
│   │   ├── predictions.py            # FastAPI router for ML predictions
│   │   └── readings.py               # Telemetry ingestion, history & WebSocket streams
│   ├── core/
│   │   ├── config.py                 # .env & environment variable loader
│   │   └── security.py               # X-Device-Token & WebSocket token guards
│   ├── database/
│   │   ├── collections.py            # MongoDB collection helpers & TTL/compound indexes
│   │   └── connection.py             # AsyncMongoClient lifecycle with in-memory fallback
│   ├── models/
│   │   ├── base.py                   # BaseDocumentModel ABC
│   │   ├── device.py                 # DeviceDocument dataclass & builder
│   │   ├── health_reading.py         # VitalsDocument & AlertDocument dataclasses
│   │   ├── serial_sample.py          # SerialSample dataclass
│   │   └── settings.py               # Immutable Settings dataclass
│   ├── schemas/
│   │   ├── device.py                 # Pydantic device contracts
│   │   ├── health_reading.py         # Pydantic ingestion & alert contracts
│   │   └── prediction.py             # Pydantic ML request/response contracts
│   ├── services/
│   │   ├── alert_service.py          # Vital threshold & anomaly alert evaluation
│   │   ├── prediction_service.py     # Fast in-memory ML inference singleton
│   │   └── reading_service.py        # Normalization, broadcast & MongoDB persistence
│   ├── websocket/
│   │   └── manager.py                # Async WebSocket ConnectionManager
│   └── main.py                       # Application entrypoint, lifespan & CORS
│
├── bridge/                           # Host-side USB hardware telemetry clients
│   ├── base.py                       # BaseTelemetryBridge ABC
│   └── serial_bridge.py              # ESP32 COM-port -> FastAPI bridge
│
├── ml/
│   ├── saved_models/
│   │   ├── isolation_forest.joblib   # Serialized Isolation Forest model
│   │   ├── scaler.joblib             # Serialized RobustScaler
│   │   └── model_metadata.json       # Calibrated thresholds and bounds
│   ├── src/
│   │   ├── data_generator.py         # Physiological telemetry synthesizer
│   │   └── feature_extraction.py     # Rolling metrics, trends, and ECG peak detector
│   ├── train.py                      # Standalone CLI training script
│   └── evaluate.py                   # Standalone evaluation & latency benchmark
│
├── tools/
│   ├── ecg_analysis/                 # Offline ECG logs, CSV converters & plotters
│   └── workflow/                     # Project progress tracker & spreadsheets
│
├── tests/                            # Isolated pytest unit & integration test suite
├── Dockerfile                        # Railway production container (app/ + ml/)
├── .dockerignore
├── railway.json
├── Procfile
├── .python-version
├── requirements.txt                  # Pinned Python package dependencies
└── README.md                         # Documentation
```

---

## 4. Getting Started

### 4.1 Prerequisites
* Python 3.10+ (Python 3.11 recommended)
* Git

### 4.2 Installation

```bash
# Clone the repository
git clone https://github.com/Sayan8945/IOT-based-health-monitoring-system.git
cd IOT-based-health-monitoring-system/server

# Create and activate virtual environment
python -m venv .venv
# On Windows:
.\.venv\Scripts\activate
# On Linux / macOS:
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

---

## 5. Running the ML Pipeline & Tests

### Train the Anomaly Model
```bash
python ml/train.py
```
*Generates 8,000 synthetic telemetry samples, extracts windowed feature vectors, trains the Isolation Forest, and saves artifacts to `ml/saved_models/`.*

### Run Evaluation & Latency Benchmarks
```bash
python ml/evaluate.py
```
*Evaluates the trained model against 3,000 independent test samples with injected clinical anomalies, displaying ROC-AUC, classification metrics, and 1,000-run latency benchmarks.*

### Run Automated Unit Tests
```bash
pytest -v tests/test_predictions.py
```

---

## 6. Running the API Server

Start the FastAPI application with Uvicorn:

```bash
uvicorn app.main:app --reload --port 8000
```

* **Interactive API Documentation (Swagger UI):** [http://localhost:8000/docs](http://localhost:8000/docs)
* **Alternative API Documentation (ReDoc):** [http://localhost:8000/redoc](http://localhost:8000/redoc)

### Core Endpoints

* **`GET /api/predictions/latest`**  
  Returns the latest ML telemetry evaluation from the rolling buffer, including anomaly score, vital trends, and ECG rhythm pattern.

* **`POST /api/predictions/evaluate`**  
  Evaluates an incoming custom telemetry packet in real time:
  ```json
  {
    "heart_rate": 74.0,
    "spo2": 98.2,
    "temperature": 36.8,
    "ecg_samples": [0.05, 0.12, 0.68, -0.21, 0.08],
    "leads_connected": true
  }
  ```

* **`GET /`** / **`GET /api/health`**  
  Service health check returning database connectivity (`connected` | `in-memory`), ML status, and active WebSocket client count.

---

## 7. Production Deployment (Railway + Vercel)

This backend includes `Dockerfile`, `.dockerignore`, `railway.json`, `Procfile`, and `.python-version` (`3.11`) for one-click deployment on **Railway**, paired with the React dashboard deployed on **Vercel**.

### 7.1 Railway Backend Setup
1. Create a new Railway service connected to the backend GitHub repository (`Sayan8945/IOT-based-health-monitoring-system`).
2. Railway automatically builds using `Dockerfile` (Python 3.11 slim, single async Uvicorn worker so in-memory WebSocket state remains consistent) and checks `GET /api/health`.
3. Configure **Railway Service Variables**:
   - `MONGODB_URI`: MongoDB Atlas connection string (`mongodb+srv://...`) — optional; falls back to in-memory if omitted
   - `MONGODB_DB_NAME`: `smarthealth_iot`
   - `DEVICE_AUTH_TOKEN`: Secret token required in `X-Device-Token` for `POST /api/readings` and `POST /api/devices/*`
   - `WS_AUTH_TOKEN`: Optional WebSocket token matching `VITE_WS_TOKEN` on Vercel
   - `CORS_ORIGINS`: `https://vitalmonitor.vercel.app` (defaults to `vitalmonitor.vercel.app`, `*.vercel.app` previews, and localhost Vite dev servers when unset)

### 7.2 Vercel Dashboard Environment Variables
In your Vercel project (**Settings → Environment Variables**), set:
- `VITE_API_BASE_URL=https://<your-service>.up.railway.app`
- `VITE_ENABLE_DEMO_FALLBACK=false`
- *(Optional)* `VITE_WS_TOKEN=<matching WS_AUTH_TOKEN>`

`buildWebSocketUrl()` automatically upgrades `https://` to `wss://<your-service>.up.railway.app/ws/health`. Trigger a Vercel redeploy after saving variables so Vite bundles the new values.

### 7.3 Streaming ESP32 USB Telemetry to Railway
Set `API_URL=https://<your-service>.up.railway.app/api/readings` (and optionally `DEVICE_AUTH_TOKEN`) in `server/.env`, or pass `--api-url` directly:
```bash
python bridge/serial_bridge.py --port COM5 --baud 115200
```
