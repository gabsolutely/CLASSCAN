# CLASSCAN — Calibration Procedure & Field Commissioning Guide

This document outlines the step-by-step physical and software calibration workflow required after mounting the CLASSCAN turret in a target classroom.

---

## 1. Physical Mounting & Mechanical Alignment

```
       [Ceiling Baseplate]
             │
             ├── Pan Servo (MG90S) — 0° to 180° Horizontal
             │      │
             │      └── Tilt Servo (MG90S) — 0° to 60° Downward Pitch
             │             │
             │             └── OV4689 Camera + LED Illumination Module
             ▼
      [Classroom Center @ 2.5m – 3.0m Elevation]
```

1. **Mounting Location:**
   - Install the turret baseplate at the geographic center or front-center of the classroom ceiling.
   - Recommended ceiling height: **2.5 meters to 3.0 meters** above finished floor level.
2. **Mechanical Zero Alignment:**
   - Before securing servo horns, command both servos to their default zero positions:
     - **Pan Servo:** Set to $90^\circ$ (center facing forward toward the back of the classroom).
     - **Tilt Servo:** Set to $30^\circ$ (pointing downward at a $30^\circ$ angle from horizontal).
   - Fasten the servo horns ensuring the camera lens points directly along the classroom center line.

---

## 2. Pan/Tilt Quadrant Angle Calibration

The classroom is divided into four spatial quadrants:
- **Quadrant 1 (Q1):** Front-Left Seating
- **Quadrant 2 (Q2):** Front-Right Seating
- **Quadrant 3 (Q3):** Rear-Right Seating
- **Quadrant 4 (Q4):** Rear-Left Seating

```
┌─────────────────────────┬─────────────────────────┐
│       QUADRANT 1        │       QUADRANT 2        │
│       (Front-Left)      │       (Front-Right)     │
│   Pan: 0° | Tilt: 35°   │   Pan: 60° | Tilt: 35°  │
├─────────────────────────┼─────────────────────────┤
│       QUADRANT 4        │       QUADRANT 3        │
│       (Rear-Left)       │       (Rear-Right)      │
│   Pan: 180° | Tilt: 25° │   Pan: 120° | Tilt: 25° │
└─────────────────────────┴─────────────────────────┘
                   [TURRET ORIGIN]
```

### Calibration Steps:
1. Open the wireless dashboard on a laptop connected to the turret's Wi-Fi network: `http://<pi-ip>:8080`.
2. Switch the system to **ZONE_CHECK** mode.
3. Observe the camera field of view for each quadrant dwell position.
4. If a quadrant is misaligned, update the coordinate lookup table in `src/esp32/include/servo_controller.h`:
   ```cpp
   static const ZoneEntry ZONE_TABLE[] = {
       {"Q1",  75, 35},   // {Zone Name, Pan Continuous Speed, Tilt Angle Deg}
       {"Q2", 105, 35},
       {"Q3", 105, 25},
       {"Q4",  75, 25},
   };
   ```
5. Update the corresponding zone dictionary in `src/pi/config.py`:
   ```python
   ZONE_POSITIONS = {
       "Q1": (0,   30),
       "Q2": (90,  30),
       "Q3": (180, 30),
       "Q4": (270, 30),
   }
   ```
6. Re-flash the ESP32 via `pio run -t upload` and restart the Pi service.

> [!TIP]
> **Rapid Servo & Display Verification:** You can verify the pan/tilt bracket and LCD without running the full vision pipeline by running:
> ```bash
> python scripts/hardware_verify.py --test-servos    # Test servo positioning
> python scripts/hardware_verify.py --test-lcd       # Test LCD headcount display
> python scripts/hardware_verify.py --interactive    # Interactive manual turret control
> ```

---

## 3. Camera-Based Illumination Threshold Calibration

Scene brightness is measured directly from the OV4689 camera feed (`cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean()`, range `0–255`), removing the need for a separate external LDR circuit.

### Calibration Steps:
1. Observe the **Camera Luma** readout in the web dashboard during **Normal Daytime Lighting** (classroom fluorescent lights ON + natural daylight).
2. Observe the **Camera Luma** readout during **Dim / Evening Conditions** (lights OFF or overcast).
3. Adjust the thresholds in `src/pi/config.py`:
   ```python
   AUTO_ILLUMINATION_ENABLED = True
   BRIGHTNESS_DIM_THRESHOLD  = 55.0   # Mean luma (0-255) below which LIGHT_ON triggers
   BRIGHTNESS_HYSTERESIS     = 15.0   # Dead-band preventing on/off oscillation
   BRIGHTNESS_MIN_HOLD_S     = 10.0   # Minimum seconds between automatic toggles
   ```
4. **Verification:** Darken the room or cover the lens briefly. Verify that the Pi sends `LIGHT_ON` and the ESP32 activates GPIO 25 (`IRLZ44N` MOSFET + 5V COB LED bar), then turns OFF (`LIGHT_OFF`) after ambient lighting returns.

---

## 4. Frame Change-Trigger Sensitivity Calibration

The `ChangeTrigger` module computes the normalized mean absolute difference between consecutive video frames to detect movement (students entering, leaving, or changing seats).

### Calibration Steps:
1. In `src/pi/config.py`, locate the change threshold constant:
   ```python
   CHANGE_THRESHOLD = 0.008  # Default: 0.8% normalized mean frame difference
   ```
2. **Sensitivity Guidelines:**
   - **Decrease threshold (`0.08 – 0.12`):** Increases sensitivity. Use if subtle student movements or single-person entry is missed.
   - **Increase threshold (`0.18 – 0.25`):** Decreases sensitivity. Use if fluctuating ceiling fan shadows, window curtain breeze, or fluorescent light hum cause spurious re-detections.
3. Test by having a person walk into the room. Verify on the dashboard console that a re-detection is triggered immediately without waiting for the 10-second heartbeat timer.

---

## 5. Zone Reconciler Tolerance Tuning

The `ZoneReconciler` verifies that the sum of quadrant counts matches the full-room count within a configurable tolerance.

1. In `src/pi/config.py` / `src/pi/main.py`:
   ```python
   reconciler = ZoneReconciler(zone_names=["Q1", "Q2", "Q3", "Q4"], tolerance=1)
   ```
2. **Tolerance Rules:**
   - `tolerance = 1`: Standard for 30–50 seat classrooms. Accommodates 1 student sitting on the visual boundary between two quadrants.
   - `tolerance = 2`: Recommended for large lecture halls with wider field overlap.

---

## 6. Camera Exposure & Gain Calibration (OV4689 / V4L2)

Under standard fluorescent or diffuse indoor classroom lighting, the OV4689 sensor's default hardware auto-exposure (AEC) tends to underexpose frames. After systematic sweeping, the root cause was identified as the **gamma control**, not exposure or gain.

### Key Finding: Default Gamma Crushes Image
- Default `gamma=110` produces completely black images regardless of exposure or gain values.
- Setting `gamma=300` (the maximum tested) was the critical fix.
- Once gamma is corrected, brightness becomes manageable with normal exposure/gain values.

### Known-Good Baseline Configuration:
```bash
# Disable auto-exposure:
v4l2-ctl -d /dev/video0 -c auto_exposure=1

# Confirmed working baseline (640x480 MJPEG @ 30 FPS):
v4l2-ctl -d /dev/video0 -c exposure_time_absolute=500
v4l2-ctl -d /dev/video0 -c gain=192
v4l2-ctl -d /dev/video0 -c brightness=64
v4l2-ctl -d /dev/video0 -c gamma=300
```

> **Note:** Brightness is acceptable at this baseline. The remaining calibration task is color/white-balance — the image at these settings is correctly bright but gray/desaturated. Next step is a narrow sweep around this neighbourhood (exposure ~300–700, gain ~128–220, brightness ~32–64, gamma ~250–300) specifically targeting white-balance and color controls.

### V4L2 Parameter Tuning:
1. List available camera controls on `/dev/video0`:
   ```bash
   v4l2-ctl -d /dev/video0 -l
   ```
2. Disable auto-exposure to switch to manual control:
   ```bash
   # 1 = Manual Mode, 3 = Aperture Priority / Auto
   v4l2-ctl -d /dev/video0 -c auto_exposure=1
   ```
3. Apply the known-good baseline and verify:
   ```bash
   v4l2-ctl -d /dev/video0 -c exposure_time_absolute=500
   v4l2-ctl -d /dev/video0 -c gain=192
   v4l2-ctl -d /dev/video0 -c brightness=64
   v4l2-ctl -d /dev/video0 -c gamma=300
   ```
4. Verify image brightness using the test tool:
   ```bash
   python scripts/camera_verify.py --camera-only --save-raw
   ```
   Inspect `camera_raw_test.jpg` to confirm heads and desk rows are cleanly visible.

---

## 7. Field Commissioning Checklist

| Step | Verification Task | Expected Result | Pass/Fail |
|:---:|---|---|:---:|
| **1** | Power-on initialization | Pi 3B boots headless; ESP32 initializes servos to home ($90^\circ, 30^\circ$) | [ ] |
| **2** | Network resilience | Wi-Fi power-save disabled; watchdog active; SSH connectivity stable | [ ] |
| **3** | Serial communication link | ESP32 reports `{"type":"state","value":"idle"}` to Pi over USB serial | [ ] |
| **4** | Camera & exposure check | OV4689 active at `/dev/video0`; exposure tuned for indoor classroom lux | [ ] |
| **5** | Web dashboard connectivity | Browser loads `http://<pi-ip>:8080`, live MJPEG stream is active | [ ] |
| **6** | Auto illumination trigger | Dimming room drops camera luma below threshold; Pi sends `LIGHT_ON` and LED array activates | [ ] |
| **7** | Continuous sweep mode | Turret smoothly sweeps between $0^\circ$ and $180^\circ$ pan | [ ] |
| **8** | Zone mode step & dwell | Turret cycles through Q1 $\to$ Q2 $\to$ Q3 $\to$ Q4, dwelling 800ms at each | [ ] |
| **9** | Real-time detection accuracy | Seated test students in Q1–Q4 detected with bounding boxes and HUD count | [ ] |
| **10** | LCD2004 Display update | LCD2004 20×4 (I2C: GPIO 21 SDA / GPIO 22 SCL, PCF8574 addr 0x27) displays current headcount on row 2 | [ ] |

