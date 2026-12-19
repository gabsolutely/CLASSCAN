/**
 * CLASSCAN Operator Console (hidden admin page: /admin)
 * Keeps detection box edits staged privately in draft_boxes until Done/Publish.
 */
(function () {
  "use strict";

  const BASE = window.location.origin;

  // ── Local Editor State ──────────────────────────────────────────────────────
  let draftBoxes = [];      // [[ymin, xmin, ymax, xmax], ...]
  let publishedBoxes = [];  // [[ymin, xmin, ymax, xmax], ...]
  let draftHistory = [];    // stack of prior draftBoxes snapshots for Undo
  let selectedIdx = -1;
  let hydratedOnce = false;
  let draftDirtyLocal = false;

  let serverAdmin = {
    boxes_mode: "auto",
    count_mode: "auto",
    servo_mode: "auto",
    has_unpublished_changes: false,
    manual_count: 0,
    manual_zones: null,
    pause_detection: false,
    light_mode: "auto",
  };

  // Pointer drag state on canvas: "draw" | "move" | null
  let dragMode = null;
  let dragStart = null;      // { x, y } normalized 0..1
  let dragBoxOrig = null;    // [y1, x1, y2, x2]
  let dragPreview = null;    // [y1, x1, y2, x2] while drawing

  // ── DOM References ──────────────────────────────────────────────────────────
  const rawFeed = document.getElementById("raw-feed");
  const canvas = document.getElementById("box-canvas");
  const ctx = canvas.getContext("2d");

  const draftSyncBadge = document.getElementById("draft-sync-badge");
  const connBadge = document.getElementById("conn-badge");
  const boxCountPill = document.getElementById("box-count-pill");
  const boxesModeNote = document.getElementById("boxes-mode-note");
  const adminLog = document.getElementById("admin-log");

  const btnBoxesAuto = document.getElementById("boxes-mode-auto");
  const btnBoxesManual = document.getElementById("boxes-mode-manual");
  const btnCountAuto = document.getElementById("count-mode-auto");
  const btnCountManual = document.getElementById("count-mode-manual");
  const btnServoAuto = document.getElementById("servo-mode-auto");
  const btnServoManual = document.getElementById("servo-mode-manual");

  const manualCountInput = document.getElementById("manual-count-input");
  const btnMatchDraft = document.getElementById("cnt-match-draft");
  const btnMatchPub = document.getElementById("cnt-match-pub");
  const zoneInputs = {
    Q1: document.getElementById("zone-q1"),
    Q2: document.getElementById("zone-q2"),
    Q3: document.getElementById("zone-q3"),
    Q4: document.getElementById("zone-q4"),
  };

  const servoSpeedSlider = document.getElementById("servo-speed");
  const servoSpeedVal = document.getElementById("servo-speed-val");
  const servoTiltSlider = document.getElementById("servo-tilt");
  const servoTiltVal = document.getElementById("servo-tilt-val");
  const servoPulseCheck = document.getElementById("servo-pulse-mode");

  const btnPauseAi = document.getElementById("btn-pause-ai");
  const lightBadge = document.getElementById("light-status-badge");
  const statPublic = document.getElementById("stat-public");
  const statTurret = document.getElementById("stat-turret");
  const statHealth = document.getElementById("stat-health");
  const telemetryTs = document.getElementById("telemetry-ts");
  const wdAlertsBox = document.getElementById("wd-alerts-box");

  // ── Helpers ─────────────────────────────────────────────────────────────────
  function logEvent(msg) {
    const ts = new Date().toLocaleTimeString();
    const line = document.createElement("div");
    line.textContent = `[${ts}] ${msg}`;
    adminLog.prepend(line);
    while (adminLog.children.length > 40) {
      adminLog.removeChild(adminLog.lastChild);
    }
  }

  async function postJson(path, payload) {
    try {
      const res = await fetch(`${BASE}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return await res.json();
    } catch (err) {
      logEvent(`Request error (${path}): ${err.message}`);
      return null;
    }
  }

  async function sendConfig(patch) {
    const out = await postJson("/admin/config", patch);
    if (out && out.admin) {
      applyAdminState(out.admin, /* forceBoxes */ Boolean(patch.publish_boxes || patch.discard_draft || patch.reset_all_auto));
    }
    return out;
  }

  async function sendCommand(cmd) {
    logEvent(`Command -> ${typeof cmd === "string" ? cmd : JSON.stringify(cmd)}`);
    return await postJson("/command", typeof cmd === "string" ? { command: cmd } : cmd);
  }

  function cloneBoxes(list) {
    return (list || []).map((b) => [b[0], b[1], b[2], b[3]]);
  }

  function boxesEqual(a, b) {
    if (!a || !b || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      for (let j = 0; j < 4; j++) {
        if (Math.abs(a[i][j] - b[i][j]) > 0.001) return false;
      }
    }
    return true;
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  // ── UI Rendering ────────────────────────────────────────────────────────────
  function setSegState(autoBtn, manualBtn, mode) {
    autoBtn.className = "seg-btn" + (mode === "auto" ? " active-auto" : "");
    manualBtn.className = "seg-btn" + (mode === "manual" ? " active-manual" : "");
  }

  function applyAdminState(admin, forceBoxes = false) {
    serverAdmin = admin;

    if (!hydratedOnce || forceBoxes || (!draftDirtyLocal && !dragMode)) {
      draftBoxes = cloneBoxes(admin.draft_boxes);
      publishedBoxes = cloneBoxes(admin.published_boxes);
      hydratedOnce = true;
      draftDirtyLocal = false;
      if (selectedIdx >= draftBoxes.length) selectedIdx = -1;
    } else {
      publishedBoxes = cloneBoxes(admin.published_boxes);
    }

    setSegState(btnBoxesAuto, btnBoxesManual, admin.boxes_mode);
    setSegState(btnCountAuto, btnCountManual, admin.count_mode);
    setSegState(btnServoAuto, btnServoManual, admin.servo_mode);

    const dirty = !boxesEqual(draftBoxes, publishedBoxes);
    if (dirty || admin.has_unpublished_changes) {
      draftSyncBadge.className = "badge draft";
      draftSyncBadge.textContent = `Draft Unpublished (${draftBoxes.length})`;
    } else {
      draftSyncBadge.className = "badge synced";
      draftSyncBadge.textContent = admin.boxes_mode === "manual" ? "Live Manual · Synced" : "Auto AI · Synced";
    }

    boxCountPill.textContent = `Draft: ${draftBoxes.length} · Published: ${publishedBoxes.length}`;
    btnMatchDraft.textContent = `Match Draft Boxes (${draftBoxes.length})`;
    btnMatchPub.textContent = `Match Published (${publishedBoxes.length})`;

    if (admin.boxes_mode === "manual") {
      boxesModeNote.className = "info-banner warn";
      boxesModeNote.innerHTML = dirty
        ? `Boxes Mode is <strong>MANUAL</strong> (users see <strong>${publishedBoxes.length}</strong> published boxes). Your <strong>${draftBoxes.length}</strong> draft edits remain hidden until you click <strong>Done · Publish Boxes</strong>.`
        : `Boxes Mode is <strong>MANUAL</strong>: public stream displays your <strong>${publishedBoxes.length}</strong> published boxes.`;
    } else {
      boxesModeNote.className = "info-banner";
      boxesModeNote.innerHTML =
        `Boxes Mode is <strong>AUTO</strong>: users see live AI boxes. Drawing here stays hidden in Draft until you click <strong>Done · Publish Boxes</strong>.`;
    }

    if (document.activeElement !== manualCountInput) {
      manualCountInput.value = String(admin.manual_count ?? 0);
    }

    if (admin.manual_zones && document.activeElement?.closest(".zone-inputs") === null) {
      for (const k of ["Q1", "Q2", "Q3", "Q4"]) {
        zoneInputs[k].value = String(admin.manual_zones[k] ?? 0);
      }
    }

    btnPauseAi.classList.toggle("active", Boolean(admin.pause_detection));
    btnPauseAi.textContent = admin.pause_detection ? "▶ Resume AI" : "⏸ Pause AI";

    const lm = (admin.light_mode || "auto").toUpperCase();
    lightBadge.textContent = `Light: ${lm}`;

    renderCanvas();
  }

  function resizeCanvas() {
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const targetW = Math.max(1, Math.round(rect.width * dpr));
    const targetH = Math.max(1, Math.round(rect.height * dpr));
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
      renderCanvas();
    }
  }

  function drawRect(box, color, lineWidth, dashed, tagText) {
    const [y1, x1, y2, x2] = box;
    const w = canvas.width;
    const h = canvas.height;
    const px = x1 * w;
    const py = y1 * h;
    const pw = (x2 - x1) * w;
    const ph = (y2 - y1) * h;

    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = lineWidth * (window.devicePixelRatio || 1);
    ctx.setLineDash(dashed ? [8, 5] : []);
    ctx.strokeRect(px, py, pw, ph);

    if (tagText) {
      ctx.font = `600 ${Math.round(12 * (window.devicePixelRatio || 1))}px 'JetBrains Mono', monospace`;
      const pad = 4 * (window.devicePixelRatio || 1);
      const tw = ctx.measureText(tagText).width + pad * 2;
      const th = 18 * (window.devicePixelRatio || 1);
      const ly = Math.max(0, py - th);
      ctx.fillStyle = color;
      ctx.fillRect(px, ly, tw, th);
      ctx.fillStyle = "#080b10";
      ctx.fillText(tagText, px + pad, ly + th - pad);
    }
    ctx.restore();
  }

  function renderCanvas() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // 1. Faint outline of what is currently published to users
    publishedBoxes.forEach((b, i) => {
      drawRect(b, "rgba(34, 197, 94, 0.55)", 1.5, false, `LIVE ${i + 1}`);
    });

    // 2. Draft boxes (private staging layer)
    draftBoxes.forEach((b, i) => {
      const isSel = i === selectedIdx;
      const color = isSel ? "#3b82f6" : "#f59e0b";
      drawRect(b, color, isSel ? 2.8 : 2.2, !isSel, `DRAFT ${i + 1}`);
    });

    // 3. In-progress drag box
    if (dragPreview) {
      drawRect(dragPreview, "#60a5fa", 2, true, "NEW");
    }
  }

  // ── Canvas Interaction (Draw + Select/Move) ─────────────────────────────────
  function normPoint(ev) {
    const rect = canvas.getBoundingClientRect();
    const clientX = ev.touches ? ev.touches[0].clientX : ev.clientX;
    const clientY = ev.touches ? ev.touches[0].clientY : ev.clientY;
    return {
      x: clamp((clientX - rect.left) / rect.width, 0, 1),
      y: clamp((clientY - rect.top) / rect.height, 0, 1),
    };
  }

  function hitTestBox(pt) {
    for (let i = draftBoxes.length - 1; i >= 0; i--) {
      const [y1, x1, y2, x2] = draftBoxes[i];
      if (pt.x >= x1 && pt.x <= x2 && pt.y >= y1 && pt.y <= y2) {
        return i;
      }
    }
    return -1;
  }

  async function syncDraftToServer() {
    draftDirtyLocal = true;
    await sendConfig({ draft_boxes: draftBoxes });
    draftDirtyLocal = false;
  }

  function pushUndo() {
    draftHistory.push(cloneBoxes(draftBoxes));
    if (draftHistory.length > 30) draftHistory.shift();
  }

  function onPointerDown(ev) {
    ev.preventDefault();
    const pt = normPoint(ev);
    const hit = hitTestBox(pt);
    if (hit !== -1) {
      selectedIdx = hit;
      pushUndo();
      dragMode = "move";
      dragStart = pt;
      dragBoxOrig = [...draftBoxes[hit]];
      renderCanvas();
    } else {
      selectedIdx = -1;
      dragMode = "draw";
      dragStart = pt;
      dragPreview = [pt.y, pt.x, pt.y, pt.x];
      renderCanvas();
    }
  }

  function onPointerMove(ev) {
    if (!dragMode || !dragStart) return;
    ev.preventDefault();
    const pt = normPoint(ev);
    if (dragMode === "draw") {
      dragPreview = [
        Math.min(dragStart.y, pt.y),
        Math.min(dragStart.x, pt.x),
        Math.max(dragStart.y, pt.y),
        Math.max(dragStart.x, pt.x),
      ];
      renderCanvas();
    } else if (dragMode === "move" && selectedIdx >= 0 && dragBoxOrig) {
      const dx = pt.x - dragStart.x;
      const dy = pt.y - dragStart.y;
      const bw = dragBoxOrig[3] - dragBoxOrig[1];
      const bh = dragBoxOrig[2] - dragBoxOrig[0];
      const ny1 = clamp(dragBoxOrig[0] + dy, 0, 1 - bh);
      const nx1 = clamp(dragBoxOrig[1] + dx, 0, 1 - bw);
      draftBoxes[selectedIdx] = [
        Number(ny1.toFixed(4)),
        Number(nx1.toFixed(4)),
        Number((ny1 + bh).toFixed(4)),
        Number((nx1 + bw).toFixed(4)),
      ];
      renderCanvas();
    }
  }

  async function onPointerUp() {
    if (!dragMode) return;
    if (dragMode === "draw" && dragPreview) {
      const [y1, x1, y2, x2] = dragPreview;
      dragPreview = null;
      if ((y2 - y1) >= 0.015 && (x2 - x1) >= 0.015) {
        pushUndo();
        draftBoxes.push([
          Number(y1.toFixed(4)),
          Number(x1.toFixed(4)),
          Number(y2.toFixed(4)),
          Number(x2.toFixed(4)),
        ]);
        selectedIdx = draftBoxes.length - 1;
        dragMode = null;
        dragStart = null;
        await syncDraftToServer();
        return;
      }
    } else if (dragMode === "move") {
      dragMode = null;
      dragStart = null;
      dragBoxOrig = null;
      await syncDraftToServer();
      return;
    }
    dragMode = null;
    dragStart = null;
    dragBoxOrig = null;
    renderCanvas();
  }

  canvas.addEventListener("mousedown", onPointerDown);
  window.addEventListener("mousemove", onPointerMove);
  window.addEventListener("mouseup", onPointerUp);
  canvas.addEventListener("touchstart", onPointerDown, { passive: false });
  window.addEventListener("touchmove", onPointerMove, { passive: false });
  window.addEventListener("touchend", onPointerUp);

  // ── Button Wiring: Boxes ────────────────────────────────────────────────────
  btnBoxesAuto.addEventListener("click", () => {
    logEvent("Boxes -> AUTO AI");
    sendConfig({ boxes_mode: "auto" });
  });
  btnBoxesManual.addEventListener("click", () => {
    logEvent("Boxes -> MANUAL");
    sendConfig({ boxes_mode: "manual" });
  });

  document.getElementById("btn-publish-boxes").addEventListener("click", async () => {
    logEvent(`Published ${draftBoxes.length} boxes to user view`);
    await sendConfig({ draft_boxes: draftBoxes, publish_boxes: true, boxes_mode: "manual" });
  });

  document.getElementById("btn-publish-all").addEventListener("click", async () => {
    const n = draftBoxes.length;
    logEvent(`Done -> Published ${n} boxes + set Manual Count = ${n}`);
    await sendConfig({
      draft_boxes: draftBoxes,
      publish_boxes: true,
      boxes_mode: "manual",
      count_mode: "manual",
      manual_count: n,
    });
  });

  document.getElementById("btn-reset-auto").addEventListener("click", async () => {
    logEvent("Resetting ALL controls to AUTO");
    await sendConfig({ reset_all_auto: true, auto_servo_target: "MODE_ZONE" });
  });

  document.getElementById("btn-undo-box").addEventListener("click", async () => {
    if (draftHistory.length > 0) {
      draftBoxes = draftHistory.pop();
      selectedIdx = -1;
      await syncDraftToServer();
    }
  });

  async function deleteSelectedBox() {
    if (selectedIdx >= 0 && selectedIdx < draftBoxes.length) {
      pushUndo();
      draftBoxes.splice(selectedIdx, 1);
      selectedIdx = -1;
      await syncDraftToServer();
    }
  }
  document.getElementById("btn-del-box").addEventListener("click", deleteSelectedBox);

  document.getElementById("btn-clear-draft").addEventListener("click", async () => {
    pushUndo();
    draftBoxes = [];
    selectedIdx = -1;
    await syncDraftToServer();
  });

  document.getElementById("btn-discard-draft").addEventListener("click", async () => {
    pushUndo();
    selectedIdx = -1;
    await sendConfig({ discard_draft: true });
  });

  btnPauseAi.addEventListener("click", async () => {
    await sendConfig({ pause_detection: !serverAdmin.pause_detection });
  });

  // ── Button Wiring: Count & Zones ────────────────────────────────────────────
  btnCountAuto.addEventListener("click", () => {
    logEvent("Count -> AUTO AI");
    sendConfig({ count_mode: "auto", manual_zones: null });
  });
  btnCountManual.addEventListener("click", () => {
    const val = Math.max(0, parseInt(manualCountInput.value || "0", 10));
    logEvent(`Count -> MANUAL (${val})`);
    sendConfig({ count_mode: "manual", manual_count: val });
  });

  function setManualCountVal(val, autoEnable = true) {
    const v = Math.max(0, Math.round(val));
    manualCountInput.value = String(v);
    const patch = { manual_count: v };
    if (autoEnable) patch.count_mode = "manual";
    sendConfig(patch);
  }

  document.getElementById("cnt-m5").addEventListener("click", () => setManualCountVal(Number(manualCountInput.value) - 5));
  document.getElementById("cnt-m1").addEventListener("click", () => setManualCountVal(Number(manualCountInput.value) - 1));
  document.getElementById("cnt-p1").addEventListener("click", () => setManualCountVal(Number(manualCountInput.value) + 1));
  document.getElementById("cnt-p5").addEventListener("click", () => setManualCountVal(Number(manualCountInput.value) + 5));
  document.getElementById("cnt-apply").addEventListener("click", () => setManualCountVal(Number(manualCountInput.value)));

  btnMatchDraft.addEventListener("click", () => setManualCountVal(draftBoxes.length));
  btnMatchPub.addEventListener("click", () => setManualCountVal(publishedBoxes.length));

  document.getElementById("cnt-split-zones").addEventListener("click", () => {
    const total = Math.max(0, parseInt(manualCountInput.value || "0", 10));
    const base = Math.floor(total / 4);
    let rem = total % 4;
    const z = {};
    for (const k of ["Q1", "Q2", "Q3", "Q4"]) {
      z[k] = base + (rem > 0 ? 1 : 0);
      rem--;
      zoneInputs[k].value = String(z[k]);
    }
    sendConfig({ count_mode: "manual", manual_count: total, manual_zones: z });
  });

  document.getElementById("cnt-clear-zones").addEventListener("click", () => {
    sendConfig({ manual_zones: null });
  });

  document.getElementById("zones-apply").addEventListener("click", () => {
    const z = {
      Q1: Math.max(0, parseInt(zoneInputs.Q1.value || "0", 10)),
      Q2: Math.max(0, parseInt(zoneInputs.Q2.value || "0", 10)),
      Q3: Math.max(0, parseInt(zoneInputs.Q3.value || "0", 10)),
      Q4: Math.max(0, parseInt(zoneInputs.Q4.value || "0", 10)),
    };
    const sum = z.Q1 + z.Q2 + z.Q3 + z.Q4;
    manualCountInput.value = String(sum);
    sendConfig({ count_mode: "manual", manual_count: sum, manual_zones: z });
  });

  // ── Button Wiring: Servos ───────────────────────────────────────────────────
  btnServoAuto.addEventListener("click", () => {
    logEvent("Servos -> AUTO (Zone Check)");
    sendConfig({ servo_mode: "auto", auto_servo_target: "MODE_ZONE" });
  });
  btnServoManual.addEventListener("click", () => {
    logEvent("Servos -> MANUAL (Stopped)");
    sendConfig({ servo_mode: "manual" });
  });

  servoSpeedSlider.addEventListener("input", () => {
    servoSpeedVal.textContent = servoSpeedSlider.value;
  });

  servoTiltSlider.addEventListener("input", () => {
    servoTiltVal.textContent = `${servoTiltSlider.value}°`;
  });
  servoTiltSlider.addEventListener("change", () => {
    const tilt = Number(servoTiltSlider.value);
    sendCommand({ servo: { pan: 90, tilt, duration_ms: 0 } });
  });

  function stopServos() {
    const tilt = Number(servoTiltSlider.value);
    sendCommand("STOP_SERVOS");
    sendCommand({ servo: { pan: 90, tilt, duration_ms: 0 } });
  }
  document.getElementById("servo-stop").addEventListener("click", stopServos);

  function bindPanJog(btnId, direction) {
    const btn = document.getElementById(btnId);
    let holding = false;

    const startJog = (ev) => {
      ev.preventDefault();
      const speed = Number(servoSpeedSlider.value);
      const tilt = Number(servoTiltSlider.value);
      const pan = clamp(90 + direction * speed, 0, 180);
      if (servoPulseCheck.checked) {
        sendCommand({ servo: { pan, tilt, duration_ms: 400 } });
      } else {
        holding = true;
        sendCommand({ servo: { pan, tilt, duration_ms: 0 } });
      }
    };
    const endJog = () => {
      if (!holding) return;
      holding = false;
      stopServos();
    };

    btn.addEventListener("mousedown", startJog);
    btn.addEventListener("mouseup", endJog);
    btn.addEventListener("mouseleave", endJog);
    btn.addEventListener("touchstart", startJog, { passive: false });
    btn.addEventListener("touchend", endJog);
  }
  bindPanJog("servo-pan-left", -1);
  bindPanJog("servo-pan-right", +1);

  document.querySelectorAll(".zone-jump").forEach((b) => {
    b.addEventListener("click", () => sendCommand(b.dataset.cmd));
  });
  document.getElementById("servo-center").addEventListener("click", () => sendCommand("SET_CENTER"));
  document.getElementById("servo-auto-zone").addEventListener("click", () => {
    sendConfig({ servo_mode: "auto", auto_servo_target: "MODE_ZONE" });
  });
  document.getElementById("servo-auto-sweep").addEventListener("click", () => {
    sendConfig({ servo_mode: "auto", auto_servo_target: "MODE_SWEEP" });
  });
  document.getElementById("servo-rescan").addEventListener("click", () => sendCommand("RESCAN"));

  // ── Button Wiring: Illumination ─────────────────────────────────────────────
  document.getElementById("light-auto").addEventListener("click", () => sendCommand("LIGHT_AUTO"));
  document.getElementById("light-on").addEventListener("click", () => sendCommand("LIGHT_ON"));
  document.getElementById("light-off").addEventListener("click", () => sendCommand("LIGHT_OFF"));

  // ── Keyboard Shortcuts ──────────────────────────────────────────────────────
  window.addEventListener("keydown", (ev) => {
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA") return;
    if (ev.code === "Space") {
      ev.preventDefault();
      stopServos();
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      document.getElementById("btn-publish-boxes").click();
    } else if (ev.key === "Delete" || ev.key === "Backspace") {
      if (selectedIdx !== -1) {
        ev.preventDefault();
        deleteSelectedBox();
      }
    } else if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "z") {
      ev.preventDefault();
      document.getElementById("btn-undo-box").click();
    }
  });

  // ── Stream & Polling ────────────────────────────────────────────────────────
  let mjpegLive = false;
  let mjpegFailed = false;
  let adminPollTimer = null;

  function startRawStream() {
    mjpegFailed = false;
    rawFeed.onload = () => {
      mjpegLive = true;
      mjpegFailed = false;
      resizeCanvas();
    };
    rawFeed.onerror = () => {
      mjpegLive = false;
      mjpegFailed = true;
    };
    rawFeed.src = `${BASE}/stream_raw?sid=${Date.now()}`;
  }

  startRawStream();

  async function pollAdminState() {
    try {
      const res = await fetch(`${BASE}/admin/state`, { cache: "no-store", signal: AbortSignal.timeout(4000) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();

      connBadge.className = "badge synced";
      connBadge.textContent = "Online";

      if (data.admin) applyAdminState(data.admin);

      if (data.telemetry) {
        const t = data.telemetry;
        telemetryTs.textContent = t.timestamp || "--:--:--";
        statPublic.textContent = `${t.count ?? 0} · ${t.mode || "—"}`;
        statTurret.textContent = `${t.pan_pct ?? 50}% · Q${t.quadrant || 0}${t.pan_moving ? " (moving)" : ""}`;
        const bright = t.brightness !== null && t.brightness !== undefined ? `${t.brightness}/255` : "—";
        statHealth.textContent = `${Number(t.fps || 0).toFixed(1)} FPS · ${bright}`;

        const wd = t.watchdog || {};
        if (Array.isArray(wd.alerts) && wd.alerts.length > 0) {
          wdAlertsBox.style.color = "#fcd34d";
          wdAlertsBox.textContent = wd.alerts.join(" · ");
        } else {
          wdAlertsBox.style.color = "var(--text-muted)";
          wdAlertsBox.textContent = "Watchdog nominal (Camera, AI, Serial OK).";
        }
      }

      if (mjpegFailed && data.raw_snapshot) {
        rawFeed.src = `data:image/jpeg;base64,${data.raw_snapshot}`;
      }
    } catch (_err) {
      connBadge.className = "badge draft";
      connBadge.textContent = "Disconnected";
    }
  }

  new ResizeObserver(resizeCanvas).observe(canvas);
  window.addEventListener("resize", resizeCanvas);

  window.addEventListener("pagehide", () => {
    clearInterval(adminPollTimer);
    rawFeed.onload = null;
    rawFeed.onerror = null;
    rawFeed.src = "";
  });

  window.addEventListener("pageshow", (ev) => {
    if (ev.persisted) {
      startRawStream();
      pollAdminState();
    }
  });

  pollAdminState();
  adminPollTimer = setInterval(pollAdminState, 1200);
})();
