"""
CLASSCAN - Unified Pi 3B Main Server and Detection Loop
======================================================
Consolidated system runner supporting both live hardware deployments and
camera-less prototype testing.

Features:
  - Automatic hardware detection with seamless simulation/mock fallback
  - Serves the unified web dashboard UI (HTML/CSS/JS)
  - Live MJPEG video stream with HUD overlays
  - Periodic and motion-triggered person detection
  - Multi-zone reconciliation and ESP32 serial relay

Usage:
    # Auto mode (uses hardware if present, falls back to simulation if no camera/model):
    python main.py

    # Force simulation / mock mode:
    python main.py --mock --mock-count 5

    # Run with specific hardware settings:
    python main.py --camera 0 --model models/mobilenet_v2_ssd_classcan.tflite --port 8080

Open http://localhost:8080 or http://<pi-ip>:8080 in your browser.
"""

import argparse
import os
import threading
import time
import cv2

from config import Config
from comms.dashboard_server import DashboardServer
from comms.serial_bridge import SerialBridge
from detection.change_trigger import ChangeTrigger
from detection.detector import (
    Detector,
    DensityDetector,
    EnsembleDensityDetector,
    draw_hud_overlay,
    extract_zone_counts,
)
from detection.zone_reconciler import ZoneReconciler
from setup.startup import run_boot_sequence


def parse_args():
    cfg = Config()
    parser = argparse.ArgumentParser(description="CLASSCAN Pi 3B Main System and Server")
    parser.add_argument("--mock", action="store_true",
                        help="Force mock camera and detector simulation (no hardware required)")
    parser.add_argument("--camera", type=int, default=0,
                        help="OpenCV camera device index (default: 0)")
    parser.add_argument("--model", default=cfg.MODEL_PATH,
                        help=f"Path to box detector .tflite (default: {cfg.MODEL_PATH})")
    parser.add_argument("--density-model", default=cfg.DENSITY_MODEL_PATH,
                        help="Path to density-map .tflite (default: auto-detect float32/int8)")
    parser.add_argument("--port", type=int, default=cfg.DASHBOARD_PORT,
                        help=f"HTTP port for the dashboard (default: {cfg.DASHBOARD_PORT})")
    parser.add_argument("--host", default=cfg.DASHBOARD_HOST,
                        help=f"HTTP bind host (default: {cfg.DASHBOARD_HOST})")
    parser.add_argument("--conf", type=float, default=cfg.CONF_THRESHOLD,
                        help=f"Confidence threshold (default: {cfg.CONF_THRESHOLD})")
    parser.add_argument("--serial-port", default=cfg.SERIAL_PORT,
                        help=f"Serial port for ESP32 (default: {cfg.SERIAL_PORT})")
    parser.add_argument("--serial-baud", type=int, default=cfg.SERIAL_BAUD,
                        help=f"Serial baud rate (default: {cfg.SERIAL_BAUD})")
    parser.add_argument("--mock-count", type=int, default=4,
                        help="Initial student count in mock simulation (default: 4)")
    parser.add_argument("--skip-boot-check", action="store_true",
                        help="Skip the hardware self-test boot sequence entirely")
    return parser.parse_args()


def _send_light(serial_bridge, on: bool) -> None:
    """Send LIGHT_ON/LIGHT_OFF via SerialBridge (compatible with older SerialBridge too)."""
    if hasattr(serial_bridge, "send_light"):
        serial_bridge.send_light(on)
    else:
        serial_bridge.send_command("LIGHT_ON" if on else "LIGHT_OFF")


def main():
    args = parse_args()
    cfg = Config()

    # Override config with CLI options if provided
    cfg.MODEL_PATH         = args.model
    cfg.DENSITY_MODEL_PATH = args.density_model
    cfg.CONF_THRESHOLD     = args.conf
    cfg.DASHBOARD_HOST     = args.host
    cfg.DASHBOARD_PORT     = args.port
    cfg.SERIAL_PORT        = args.serial_port
    cfg.SERIAL_BAUD        = args.serial_baud

    # Hardware self-test
    if not args.mock and not args.skip_boot_check:
        if cfg.DENSITY_V5_PATH:
            boot_density_path  = cfg.DENSITY_V5_PATH
            boot_density_path2 = None
        elif cfg.ENSEMBLE_ROUND4_EP8_PATH and cfg.ENSEMBLE_STYLE_AUG_EP8_PATH:
            boot_density_path  = cfg.ENSEMBLE_ROUND4_EP8_PATH
            boot_density_path2 = cfg.ENSEMBLE_STYLE_AUG_EP8_PATH
        else:
            boot_density_path  = cfg.DENSITY_MODEL_PATH
            boot_density_path2 = None

        run_boot_sequence(
            camera_index=args.camera,
            model_path=cfg.MODEL_PATH,
            density_model_path=boot_density_path,
            density_model_path2=boot_density_path2,
            serial_port=cfg.SERIAL_PORT,
            serial_baud=cfg.SERIAL_BAUD,
        )

    print("=" * 60)
    print("  CLASSCAN - Pi 3B System Active")
    print("=" * 60)

    # 1. Initialize Subsystems

    # ── Headcount engine selection (priority order) ─────────────────────────
    # Priority 1: v5 single model (MAE=1.47, r=0.86) — fastest & most accurate
    # Priority 2: v4 ensemble (MAE=2.77, r=0.586) — superseded by v5
    # Priority 3: v4 single model (MAE=3.87) — legacy fallback
    # Priority 4: none — box detector count only (HUD visual, low accuracy)
    density_detector = None
    if cfg.DENSITY_V5_PATH:
        print("[CLASSCAN] Primary Headcount AI: classcan_v5_final.tflite")
        print("           MAE=1.47, r=0.86, within +/-2=72% (5-clip leave-one-out holdout)")
        density_detector = DensityDetector(
            model_path=cfg.DENSITY_V5_PATH,
            camera_index=args.camera,
            force_mock=args.mock,
            mock_count=args.mock_count,
            density_threshold=cfg.DENSITY_V5_THRESHOLD,  # 0.0 — v5 uses Count L1 (no threshold)
            exclusion_masks=getattr(cfg, "ZONE_EXCLUSION_MASKS", None),
            max_capacity=getattr(cfg, "MAX_ROOM_CAPACITY", None),
            linear_calibration=getattr(cfg, "LINEAR_CALIBRATION", None),
            native_roi_crop=getattr(cfg, "NATIVE_ROI_CROP", None),
        )
    elif cfg.ENSEMBLE_ROUND4_EP8_PATH and cfg.ENSEMBLE_STYLE_AUG_EP8_PATH:
        print("[CLASSCAN] Headcount AI: v4 ensemble (v5 not found, using fallback)")
        print("           MAE=2.77, r=0.586. For best accuracy, add classcan_v5_final.tflite to models/")
        density_detector = EnsembleDensityDetector(
            round4_ep8_path=cfg.ENSEMBLE_ROUND4_EP8_PATH,
            style_aug_ep8_path=cfg.ENSEMBLE_STYLE_AUG_EP8_PATH,
            camera_index=args.camera,
            force_mock=args.mock,
            mock_count=args.mock_count,
            density_threshold=cfg.DENSITY_THRESHOLD,  # suppress background density-map noise
            exclusion_masks=getattr(cfg, "ZONE_EXCLUSION_MASKS", None),
            max_capacity=getattr(cfg, "MAX_ROOM_CAPACITY", None),
            linear_calibration=getattr(cfg, "LINEAR_CALIBRATION", None),
            native_roi_crop=getattr(cfg, "NATIVE_ROI_CROP", None),
        )
    elif cfg.DENSITY_MODEL_PATH:
        print("[CLASSCAN] Headcount AI: v4 single density model (legacy fallback)")
        print(f"           To enable v5: add classcan_v5_final.tflite to models/")
        density_detector = DensityDetector(
            model_path=cfg.DENSITY_MODEL_PATH,
            camera_index=args.camera,
            force_mock=args.mock,
            mock_count=args.mock_count,
            density_threshold=cfg.DENSITY_THRESHOLD,  # suppress background density-map noise
            exclusion_masks=getattr(cfg, "ZONE_EXCLUSION_MASKS", None),
            max_capacity=getattr(cfg, "MAX_ROOM_CAPACITY", None),
            linear_calibration=getattr(cfg, "LINEAR_CALIBRATION", None),
            native_roi_crop=getattr(cfg, "NATIVE_ROI_CROP", None),
        )
    else:
        print("[CLASSCAN] WARNING: No density model found. Headcount will use box detector count.")
        print("           Add classcan_v5_final.tflite to models/ for best accuracy (MAE=1.47).")
        print("           Fallbacks: classcan_density_round4_ep8.tflite + style_aug_ep8.tflite (ensemble)")
        print("           Or:        classcan_density_float32.tflite (legacy single-model)")

    # Secondary box detector: bounding boxes for HUD overlay
    # Share the camera already opened by density_detector — V4L2 only allows
    # one exclusive open per device, so Detector must reuse the same handle.
    detector = Detector(
        model_path=cfg.MODEL_PATH,
        conf_threshold=cfg.CONF_THRESHOLD,
        camera_index=args.camera,
        force_mock=args.mock,
        mock_count=args.mock_count,
        shared_cap=density_detector.cap if density_detector is not None else None,
    )
    trigger    = ChangeTrigger(threshold=cfg.CHANGE_THRESHOLD)
    reconciler = ZoneReconciler(
        zone_names=list(cfg.ZONE_POSITIONS.keys()),
        max_room_capacity=getattr(cfg, "MAX_ROOM_CAPACITY", None),
        max_zone_capacity=getattr(cfg, "MAX_ZONE_CAPACITY", None),
        hysteresis_delta=getattr(cfg, "COUNT_HYSTERESIS_DELTA", 0.6),
    )

    serial_bridge = SerialBridge(port=cfg.SERIAL_PORT, baud=cfg.SERIAL_BAUD)
    dashboard     = DashboardServer(host=cfg.DASHBOARD_HOST, port=cfg.DASHBOARD_PORT)

    # 4-Zone Accumulator state (Option B: full-room coverage without blind spots)
    accumulated_zones = {
        "Q1": 0,
        "Q2": 0,
        "Q3": 0,
        "Q4": 0,
    }

    # Zone scan status tracking (exposed to dashboard)
    current_scan_zone    = None   # e.g. "Q1" ... "Q4"; None while moving between zones
    zone_inference_pending = False  # True after zone_ready received, False after inference done
    cycle_complete            = False  # True for one loop when all 4 zones scanned
    _zones_scanned_this_cycle: set  = set()  # zones done in current cycle
    _trial_log_path           = "trial_log.csv"  # appended every full scan cycle

    # ── Boot commands ─────────────────────────────────────────────────────────
    # SerialBridge.__init__ already waited 2 s for the ESP32 DTR-reset to
    # settle, so these are guaranteed to arrive after the bootloader exits.
    if serial_bridge.is_connected:
        if cfg.MODE == "ZONE_CHECK":
            serial_bridge.send_command("MODE_ZONE")
            serial_bridge.send_zones(accumulated_zones, 0, active="Q1")
            print("[CLASSCAN] Boot commands sent → MODE_ZONE (Option B: 4-Zone Accumulator), total=0")
        else:
            serial_bridge.send_command(f"MODE_{cfg.MODE}")
            serial_bridge.send_count(0)
            print(f"[CLASSCAN] Boot commands sent → MODE_{cfg.MODE}, count=0")

    last_count       = -1   # -1 sentinel forces first inference result (even 0) to LCD
    last_zone_counts = None
    last_check_time = time.time()
    last_fps_time   = time.time()
    current_fps     = 0.0
    _last_frame_count     = -1  # tracks ThreadedCamera.frame_count to skip duplicate frames
    _fps_frame_count_ref  = 0   # camera frame_count snapshot at last FPS measurement window

    source_tag = "SIMULATED" if detector.is_mock else "HARDWARE"

    # ── Watchdog state ────────────────────────────────────────────────────────
    # Tracks health of camera, AI inference, and serial link so the dashboard
    # can show alerts when something stops responding.
    _WD_AI_TIMEOUT     = 15.0  # seconds — flag AI as down if no successful inference
    _WD_CAMERA_TIMEOUT = 5.0   # seconds — flag camera as down if no valid frame
    _wd_last_inference = time.time()  # updated after each successful inference cycle
    _wd_last_frame     = time.time()  # updated whenever a non-None frame is captured

    # Camera-based illumination tracking (replaces removed ESP32 LDR)
    frame_brightness       = None  # Latest mean grayscale pixel luminance (0-255)
    _last_brightness_check = 0.0
    _last_light_change     = 0.0
    manual_light_override  = None  # None = Auto, True/False = Manual dashboard override


    print("-" * 60)
    print(f"[CLASSCAN] Dashboard live: http://{cfg.DASHBOARD_HOST}:{cfg.DASHBOARD_PORT}")
    print(f"[CLASSCAN] Video stream:   http://{cfg.DASHBOARD_HOST}:{cfg.DASHBOARD_PORT}/stream")
    print("-" * 60)
    print("Press Ctrl-C to stop.\n")

    # ---- Inference background thread ----------------------------------------
    #
    # ROOT CAUSE OF SYNC LAG (fixed here):
    #   TFLite ensemble inference takes ~700 ms - 1 s+ on the Pi 3B.
    #   Running it synchronously in the main loop blocked frame capture for
    #   that entire duration. The MJPEG stream thread was re-sending the same
    #   stale annotated frame during that window, making video appear frozen
    #   and detection boxes look "late" relative to live motion.
    #
    # FIX - producer/consumer split:
    #   Main loop         : grabs fresh frame -> annotates with last inference
    #                       boxes -> pushes to stream. Runs at full camera rate
    #                       (~30 Hz, limited by LOOP_SLEEP=0.033 s). Never
    #                       blocks on AI inference.
    #   InferenceWorker   : waits for a frame, runs detector.detect() and
    #                       density_detector.predict(), writes results atomically.
    #
    # Synchronisation:
    #   _infer_trigger (Event) - main sets to hand a frame to the worker
    #   _infer_busy    (Event) - worker sets while inference is running
    #   _stop_flag     (Event) - main sets on shutdown
    #   _infer_lock    (Lock)  - guards _result dict reads/writes
    #   _pending_frame (list)  - [frame] passed from main to worker

    _infer_lock         = threading.Lock()
    _infer_trigger      = threading.Event()
    _infer_busy         = threading.Event()
    _stop_flag          = threading.Event()
    _pending_frame_lock = threading.Lock()
    _pending_frame      = [None]  # list wrapper avoids closure rebind issues
    _pending_zone_req   = [None]  # zone identifier (e.g. 'Q1') if triggered for a quadrant scan

    # Shared inference results - worker writes, main loop reads
    _result = {
        "detections":       [],
        "count":            0,
        "zone_counts":      dict(accumulated_zones),
        "density_map":      None,  # latest 104x104 float32 density map for dashboard heatmap
        "completed_zone":   None,  # set when a quadrant finishes scanning
    }

    def _inference_worker():
        """
        Daemon thread: sits idle between detection cycles.
        When the main loop posts a frame (_infer_trigger), runs full TFLite
        inference and writes results to _result under _infer_lock.
        """
        nonlocal _wd_last_inference
        while not _stop_flag.is_set():
            # Block until main loop signals (1-second timeout to re-check _stop_flag)
            triggered = _infer_trigger.wait(timeout=1.0)
            if not triggered:
                continue

            _infer_trigger.clear()
            _infer_busy.set()

            with _pending_frame_lock:
                frame = _pending_frame[0]
                target_zone = _pending_zone_req[0]

            if frame is None:
                _infer_busy.clear()
                continue

            try:
                # Camera orientation: if mounted ceiling-down (CAMERA_FLIP=True),
                # flip frame so the neural network sees students right-side up!
                if getattr(cfg, "CAMERA_FLIP", False):
                    infer_frame = cv2.flip(frame, -1)
                else:
                    infer_frame = frame

                # 1. Primary AI Engine: v5 Density Model
                if density_detector:
                    # Zone mode: 3-shot median to suppress single-frame outliers
                    if cfg.MODE == "ZONE_CHECK" and target_zone:
                        result = density_detector.predict_multicapture(
                            [infer_frame, infer_frame, infer_frame],
                            zone_name=target_zone,
                        )
                    else:
                        result = density_detector.predict(infer_frame)
                    raw_sum = result.get("calibrated_sum", result["raw_sum"])
                    d_map = result.get("density_map")

                    if cfg.MODE == "ZONE_CHECK" and target_zone:
                        # Option B: 4-Quadrant Accumulator
                        q_count = max(0, round(raw_sum))
                        accumulated_zones[target_zone] = q_count
                        total_count = sum(accumulated_zones.values())
                        total_count = reconciler.clip_capacity(total_count)
                        new_count = total_count
                        new_zone_counts = dict(accumulated_zones)
                        completed_zone = target_zone
                    else:
                        # Sweep / single-frame mode fallback
                        with _infer_lock:
                            prev_count = _result["count"]
                        density_count = reconciler.apply_hysteresis(raw_sum, prev_count)
                        density_count = reconciler.clip_capacity(density_count)
                        new_count = density_count
                        new_zone_counts = extract_zone_counts(d_map, new_count, camera_flip=False)
                        completed_zone = None
                else:
                    result = {}
                    d_map = None
                    new_detections = detector.detect(infer_frame)
                    new_count = reconciler.clip_capacity(len(new_detections))
                    new_zone_counts = detector.detect_zones(infer_frame, cfg.ZONE_POSITIONS)
                    completed_zone = None

                # 2. Secondary Box Detector: for HUD video overlay boxes only
                new_detections = detector.detect(infer_frame)

                with _infer_lock:
                    _result["detections"]     = new_detections
                    _result["count"]          = new_count
                    _result["zone_counts"]    = new_zone_counts
                    _result["density_map"]    = d_map  # for dashboard heatmap overlay
                    _result["completed_zone"] = completed_zone
                _wd_last_inference = time.time()  # watchdog: mark AI healthy

            except Exception as exc:
                print(f"[CLASSCAN][InferenceWorker] Error: {exc}")
            finally:
                _infer_busy.clear()

    worker_thread = threading.Thread(
        target=_inference_worker, daemon=True, name="InferenceWorker")
    worker_thread.start()

    motion_active        = False
    motion_active_until  = 0.0
    initial_infer_queued = False
    latest_density_map   = None  # last density map from AI worker, forwarded to dashboard
    _prev_lcd_sig        = None

    try:
        while True:
            loop_start_time = time.time()
            admin_state = dashboard.get_admin_state()
            detection_paused = bool(admin_state.get("pause_detection", False))
            if detection_paused:
                _wd_last_inference = time.time()
            # 2. Grab Frame — only process if a genuinely new frame arrived from sensor.
            # ThreadedCamera.frame_count increments on each new capture; comparing it
            # here avoids pushing duplicate frames at 30Hz to a 15 FPS camera, which
            # was the root cause of choppy/stuttery MJPEG video.
            _cam = detector.cap  # ThreadedCamera itself
            _new_frame_count = getattr(_cam, "frame_count", _last_frame_count + 1)
            frame = detector.capture_frame()
            is_new_frame = _new_frame_count != _last_frame_count
            if is_new_frame:
                _last_frame_count = _new_frame_count
            if frame is not None:
                _wd_last_frame = time.time()  # watchdog: mark camera healthy
                # Camera-based ambient brightness check (throttled to 1 Hz)
                _now_b = time.time()
                if is_new_frame and (_now_b - _last_brightness_check >= 1.0):
                    _last_brightness_check = _now_b
                    frame_brightness = float(
                        (cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame).mean()
                    )
                    if getattr(cfg, "AUTO_ILLUMINATION_ENABLED", True) and manual_light_override is None:
                        _cur_light = serial_bridge.get_illumination()
                        _thresh = getattr(cfg, "BRIGHTNESS_DIM_THRESHOLD", 55.0)
                        _hyst = getattr(cfg, "BRIGHTNESS_HYSTERESIS", 15.0)
                        _hold_s = getattr(cfg, "BRIGHTNESS_MIN_HOLD_S", 10.0)
                        if (_now_b - _last_light_change) >= _hold_s:
                            if not _cur_light and frame_brightness < (_thresh - _hyst / 2.0):
                                _send_light(serial_bridge, True)
                                _last_light_change = _now_b
                                print(f"[CLASSCAN][Light] Camera dim ({frame_brightness:.1f}/255) -> LIGHT_ON")
                            elif _cur_light and frame_brightness > (_thresh + _hyst):
                                _send_light(serial_bridge, False)
                                _last_light_change = _now_b
                                print(f"[CLASSCAN][Light] Camera bright ({frame_brightness:.1f}/255) -> LIGHT_OFF")
            esp_state = serial_bridge.get_state()  # "idle" | "moving"

            # 3. FPS — measured from ThreadedCamera.frame_count delta over the
            #    elapsed window, not from main-loop iterations. If the camera
            #    delivers multiple frames between loop ticks (camera rate > loop rate)
            #    the old iteration counter would undercount; frame_count sees every
            #    frame the sensor produced regardless of main-loop speed.
            elapsed_fps = time.time() - last_fps_time
            if elapsed_fps >= 1.0:
                _cam_fc_now          = getattr(_cam, "frame_count", _fps_frame_count_ref)
                current_fps          = max(0.0, (_cam_fc_now - _fps_frame_count_ref) / elapsed_fps)
                _fps_frame_count_ref = _cam_fc_now
                last_fps_time        = time.time()

            # 4. Schedule next inference pass when worker is idle
            worker_idle = not _infer_busy.is_set() and not _infer_trigger.is_set()

            # Poll for quadrant ready signal from ESP32
            ready_zone = serial_bridge.get_ready_zone()

            # Mock simulation of quadrant progression if serial is unavailable (desktop testing)
            if serial_bridge._is_mock and cfg.MODE == "ZONE_CHECK":
                if time.time() - last_check_time >= 3.0:
                    mock_quadrants = ["Q1", "Q2", "Q3", "Q4"]
                    _mock_q_idx = getattr(main, "_mock_q_idx", 0)
                    ready_zone = mock_quadrants[_mock_q_idx]
                    main._mock_q_idx = (_mock_q_idx + 1) % len(mock_quadrants)

            if frame is not None and worker_idle and not detection_paused:
                if cfg.MODE == "ZONE_CHECK":
                    if ready_zone is not None:
                        last_check_time = time.time()
                        current_scan_zone    = ready_zone
                        zone_inference_pending = True
                        with _pending_frame_lock:
                            _pending_frame[0] = frame.copy()
                            _pending_zone_req[0] = ready_zone
                        _infer_trigger.set()
                else:
                    # Continuous sweep mode fallback
                    if is_new_frame:
                        significant_change = trigger.check(frame)
                        if significant_change:
                            motion_active_until = time.time() + 2.0
                    motion_active = time.time() < motion_active_until
                    heartbeat_due = (time.time() - last_check_time) >= cfg.HEARTBEAT_INTERVAL

                    if not initial_infer_queued or motion_active or heartbeat_due:
                        initial_infer_queued = True
                        last_check_time = time.time()
                        with _pending_frame_lock:
                            _pending_frame[0] = frame.copy()
                            _pending_zone_req[0] = None
                        _infer_trigger.set()
            motion_active = (time.time() < motion_active_until) if cfg.MODE != "ZONE_CHECK" else False

            # 5. Read the most recently completed inference results (non-blocking)
            with _infer_lock:
                detections          = _result["detections"]
                new_count           = _result["count"]
                zone_counts         = _result["zone_counts"]
                latest_density_map  = _result["density_map"]
                just_completed_zone = _result["completed_zone"]
                _result["completed_zone"] = None

            # Handshake with ESP32 when a quadrant finishes scanning
            if just_completed_zone is not None and cfg.MODE == "ZONE_CHECK":
                last_count = new_count
                last_zone_counts = dict(zone_counts) if zone_counts else None
                zone_inference_pending = False          # inference done for this zone
                _zones_scanned_this_cycle.add(just_completed_zone)
                cycle_complete = len(_zones_scanned_this_cycle) >= 4
                if cycle_complete:
                    import csv as _csv
                    _ts = time.strftime("%Y-%m-%d %H:%M:%S")
                    _row = [_ts, last_count,
                            zone_counts.get("Q1", 0), zone_counts.get("Q2", 0),
                            zone_counts.get("Q3", 0), zone_counts.get("Q4", 0)]
                    try:
                        _write_hdr = not os.path.exists(_trial_log_path)
                        with open(_trial_log_path, "a", newline="") as _lf:
                            _cw = _csv.writer(_lf)
                            if _write_hdr:
                                _cw.writerow(["timestamp", "total", "Q1", "Q2", "Q3", "Q4"])
                            _cw.writerow(_row)
                        print(f"[CLASSCAN][TrialLog] Cycle done: Total={last_count} | {zone_counts}")
                    except Exception as _le:
                        print(f"[CLASSCAN][TrialLog] Write error: {_le}")
                if admin_state.get("count_mode") != "manual":
                    serial_bridge.send_zones(zone_counts, last_count, active=just_completed_zone)
                serial_bridge.send_command("NEXT_ZONE")
                print(f"[CLASSCAN][ZoneAccumulator] Scanned {just_completed_zone} -> Zone: {zone_counts[just_completed_zone]} | Total: {last_count}")
            elif cfg.MODE == "SWEEP" and new_count != last_count:
                last_count = new_count
                if admin_state.get("count_mode") != "manual":
                    serial_bridge.send_count(last_count)
                print(f"[CLASSCAN] Headcount updated -> {last_count}")

            # Resolve public count/zones (AI auto vs admin manual override)
            if admin_state.get("count_mode") == "manual":
                effective_count = int(admin_state.get("manual_count", 0))
                manual_zones = admin_state.get("manual_zones")
                effective_zones = dict(manual_zones) if isinstance(manual_zones, dict) else zone_counts
            else:
                effective_count = last_count
                effective_zones = zone_counts

            # Sync ESP32 LCD when manual override changes or when returning to auto
            _lcd_sig = (
                admin_state.get("count_mode"),
                effective_count,
                tuple(sorted(effective_zones.items())) if isinstance(effective_zones, dict) else None,
            )
            if _lcd_sig != _prev_lcd_sig:
                _was_manual = _prev_lcd_sig is not None and _prev_lcd_sig[0] == "manual"
                _is_manual = admin_state.get("count_mode") == "manual"
                if _prev_lcd_sig is not None and (_is_manual or _was_manual):
                    if cfg.MODE == "ZONE_CHECK" and effective_zones:
                        serial_bridge.send_zones(effective_zones, effective_count)
                    else:
                        serial_bridge.send_count(effective_count)
                _prev_lcd_sig = _lcd_sig

            # Cap boxes to last_count (top-N by confidence) only when Boxes mode is Auto
            if detections and last_count > 0 and len(detections) > last_count:
                detections = sorted(detections, key=lambda d: d["score"], reverse=True)[:last_count]

            # 5a. Watchdog — build health report for dashboard
            _now = time.time()
            _wd_camera_ok = (_now - _wd_last_frame)     < _WD_CAMERA_TIMEOUT
            _wd_ai_ok     = (_now - _wd_last_inference) < _WD_AI_TIMEOUT
            _wd_serial_ok = not serial_bridge._is_mock
            _wd_alerts = []
            if not _wd_camera_ok:
                _wd_alerts.append("Camera disconnected or not responding")
            if not _wd_ai_ok:
                _wd_alerts.append("AI inference stalled — no result in >15 s")
            if not _wd_serial_ok:
                _wd_alerts.append("ESP32 serial not connected (simulated mode)")
            watchdog_status = {
                "camera":       _wd_camera_ok,
                "ai":           _wd_ai_ok,
                "serial":       _wd_serial_ok,
                "illumination": serial_bridge.get_illumination(),
                "brightness":   round(frame_brightness, 1) if frame_brightness is not None else None,
                "light_mode":   "MANUAL" if manual_light_override is not None else "AUTO",
                "alerts":       _wd_alerts,
            }

            # 6. Annotate and Push Frame to Dashboard.
            #    Only push when a new frame is available — avoids flooding the MJPEG
            #    stream with duplicate frames when the loop outruns the camera.
            if frame is not None and is_new_frame:
                top_conf = max((d["score"] for d in detections), default=0.0)

                # Camera 180 deg rotation (ceiling-down mount)
                if getattr(cfg, 'CAMERA_FLIP', False):
                    display_frame = cv2.flip(frame, -1)
                else:
                    display_frame = frame

                # Provide clean unannotated upright frame to private admin box editor (/stream_raw)
                dashboard.set_raw_frame(display_frame)

                # Choose detections for public stream: Auto AI vs Published Manual Boxes
                # (admin draft_boxes are NEVER used here until published!)
                if admin_state.get("boxes_mode") == "manual":
                    display_detections = [
                        {"box": tuple(b), "score": 1.0, "label": "head"}
                        for b in admin_state.get("published_boxes", [])
                    ]
                else:
                    display_detections = detections

                annotated_frame = draw_hud_overlay(
                    display_frame, display_detections, fps=current_fps, mode_str=cfg.MODE,
                    source_tag=source_tag, count=effective_count,
                )

                pan_pct = serial_bridge.get_pan_pct()
                pan_moving = serial_bridge.get_pan_moving()
                quadrant = min(4, max(1, int(pan_pct // 25) + 1))

                dashboard.push(
                    count=effective_count,
                    frame=annotated_frame,
                    fps=current_fps,
                    top_conf=top_conf,
                    zones=effective_zones,
                    mode=cfg.MODE,
                    motion=motion_active,
                    watchdog=watchdog_status,
                    pan_pct=pan_pct,
                    pan_moving=pan_moving,
                    quadrant=quadrant,
                    density_map=latest_density_map,
                    scan_zone=current_scan_zone,
                    scan_pending=zone_inference_pending,
                    cycle_complete=cycle_complete,
                    brightness=frame_brightness,
                )
                if cycle_complete:
                    cycle_complete = False
                    _zones_scanned_this_cycle.clear()

            # 7. Handle Inbound Dashboard Commands
            while (cmd := dashboard.poll_command()) is not None:
                print(f"[CLASSCAN] Command received from dashboard: {cmd}")
                if isinstance(cmd, dict):
                    ctype = cmd.get("type")
                    if ctype == "servo":
                        serial_bridge.send_servo_speed(
                            cmd.get("pan", 90),
                            tilt=cmd.get("tilt", 30),
                            duration_ms=cmd.get("duration_ms", 0),
                        )
                    elif ctype == "servo_angle":
                        serial_bridge.send_servo_angle(
                            cmd.get("pan_angle", 90),
                            tilt_angle=cmd.get("tilt_angle", 30),
                            speed=cmd.get("speed", 155),
                        )
                    elif ctype == "sync_manual_count":
                        _prev_lcd_sig = None
                    continue

                if cmd == "LIGHT_ON":
                    manual_light_override = True
                    _send_light(serial_bridge, True)
                elif cmd == "LIGHT_OFF":
                    manual_light_override = False
                    _send_light(serial_bridge, False)
                elif cmd == "LIGHT_AUTO":
                    manual_light_override = None
                else:
                    serial_bridge.send_command(cmd)
                if cmd == "MODE_SWEEP":
                    cfg.MODE = "SWEEP"
                    serial_bridge.send_count(effective_count)
                elif cmd == "MODE_ZONE":
                    cfg.MODE = "ZONE_CHECK"
                    if effective_zones:
                        serial_bridge.send_zones(effective_zones, effective_count)
                elif cmd == "RESCAN":
                    for _zk in accumulated_zones:
                        accumulated_zones[_zk] = 0
                    _zones_scanned_this_cycle.clear()
                    current_scan_zone = None
                    zone_inference_pending = False
                    cycle_complete = False
                    serial_bridge.send_zones(accumulated_zones, 0)
                    print("[CLASSCAN] RESCAN triggered - zone accumulator reset")

            # Dynamic loop pacing: when a new frame is processed, sleep just enough
            # to hit target 30 FPS without artificial delay.
            # If no new frame arrived, sleep briefly (5ms) to yield CPU to background threads.
            if is_new_frame:
                loop_elapsed = time.time() - loop_start_time
                target_period = 1.0 / 30.0  # target 30 FPS
                sleep_time = max(0.002, target_period - loop_elapsed)
                time.sleep(sleep_time)
            else:
                time.sleep(0.005)

    except KeyboardInterrupt:
        print("\n[CLASSCAN] Shutting down gracefully...")
    finally:
        _stop_flag.set()
        _infer_trigger.set()            # unblock the worker if it is waiting
        worker_thread.join(timeout=3.0)
        serial_bridge.close()
        dashboard.close()
        detector.release()
        if density_detector:
            density_detector.release()
        print("[CLASSCAN] Stopped.")


if __name__ == "__main__":
    main()
