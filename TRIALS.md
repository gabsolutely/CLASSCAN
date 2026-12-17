# CLASSCAN — Trial Log

Records of physical build trials aligned with **Thesis Chapter 3, Table 3.1 (Description of Experimental Trials)**, including observed failures, fixes applied, and observer evaluation scores.

---

## Thesis Chapter 3 · Table 3.1 Summary

| Trial | Physical Build & Setup (Table 3.1) | Key Findings / Issues | Avg. Observer Rating |
|---|---|---|---:|
| **Trial 1** | Breadboard prototype, exposed wiring, **no casing/enclosure** | LCD lit up blank (deferred to dashboard); continuous sweep inference caused motion blur; slice counts overwrote room total; `D12` boot-pin risk flagged | — *(Bringup baseline)* |
| **Trial 2** | Prototype **held together by tape**; servos turned **manually by hand** (servo wiring not permanently fixed in place); LCD and servo/camera rig **temporarily taped to the enclosure**; **camera fed upside-down images** to the AI | Upside-down orientation dropped detections by **~40%** (measured ~42% loss, e.g., 7 vs 12); unpowered/taped mechanical harness & manual positioning slowed operation | **~3.8 / 5** |
| **Trial 3** | Wires **taped in an organized harness**; all parts **attached to the enclosure**; LCD mounted in **its own dedicated case**; **servos automated via the dashboard**; **upside-down camera bug fixed** (`CAMERA_FLIP = True`) | Smooth end-to-end automated operation (`ZONE_CHECK` / `SWEEP` + operator `/admin` console), upright inference restored, wall-powered 5V harness stable | **~4.5 / 5** |

*(Observer ratings recorded Dec 15, 2026 on the 5-point research evaluation scale in [`docs/evaluation_instrument.md`](docs/evaluation_instrument.md).)*

---

## Trial 1 — Breadboard & Exposed Wiring Bringup (Nov 12, 2026)

### Context

First attempt running the full hardware stack together (Pi 3B + OV4689 camera + ESP32 + MG90S servos + LCD2004). The ESP32, servos, and LCD were mounted on a **breadboard** with exposed wiring and **no protective enclosure**.

### Configuration at Time of Trial

| Component | Pin / Setting | Notes |
|---|---|---|
| Pan Servo (MG90S) | `D12` | Breadboard config — later moved off boot-strapping pin `D12` to `GPIO 18` |
| Tilt Servo (MG90S) | `D13` | Breadboard config — later finalized to `GPIO 19` |
| LCD SDA / SCL (PCF8574) | `D14` / `D27` | Breadboard config — later finalized to I2C `GPIO 21` / `GPIO 22` |
| Mounting / Harness | Breadboard, exposed | No casing |
| Camera flip | Off | Ceiling inversion not yet corrected |
| Sweep & Inference | Free-running (`4000 ms`, speed `120`) | Every frame triggered inference with no settle wait or zone accumulator |

### Issues Diagnosed

1. **LCD lit up but stayed blank:** Backlight energized but no characters rendered (PCF8574 I2C address/init timing mismatch). Deferred hardware LCD debugging so dashboard carried live headcounts.
2. **Inference during servo motion:** No motion-settle handshake between ESP32 and Pi caused blurry frames during rotation.
3. **Each narrow sweep slice overwrote full-room total:** Missing accumulator caused displayed count to fluctuate (`6 → 11 → 4 → 0`) per angle instead of summing room zones.
4. **Boot-strapping pin risk (`D12`):** Pan servo on `D12` risked interfering with ESP32 SPI flash boot strapping.

### Code & Pin Fixes Applied

- Remapped ESP32 pins to **Pan `GPIO 18`**, **Tilt `GPIO 19`**, **Illumination MOSFET `GPIO 25`**, and **LCD2004 SDA `GPIO 21` / SCL `GPIO 22`** (`src/esp32/include/config.h`).
- Added **`zone_ready` / `NEXT_ZONE`** settle handshake and **Option B 4-Quadrant Accumulator** (`Q1–Q4` summed across full room cycles and logged to `trial_log.csv`).
- Slowed sweep timing (`SERVO_SWEEP_MOVE_MS` `4000 → 8000 ms`, speed `120 → 104`) and updated density noise floor to `raw_sum < 0.5 AND peak < 0.025`.

---

## Trial 2 — Taped Enclosure Rig, Manual Servos & Inverted Camera (Dec 2026)

### Context

First trial assembled with the enclosure body, but **held together by tape**. Servo wiring was not yet routed/fixed in place, so the **servos had to be positioned manually by hand** while the LCD and camera/servo rig remained temporarily taped to the enclosure.

### Observed Issues & Measurement

- **Upside-down camera orientation (~40% undercounting):** The ceiling-down OV4689 feed entered the AI model inverted (`CAMERA_FLIP` not yet enabled for the run), causing **~40% fewer people counted** (measured ~42% drop on ceiling footage, e.g., **7 detected instead of 12** when inverted relative to upright training data).
- **Temporary taped mechanics & manual pan positioning:** Unfixed servo wiring required turning the rig by hand rather than automated dashboard sweeps, creating alignment variance across zones.
- **Observer Rating Average:** **~3.8 / 5** (scored mid-to-high 3s).

### Fixes Applied Before Trial 3

1. **Fixed upside-down orientation (`CAMERA_FLIP = True`):** Configured 180° frame flip (`cv2.flip(frame, -1)`) in `src/pi/config.py` / `src/pi/main.py` and aligned `extract_zone_counts(..., camera_flip=True)` so density predictions and displayed HUD match real upright classroom orientation.
2. **Organized wiring & enclosure mounting:** Removed breadboard/perfboard and retired the unstable 18650 battery/boost stack in favor of a direct wall 5V PSU via a soft high-current Type-C cable and a soft flexible data Type-C camera cable; hot-glued pin-side leads at ESP32/LCD2004 with electrical-taped mid-span splices for servicing; mounted LCD2004 inside its own dedicated casing.
3. **Automated dashboard servo control + hidden operator console (`/admin`):** Enabled live dashboard `MODE_ZONE` / `MODE_SWEEP` control plus a private operator console (`src/dashboard/admin.html`, `src/dashboard/admin.js`, `src/pi/comms/dashboard_server.py`) with independent Auto/Manual toggles for boxes (staged in private draft until Done/Publish), servos (Move/Stop/Tilt/Zones), and headcount.

---

## Trial 3 — Organized Enclosure Build, Automated Servos & Upright Camera (Dec 2026)

### Configuration

- **Enclosure & Wiring:** Organized taped wire harness; all subsystems firmly attached to the main enclosure; **LCD2004 in its own dedicated case** (`GPIO 21` SDA / `GPIO 22` SCL).
- **Power & Illumination:** Tethered wall 5V supply (`15×10 mm` enclosure pass-through slot); camera-brightness auto-illumination driving ESP32 `GPIO 25` (`IRLZ44N` MOSFET, `BRIGHTNESS_DIM_THRESHOLD = 55.0`).
- **Servos & Software:** Automated pan/tilt turret (`GPIO 18` / `GPIO 19`) controlled via the web dashboard (`ZONE_CHECK`, `SWEEP`, `ZONE_Q1–Q4`, `RESCAN`) and `STOP_SERVOS` / manual controls; **`CAMERA_FLIP = True`** upright pipeline active; 3-shot median inference (`MULTI_CAPTURE_COUNT = 3`) via `classcan_v5_final.tflite`.

### Outcome

- **Observer Rating Average:** **~4.5 / 5** — major jump in reliability, usability, and counting consistency once the inverted-camera bug was resolved and automated enclosure mounting replaced manual hand-turning.
- Hardware/software lessons and forward engineering recommendations for Thesis Chapter 4 are documented in [`docs/recommendations.md`](docs/recommendations.md).

---

## Earlier Milestones (Pre-Trial)

### First Live End-to-End Run
- Pi, OV4689 camera, and v5 density model ran together successfully on first attempt; dashboard connected and displayed counts.
- Initial issues (frame delivery lag via OpenCV/V4L2 buffer, lack of 5+ person validation) were subsequently resolved by buffer draining (`_grab_fresh_frame()`) and field trials.

### First v5 Model Run on Pi Hardware
- `classcan_v5_final.tflite` verified against hand-counted test images on Pi: **`12.08` vs `11–12`**, **`3.35` vs `3`**, **`1.90` vs `1`**.

### PoC Presentation
- Hardware assembly was incomplete at presentation time, so evaluation relied on the pre-recorded live pipeline demo video (which succeeded).
