# CLASSCAN

**Intelligent Classroom Headcount Monitoring System**  
PCU-D Capstone · Computer Vision + Embedded Systems

---

## Repository Layout

```
CLASSCAN/
├── src/
│   ├── pi/                     ← Raspberry Pi 3B (Python, Raspberry Pi OS Lite 64-bit)
│   │   ├── main.py             ← Main detection + comms loop
│   │   ├── config.py           ← All tuneable constants
│   │   ├── requirements.txt
│   │   ├── detection/
│   │   │   ├── detector.py         ← TFLite model wrapper (density + box; density is primary)
│   │   │   ├── change_trigger.py   ← Frame-diff re-detect trigger
│   │   │   └── zone_reconciler.py  ← Quadrant count self-consistency check
│   │   └── comms/
│   │       ├── serial_bridge.py    ← USB serial ↔ ESP32 (JSON protocol)
│   │       └── dashboard_server.py ← HTTP server → laptop dashboard
│   │   └── setup/
│   │       ├── startup.py                   ← Boot self-test sequence
│   │       ├── direct_connect.sh            ← eth0 static IP (Pi 192.168.10.1)
│   │       ├── usb_gadget.sh                ← USB gadget/RNDIS (Pi 192.168.7.1)
│   │       ├── hotspot.sh                   ← wlan0 AP mode (Pi 192.168.20.1, SSID CLASSCAN)
│   │       ├── wifi-powersave-off.service   ← systemd: keeps Wi-Fi awake
│   │       └── wifi-watchdog.sh             ← cron: reconnect / reboot on drop
│   │
│   ├── esp32/                  ← ESP32 firmware (PlatformIO / Arduino Framework)
│   │   ├── platformio.ini      ← PlatformIO build & dependency config
│   │   ├── include/            ← Modular header files
│   │   │   ├── config.h            ← Pin & timing constants
│   │   │   ├── servo_controller.h  ← Pan/tilt sweep + zone-step
│   │   │   ├── lcd_display.h       ← LCD2004 (I2C 20×4) character LCD display driver
│   │   │   └── led_matrix.h        ← Backward-compatibility wrapper (forwards to lcd_display.h)
│   │   └── src/
│   │       └── main.cpp        ← Firmware entry point & state loops
│   │
│   └── dashboard/              ← Laptop monitoring dashboard
│       ├── index.html          ← Semantic markup & layout structure (public user view)
│       ├── styles.css          ← Dark-mode design system & animations
│       ├── app.js              ← Polling logic, event handlers & UI state
│       ├── admin.html          ← Hidden operator console (/admin)
│       └── admin.js            ← Staged draft boxes, servo jog, manual count overrides
│
├── .gemini/skills/classcan/SKILL.md ← Gemini CLI project skill guide
├── models/                     ← TFLite model files (classcan_v5_final.tflite primary; ensemble & mobilenet_v2_ssd fallbacks)
├── docs/                       ← Scope, BOM, calibration, eval instruments, recommendations, design docs
├── CAD/                        ← Parametric CadQuery script (classcan_cad.py)
├── classcan_cad_out/           ← Built STEP/STL/GLB assemblies, 1:1 SVG drill templates & report.txt
├── hardware/                   ← Wiring diagrams, pinouts
├── tests/                      ← Offline unit tests (42 tests, no hardware needed)
│   ├── test_admin_dashboard.py
│   ├── test_change_trigger.py
│   ├── test_reconciler.py
│   ├── test_detector.py
│   ├── test_postprocess.py
│   ├── test_hardware_verify.py
│   └── test_serial_bridge.py
├── TRIALS.md
├── DEPLOY_CHECKLIST.md
├── README.md
└── ROADMAP.md
```

---

## Quick Start

### Pi 3B

```bash
cd src/pi
pip install -r requirements.txt
# Copy your trained .tflite model to models/
python main.py
```

### ESP32 (PlatformIO)

```bash
cd src/esp32
# Build firmware & automatically install library dependencies:
pio run

# Flash to connected ESP32:
pio run -t upload

# Open Serial Monitor:
pio device monitor
```
*(Alternatively, open `src/esp32` in VS Code / Cursor with the PlatformIO extension and click Build / Upload).*

### Dashboard

Open `src/dashboard/index.html` in a browser on the same network as the Pi.  
Enter the Pi's IP address and click **Connect**.

---

## Running Tests (no hardware)

```bash
python -m pytest tests/ -v
```

---

See [README.md](README.md) for full system architecture and design rationale.
