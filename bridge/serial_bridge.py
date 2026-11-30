"""USB Serial-to-HTTP Telemetry Bridge for ESP32 (COM port -> FastAPI /api/readings).

Reads live sensor lines from an ESP32 connected over USB (e.g. CH9102 / CP2102 on COM5),
batches Lead-I ECG samples, detects per-sensor connect/disconnect states in real time,
estimates heart rate from ECG R-peaks when no dedicated PPG heart rate is supplied,
and forwards JSON batches + hardware offline status updates to FastAPI.

Supported serial line formats:
  1. Raw integer/float ADC counts per line (e.g. ``2259`` or ``0``), plus ``!`` for leads-off.
  2. CSV values per line: ``ecg,heart_rate,spo2,temperature``.
  3. JSON object per line: ``{"ecg": 2259, "heart_rate": 74, "spo2": 98.5, "temperature": 36.8}``.

Usage:
    python bridge/serial_bridge.py --port COM5 --baud 115200
    python -m bridge.serial_bridge --port COM5 --baud 115200
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence

import httpx
import numpy as np
from scipy import signal

_SERVER_ROOT = str(Path(__file__).resolve().parent.parent)
if _SERVER_ROOT not in sys.path:
    sys.path.insert(0, _SERVER_ROOT)

from app.core.config import get_settings
from app.models.serial_sample import SerialSample
from bridge.base import BaseTelemetryBridge

DEFAULT_API_URL = "http://127.0.0.1:8000/api/readings"

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover - guarded for import-safe unit testing
    serial = None
    list_ports = None

SERIAL_SILENCE_TIMEOUT_SEC = 2.5


def _coerce_float(value: Any) -> Optional[float]:
    try:
        num = float(value)
        return num if np.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _is_valid_temp(temp: Optional[float]) -> bool:
    return temp is not None and 30.0 <= temp <= 45.0


def _is_valid_spo2(spo2: Optional[float]) -> bool:
    return spo2 is not None and 50.0 <= spo2 <= 100.0


def _is_valid_hr(hr: Optional[float]) -> bool:
    return hr is not None and 20.0 <= hr <= 250.0


def parse_serial_line(raw_line: str) -> Optional[SerialSample]:
    """Parse one serial line (raw ADC number, '!', CSV, or JSON) into a SerialSample."""
    text = raw_line.strip()
    if not text:
        return None

    upper = text.upper()
    if upper in {"!", "LO", "LEADS_OFF", "LEAD_OFF"}:
        return SerialSample(ecg_values=[0.0], leads_off_marker=True)

    # JSON line format
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(obj, dict):
            return None

        ecg_values: List[float] = []
        raw_ecg = obj.get("ecg_samples", obj.get("ecg"))
        if isinstance(raw_ecg, list):
            for item in raw_ecg:
                num = _coerce_float(item)
                if num is not None:
                    ecg_values.append(num)
        else:
            num = _coerce_float(raw_ecg)
            if num is not None:
                ecg_values.append(num)

        explicit_leads: Optional[bool] = None
        if isinstance(obj.get("leads_connected"), bool):
            explicit_leads = obj["leads_connected"]
        elif isinstance(obj.get("leads_off"), bool):
            explicit_leads = not obj["leads_off"]

        hr_raw = _coerce_float(obj.get("heart_rate", obj.get("hr")))
        spo2_raw = _coerce_float(obj.get("spo2"))
        temp_raw = _coerce_float(obj.get("temperature", obj.get("temp")))
        sensors = obj.get("sensors") if isinstance(obj.get("sensors"), dict) else {}

        pulse_flag: Optional[bool] = None
        if "pulse_oximeter" in sensors:
            pulse_flag = bool(sensors["pulse_oximeter"])
        elif "spo2" in obj:
            pulse_flag = _is_valid_spo2(spo2_raw)

        temp_flag: Optional[bool] = None
        if "temp_probe" in sensors:
            temp_flag = bool(sensors["temp_probe"])
        elif "temperature" in obj or "temp" in obj:
            temp_flag = _is_valid_temp(temp_raw)

        ecg_flag: Optional[bool] = (
            bool(sensors["ecg"]) if "ecg" in sensors else None
        )

        return SerialSample(
            ecg_values=ecg_values,
            explicit_leads_connected=explicit_leads,
            explicit_ecg_connected=ecg_flag,
            heart_rate=hr_raw if _is_valid_hr(hr_raw) else None,
            spo2=spo2_raw if _is_valid_spo2(spo2_raw) else None,
            temperature=temp_raw if _is_valid_temp(temp_raw) else None,
            pulse_ox_connected=pulse_flag,
            temp_probe_connected=temp_flag,
            device_id=str(obj["device_id"]) if obj.get("device_id") else None,
        )

    # CSV line format: ecg,hr,spo2,temp
    if "," in text:
        parts = [p.strip() for p in text.split(",")]
        nums = [_coerce_float(p) for p in parts]
        if nums and nums[0] is not None:
            hr_raw = nums[1] if len(nums) > 1 else None
            spo2_raw = nums[2] if len(nums) > 2 else None
            temp_raw = nums[3] if len(nums) > 3 else None
            return SerialSample(
                ecg_values=[nums[0]],
                heart_rate=hr_raw if _is_valid_hr(hr_raw) else None,
                spo2=spo2_raw if _is_valid_spo2(spo2_raw) else None,
                temperature=temp_raw if _is_valid_temp(temp_raw) else None,
                pulse_ox_connected=(
                    _is_valid_spo2(spo2_raw) if len(nums) > 2 else None
                ),
                temp_probe_connected=(
                    _is_valid_temp(temp_raw) if len(nums) > 3 else None
                ),
            )
        return None

    # Single raw ADC integer/float line (current ESP32 AD8232 sketch)
    val = _coerce_float(text)
    if val is None:
        return None
    return SerialSample(ecg_values=[val])


def detect_leads_connected(
    ecg_batch: Sequence[float],
    saw_leads_off_marker: bool = False,
    explicit_leads_connected: Optional[bool] = None,
) -> bool:
    """Infer AD8232 electrode/module connection status from batch markers and ADC range."""
    if explicit_leads_connected is not None:
        return explicit_leads_connected
    if saw_leads_off_marker or not ecg_batch:
        return False
    if all(v <= 0.0 for v in ecg_batch):
        return False

    span = max(ecg_batch) - min(ecg_batch)
    max_val = max(ecg_batch)
    min_val = min(ecg_batch)
    # Saturated 12-bit rail flatline (<=5 or >=4090 with negligible variation)
    if span <= 2.0 and (max_val <= 5.0 or min_val >= 4090.0):
        return False
    return True


def estimate_heart_rate_from_ecg(
    ecg_window: Sequence[float],
    fs: float = 100.0,
    adc_max: int = 4095,
    mv_range: float = 3.3,
) -> Optional[float]:
    """Estimate heart rate (BPM) from a rolling ECG window using SciPy R-peak detection."""
    if len(ecg_window) < int(fs * 2.0):
        return None

    arr = np.asarray(ecg_window, dtype=np.float64)
    centered = arr - np.mean(arr)
    if np.max(np.abs(arr)) > 5.0:
        centered = centered / max(1.0, adc_max / mv_range)

    std_mv = float(np.std(centered))
    if std_mv < 0.02:
        return None

    min_distance = max(1, int(round(0.35 * fs)))  # up to ~171 BPM
    prominence = max(0.08, 1.4 * std_mv)
    peaks, _ = signal.find_peaks(centered, distance=min_distance, prominence=prominence)
    if len(peaks) < 2:
        return None

    rr_sec = np.diff(peaks) / float(fs)
    valid_rr = rr_sec[(rr_sec >= 0.3) & (rr_sec <= 1.8)]
    if len(valid_rr) == 0:
        return None

    median_rr = float(np.median(valid_rr))
    bpm = 60.0 / median_rr
    if 35.0 <= bpm <= 200.0:
        return round(bpm, 1)
    return None


def resolve_serial_port(requested_port: str) -> str:
    """Return requested COM port or auto-detect a likely ESP32 USB-UART port."""
    if requested_port.lower() != "auto":
        return requested_port
    if list_ports is None:
        raise RuntimeError("pyserial is required for serial port auto-detection.")

    ports = list(list_ports.comports())
    for port in ports:
        desc = f"{port.description} {port.manufacturer}".lower()
        if any(k in desc for k in ("ch910", "ch340", "cp210", "ftdi", "usb", "uart")):
            return port.device
    if ports:
        return port.device
    raise RuntimeError("No serial COM ports detected.")


def get_default_api_url() -> str:
    """Return configured API_URL from environment/.env, falling back to local FastAPI."""
    return get_settings().api_url or DEFAULT_API_URL


def normalize_readings_url(raw_url: str) -> str:
    """Normalize a local or remote Railway base URL into a full /api/readings URL."""
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        cleaned = get_default_api_url().strip().rstrip("/") or DEFAULT_API_URL
    if not cleaned.startswith(("http://", "https://")):
        scheme = (
            "http://"
            if cleaned.startswith(("localhost", "127.0.0.1", "0.0.0.0"))
            else "https://"
        )
        cleaned = f"{scheme}{cleaned}"
    if cleaned.endswith(("/api/readings/latest", "/api/readings/history")):
        cleaned = cleaned.rsplit("/", 1)[0]
    if "/api/" not in cleaned:
        cleaned = f"{cleaned}/api/readings"
    return cleaned


def derive_status_url(readings_api_url: str, device_id: str) -> str:
    """Derive /api/devices/{device_id}/status URL from the /api/readings URL."""
    normalized = normalize_readings_url(readings_api_url)
    base = normalized.split("/api/", 1)[0].rstrip("/")
    return f"{base}/api/devices/{device_id}/status"


class SerialTelemetryBridge(BaseTelemetryBridge):
    """Buffers serial samples into HealthReadingIn batches and posts them to FastAPI."""

    def __init__(
        self,
        api_url: Optional[str] = None,
        device_id: str = "ESP32_001",
        device_token: str = "",
        batch_size: int = 50,
        fs: float = 100.0,
        pulse_ox_connected: bool = False,
        temp_probe_connected: bool = False,
    ) -> None:
        self.api_url = normalize_readings_url(api_url or get_default_api_url())
        self.device_id = device_id
        self.device_token = device_token
        self.batch_size = max(1, batch_size)
        self.fs = max(1.0, fs)
        self.default_pulse_ox = pulse_ox_connected
        self.default_temp_probe = temp_probe_connected

        self._ecg_batch: List[float] = []
        self._ecg_window: Deque[float] = collections.deque(maxlen=int(self.fs * 5.0))
        self._saw_leads_off = False
        self._explicit_leads: Optional[bool] = None
        self._batch_explicit_ecg: Optional[bool] = None
        self._batch_hr: Optional[float] = None
        self._batch_spo2: Optional[float] = None
        self._batch_temp: Optional[float] = None
        self._batch_pulse_ox: Optional[bool] = None
        self._batch_temp_probe: Optional[bool] = None
        self._last_ecg_hr: Optional[float] = None
        self._active_device_id = device_id

    @property
    def active_device_id(self) -> str:
        """Return the most recently observed ESP32 device ID."""
        return self._active_device_id

    def _reset_batch_flags(self) -> None:
        self._saw_leads_off = False
        self._explicit_leads = None
        self._batch_explicit_ecg = None
        self._batch_hr = None
        self._batch_spo2 = None
        self._batch_temp = None
        self._batch_pulse_ox = None
        self._batch_temp_probe = None

    def feed_line(self, raw_line: str) -> Optional[Dict[str, Any]]:
        """Consume one serial line and return a POST payload dict once a batch is full."""
        sample = parse_serial_line(raw_line)
        if sample is None:
            return None

        if sample.leads_off_marker:
            self._saw_leads_off = True
        if sample.explicit_leads_connected is not None:
            self._explicit_leads = sample.explicit_leads_connected
        if sample.explicit_ecg_connected is not None:
            self._batch_explicit_ecg = sample.explicit_ecg_connected
        if sample.heart_rate is not None:
            self._batch_hr = sample.heart_rate
        if sample.spo2 is not None:
            self._batch_spo2 = sample.spo2
        if sample.temperature is not None:
            self._batch_temp = sample.temperature
        if sample.pulse_ox_connected is not None:
            self._batch_pulse_ox = sample.pulse_ox_connected
        if sample.temp_probe_connected is not None:
            self._batch_temp_probe = sample.temp_probe_connected
        if sample.device_id:
            self._active_device_id = sample.device_id

        for val in sample.ecg_values:
            self._ecg_batch.append(round(val, 4))
            self._ecg_window.append(val)

        if len(self._ecg_batch) < self.batch_size:
            return None

        batch = self._ecg_batch[: self.batch_size]
        self._ecg_batch = self._ecg_batch[self.batch_size :]

        leads_connected = detect_leads_connected(
            batch,
            saw_leads_off_marker=self._saw_leads_off,
            explicit_leads_connected=self._explicit_leads,
        )
        ecg_connected = (
            self._batch_explicit_ecg
            if self._batch_explicit_ecg is not None
            else leads_connected
        )
        pulse_ox_connected = (
            self._batch_pulse_ox
            if self._batch_pulse_ox is not None
            else self.default_pulse_ox
        )
        temp_probe_connected = (
            self._batch_temp_probe
            if self._batch_temp_probe is not None
            else self.default_temp_probe
        )

        if not leads_connected:
            self._ecg_window.clear()
            self._last_ecg_hr = None

        hr: Optional[float] = self._batch_hr if pulse_ox_connected else None
        if hr is None and ecg_connected and leads_connected:
            estimated = estimate_heart_rate_from_ecg(list(self._ecg_window), fs=self.fs)
            if estimated is not None:
                self._last_ecg_hr = estimated
            hr = self._last_ecg_hr

        spo2 = self._batch_spo2 if pulse_ox_connected else None
        temp = self._batch_temp if temp_probe_connected else None

        self._reset_batch_flags()

        return {
            "device_id": self._active_device_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "heart_rate": round(float(hr), 1) if hr is not None else None,
            "spo2": round(float(spo2), 1) if spo2 is not None else None,
            "temperature": round(float(temp), 2) if temp is not None else None,
            "ecg_samples": batch,
            "leads_connected": leads_connected,
            "sensors": {
                "pulse_oximeter": bool(pulse_ox_connected),
                "temp_probe": bool(temp_probe_connected),
                "ecg": bool(ecg_connected),
            },
        }


def post_offline_status(
    client: httpx.Client,
    readings_api_url: str,
    device_id: str,
    headers: Dict[str, str],
    reason: str,
) -> None:
    """Notify FastAPI immediately when the USB serial connection or stream drops."""
    status_url = derive_status_url(readings_api_url, device_id)
    try:
        client.post(
            status_url,
            json={
                "status": "offline",
                "sensors": {
                    "pulse_oximeter": False,
                    "temp_probe": False,
                    "ecg": False,
                },
                "leads_connected": False,
                "reason": reason,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
            headers=headers,
        )
    except httpx.HTTPError:
        pass


def run_bridge(args: argparse.Namespace) -> None:
    """Continuously read from the ESP32 serial port and forward batches to FastAPI."""
    if serial is None:
        raise RuntimeError(
            "pyserial is not installed. Run: .\\.venv\\Scripts\\pip.exe install pyserial"
        )

    settings = get_settings()
    api_url = normalize_readings_url(args.api_url or settings.api_url)
    headers: Dict[str, str] = {}
    token = args.device_token or settings.device_auth_token
    if token:
        headers["X-Device-Token"] = token

    bridge = SerialTelemetryBridge(
        api_url=api_url,
        device_id=args.device_id,
        device_token=token,
        batch_size=args.batch_size,
        fs=args.fs,
        pulse_ox_connected=args.pulse_ox_connected,
        temp_probe_connected=args.temp_probe_connected,
    )

    batches_sent = 0
    offline_notified = False

    with httpx.Client(timeout=max(1.0, args.timeout)) as client:
        while True:
            try:
                port_name = resolve_serial_port(args.port)
            except RuntimeError as exc:
                if not offline_notified and not args.dry_run:
                    post_offline_status(
                        client,
                        api_url,
                        bridge.active_device_id,
                        headers,
                        f"ESP32 USB port unavailable ({exc})",
                    )
                    offline_notified = True
                print(f"[serial-bridge] {exc} Retrying in 2s...", flush=True)
                time.sleep(2.0)
                continue

            try:
                print(
                    f"[serial-bridge] Opening {port_name} @ {args.baud} baud -> {api_url}",
                    flush=True,
                )
                with serial.Serial(port_name, args.baud, timeout=0.5) as ser:
                    ser.dtr = False
                    ser.rts = False
                    time.sleep(1.2)
                    ser.reset_input_buffer()
                    last_line_at = time.monotonic()

                    while True:
                        raw_bytes = ser.readline()
                        if not raw_bytes:
                            if (
                                not offline_notified
                                and (time.monotonic() - last_line_at) >= SERIAL_SILENCE_TIMEOUT_SEC
                            ):
                                if not args.dry_run:
                                    post_offline_status(
                                        client,
                                        api_url,
                                        bridge.active_device_id,
                                        headers,
                                        f"No serial telemetry on {port_name} for {SERIAL_SILENCE_TIMEOUT_SEC:.1f}s",
                                    )
                                offline_notified = True
                                print(
                                    f"[serial-bridge] Serial silence on {port_name}; marked offline.",
                                    flush=True,
                                )
                            continue

                        last_line_at = time.monotonic()
                        line = raw_bytes.decode("utf-8", errors="ignore")
                        payload = bridge.feed_line(line)
                        if payload is None:
                            continue

                        offline_notified = False
                        if args.dry_run:
                            print(f"[dry-run #{batches_sent}] {payload}", flush=True)
                        else:
                            try:
                                resp = client.post(
                                    api_url, json=payload, headers=headers
                                )
                                if resp.status_code == 200:
                                    body = resp.json()
                                    print(
                                        f"[batch #{batches_sent}] hr={payload['heart_rate']} "
                                        f"ecg={payload['sensors']['ecg']} "
                                        f"leads={payload['leads_connected']} "
                                        f"clients={body.get('clients_notified')} "
                                        f"score={body.get('anomaly_score')}",
                                        flush=True,
                                    )
                                else:
                                    print(
                                        f"[batch #{batches_sent}] HTTP {resp.status_code}: {resp.text}",
                                        flush=True,
                                    )
                            except httpx.HTTPError as exc:
                                print(
                                    f"[batch #{batches_sent}] Backend unreachable ({exc})",
                                    flush=True,
                                )

                        batches_sent += 1
                        if args.max_batches > 0 and batches_sent >= args.max_batches:
                            return
            except serial.SerialException as exc:
                if not offline_notified and not args.dry_run:
                    post_offline_status(
                        client,
                        api_url,
                        bridge.active_device_id,
                        headers,
                        f"ESP32 USB disconnected ({port_name})",
                    )
                    offline_notified = True
                print(
                    f"[serial-bridge] Serial error on {port_name}: {exc}. Retrying in 2s...",
                    flush=True,
                )
                time.sleep(2.0)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stream live ESP32 USB serial telemetry to FastAPI /api/readings."
    )
    parser.add_argument("--port", default="COM5", help="Serial COM port (or 'auto')")
    parser.add_argument("--baud", type=int, default=115200, help="Serial baud rate")
    parser.add_argument(
        "--api-url",
        default=None,
        help="FastAPI backend base URL or /api/readings endpoint (defaults to API_URL in env/.env or http://127.0.0.1:8000/api/readings)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="HTTP request timeout in seconds for local or remote Railway ingestion",
    )
    parser.add_argument("--device-id", default="ESP32_001", help="ESP32 device ID")
    parser.add_argument("--device-token", default="", help="Optional X-Device-Token")
    parser.add_argument(
        "--batch-size", type=int, default=50, help="ECG samples per HTTP POST batch"
    )
    parser.add_argument(
        "--fs", type=float, default=100.0, help="Serial ECG sampling rate (Hz)"
    )
    parser.add_argument("--pulse-ox-connected", action="store_true")
    parser.add_argument("--temp-probe-connected", action="store_true")
    parser.add_argument("--max-batches", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    try:
        run_bridge(args)
    except KeyboardInterrupt:
        print("\n[serial-bridge] Stopped by user.", flush=True)


if __name__ == "__main__":
    main()
