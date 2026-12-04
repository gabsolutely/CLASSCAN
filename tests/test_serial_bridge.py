"""
Unit tests for src/pi/comms/serial_bridge.py — no hardware required.
"""

import json
import sys
from unittest.mock import MagicMock

sys.path.insert(0, "src/pi")

from comms.serial_bridge import SerialBridge


def test_serial_bridge_mock_fallback_and_send_light():
    # Passing a non-existent port puts SerialBridge in mock mode cleanly
    bridge = SerialBridge(port="__nonexistent_test_port__", baud=115200)
    assert bridge.is_connected is False
    assert bridge.get_state() == "idle"
    assert bridge.get_illumination() is False

    bridge.send_light(True)
    assert bridge.get_illumination() is True

    bridge.send_light(False)
    assert bridge.get_illumination() is False
    bridge.close()


def test_serial_bridge_send_light_writes_json():
    bridge = SerialBridge(port="__nonexistent_test_port__", baud=115200)
    mock_ser = MagicMock()
    mock_ser.is_open = True
    bridge._ser = mock_ser

    bridge.send_light(True)
    assert bridge.get_illumination() is True
    written = mock_ser.write.call_args[0][0].decode("utf-8").strip()
    assert json.loads(written) == {"type": "command", "value": "LIGHT_ON"}

    bridge.send_light(False)
    assert bridge.get_illumination() is False
    written = mock_ser.write.call_args[0][0].decode("utf-8").strip()
    assert json.loads(written) == {"type": "command", "value": "LIGHT_OFF"}


def test_serial_bridge_parses_inbound_light_and_zone_ready():
    bridge = SerialBridge(port="__nonexistent_test_port__", baud=115200)
    lines = iter([
        b'{"type": "state", "value": "moving"}\n',
        b'{"type": "light", "illumination": true}\n',
        b'{"type": "zone_ready", "zone": "Q2"}\n',
        b'{"type": "pan_pos", "pct": 63, "moving": true}\n',
    ])

    class _FakeSer:
        def readline(self):
            try:
                return next(lines)
            except StopIteration:
                raise OSError("EOF")

    bridge._ser = _FakeSer()
    bridge._read_loop()

    assert bridge.get_illumination() is True
    assert bridge.get_ready_zone() == "Q2"
    assert bridge.get_ready_zone() is None
    assert bridge.get_state() == "idle"
    assert bridge.get_pan_pct() == 63
    assert bridge.get_pan_moving() is True
