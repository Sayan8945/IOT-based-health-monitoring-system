"""Automatic Project Progress Checker & Tracker Updater.

Scans the IOT-based-health-monitoring-system codebase to detect which backend,
ML, database, API, WebSocket, and test modules are implemented vs. empty/partial,
and updates:
  - things_to_be_done.csv
  - things_to_be_done.xlsx
  - things_to_be_done.txt

Run from anywhere:
  python tools/workflow/update_tracker.py
"""

from __future__ import annotations

import ast
import csv
import re
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

WORKFLOW_DIR = Path(__file__).resolve().parent
ROOT_DIR = WORKFLOW_DIR.parent.parent

CSV_PATH = WORKFLOW_DIR / "things_to_be_done.csv"
XLSX_PATH = WORKFLOW_DIR / "things_to_be_done.xlsx"
TXT_PATH = WORKFLOW_DIR / "things_to_be_done.txt"

HEADERS = ["#", "Area", "What Needs to Be Done", "Simple Explanation", "Status", "Where in Code / Hardware"]


def _read_text(rel_path: str) -> str:
    path = ROOT_DIR / rel_path
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="ignore")


def has_python_code(rel_path: str) -> bool:
    """Return True if a Python file exists and defines at least one non-trivial statement."""
    text = _read_text(rel_path).strip()
    if not text:
        return False
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return len(text) > 0

    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            continue
        return True
    return False


def has_python_tests(rel_path: str) -> bool:
    """Return True if a test file defines at least one test_* function."""
    text = _read_text(rel_path)
    if not text.strip():
        return False
    return bool(re.search(r"^\s*(?:async\s+)?def\s+test_", text, re.MULTILINE))


def file_nonempty(rel_path: str) -> bool:
    """Return True if a non-Python or binary file exists and has size > 0."""
    path = ROOT_DIR / rel_path
    return path.is_file() and path.stat().st_size > 0


def text_has_any(rel_path: str, patterns: List[str]) -> bool:
    text = _read_text(rel_path)
    return any(re.search(pat, text, re.IGNORECASE) for pat in patterns)


def group_status(checks: List[bool]) -> str:
    """Return Done if all checks pass, In Progress if some pass, else To Do."""
    if all(checks):
        return "Done"
    if any(checks):
        return "In Progress"
    return "To Do"


def load_existing_statuses() -> Dict[int, str]:
    """Read existing statuses from CSV so manual hardware statuses are preserved."""
    statuses: Dict[int, str] = {}
    if not CSV_PATH.is_file():
        return statuses
    try:
        with open(CSV_PATH, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                num_str = (row.get("#") or "").strip()
                status = (row.get("Status") or "").strip()
                if num_str.isdigit() and status in {"Done", "In Progress", "To Do"}:
                    statuses[int(num_str)] = status
    except Exception:
        pass
    return statuses


# --- Individual check functions ---

def check_ml_pipeline() -> str:
    required_py = [
        "ml/train.py",
        "ml/evaluate.py",
        "ml/src/data_generator.py",
        "ml/src/feature_extraction.py",
        "app/api/predictions.py",
        "app/services/prediction_service.py",
        "app/schemas/prediction.py",
    ]
    required_artifacts = [
        "ml/saved_models/isolation_forest.joblib",
        "ml/saved_models/scaler.joblib",
        "ml/saved_models/model_metadata.json",
    ]
    checks = [has_python_code(p) for p in required_py] + [file_nonempty(p) for p in required_artifacts]
    return group_status(checks)


def check_ml_tests() -> str:
    return "Done" if has_python_tests("tests/test_predictions.py") else "To Do"


def check_real_samples_collected(manual: Dict[int, str]) -> str:
    csv_dir = ROOT_DIR / "tools" / "ecg_analysis" / "csv_data"
    if csv_dir.is_dir() and len(list(csv_dir.glob("*.csv"))) >= 4:
        return "Done"
    return manual.get(2, "Done")


def check_real_samples_ml_test(manual: Dict[int, str]) -> str:
    eval_mentions_real = text_has_any("ml/evaluate.py", [r"ecg_analysis", r"sample_data_and_plots", r"real_sample", r"csv_data"])
    if eval_mentions_real:
        return "Done"
    return manual.get(7, "To Do")


def check_env_and_packages() -> str:
    env_ok = file_nonempty(".env.example")
    config_ok = has_python_code("app/core/config.py")
    req_text = _read_text("requirements.txt")
    db_pkg_ok = bool(re.search(r"\b(motor|pymongo)\b", req_text, re.IGNORECASE))
    return group_status([env_ok, config_ok, db_pkg_ok])


def check_security() -> str:
    return "Done" if has_python_code("app/core/security.py") else "To Do"


def check_database() -> str:
    checks = [
        has_python_code("app/database/connection.py"),
        has_python_code("app/database/collections.py"),
    ]
    return group_status(checks)


def check_models_and_schemas() -> str:
    checks = [
        has_python_code("app/models/base.py"),
        has_python_code("app/models/device.py"),
        has_python_code("app/models/health_reading.py"),
        has_python_code("app/models/serial_sample.py"),
        has_python_code("app/models/settings.py"),
        has_python_code("app/schemas/device.py"),
        has_python_code("app/schemas/health_reading.py"),
        has_python_code("app/schemas/prediction.py"),
    ]
    return group_status(checks)


def check_serial_bridge() -> str:
    checks = [
        has_python_code("bridge/base.py"),
        has_python_code("bridge/serial_bridge.py"),
        has_python_code("bridge/__init__.py"),
        has_python_tests("tests/test_serial_bridge.py"),
    ]
    return group_status(checks)


def check_railway_deployment() -> str:
    checks = [
        file_nonempty("Dockerfile"),
        file_nonempty(".dockerignore"),
        file_nonempty("railway.json"),
        file_nonempty("Procfile"),
        file_nonempty(".python-version"),
        has_python_tests("tests/test_production_config.py"),
    ]
    return group_status(checks)


def check_models_and_abcs() -> str:
    checks = [
        has_python_code("app/models/base.py"),
        has_python_code("tests/conftest.py"),
        has_python_tests("tests/test_models.py"),
    ]
    return group_status(checks)


def check_devices_api() -> str:
    if has_python_code("app/api/devices.py") and text_has_any("app/api/devices.py", [r"APIRouter", r"@router\."]):
        return "Done"
    if has_python_code("app/api/devices.py"):
        return "In Progress"
    return "To Do"


def check_readings_api() -> str:
    api_ok = has_python_code("app/api/readings.py") and text_has_any("app/api/readings.py", [r"APIRouter", r"@router\."])
    svc_ok = has_python_code("app/services/reading_service.py")
    return group_status([api_ok, svc_ok])


def check_alerts() -> str:
    return "Done" if has_python_code("app/services/alert_service.py") else "To Do"


def check_multi_device_predictions() -> str:
    text = _read_text("app/services/prediction_service.py")
    if not text:
        return "To Do"
    has_device_arg = bool(re.search(r"def\s+predict\([^)]*device_id", text, re.DOTALL))
    has_buffers_map = bool(re.search(r"self\.buffers\b|defaultdict", text))
    if has_device_arg and has_buffers_map:
        return "Done"
    if has_device_arg or has_buffers_map:
        return "In Progress"
    return "To Do"


def check_websockets() -> str:
    return "Done" if has_python_code("app/websocket/manager.py") else "To Do"


def check_main_wiring() -> str:
    main_text = _read_text("app/main.py")
    readings_text = _read_text("app/api/readings.py")
    has_devices = bool(re.search(r"devices_router|devices", main_text))
    has_readings = bool(re.search(r"readings_router|readings", main_text))
    has_ws = bool(re.search(r"websocket|get_ws_manager", main_text, re.IGNORECASE)) or bool(
        re.search(r"@router\.websocket", readings_text)
    )
    has_db = bool(re.search(r"connect_to_mongo|get_db_manager|mongo|database", main_text, re.IGNORECASE))
    return group_status([has_devices, has_readings, has_ws, has_db])


def check_device_reading_tests() -> str:
    checks = [
        has_python_tests("tests/test_devices.py"),
        has_python_tests("tests/test_readings.py"),
        has_python_tests("tests/test_models.py"),
        has_python_tests("tests/test_production_config.py"),
        has_python_tests("tests/test_serial_bridge.py"),
    ]
    return group_status(checks)


def check_readme_updated() -> str:
    text = _read_text("README.md")
    if not text:
        return "To Do"
    has_new_endpoints = bool(re.search(r"/api/devices|/api/readings|/api/health|/ws", text))
    has_env_docs = bool(re.search(r"\.env|MONGODB|API_URL", text))
    return group_status([has_new_endpoints, has_env_docs])


def build_items() -> List[Tuple[int, str, str, str, str, str]]:
    """Inspect the codebase and return all tracker items with live statuses."""
    manual = load_existing_statuses()

    specs: List[Tuple[int, str, str, str, Callable[[], str], str]] = [
        (1, "Hardware", "ECG hardware setup",
         "Built and tested the ECG sensor hardware (ESP32 + AD8232).",
         lambda: manual.get(1, "Done"), "Hardware (ESP32 + AD8232)"),
        (2, "ML & Real Data", "Collect 4 people's ECG samples",
         "Collected real ECG sample recordings from 4 people for testing (stored in tools/ecg_analysis/).",
         lambda: check_real_samples_collected(manual), "tools/ecg_analysis/ (csv_data, txt_data, plots)"),
        (3, "Backend & ML", "Anomaly detection model & prediction API",
         "Built the ML model, feature extraction, and /api/predictions endpoints for real-time scoring.",
         check_ml_pipeline, "ml/, app/api/predictions.py, app/services/prediction_service.py, app/schemas/prediction.py"),
        (4, "Testing & Docs", "ML prediction tests",
         "Wrote automated tests verifying feature extraction, ECG rhythm labels, and prediction endpoints.",
         check_ml_tests, "tests/test_predictions.py"),
        (5, "Hardware", "Connect remaining vital sensors",
         "Wire and test Heart Rate/SpO2 (MAX30102) and Body Temperature (DS18B20) sensors with the ESP32.",
         lambda: manual.get(5, "To Do"), "Hardware (ESP32 + MAX30102, DS18B20)"),
        (6, "Hardware", "Send live ESP32 data over Wi-Fi",
         "Program the ESP32 to send JSON sensor batches (heart rate, SpO2, temperature, 50 ECG points, leads status) to the backend.",
         lambda: manual.get(6, "To Do"), "ESP32 Firmware -> FastAPI"),
        (7, "ML & Real Data", "Test ML model with 4 people's ECG samples",
         "Run the 4 collected ECG samples through the ML pipeline to verify peak detection, RMS, and scores (model currently uses synthetic data).",
         lambda: check_real_samples_ml_test(manual), "ml/evaluate.py, ml/src/feature_extraction.py"),
        (8, "Setup & Security", "Add environment config & database packages",
         "Populate .env.example, load settings in config.py/models/settings.py, and add MongoDB driver (pymongo[srv]) + certifi to requirements.txt.",
         check_env_and_packages, ".env.example, app/core/config.py, app/models/settings.py, requirements.txt"),
        (9, "Setup & Security", "Protect API with device keys",
         "Add API key/token checks so only authorized ESP32 devices and dashboard clients can send or read data.",
         check_security, "app/core/security.py, app/core/__init__.py"),
        (10, "Database", "Connect backend to MongoDB",
         "Set up the MongoDB Atlas connection and create database collections and indexes for devices, health readings, and alerts.",
         check_database, "app/database/connection.py, app/database/collections.py, app/database/__init__.py"),
        (11, "Database", "Define data formats for saving records",
         "Define all @dataclass domain/MongoDB models (with BaseDocumentModel ABC) and Pydantic request/response schemas.",
         check_models_and_schemas, "app/models/*, app/schemas/*"),
        (12, "Backend & ML", "Build Device registration & status APIs",
         "Create endpoints to register ESP32 devices, list them, and track when each device was last online.",
         check_devices_api, "app/api/devices.py"),
        (13, "Backend & ML", "Build Readings save & history APIs",
         "Create endpoints to receive live sensor readings, save them to MongoDB, run ML checks, and fetch past readings for charts.",
         check_readings_api, "app/api/readings.py, app/services/reading_service.py"),
        (14, "Backend & ML", "Build Health Alert system",
         "Automatically detect abnormal vitals or ML anomalies, save an alert record, and avoid duplicate alert spam.",
         check_alerts, "app/services/alert_service.py"),
        (15, "Backend & ML", "Support multiple devices at once",
         "Update prediction_service.py so each ESP32 device gets its own 30-sample rolling history instead of sharing one global buffer.",
         check_multi_device_predictions, "app/services/prediction_service.py"),
        (16, "Live Dashboard", "Add live WebSocket updates",
         "Set up WebSockets so new vitals, ML scores, and alerts appear instantly on the React dashboard without refreshing.",
         check_websockets, "app/websocket/manager.py, app/websocket/__init__.py"),
        (17, "Backend & ML", "Connect all routes in main server file",
         "Wire MongoDB startup/shutdown, device & reading routers, WebSockets, package exports, and config-based CORS into main.py.",
         check_main_wiring, "app/main.py, app/api/__init__.py, app/services/__init__.py"),
        (18, "Testing & Docs", "Write tests for devices, models & readings",
         "Add isolated pytest suites covering device management, models/ABCs, Railway config, serial bridge, and WebSockets.",
         check_device_reading_tests, "tests/test_devices.py, tests/test_readings.py, tests/test_models.py, tests/test_production_config.py, tests/test_serial_bridge.py"),
        (19, "Testing & Docs", "Update root README instructions",
         "Update root README.md with .env setup, Railway/Vercel deployment, API endpoints, and accurate folder paths.",
         check_readme_updated, "README.md"),
        (20, "Hardware Bridge", "ESP32 USB serial-to-FastAPI bridge",
         "Stream ESP32 COM-port telemetry to local or Railway /api/readings with per-sensor state detection and BaseTelemetryBridge ABC.",
         check_serial_bridge, "bridge/base.py, bridge/serial_bridge.py, bridge/__init__.py"),
        (21, "Deployment", "Railway production container & CORS/TLS",
         "Configure Python 3.11 Dockerfile, railway.json healthchecks, spec-compliant CORS, certifi TLS, and .dockerignore exclusions.",
         check_railway_deployment, "Dockerfile, .dockerignore, railway.json, Procfile, .python-version"),
        (22, "Architecture", "Consolidate dataclasses, ABCs & test isolation",
         "Group all @dataclass models under app/models/, enforce BaseDocumentModel ABC, and isolate pytest from .env credentials.",
         check_models_and_abcs, "app/models/base.py, app/models/*, tests/conftest.py"),
    ]

    return [(num, area, title, desc, fn(), loc) for num, area, title, desc, fn, loc in specs]


def write_csv(items: List[Tuple[int, str, str, str, str, str]]) -> None:
    with open(CSV_PATH, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(HEADERS)
        writer.writerows(items)


def write_xlsx(items: List[Tuple[int, str, str, str, str, str]], updated_date: str) -> None:
    wb = openpyxl.Workbook()

    thin_side = Side(style="thin", color="BFBFBF")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    title_font = Font(bold=True, size=15, color="1F4E78")
    subtitle_font = Font(italic=True, size=10, color="595959")
    section_font = Font(bold=True, size=11, color="1F4E78")
    header_font = Font(bold=True, size=11, color="FFFFFF")
    header_fill = PatternFill(fill_type="solid", start_color="1F4E78", end_color="1F4E78")

    cell_font = Font(size=10)
    bold_font = Font(bold=True, size=10)
    wrap_left = Alignment(vertical="center", horizontal="left", wrap_text=True)
    wrap_center = Alignment(vertical="center", horizontal="center", wrap_text=True)

    status_styles = {
        "Done": (
            PatternFill(fill_type="solid", start_color="E2EFDA", end_color="E2EFDA"),
            Font(bold=True, size=10, color="274E13"),
        ),
        "In Progress": (
            PatternFill(fill_type="solid", start_color="FFE699", end_color="FFE699"),
            Font(bold=True, size=10, color="9C6500"),
        ),
        "To Do": (
            PatternFill(fill_type="solid", start_color="D9E1F2", end_color="D9E1F2"),
            Font(bold=True, size=10, color="1F4E78"),
        ),
    }

    # Sheet 1: Checklist
    ws = wb.active
    ws.title = "Checklist"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{len(items) + 1}"

    col_widths = [6, 18, 36, 58, 14, 44]
    ws.row_dimensions[1].height = 26
    for c, (h, w) in enumerate(zip(HEADERS, col_widths), start=1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = wrap_center
        ws.column_dimensions[get_column_letter(c)].width = w

    for r_idx, row in enumerate(items, start=2):
        ws.row_dimensions[r_idx].height = 38
        for c_idx, val in enumerate(row, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.border = border
            if c_idx == 1:
                cell.font = cell_font
                cell.alignment = wrap_center
            elif c_idx == 3:
                cell.font = bold_font
                cell.alignment = wrap_left
            elif c_idx == 5:
                fill, font = status_styles.get(val, status_styles["To Do"])
                cell.fill = fill
                cell.font = font
                cell.alignment = wrap_center
            else:
                cell.font = cell_font
                cell.alignment = wrap_left

    # Sheet 2: Overview
    ws_ov = wb.create_sheet("Overview")
    ws_ov.column_dimensions["A"].width = 28
    for col in ("B", "C", "D", "E"):
        ws_ov.column_dimensions[col].width = 14

    ws_ov["A1"] = "SmartHealth IoT Health Monitoring - Simple Project Tracker"
    ws_ov["A1"].font = title_font
    ws_ov["A2"] = f"Auto-checked on: {updated_date} | Generated by tools/workflow/update_tracker.py"
    ws_ov["A2"].font = subtitle_font

    section_border = Border(bottom=Side(style="thin", color="1F4E78"))
    ws_ov["A4"] = "Overall Progress"
    ws_ov["A4"].font = section_font
    ws_ov["A4"].border = section_border

    for c_idx, label in enumerate(("Status", "Count"), start=1):
        cell = ws_ov.cell(row=5, column=c_idx, value=label)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = wrap_center

    for r_offset, status_name in enumerate(("Done", "In Progress", "To Do"), start=6):
        fill, font = status_styles[status_name]
        s_cell = ws_ov.cell(row=r_offset, column=1, value=status_name)
        s_cell.fill = fill
        s_cell.font = font
        s_cell.border = border
        s_cell.alignment = wrap_center

        c_cell = ws_ov.cell(
            row=r_offset,
            column=2,
            value=f'=COUNTIF(Checklist!E2:E{len(items) + 1}, "{status_name}")',
        )
        c_cell.font = cell_font
        c_cell.border = border
        c_cell.alignment = wrap_center

    tot_label = ws_ov.cell(row=9, column=1, value="Total Items")
    tot_label.font = bold_font
    tot_label.border = border
    tot_label.alignment = wrap_left
    tot_val = ws_ov.cell(row=9, column=2, value="=SUM(B6:B8)")
    tot_val.font = bold_font
    tot_val.border = border
    tot_val.alignment = wrap_center

    ws_ov["A11"] = "Progress by Area"
    ws_ov["A11"].font = section_font
    ws_ov["A11"].border = section_border

    for c_idx, label in enumerate(("Area", "Done", "In Progress", "To Do", "Total"), start=1):
        cell = ws_ov.cell(row=12, column=c_idx, value=label)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = wrap_center

    areas = list(dict.fromkeys(row[1] for row in items))
    for idx, area in enumerate(areas, start=13):
        a_cell = ws_ov.cell(row=idx, column=1, value=area)
        a_cell.font = cell_font
        a_cell.border = border
        a_cell.alignment = wrap_left

        for col_offset, status_name in enumerate(("Done", "In Progress", "To Do"), start=2):
            f_cell = ws_ov.cell(
                row=idx,
                column=col_offset,
                value=f'=COUNTIFS(Checklist!B2:B{len(items) + 1}, A{idx}, Checklist!E2:E{len(items) + 1}, "{status_name}")',
            )
            f_cell.font = cell_font
            f_cell.border = border
            f_cell.alignment = wrap_center

        sum_cell = ws_ov.cell(row=idx, column=5, value=f"=SUM(B{idx}:D{idx})")
        sum_cell.font = cell_font
        sum_cell.border = border
        sum_cell.alignment = wrap_center

    tot_row = 13 + len(areas)
    t_cell = ws_ov.cell(row=tot_row, column=1, value="Total")
    t_cell.font = bold_font
    t_cell.border = border
    t_cell.alignment = wrap_left
    for c_idx, col_letter in enumerate(("B", "C", "D", "E"), start=2):
        cell = ws_ov.cell(
            row=tot_row,
            column=c_idx,
            value=f"=SUM({col_letter}13:{col_letter}{tot_row - 1})",
        )
        cell.font = bold_font
        cell.border = border
        cell.alignment = wrap_center

    wb.save(str(XLSX_PATH))


def write_txt(items: List[Tuple[int, str, str, str, str, str]], updated_date: str) -> None:
    done_items = [row for row in items if row[4] == "Done"]
    in_progress_items = [row for row in items if row[4] == "In Progress"]
    todo_items = [row for row in items if row[4] == "To Do"]

    lines: List[str] = [
        "=" * 80,
        "SMARTHEALTH IOT HEALTH MONITORING - PROJECT STATUS & THINGS TO BE DONE",
        f"Updated: {updated_date} (auto-generated by tools/workflow/update_tracker.py)",
        "=" * 80,
        "",
        f"SUMMARY: {len(done_items)} Done | {len(in_progress_items)} In Progress | {len(todo_items)} To Do (Total: {len(items)})",
        "",
        "ALREADY COMPLETED (DONE)",
        "-" * 24,
    ]

    for num, area, title, desc, _status, loc in done_items:
        lines.append(f"[x] {num}. [{area}] {title}")
        lines.append(f"       {desc}")
        lines.append(f"       Where: {loc}")
        lines.append("")

    if in_progress_items:
        lines.append("-" * 80)
        lines.append("IN PROGRESS (PARTIALLY IMPLEMENTED)")
        lines.append("-" * 35)
        for num, area, title, desc, _status, loc in in_progress_items:
            lines.append(f"[~] {num}. [{area}] {title}")
            lines.append(f"       {desc}")
            lines.append(f"       Where: {loc}")
            lines.append("")

    lines.append("-" * 80)
    lines.append("STILL TO BE DONE (IN SIMPLE TERMS)")
    lines.append("-" * 80)

    current_area = None
    for num, area, title, desc, _status, loc in todo_items:
        if area != current_area:
            current_area = area
            lines.append("")
            lines.append(area.upper())
        lines.append(f"[ ] {num}. {title}")
        lines.append(f"       {desc}")
        lines.append(f"       Where: {loc}")

    lines.append("")
    TXT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    updated_date = datetime.now().strftime("%Y-%m-%d %H:%M")
    items = build_items()

    write_csv(items)
    write_xlsx(items, updated_date)
    write_txt(items, updated_date)

    counts = {s: sum(1 for row in items if row[4] == s) for s in ("Done", "In Progress", "To Do")}
    print(f"Codebase checked at {ROOT_DIR}")
    print(f"Status summary -> Done: {counts['Done']}, In Progress: {counts['In Progress']}, To Do: {counts['To Do']}")
    print(f"Updated:\n  - {CSV_PATH}\n  - {XLSX_PATH}\n  - {TXT_PATH}")


if __name__ == "__main__":
    main()
