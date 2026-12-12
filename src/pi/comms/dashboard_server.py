"""
Dashboard server — Pi 3B ↔ Laptop over Wi-Fi / LAN.

Exposes:
  GET  / or /index.html → Serves src/dashboard/index.html
  GET  /styles.css      → Serves src/dashboard/styles.css
  GET  /app.js          → Serves src/dashboard/app.js
  GET  /status          → JSON polling endpoint for app.js
  GET  /stream          → Multipart MJPEG live video stream
  POST /command         → Receives control commands from dashboard UI
"""

import base64
import json
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
DASHBOARD_DIR = (BASE_DIR.parent / "dashboard").resolve()

# ── Shared state across server threads ─────────────────────────────────────────
_command_queue: queue.Queue = queue.Queue()
_state_lock = threading.Lock()
_frame_condition = threading.Condition(_state_lock)
_frame_id: int = 0
_latest_frame_jpg: bytes | None = None
_latest_snapshot_b64: str = ""
_raw_frame_id: int = 0
_raw_frame_jpg: bytes | None = None
_raw_snapshot_b64: str = ""
_last_snapshot_ts: float = 0.0
_last_raw_snapshot_ts: float = 0.0
_last_heatmap_ts: float = 0.0


def _default_admin_state() -> dict:
    return {
        "boxes_mode": "auto",       # "auto" | "manual"
        "count_mode": "auto",       # "auto" | "manual"
        "servo_mode": "auto",       # "auto" | "manual"
        "draft_boxes": [],          # list of [ymin, xmin, ymax, xmax]
        "published_boxes": [],      # shown on user feed only when boxes_mode == "manual"
        "has_unpublished_changes": False,
        "manual_count": 0,
        "manual_zones": None,       # None or {"Q1": int, "Q2": int, "Q3": int, "Q4": int}
        "pause_detection": False,
        "light_mode": "auto",       # "auto" | "on" | "off"
    }


_admin_state: dict = _default_admin_state()


def _normalize_boxes(raw_boxes) -> list[list[float]]:
    """Validate and normalize box coordinates to [[ymin, xmin, ymax, xmax], ...] in [0, 1]."""
    if not isinstance(raw_boxes, list):
        return []
    cleaned: list[list[float]] = []
    for item in raw_boxes:
        coords = item.get("box") if isinstance(item, dict) else item
        if not isinstance(coords, (list, tuple)) or len(coords) != 4:
            continue
        try:
            y1, x1, y2, x2 = (max(0.0, min(1.0, float(v))) for v in coords)
        except (TypeError, ValueError):
            continue
        if y1 > y2:
            y1, y2 = y2, y1
        if x1 > x2:
            x1, x2 = x2, x1
        if (y2 - y1) < 0.005 or (x2 - x1) < 0.005:
            continue
        cleaned.append([round(y1, 4), round(x1, 4), round(y2, 4), round(x2, 4)])
    return cleaned


def _normalize_zones(raw_zones) -> dict[str, int] | None:
    if raw_zones is None or not isinstance(raw_zones, dict):
        return None
    result = {}
    for key in ("Q1", "Q2", "Q3", "Q4"):
        try:
            result[key] = max(0, int(raw_zones.get(key, 0)))
        except (TypeError, ValueError):
            result[key] = 0
    return result


_latest_telemetry: dict = {
    "count": 0,
    "fps": 0.0,
    "top_conf": 0.0,
    "timestamp": "--:--:--",
    "snapshot": "",
    "zones": None,
    "mode": "SWEEP",
    "motion": False,
    "pan_pct": 50,
    "pan_moving": False,
    "quadrant": 0,
    "heatmap": None,   # base64-encoded uint8 104x104 density map (throttled, nullable)
    "cycle_complete": False,
    "brightness": None,
    "watchdog": {
        "camera": True,
        "ai": True,
        "serial": True,
        "alerts": [],
    },
}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # Silence routine access logs

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def _send_json(self, payload: dict, status: int = 200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _stream_mjpeg(self, raw: bool = False):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self._send_cors_headers()
        self.end_headers()
        last_sent_id = -1
        try:
            while True:
                with _frame_condition:
                    while True:
                        cur_id = _raw_frame_id if raw and _raw_frame_jpg is not None else _frame_id
                        cur_jpg = _raw_frame_jpg if raw and _raw_frame_jpg is not None else _latest_frame_jpg
                        if cur_id != last_sent_id and cur_jpg is not None:
                            jpg = cur_jpg
                            last_sent_id = cur_id
                            break
                        if not _frame_condition.wait(timeout=0.5):
                            cur_id = _raw_frame_id if raw and _raw_frame_jpg is not None else _frame_id
                            cur_jpg = _raw_frame_jpg if raw and _raw_frame_jpg is not None else _latest_frame_jpg
                            if cur_id != last_sent_id and cur_jpg is not None:
                                jpg = cur_jpg
                                last_sent_id = cur_id
                                break
                            # Heartbeat timeout: continue waiting until new frame arrives
                    
                header = (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    b"Content-Length: " + str(len(jpg)).encode() + b"\r\n\r\n"
                )
                self.wfile.write(header + jpg + b"\r\n")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            self.close_connection = True

    def do_GET(self):
        path = self.path.split("?", 1)[0]

        # 1. Static Dashboard Web Assets (user + hidden admin)
        if path in ("/", "/index.html"):
            self._serve_file(DASHBOARD_DIR / "index.html", "text/html; charset=utf-8")
        elif path == "/styles.css":
            self._serve_file(DASHBOARD_DIR / "styles.css", "text/css; charset=utf-8")
        elif path == "/app.js":
            self._serve_file(DASHBOARD_DIR / "app.js", "application/javascript; charset=utf-8")
        elif path in ("/admin", "/admin.html"):
            self._serve_file(DASHBOARD_DIR / "admin.html", "text/html; charset=utf-8")
        elif path == "/admin.js":
            self._serve_file(DASHBOARD_DIR / "admin.js", "application/javascript; charset=utf-8")

        # 2. Public Polling API for dashboard app.js (NEVER exposes admin draft state)
        elif path == "/status":
            with _state_lock:
                payload = dict(_latest_telemetry)
            self._send_json(payload)

        # 3. Private Polling API for hidden admin dashboard
        elif path == "/admin/state":
            with _state_lock:
                admin_copy = {
                    **_admin_state,
                    "draft_boxes": [list(b) for b in _admin_state["draft_boxes"]],
                    "published_boxes": [list(b) for b in _admin_state["published_boxes"]],
                    "manual_zones": dict(_admin_state["manual_zones"]) if _admin_state["manual_zones"] else None,
                }
                telemetry_summary = {
                    k: v for k, v in _latest_telemetry.items()
                    if k not in ("snapshot", "heatmap")
                }
                raw_b64 = _raw_snapshot_b64 or _latest_snapshot_b64
            self._send_json({
                "ok": True,
                "admin": admin_copy,
                "telemetry": telemetry_summary,
                "raw_snapshot": raw_b64,
            })

        # 4. Live MJPEG Video Streams
        elif path == "/stream":
            self._stream_mjpeg(raw=False)
        elif path == "/stream_raw":
            self._stream_mjpeg(raw=True)

        else:
            self.send_error(404, "File Not Found")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        try:
            data = json.loads(body) if body else {}
        except json.JSONDecodeError:
            self.send_error(400, "Bad JSON")
            return

        if not isinstance(data, dict):
            self.send_error(400, "JSON object required")
            return

        if path == "/command":
            cmd = str(data.get("command", "")).strip()
            servo_payload = data.get("servo")
            servo_angle_payload = data.get("servo_angle")

            if cmd:
                with _state_lock:
                    if cmd == "LIGHT_ON":
                        _admin_state["light_mode"] = "on"
                    elif cmd == "LIGHT_OFF":
                        _admin_state["light_mode"] = "off"
                    elif cmd == "LIGHT_AUTO":
                        _admin_state["light_mode"] = "auto"
                    elif cmd in ("MODE_SWEEP", "MODE_ZONE"):
                        _admin_state["servo_mode"] = "auto"
                    elif cmd in ("MODE_MANUAL", "STOP_SERVOS"):
                        _admin_state["servo_mode"] = "manual"
                _command_queue.put(cmd)
                self._send_json({"ok": True, "command": cmd})
                return

            if isinstance(servo_payload, dict):
                try:
                    pan = max(0, min(180, int(servo_payload.get("pan", 90))))
                    tilt = max(0, min(180, int(servo_payload.get("tilt", 30))))
                    duration_ms = max(0, min(10000, int(servo_payload.get("duration_ms", 0))))
                except (TypeError, ValueError):
                    self.send_error(400, "Invalid servo payload")
                    return
                with _state_lock:
                    _admin_state["servo_mode"] = "manual"
                _command_queue.put({
                    "type": "servo",
                    "pan": pan,
                    "tilt": tilt,
                    "duration_ms": duration_ms,
                })
                self._send_json({"ok": True, "servo": {"pan": pan, "tilt": tilt, "duration_ms": duration_ms}})
                return

            if isinstance(servo_angle_payload, dict):
                try:
                    pan_angle = max(0, min(180, int(servo_angle_payload.get("pan_angle", 90))))
                    tilt_angle = max(0, min(180, int(servo_angle_payload.get("tilt_angle", 30))))
                    speed = max(0, min(255, int(servo_angle_payload.get("speed", 155))))
                except (TypeError, ValueError):
                    self.send_error(400, "Invalid servo_angle payload")
                    return
                with _state_lock:
                    _admin_state["servo_mode"] = "manual"
                _command_queue.put({
                    "type": "servo_angle",
                    "pan_angle": pan_angle,
                    "tilt_angle": tilt_angle,
                    "speed": speed,
                })
                self._send_json({
                    "ok": True,
                    "servo_angle": {"pan_angle": pan_angle, "tilt_angle": tilt_angle, "speed": speed},
                })
                return

            self._send_json({"ok": True, "command": ""})

        elif path == "/admin/config":
            queued_actions = []
            with _state_lock:
                if data.get("reset_all_auto"):
                    target = str(data.get("auto_servo_target", "MODE_ZONE")).strip()
                    if target not in ("MODE_ZONE", "MODE_SWEEP"):
                        target = "MODE_ZONE"
                    _admin_state["boxes_mode"] = "auto"
                    _admin_state["count_mode"] = "auto"
                    _admin_state["servo_mode"] = "auto"
                    _admin_state["pause_detection"] = False
                    _admin_state["light_mode"] = "auto"
                    queued_actions.append("LIGHT_AUTO")
                    queued_actions.append(target)

                if "draft_boxes" in data:
                    _admin_state["draft_boxes"] = _normalize_boxes(data.get("draft_boxes"))
                    _admin_state["has_unpublished_changes"] = (
                        _admin_state["draft_boxes"] != _admin_state["published_boxes"]
                    )

                if data.get("discard_draft"):
                    _admin_state["draft_boxes"] = [list(b) for b in _admin_state["published_boxes"]]
                    _admin_state["has_unpublished_changes"] = False

                if data.get("publish_boxes"):
                    _admin_state["published_boxes"] = [list(b) for b in _admin_state["draft_boxes"]]
                    _admin_state["has_unpublished_changes"] = False
                    if "boxes_mode" not in data:
                        _admin_state["boxes_mode"] = "manual"

                if "boxes_mode" in data and data["boxes_mode"] in ("auto", "manual"):
                    _admin_state["boxes_mode"] = data["boxes_mode"]

                if "manual_count" in data:
                    try:
                        _admin_state["manual_count"] = max(0, int(data["manual_count"]))
                    except (TypeError, ValueError):
                        pass

                if "manual_zones" in data:
                    _admin_state["manual_zones"] = _normalize_zones(data.get("manual_zones"))

                if "count_mode" in data and data["count_mode"] in ("auto", "manual"):
                    prev_count_mode = _admin_state["count_mode"]
                    _admin_state["count_mode"] = data["count_mode"]
                    if data["count_mode"] == "manual" and prev_count_mode != "manual":
                        queued_actions.append({"type": "sync_manual_count"})

                if "pause_detection" in data:
                    _admin_state["pause_detection"] = bool(data["pause_detection"])

                if "servo_mode" in data and data["servo_mode"] in ("auto", "manual"):
                    new_sm = data["servo_mode"]
                    _admin_state["servo_mode"] = new_sm
                    if new_sm == "manual":
                        queued_actions.append("STOP_SERVOS")
                        queued_actions.append("MODE_MANUAL")
                    else:
                        target = str(data.get("auto_servo_target", "MODE_ZONE")).strip()
                        if target not in ("MODE_ZONE", "MODE_SWEEP"):
                            target = "MODE_ZONE"
                        queued_actions.append(target)

                admin_copy = {
                    **_admin_state,
                    "draft_boxes": [list(b) for b in _admin_state["draft_boxes"]],
                    "published_boxes": [list(b) for b in _admin_state["published_boxes"]],
                    "manual_zones": dict(_admin_state["manual_zones"]) if _admin_state["manual_zones"] else None,
                }

            for act in queued_actions:
                _command_queue.put(act)

            self._send_json({"ok": True, "admin": admin_copy})

        else:
            self.send_error(404)

    def _serve_file(self, file_path: Path, content_type: str):
        if not file_path.is_file():
            self.send_error(404, f"File not found: {file_path.name}")
            return
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(data)


class _ClasscanHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


class DashboardServer:
    def __init__(self, host: str = "0.0.0.0", port: int = 8080):
        self._host = host
        self._port = port
        self._server = _ClasscanHTTPServer((host, port), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        print(f"[DashboardServer] Listening on http://{host}:{port} (Serving {DASHBOARD_DIR})")

    @staticmethod
    def reset_admin_state():
        """Reset all admin override/draft state back to auto defaults."""
        with _state_lock:
            _admin_state.clear()
            _admin_state.update(_default_admin_state())

    @staticmethod
    def get_admin_state() -> dict:
        """Return a thread-safe snapshot of admin overrides (read by main.py)."""
        with _state_lock:
            return {
                **_admin_state,
                "draft_boxes": [list(b) for b in _admin_state["draft_boxes"]],
                "published_boxes": [list(b) for b in _admin_state["published_boxes"]],
                "manual_zones": dict(_admin_state["manual_zones"]) if _admin_state["manual_zones"] else None,
            }

    def set_raw_frame(self, frame: np.ndarray):
        """Store clean upright unannotated frame for the hidden admin box editor."""
        global _raw_frame_jpg, _raw_frame_id, _raw_snapshot_b64, _last_raw_snapshot_ts
        _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        jpg_bytes = bytes(buf)
        now = time.time()
        with _frame_condition:
            _raw_frame_jpg = jpg_bytes
            _raw_frame_id += 1
            if now - _last_raw_snapshot_ts >= 1.0 or not _raw_snapshot_b64:
                _raw_snapshot_b64 = base64.b64encode(buf).decode("utf-8")
                _last_raw_snapshot_ts = now
            _frame_condition.notify_all()

    def push(self, count: int, frame: np.ndarray, fps: float = 0.0, top_conf: float = 0.0,
             zones: dict | None = None, mode: str = "SWEEP",
             motion: bool = False, watchdog: dict | None = None,
             pan_pct: int = 50, pan_moving: bool = False, quadrant: int = 0,
             density_map: np.ndarray | None = None,
             scan_zone: str | None = None, scan_pending: bool = False,
             cycle_complete: bool = False,
             brightness: float | None = None):
        """Store latest count, annotated frame, and telemetry for polling & streaming."""
        global _latest_frame_jpg, _frame_id, _latest_snapshot_b64, _last_snapshot_ts, _last_heatmap_ts
        _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        jpg_bytes = bytes(buf)
        ts = time.strftime("%H:%M:%S")

        now = time.time()
        # Throttled base64 conversion (max 1x per second) to preserve CPU for streaming & AI
        if now - _last_snapshot_ts >= 1.0 or not _latest_snapshot_b64:
            _latest_snapshot_b64 = base64.b64encode(buf).decode("utf-8")
            _last_snapshot_ts = now

        # Encode density map as uint8 base64 (max 1x per second, ~10 KB per update)
        heatmap_b64 = None
        if density_map is not None and (now - _last_heatmap_ts >= 1.0):
            dm = np.array(density_map, dtype=np.float32)
            dm_max = float(dm.max())
            if dm_max > 0:
                dm_uint8 = (dm / dm_max * 255).astype(np.uint8)
            else:
                dm_uint8 = np.zeros((104, 104), dtype=np.uint8)
            heatmap_b64 = base64.b64encode(dm_uint8.tobytes()).decode("utf-8")
            _last_heatmap_ts = now

        with _frame_condition:
            _latest_frame_jpg = jpg_bytes
            _frame_id += 1
            _latest_telemetry["count"] = count
            _latest_telemetry["fps"] = round(fps, 1)
            _latest_telemetry["top_conf"] = round(top_conf, 3)
            _latest_telemetry["timestamp"] = ts
            _latest_telemetry["snapshot"] = _latest_snapshot_b64
            _latest_telemetry["zones"] = zones
            _latest_telemetry["mode"] = mode
            _latest_telemetry["motion"] = motion
            _latest_telemetry["pan_pct"] = pan_pct
            _latest_telemetry["pan_moving"] = pan_moving
            _latest_telemetry["quadrant"] = quadrant
            _latest_telemetry["scan_zone"] = scan_zone
            _latest_telemetry["scan_pending"] = scan_pending
            _latest_telemetry["cycle_complete"] = cycle_complete
            if brightness is not None:
                _latest_telemetry["brightness"] = round(float(brightness), 1)
            if heatmap_b64 is not None:
                _latest_telemetry["heatmap"] = heatmap_b64
            if watchdog is not None:
                _latest_telemetry["watchdog"] = watchdog
            _frame_condition.notify_all()

    def poll_command(self):
        """Non-blocking: returns a command string or structured dict if queued, else None."""
        try:
            return _command_queue.get_nowait()
        except queue.Empty:
            return None

    def close(self):
        self._server.shutdown()
