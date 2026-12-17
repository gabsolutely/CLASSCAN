# CLASSCAN — Chapter 4 Recommendations Reference

Technical, hardware, and methodology recommendations distilled from **Trials 1–3**, CAD/enclosure iterations, power/wiring troubleshooting, and model benchmarking for use in **Thesis Chapter 4 (Conclusions & Recommendations)**.

---

## 1. Hardware, Wiring & Mechanical Packaging

1. **Replace Taped Splices & Hot-Glued Leads with a Custom PCB and Keyed Connectors:**
   - During Trials 2–3, removing the breadboard/perfboard in favor of hot-glued ESP32 terminal leads and electrical-taped mid-span splices improved compactness inside the enclosure, but taped joints remain vulnerable to vibration and complicate field maintenance.
   - **Recommendation:** Design a small custom carrier PCB with soldered screw terminals or keyed **JST-XH / Molex** connectors for the MG90S servos, MOSFET gate, and I2C LCD2004 bus so modules can be swapped cleanly without desoldering or un-taping wires.

2. **Add Strain-Relieved Routing / Slip-Ring Channel for Pan/Tilt Motion:**
   - Stiff USB cables create mechanical drag on lightweight MG90S micro-servos, motivating the switch to a soft data Type-C cable in Trial 3.
   - **Recommendation:** Route the camera cable through a dedicated strain-relief service loop (or hollow-shaft slip ring) coaxial with the pan axis, and upgrade pan actuation from micro lightweight gears (`MG90S`) to higher-torque standard servos (`MG996R`) or stepper motors for zero backlash.

3. **Mechanically Lock Camera Orientation Upright at the Mount:**
   - In Trial 2, feeding inverted ceiling-mounted frames to a model trained on upright images reduced detected headcounts by **~40%** (~42% observed). Software rotation (`CAMERA_FLIP = True`) resolved this in Trial 3, but remains configuration-dependent.
   - **Recommendation:** Design the camera bracket in CAD so the OV4689 module mounts physically upright by default (eliminating orientation mistakes if config files reset) and add an automated boot orientation sanity check.

4. **Move from Taped/Modified Junction Box to a Purpose-Built 3D-Printed / Molded Enclosure:**
   - Retiring unstable 18650 battery/boost modules in favor of a regulated wall 5V $\ge$ 3A PSU and repurposing enclosure cutouts into a `15×10 mm` pass-through slot highlighted the limits of retrofitting generic ABS junction boxes.
   - **Recommendation:** Fabricate a dedicated CAD-derived enclosure featuring integrated brass heat-set standoffs, internal cable ducts, louver vents with airflow directed across the Pi heatsink/fan, and an external bulkhead Type-C power receptacle.

---

## 2. Computer Vision & AI Model Improvements

1. **Expand Local Philippine Classroom Dataset & Hard-Negative Coverage:**
   - Public datasets (`SCUT-HEAD`) reflect orderly university lecture halls with uniform overhead lighting, creating domain shift in crowded classrooms with irregular wooden armchairs, standing movement, and mixed daylight/fluorescent glare.
   - **Recommendation:** Collect labeled multi-angle ceiling footage across diverse local classrooms (varying student counts `0–50`, backpacks/fans/posters, and dim/backlit lighting), including **empty-room clutter clips** as hard negatives to suppress false positives.

2. **Accelerate Edge Inference & Reduce Frame Latency:**
   - Float32 TFLite execution of `classcan_v5_final.tflite` takes **~702 ms per frame (~1.4 FPS)** on the Raspberry Pi 3B CPU, requiring 4-quadrant stop-and-settle scanning (`ZONE_CHECK`) to avoid sweep motion blur.
   - **Recommendation:** Deploy on faster edge compute (e.g., **Raspberry Pi 4/5** or a **Coral USB TPU / Hailo NPU**) and resolve `ResizeBilinear`/XNNPack quantization compatibility for full **INT8 quantization**, targeting real-time $\ge$ 10 FPS continuous tracking without pause-and-settle delays.

3. **Calibrate Non-Floor Exclusion Masks & Zone Overlap Compensation:**
   - Adjacent camera quadrants (`Q1–Q4`) can clip students seated along boundary lines or pick up hallways through open doorways.
   - **Recommendation:** Tune per-quadrant `ZONE_EXCLUSION_MASKS` during initial room installation and evaluate overlapping-boundary deduplication across consecutive quadrant frames.

---

## 3. Embedded Firmware, Display & Software Operations

1. **Harden I2C LCD2004 Initialization & Bus Integrity:**
   - Trial 1 showed silent blank LCD failures from I2C address/startup timing mismatches (`0x27` vs `0x3F`). Placing the LCD in a dedicated standalone housing in Trial 3 improved visibility.
   - **Recommendation:** Add an automatic I2C bus scan on ESP32 boot (auto-detecting `0x27` or `0x3F`), external `4.7 kΩ` pull-up resistors to `3.3 V`, and a level shifter on the longer I2C run between the main enclosure and the standalone LCD case.

2. **Add Persistent Historical Attendance Storage & Access Control:**
   - Currently, completed scan cycles append locally to `trial_log.csv` on the Pi and serve an open local HTTP dashboard.
   - **Recommendation:** Add an embedded **SQLite** database (or optional school-server sync) for date/section filtering, daily occupancy trend reports, and role-based PIN/session authentication protecting operator/calibration controls (`/admin`) before multi-room campus rollout.

---

## Evidence Summary for Chapter 4 Discussion

- **Trial 1 → Trial 2 → Trial 3 Progression:** Moving from an exposed breadboard build (**Trial 1**) → a taped temporary enclosure with manual hand-turned servos and inverted camera frames (**Trial 2: ~3.8 / 5**) → an organized harness, dedicated LCD casing, automated dashboard servos, and fixed upright camera orientation (**Trial 3: ~4.5 / 5**) improved observer evaluation ratings by **+0.7 points out of 5**.
- **Primary Quantitative Driver:** Correcting the upside-down frame orientation alone eliminated an observed **~40%** (~42%) headcount undercounting drop, while separating servo motion from inference via `zone_ready` / `NEXT_ZONE` handshakes prevented motion-blur spikes.
