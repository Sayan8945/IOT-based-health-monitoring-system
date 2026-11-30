"""Unit tests for the ESP32 USB serial-to-FastAPI telemetry bridge."""

from __future__ import annotations

import math

from bridge.serial_bridge import (
    SerialTelemetryBridge,
    derive_status_url,
    detect_leads_connected,
    estimate_heart_rate_from_ecg,
    parse_serial_line,
)


def test_parse_serial_line_variants():
    assert parse_serial_line("") is None
    assert parse_serial_line("rst:0x1 (POWERON_RESET)") is None

    raw = parse_serial_line("2259")
    assert raw is not None
    assert raw.ecg_values == [2259.0]
    assert raw.leads_off_marker is False

    lo = parse_serial_line("!")
    assert lo is not None
    assert lo.leads_off_marker is True

    csv_sample = parse_serial_line("2110,76.5,98.4,36.9")
    assert csv_sample is not None
    assert csv_sample.ecg_values == [2110.0]
    assert csv_sample.heart_rate == 76.5
    assert csv_sample.spo2 == 98.4
    assert csv_sample.temperature == 36.9
    assert csv_sample.pulse_ox_connected is True
    assert csv_sample.temp_probe_connected is True

    # DS18B20 -127 fault and MAX30102 0 reading mark sensors disconnected
    csv_fault = parse_serial_line("2110,0,0,-127.0")
    assert csv_fault is not None
    assert csv_fault.heart_rate is None
    assert csv_fault.spo2 is None
    assert csv_fault.temperature is None
    assert csv_fault.pulse_ox_connected is False
    assert csv_fault.temp_probe_connected is False

    json_sample = parse_serial_line(
        '{"device_id":"ESP32_USB","ecg":2048,"heart_rate":82,"spo2":99,"temperature":36.7,"leads_connected":true}'
    )
    assert json_sample is not None
    assert json_sample.device_id == "ESP32_USB"
    assert json_sample.ecg_values == [2048.0]
    assert json_sample.heart_rate == 82.0
    assert json_sample.explicit_leads_connected is True


def test_detect_leads_connected():
    assert detect_leads_connected([0.0] * 50) is False
    assert detect_leads_connected([4095.0] * 50) is False
    assert detect_leads_connected([2048.0, 2100.0, 2000.0], saw_leads_off_marker=True) is False
    assert detect_leads_connected([1950.0, 2100.0, 2320.0, 1890.0]) is True


def test_estimate_heart_rate_from_synthetic_ecg():
    # 75 BPM => 0.8s period => 80 samples/beat at 100 Hz
    fs = 100.0
    samples = []
    for i in range(400):
        phase = (i % 80) / 80.0
        val = 2000.0
        if 0.28 <= phase <= 0.36:
            val += 850.0 * math.exp(-((phase - 0.32) / 0.018) ** 2 * 8)
        samples.append(val)

    bpm = estimate_heart_rate_from_ecg(samples, fs=fs)
    assert bpm is not None
    assert 72.0 <= bpm <= 78.0


def test_bridge_toggles_sensors_in_real_time():
    bridge = SerialTelemetryBridge(device_id="ESP32_COM5", batch_size=5)

    # 1. AD8232 disconnected (all 0s)
    for _ in range(4):
        assert bridge.feed_line("0") is None
    payload_off = bridge.feed_line("0")
    assert payload_off is not None
    assert payload_off["device_id"] == "ESP32_COM5"
    assert payload_off["leads_connected"] is False
    assert payload_off["heart_rate"] is None
    assert payload_off["spo2"] is None
    assert payload_off["temperature"] is None
    assert payload_off["timestamp"]
    assert payload_off["sensors"] == {
        "pulse_oximeter": False,
        "temp_probe": False,
        "ecg": False,
    }

    # 2. AD8232 connected (live ADC samples)
    for val in (1980, 2040, 2350, 1890):
        assert bridge.feed_line(str(val)) is None
    payload_on = bridge.feed_line("2010")
    assert payload_on is not None
    assert payload_on["leads_connected"] is True
    assert payload_on["sensors"] == {
        "pulse_oximeter": False,
        "temp_probe": False,
        "ecg": True,
    }

    # 3. JSON with pulse ox + temp connected, then disconnected on next batch
    for _ in range(4):
        bridge.feed_line('{"ecg":2100,"heart_rate":75,"spo2":98.5,"temperature":36.8}')
    payload_all = bridge.feed_line('{"ecg":2300,"heart_rate":75,"spo2":98.5,"temperature":36.8}')
    assert payload_all is not None
    assert payload_all["sensors"]["pulse_oximeter"] is True
    assert payload_all["sensors"]["temp_probe"] is True
    assert payload_all["spo2"] == 98.5

    for _ in range(4):
        bridge.feed_line('{"ecg":0,"heart_rate":0,"spo2":0,"temperature":-127}')
    payload_dropped = bridge.feed_line('{"ecg":0,"heart_rate":0,"spo2":0,"temperature":-127}')
    assert payload_dropped is not None
    assert payload_dropped["sensors"] == {
        "pulse_oximeter": False,
        "temp_probe": False,
        "ecg": False,
    }


def test_derive_status_url():
    assert (
        derive_status_url("http://127.0.0.1:8000/api/readings", "ESP32_001")
        == "http://127.0.0.1:8000/api/devices/ESP32_001/status"
    )
