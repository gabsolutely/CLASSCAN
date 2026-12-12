"""Tests for the hidden admin dashboard routes, box draft staging, and manual overrides."""

import json
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src" / "pi"))

from comms.dashboard_server import DashboardServer, DASHBOARD_DIR


@pytest.fixture
def server():
    DashboardServer.reset_admin_state()
    srv = DashboardServer(host="127.0.0.1", port=0)
    port = srv._server.server_address[1]
    # Drain any leftover commands from prior tests
    while srv.poll_command() is not None:
        pass
    yield srv, f"http://127.0.0.1:{port}"
    srv.close()
    DashboardServer.reset_admin_state()


def _get(url: str):
    with urllib.request.urlopen(url, timeout=3) as resp:
        return resp.status, resp.read().decode("utf-8")


def _post(url: str, payload: dict):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=3) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_user_index_has_no_admin_link():
    html = (DASHBOARD_DIR / "index.html").read_text(encoding="utf-8")
    assert "/admin" not in html
    assert "admin.html" not in html
    assert "admin.js" not in html


def test_admin_assets_served(server):
    _, base = server
    status, admin_html = _get(f"{base}/admin")
    assert status == 200
    assert "box-canvas" in admin_html

    status_js, admin_js = _get(f"{base}/admin.js")
    assert status_js == 200
    assert "/admin/config" in admin_js


def test_draft_boxes_isolated_until_publish(server):
    srv, base = server

    # Update draft_boxes (NOT published yet)
    status, res = _post(f"{base}/admin/config", {
        "draft_boxes": [[0.8, 0.7, 0.2, 0.1], [0.0, 0.0, 0.001, 0.001]],
    })
    assert status == 200
    admin = res["admin"]
    # Swapped to [ymin, xmin, ymax, xmax] and degenerate tiny box filtered out
    assert admin["draft_boxes"] == [[0.2, 0.1, 0.8, 0.7]]
    assert admin["published_boxes"] == []
    assert admin["has_unpublished_changes"] is True

    # Public /status must never leak draft/admin fields
    _, raw_pub = _get(f"{base}/status")
    pub = json.loads(raw_pub)
    assert "draft_boxes" not in pub
    assert "published_boxes" not in pub

    # Still hidden in server state getter used by main.py
    state = srv.get_admin_state()
    assert state["published_boxes"] == []

    # Discard draft reverts back to published ([])
    _, res_discard = _post(f"{base}/admin/config", {"discard_draft": True})
    assert res_discard["admin"]["draft_boxes"] == []
    assert res_discard["admin"]["has_unpublished_changes"] is False

    # Stage new draft and explicitly click Done/Publish
    _post(f"{base}/admin/config", {"draft_boxes": [[0.1, 0.2, 0.4, 0.5]]})
    _, res_pub = _post(f"{base}/admin/config", {"publish_boxes": True})
    assert res_pub["admin"]["published_boxes"] == [[0.1, 0.2, 0.4, 0.5]]
    assert res_pub["admin"]["boxes_mode"] == "manual"
    assert res_pub["admin"]["has_unpublished_changes"] is False


def test_manual_auto_toggles_and_servo_commands(server):
    srv, base = server

    # Switch servos to manual -> queues STOP_SERVOS + MODE_MANUAL
    _, res = _post(f"{base}/admin/config", {"servo_mode": "manual"})
    assert res["admin"]["servo_mode"] == "manual"
    cmds = [srv.poll_command(), srv.poll_command()]
    assert cmds == ["STOP_SERVOS", "MODE_MANUAL"]

    # Structured servo jog via /command
    _, cmd_res = _post(f"{base}/command", {"servo": {"pan": 72, "tilt": 35, "duration_ms": 400}})
    assert cmd_res["ok"] is True
    queued = srv.poll_command()
    assert queued == {"type": "servo", "pan": 72, "tilt": 35, "duration_ms": 400}

    # Manual count & zone allocation
    _, cnt_res = _post(f"{base}/admin/config", {
        "count_mode": "manual",
        "manual_count": 6,
        "manual_zones": {"Q1": 2, "Q2": 1, "Q3": 2, "Q4": 1},
    })
    assert cnt_res["admin"]["count_mode"] == "manual"
    assert cnt_res["admin"]["manual_count"] == 6
    assert cnt_res["admin"]["manual_zones"] == {"Q1": 2, "Q2": 1, "Q3": 2, "Q4": 1}
    assert srv.poll_command() == {"type": "sync_manual_count"}

    # Reset all to Auto
    _, reset_res = _post(f"{base}/admin/config", {
        "reset_all_auto": True,
        "auto_servo_target": "MODE_ZONE",
    })
    assert reset_res["admin"]["boxes_mode"] == "auto"
    assert reset_res["admin"]["count_mode"] == "auto"
    assert reset_res["admin"]["servo_mode"] == "auto"
    assert [srv.poll_command(), srv.poll_command()] == ["LIGHT_AUTO", "MODE_ZONE"]


def test_raw_snapshot_and_admin_state(server):
    srv, base = server
    dummy = np.zeros((120, 160, 3), dtype=np.uint8)
    srv.set_raw_frame(dummy)
    srv.push(count=3, frame=dummy, brightness=88.4)

    status, body = _get(f"{base}/admin/state")
    assert status == 200
    payload = json.loads(body)
    assert payload["ok"] is True
    assert payload["telemetry"]["count"] == 3
    assert payload["telemetry"]["brightness"] == 88.4
    assert len(payload["raw_snapshot"]) > 0


def test_concurrent_streams_do_not_starve_dashboard(server):
    srv, base = server
    dummy = np.zeros((120, 160, 3), dtype=np.uint8)
    srv.set_raw_frame(dummy)
    srv.push(count=2, frame=dummy)

    # Open both /stream and /stream_raw simultaneously with query params, then verify /status responds
    with urllib.request.urlopen(f"{base}/stream?sid=1", timeout=3) as s1, \
         urllib.request.urlopen(f"{base}/stream_raw?sid=2", timeout=3) as s2:
        chunk1 = s1.read(32)
        chunk2 = s2.read(32)
        assert b"--frame" in chunk1
        assert b"--frame" in chunk2

        status_code, body = _get(f"{base}/status")
        assert status_code == 200
        assert json.loads(body)["count"] == 2

    assert srv._server.daemon_threads is True
    assert srv._server.request_queue_size >= 64

