import { PlaytestViewport } from "./viewport.js";
import {
  extractVerdict,
  renderInspectorCompare,
  renderInspectorSingle,
  safeRelativeUrl,
  toneForReward,
} from "./inspector.js";
import { buildLeaderboard, cellScore, isAiRow, loadConfig, loadManifest, publicTiers } from "./report/data.js";
import { describeIssue, frameIssues, problemStarts } from "./report/issues.js";
import { absolute, copyWithFeedback, inspectorHref, readLink, syncAddress } from "./report/links.js";

async function fetchJsonSafe(url) {
  if (!url) return null;
  const resp = await fetch(url, { cache: "no-store" });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status} loading ${url}`);
  }
  return resp.json();
}

const state = {
  modeSeq: 0,
  manifest: null,
  config: null,
  leaderboard: null,
  mode: "single", // "single" | "compare"
  cameraMode: "fps", // "fps" | "orbit"
  modelAId: null,
  modelBId: null,
  activeTier: null, // first task of the manifest, or the one in the address
  speed: 1.0,
  playing: false,
  loop: false,
  playMode: "idle", // "idle" | "oneshot" | "loop"
  progress: 0,
  lastTickMs: 0,
  ready: false,
  slots: {
    a: { model: null, run: null, telemetry: null, rewardDetails: null, judgeReport: null, prefilterReport: null, issues: new Map(), loadSeq: 0 },
    b: { model: null, run: null, telemetry: null, rewardDetails: null, judgeReport: null, prefilterReport: null, issues: new Map(), loadSeq: 0 },
  },
  modal: {
    open: false,
    slotKey: "a",
    tab: "sheet", // "sheet" | "clip"
  },
};

// DOM references
const dom = {
  workspace: document.getElementById("workspace"),
  stageGrid: document.getElementById("stage-grid"),
  btnModeSingle: document.getElementById("btn-mode-single"),
  btnModeCompare: document.getElementById("btn-mode-compare"),
  selectModelA: document.getElementById("select-model-a"),
  selectModelB: document.getElementById("select-model-b"),
  wrapModelB: document.getElementById("wrap-model-b"),
  btnCamFps: document.getElementById("btn-cam-fps"),
  btnCamOrbit: document.getElementById("btn-cam-orbit"),
  btnSwap: document.getElementById("btn-swap"),
  btnCopyLink: document.getElementById("btn-copy-link"),
  btnNextProblem: document.getElementById("btn-next-problem"),
  btnResetOrbit: document.getElementById("btn-reset-orbit"),
  cardA: document.getElementById("viewport-card-a"),
  cardB: document.getElementById("viewport-card-b"),
  canvasA: document.getElementById("canvas-a"),
  canvasB: document.getElementById("canvas-b"),
  crosshairA: document.getElementById("crosshair-a"),
  crosshairB: document.getElementById("crosshair-b"),
  btnPlay: document.getElementById("btn-play"),
  btnIdle: document.getElementById("btn-idle"),
  chkLoop: document.getElementById("chk-loop"),
  scrubber: document.getElementById("scrubber"),
  lblFrame: document.getElementById("lbl-frame"),
  lblTime: document.getElementById("lbl-time"),
  collisionTicks: document.getElementById("collision-ticks"),
  inspector: document.getElementById("inspector"),
  tierBar: document.getElementById("tier-bar"),
  tierBtns: [], // built from the manifest
  speedBtns: Array.from(document.querySelectorAll(".speed-btn")),
  modal: document.getElementById("xray-modal"),
  modalBackdrop: document.getElementById("xray-modal-backdrop"),
  modalTitle: document.getElementById("xray-modal-title"),
  modalSubtitle: document.getElementById("xray-modal-subtitle"),
  modalSlotSwitch: document.getElementById("modal-slot-switch"),
  modalSlotA: document.getElementById("modal-slot-a"),
  modalSlotB: document.getElementById("modal-slot-b"),
  modalTabSheet: document.getElementById("modal-tab-sheet"),
  modalTabClip: document.getElementById("modal-tab-clip"),
  modalClose: document.getElementById("modal-close"),
  modalBody: document.getElementById("modal-body"),
};

const slotDom = {
  a: {
    card: dom.cardA,
    name: document.getElementById("vp-name-a"),
    score: document.getElementById("vp-score-a"),
    bones: document.getElementById("vp-bones-a"),
    fov: document.getElementById("vp-fov-a"),
    col: document.getElementById("vp-col-a"),
    frame: document.getElementById("vp-frame-a"),
    hint: document.getElementById("vp-hint-a"),
    overlay: document.getElementById("vp-overlay-a"),
    overlayTitle: document.getElementById("vp-overlay-title-a"),
    overlayDesc: document.getElementById("vp-overlay-desc-a"),
  },
  b: {
    card: dom.cardB,
    name: document.getElementById("vp-name-b"),
    score: document.getElementById("vp-score-b"),
    bones: document.getElementById("vp-bones-b"),
    fov: document.getElementById("vp-fov-b"),
    col: document.getElementById("vp-col-b"),
    frame: document.getElementById("vp-frame-b"),
    hint: document.getElementById("vp-hint-b"),
    overlay: document.getElementById("vp-overlay-b"),
    overlayTitle: document.getElementById("vp-overlay-title-b"),
    overlayDesc: document.getElementById("vp-overlay-desc-b"),
  },
};

const vpA = new PlaytestViewport(dom.canvasA, dom.cardA, "a");
const vpB = new PlaytestViewport(dom.canvasB, dom.cardB, "b");
const viewports = { a: vpA, b: vpB };

function getModelById(id) {
  return (state.manifest?.models || []).find((m) => m.id === id) || null;
}

function getRow(id) {
  return state.leaderboard?.allRows.find((r) => r.id === id) || null;
}

// "Claude Opus 5.6 · high #2"
function rowName(id) {
  const row = getRow(id);
  if (!row) return getModelById(id)?.name || "—";
  return `${row.fullLabel}${row.repeatOf ? ` #${row.attempt}` : ""}`;
}

// AI models grouped by family in leaderboard order; synthetic grader demos in their own last group.
function populateModelSelects() {
  const rows = state.leaderboard.rows;
  const groups = new Map();
  for (const row of rows.filter(isAiRow)) groups.set(row.family, [...(groups.get(row.family) || []), ...row.attempts]);
  const demos = rows.filter((r) => !isAiRow(r));
  if (demos.length) groups.set("Grader sanity demos (synthetic)", demos);
  const fill = (selectEl, selectedId) => {
    while (selectEl.firstChild) selectEl.removeChild(selectEl.firstChild);
    for (const [label, members] of groups) {
      const group = document.createElement("optgroup");
      group.label = label;
      for (const row of members) {
        const opt = document.createElement("option");
        opt.value = row.id;
        opt.textContent = isAiRow(row) ? rowName(row.id) : row.shortName;
        if (row.id === selectedId) opt.selected = true;
        group.appendChild(opt);
      }
      selectEl.appendChild(group);
    }
  };
  fill(dom.selectModelA, state.modelAId);
  fill(dom.selectModelB, state.modelBId);
}

function updateSlotHud(slotKey) {
  const s = state.slots[slotKey];
  const vp = viewports[slotKey];
  const d = slotDom[slotKey];

  d.name.textContent = s.model ? rowName(s.model.id) : "—";

  if (!s.run) {
    d.score.textContent = "NO RUN";
    d.score.className = "vp-pill muted";
    d.bones.textContent = "— bones";
    d.fov.textContent = "FOV —";
    d.col.classList.add("hidden");
    d.frame.textContent = "—";
    d.overlayTitle.textContent = `No run of this task for ${s.model ? rowName(s.model.id) : "this model"}`;
    d.overlayDesc.textContent =
      "Pick another task or model, or export this run with scripts/export_to_viewer.py.";
    d.overlay.classList.remove("hidden");
    return;
  }

  d.overlay.classList.add("hidden");
  const verdict = extractVerdict(s);
  const tone = toneForReward(verdict.reward, verdict.stage);
  d.score.className = `vp-pill ${tone}`;
  if (verdict.stage === "prefilter") {
    d.score.textContent = `0/${verdict.maxScore} · ${s.run?.stats?.timed_out ? "out of time" : "rejected"}`;
  } else if (verdict.totalScore !== null && verdict.totalScore !== undefined) {
    d.score.textContent = `${verdict.totalScore}/${verdict.maxScore}`;
  } else {
    d.score.textContent = "—";
  }

  d.bones.textContent = `${vp.boneCount} bones`;
  const camReadout = vp.getCameraReadout();
  d.fov.textContent =
    state.cameraMode === "fps"
      ? `H-FOV ${camReadout.hFov}°`
      : `Orbit ${camReadout.vFov}°`;

  const issue = s.issues.get(vp.currentFrame);
  d.col.classList.toggle("hidden", !issue);
  if (issue) {
    d.col.textContent = describeIssue(issue);
    d.col.className = `vp-pill ${issue.clip ? "danger" : "contact"}`;
  }

  d.frame.textContent = `F${vp.currentFrame} (clip ${vp.currentFrame - vp.clipFrameStart + 1}/${vp.getTotalFrames()})`;
}

function updateCollisionTicks() {
  while (dom.collisionTicks.firstChild) {
    dom.collisionTicks.removeChild(dom.collisionTicks.firstChild);
  }
  // In compare mode the upper half of the track belongs to A and the lower half to B.
  const addTicksFor = (slotKey, clsName) => {
    const vp = viewports[slotKey];
    const total = vp.getTotalFrames();
    if (!state.slots[slotKey].run || total <= 1) return;
    for (const issue of state.slots[slotKey].issues.values()) {
      if (issue.frame < vp.clipFrameStart || issue.frame > vp.clipFrameEnd) continue;
      const kind = issue.clip ? "" : " is-contact";
      const tick = document.createElement("div");
      tick.className = `collision-tick ${clsName}${kind}`;
      tick.style.left = `${(((issue.frame - vp.clipFrameStart) / (total - 1)) * 100).toFixed(2)}%`;
      tick.style.width = `${(100 / (total - 1)).toFixed(2)}%`;
      dom.collisionTicks.appendChild(tick);
    }
  };
  addTicksFor("a", state.mode === "compare" ? "tick-a" : "");
  if (state.mode === "compare") addTicksFor("b", "tick-b");
}

function pauseAt(progress) {
  state.playing = false;
  state.playMode = "idle";
  applyProgress(progress, true);
}

function stepFrame(delta) {
  const total = vpA.getTotalFrames();
  if (total > 1) pauseAt((vpA.currentFrame - vpA.clipFrameStart + delta) / (total - 1));
}

// Next problem of either visible run, in shared timeline progress.
function nextProblem() {
  const keys = state.mode === "compare" ? ["a", "b"] : ["a"];
  const stops = [];
  for (const key of keys) {
    const vp = viewports[key];
    const total = vp.getTotalFrames();
    if (!state.slots[key].run || total <= 1) continue;
    for (const n of problemStarts(state.slots[key].issues, vp.clipFrameStart, vp.clipFrameEnd)) {
      stops.push((n - vp.clipFrameStart) / (total - 1));
    }
  }
  stops.sort((a, b) => a - b);
  if (stops.length) pauseAt(stops.find((p) => p > state.progress + 1e-3) ?? stops[0]);
}

function currentLink(withFrame) {
  const compare = state.mode === "compare";
  const paused = !state.playing && state.progress > 0 && state.progress < 1;
  return {
    model: state.modelAId,
    b: compare ? state.modelBId : null,
    tier: state.activeTier,
    compare,
    frame: withFrame && paused ? vpA.currentFrame : null,
  };
}

function copyLink() {
  return copyWithFeedback(dom.btnCopyLink, absolute(inspectorHref(currentLink(true))));
}

async function setModels(aId, bId) {
  state.modelAId = aId;
  state.modelBId = bId;
  dom.selectModelA.value = aId;
  dom.selectModelB.value = bId;
  await reloadVisibleSlots(true);
}

function updateTimelineReadout() {
  const fA = vpA.currentFrame;
  const tA = vpA.getTotalFrames();
  const relA = fA - vpA.clipFrameStart + 1;
  const msA = Math.round(((relA - 1) / vpA.fps) * 1000);
  if (state.mode === "compare" && state.slots.b.run) {
    const relB = vpB.currentFrame - vpB.clipFrameStart + 1;
    const tB = vpB.getTotalFrames();
    const msB = Math.round(((relB - 1) / vpB.fps) * 1000);
    dom.lblFrame.textContent = `A: F${relA}/${tA} · B: F${relB}/${tB}`;
    dom.lblTime.textContent = `A: ${msA}ms · B: ${msB}ms · ${vpA.fps} fps`;
  } else {
    dom.lblFrame.textContent = `F${fA} (${relA}/${tA})`;
    dom.lblTime.textContent = `${msA} ms · ${vpA.fps} fps`;
  }
  dom.scrubber.value = String(Math.round(state.progress * 1000));
  dom.btnPlay.textContent = state.playing ? "Pause" : "Play";
}

function refreshInspector() {
  if (state.mode === "compare") {
    renderInspectorCompare(dom.inspector, state.slots.a, state.slots.b, openXrayModal);
  } else {
    renderInspectorSingle(dom.inspector, state.slots.a, vpA.currentFrame, openXrayModal);
  }
}

function applyProgress(p, updateInspector = true) {
  state.progress = Math.max(0, Math.min(1, Number(p) || 0));
  if (state.slots.a.run) vpA.setNormalizedProgress(state.progress);
  if (state.mode === "compare" && state.slots.b.run) vpB.setNormalizedProgress(state.progress);
  updateSlotHud("a");
  if (state.mode === "compare") updateSlotHud("b");
  updateTimelineReadout();
  if (updateInspector) refreshInspector();
}

async function loadSlot(slotKey, modelId, tierId) {
  const slot = state.slots[slotKey];
  const vp = viewports[slotKey];
  const seq = ++slot.loadSeq;
  const model = getModelById(modelId);
  const runRaw = model && model.runs ? model.runs[tierId] || null : null;

  slot.model = model;
  slot.label = model ? rowName(model.id) : null;
  slot.telemetry = null;
  slot.rewardDetails = null;
  slot.judgeReport = null;
  slot.prefilterReport = null;
  slot.issues = new Map();

  if (!runRaw) {
    slot.run = null;
    await vp.loadRun(null, null);
    updateSlotHud(slotKey);
    return;
  }

  const paths = runRaw.paths || {};
  const run = {
    ...runRaw,
    glbUrl: safeRelativeUrl(paths.glb),
  };

  try {
    const [telemetry, rewardDetails, judgeReport, prefilterReport] = await Promise.all([
      fetchJsonSafe(safeRelativeUrl(paths.telemetry)),
      fetchJsonSafe(safeRelativeUrl(paths.reward_details)),
      fetchJsonSafe(safeRelativeUrl(paths.judge_report)),
      fetchJsonSafe(safeRelativeUrl(paths.prefilter_report)),
    ]);

    if (seq !== slot.loadSeq) return;

    slot.run = run;
    slot.telemetry = telemetry;
    slot.rewardDetails = rewardDetails;
    slot.judgeReport = judgeReport;
    slot.prefilterReport = prefilterReport;
    slot.issues = frameIssues(telemetry, judgeReport);

    const loadRes = await vp.loadRun(run, telemetry);
    if (seq !== slot.loadSeq || loadRes.stale) return;
    vp.setNormalizedProgress(state.progress);
    updateSlotHud(slotKey);
  } catch (err) {
    if (seq !== slot.loadSeq) return;
    console.error(`[viewer] Failed loading slot ${slotKey}:`, err);
    window.__VIEWER_ERRORS__.push({ type: "load", message: String(err) });
    slot.run = null;
    await vp.loadRun(null, null);
    updateSlotHud(slotKey);
    slotDom[slotKey].overlayTitle.textContent = "Failed to load assets";
    slotDom[slotKey].overlayDesc.textContent = String(err.message || err);
  }
}

async function reloadVisibleSlots(resetProgress = true) {
  if (resetProgress) {
    state.progress = 0;
    state.playing = false;
    state.playMode = "idle";
  }
  const tasks = [loadSlot("a", state.modelAId, state.activeTier)];
  if (state.mode === "compare") {
    tasks.push(loadSlot("b", state.modelBId, state.activeTier));
  }
  updateTierButtons();
  if (state.ready) syncAddress(currentLink(false));
  await Promise.all(tasks);
  updateCollisionTicks();
  updateTimelineReadout();
  refreshInspector();
}

function setMode(mode) {
  const next = mode === "compare" ? "compare" : "single";
  if (state.mode === next) return;
  state.mode = next;
  const modeToken = ++state.modeSeq;
  const isCompare = next === "compare";

  dom.btnModeSingle.classList.toggle("active", !isCompare);
  dom.btnModeCompare.classList.toggle("active", isCompare);
  dom.workspace.classList.toggle("compare", isCompare);
  dom.stageGrid.classList.toggle("single", !isCompare);
  dom.stageGrid.classList.toggle("compare", isCompare);
  dom.cardB.classList.toggle("hidden", !isCompare);
  dom.wrapModelB.classList.toggle("hidden", !isCompare);
  dom.btnSwap.classList.toggle("hidden", !isCompare);
  updateTierButtons();
  if (state.ready) syncAddress(currentLink(false));

  vpA.resize();
  if (isCompare) {
    vpB.resize();
    loadSlot("b", state.modelBId, state.activeTier).then(() => {
      if (modeToken !== state.modeSeq || state.mode !== "compare") return;
      updateCollisionTicks();
      updateTimelineReadout();
      refreshInspector();
    });
  } else {
    updateCollisionTicks();
    updateTimelineReadout();
    refreshInspector();
  }
}

function setCameraMode(camMode) {
  state.cameraMode = camMode === "orbit" ? "orbit" : "fps";
  const isOrbit = state.cameraMode === "orbit";
  dom.btnCamFps.classList.toggle("active", !isOrbit);
  dom.btnCamOrbit.classList.toggle("active", isOrbit);
  dom.cardA.classList.toggle("orbit-mode", isOrbit);
  dom.cardB.classList.toggle("orbit-mode", isOrbit);
  dom.crosshairA.classList.toggle("hidden", isOrbit);
  dom.crosshairB.classList.toggle("hidden", isOrbit);
  slotDom.b.hint.textContent = isOrbit
    ? "Synced timeline · Independent 3D Orbit"
    : "Synced timeline with Model A";
  vpA.setCameraMode(state.cameraMode);
  vpB.setCameraMode(state.cameraMode);
  updateSlotHud("a");
  if (state.mode === "compare") updateSlotHud("b");
}

function tierByType(type) {
  return state.manifest.tiers.find((t) => t.task_type === type)?.id || state.activeTier;
}

function buildTierButtons() {
  for (const tier of state.manifest.tiers) {
    const btn = document.createElement("button");
    btn.className = "tier-btn";
    btn.type = "button";
    btn.dataset.tier = tier.id;
    const part = (tag, text, cls = "") => {
      const node = document.createElement(tag);
      node.textContent = text;
      if (cls) node.className = cls;
      btn.appendChild(node);
    };
    part("kbd", tier.hotkey);
    part("span", tier.title);
    part("span", "", "tier-score");
    btn.addEventListener("click", () => triggerTier(tier.id, true));
    dom.tierBar.appendChild(btn);
    dom.tierBtns.push(btn);
  }
}

function updateTierButtons() {
  for (const btn of dom.tierBtns) {
    const tierId = btn.dataset.tier;
    btn.classList.toggle("active", tierId === state.activeTier);
    const score = (id) => {
      const cell = getRow(id)?.cells[tierId];
      return cell ? `${cellScore(cell)}/${cell.maxScore}` : "–";
    };
    btn.querySelector(".tier-score").textContent =
      state.mode === "compare" ? `A ${score(state.modelAId)} · B ${score(state.modelBId)}` : score(state.modelAId);
  }
}

async function triggerTier(tierId, autoPlay = true) {
  const tierChanged = tierId !== state.activeTier;
  state.activeTier = tierId;
  updateTierButtons();

  if (tierChanged) {
    await reloadVisibleSlots(true);
  }

  if (autoPlay) {
    state.progress = 0;
    state.playing = true;
    state.playMode = state.loop ? "loop" : "oneshot";
    state.lastTickMs = performance.now();
    applyProgress(0, true);
  }
}

function setSpeed(speedVal) {
  state.speed = Number(speedVal) || 1.0;
  for (const btn of dom.speedBtns) {
    btn.classList.toggle("active", Number(btn.dataset.speed) === state.speed);
  }
}

// Modal handling
function renderModalContent() {
  while (dom.modalBody.firstChild) {
    dom.modalBody.removeChild(dom.modalBody.firstChild);
  }
  const slotKey = state.modal.slotKey;
  const slot = state.slots[slotKey];
  const labelPrefix = state.mode === "compare" ? `Model ${slotKey.toUpperCase()} · ` : "";
  dom.modalTitle.textContent = `${labelPrefix}X-Ray Verification Output`;
  dom.modalSubtitle.textContent = `${slot.model ? rowName(slot.model.id) : "—"} · ${state.manifest.tiers.find((t) => t.id === state.activeTier)?.title || state.activeTier}`;

  dom.modalSlotSwitch.classList.toggle("hidden", state.mode !== "compare");
  dom.modalSlotA.classList.toggle("active", slotKey === "a");
  dom.modalSlotB.classList.toggle("active", slotKey === "b");

  const sheetUrl = safeRelativeUrl(slot.run?.paths?.xray_contact_sheet);
  const clipUrl = safeRelativeUrl(slot.run?.paths?.xray_clip);
  dom.modalTabSheet.disabled = !sheetUrl;
  dom.modalTabClip.disabled = !clipUrl;

  if (state.modal.tab === "clip" && !clipUrl && sheetUrl) {
    state.modal.tab = "sheet";
  }

  dom.modalTabSheet.classList.toggle("active", state.modal.tab === "sheet");
  dom.modalTabClip.classList.toggle("active", state.modal.tab === "clip");

  if (state.modal.tab === "clip" && clipUrl) {
    const vid = document.createElement("video");
    vid.src = clipUrl;
    vid.controls = true;
    vid.muted = true;
    vid.loop = true;
    vid.autoplay = true;
    vid.playsInline = true;
    dom.modalBody.appendChild(vid);
  } else if (sheetUrl) {
    const img = document.createElement("img");
    img.src = sheetUrl;
    img.alt = "X-Ray contact sheet";
    dom.modalBody.appendChild(img);
  } else {
    const p = document.createElement("p");
    p.style.color = "#93a4bc";
    p.textContent = "No X-Ray media available for this run.";
    dom.modalBody.appendChild(p);
  }
}

function openXrayModal(slotKey = "a", tab = "sheet") {
  state.modal.open = true;
  state.modal.slotKey = slotKey === "b" ? "b" : "a";
  state.modal.tab = tab === "clip" ? "clip" : "sheet";
  renderModalContent();
  dom.modal.classList.remove("hidden");
}

function closeXrayModal() {
  state.modal.open = false;
  dom.modal.classList.add("hidden");
  while (dom.modalBody.firstChild) {
    dom.modalBody.removeChild(dom.modalBody.firstChild);
  }
}

// Animation loop
function getSyncDurationSec() {
  const durA = state.slots.a.run ? vpA.getDurationSec() : 0.5;
  const durB = state.mode === "compare" && state.slots.b.run ? vpB.getDurationSec() : 0;
  // Minimum 0.35s duration so short 2–4 frame clips remain legible in real time
  return Math.max(0.35, durA, durB);
}

let lastInspectorFrameA = -1;
function tick(nowMs) {
  requestAnimationFrame(tick);
  if (!state.ready) return;

  if (state.playing) {
    const dtSec = Math.min(0.1, Math.max(0, (nowMs - state.lastTickMs) / 1000));
    state.lastTickMs = nowMs;
    const duration = getSyncDurationSec();
    let nextP = state.progress + (dtSec * state.speed) / duration;

    if (nextP >= 1.0) {
      if (state.loop || state.playMode === "loop") {
        nextP = nextP % 1.0;
        applyProgress(nextP, false);
      } else {
        // Hold the final pose (Tier 1 ends in the safe grip)
        state.playing = false;
        state.playMode = "idle";
        applyProgress(1, true);
        lastInspectorFrameA = vpA.currentFrame;
        return;
      }
    } else {
      applyProgress(nextP, false);
    }

    if (vpA.currentFrame !== lastInspectorFrameA) {
      lastInspectorFrameA = vpA.currentFrame;
      refreshInspector();
    }
  } else if (state.cameraMode === "orbit") {
    vpA.render();
    if (state.mode === "compare") vpB.render();
  }
}

function attachCanvasFireGesture(canvas) {
  let downX = 0;
  let downY = 0;
  let active = false;
  const reset = () => {
    active = false;
  };
  canvas.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0 || state.cameraMode !== "fps" || state.modal.open) return;
    downX = ev.clientX;
    downY = ev.clientY;
    active = true;
  });
  canvas.addEventListener("pointerup", (ev) => {
    if (!active || ev.button !== 0) return;
    active = false;
    if (state.cameraMode !== "fps" || state.modal.open) return;
    const dist = Math.hypot(ev.clientX - downX, ev.clientY - downY);
    if (dist < 6) {
      triggerTier(tierByType("controlled_pair"), true);
    }
  });
  canvas.addEventListener("pointercancel", reset);
  canvas.addEventListener("pointerleave", reset);
}

function wireEvents() {
  dom.btnModeSingle.addEventListener("click", () => setMode("single"));
  dom.btnModeCompare.addEventListener("click", () => setMode("compare"));
  dom.btnCamFps.addEventListener("click", () => setCameraMode("fps"));
  dom.btnCamOrbit.addEventListener("click", () => setCameraMode("orbit"));
  dom.btnResetOrbit.addEventListener("click", () => {
    vpA.resetOrbit();
    vpB.resetOrbit();
  });

  dom.selectModelA.addEventListener("change", async () => {
    state.modelAId = dom.selectModelA.value;
    await reloadVisibleSlots(true);
  });
  dom.selectModelB.addEventListener("change", async () => {
    state.modelBId = dom.selectModelB.value;
    await reloadVisibleSlots(true);
  });
  dom.btnSwap.addEventListener("click", () => setModels(state.modelBId, state.modelAId));
  dom.btnCopyLink.addEventListener("click", copyLink);
  dom.btnNextProblem.addEventListener("click", nextProblem);

  for (const btn of dom.speedBtns) {
    btn.addEventListener("click", () => setSpeed(btn.dataset.speed));
  }

  dom.btnPlay.addEventListener("click", () => {
    state.playing = !state.playing;
    if (state.playing) {
      if (state.progress >= 1) {
        state.progress = 0;
        applyProgress(0, false);
      }
      state.playMode = state.loop ? "loop" : "oneshot";
      state.lastTickMs = performance.now();
    }
    updateTimelineReadout();
  });

  dom.btnIdle.addEventListener("click", () => {
    state.playing = false;
    state.playMode = "idle";
    applyProgress(0, true);
  });

  dom.chkLoop.addEventListener("change", () => {
    state.loop = dom.chkLoop.checked;
    if (state.playing) {
      state.playMode = state.loop ? "loop" : "oneshot";
    }
  });

  dom.scrubber.addEventListener("input", () => {
    state.playing = false;
    state.playMode = "idle";
    applyProgress(Number(dom.scrubber.value) / 1000, true);
  });

  attachCanvasFireGesture(dom.canvasA);
  attachCanvasFireGesture(dom.canvasB);

  dom.modalClose.addEventListener("click", closeXrayModal);
  dom.modalBackdrop.addEventListener("click", closeXrayModal);
  dom.modalSlotA.addEventListener("click", () => {
    state.modal.slotKey = "a";
    renderModalContent();
  });
  dom.modalSlotB.addEventListener("click", () => {
    state.modal.slotKey = "b";
    renderModalContent();
  });
  dom.modalTabSheet.addEventListener("click", () => {
    state.modal.tab = "sheet";
    renderModalContent();
  });
  dom.modalTabClip.addEventListener("click", () => {
    state.modal.tab = "clip";
    renderModalContent();
  });

  window.addEventListener("keydown", (ev) => {
    if (state.modal.open) {
      if (ev.key === "Escape") closeXrayModal();
      return;
    }
    const tag = (ev.target && ev.target.tagName) || "";
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
    if (ev.metaKey || ev.ctrlKey || ev.altKey) return;

    const key = ev.key.toLowerCase();
    if (/^[1-9]$/.test(key) && state.manifest.tiers[key - 1]) {
      triggerTier(state.manifest.tiers[key - 1].id, true);
    } else if (key === "r") {
      triggerTier(tierByType("empty_reload"), true);
    } else if (key === " ") {
      ev.preventDefault();
      dom.btnPlay.click();
    } else if (key === "arrowleft" || key === "arrowright") {
      ev.preventDefault();
      stepFrame(key === "arrowleft" ? -1 : 1);
    } else if (key === "n") {
      nextProblem();
    } else if (key === "c") {
      copyLink();
    } else if (key === "x" && state.mode === "compare") {
      setModels(state.modelBId, state.modelAId);
    }
  });
}

// Read-only & verification API
window.__FPS_BENCH_VIEWER__ = {
  getState: () => ({
    ready: state.ready,
    errors: window.__VIEWER_ERRORS__,
    mode: state.mode,
    cameraMode: state.cameraMode,
    activeTier: state.activeTier,
    modelAId: state.modelAId,
    modelBId: state.modelBId,
    speed: state.speed,
    playing: state.playing,
    progress: state.progress,
    slots: {
      a: vpA.getDebugInfo(),
      b: vpB.getDebugInfo(),
    },
  }),
  sampleBonePositions: (slot = "a") => (slot === "b" ? vpB : vpA).sampleBoneWorldPositions(),
  setProgress: (p) => {
    state.playing = false;
    state.playMode = "idle";
    applyProgress(p, true);
  },
  setMode: (m) => setMode(m),
  setCameraMode: (c) => setCameraMode(c),
  setSpeed: (s) => setSpeed(s),
  triggerTier: (t, autoPlay = false) => triggerTier(t, autoPlay),
  setModels: (aId, bId) => setModels(aId || state.modelAId, bId || state.modelBId),
  openXray: (slot = "a", tab = "sheet") => openXrayModal(slot, tab),
  closeXray: () => closeXrayModal(),
};

async function init() {
  wireEvents();
  try {
    const [manifest, config] = await Promise.all([loadManifest(), loadConfig()]);
    if (!manifest.models.length) throw new Error("runs_manifest.json lists no models.");
    state.manifest = manifest;
    state.config = config;
    state.leaderboard = await buildLeaderboard(manifest, config);
    manifest.tiers = publicTiers(manifest); // the inspector only lists what can be played
    state.activeTier = manifest.tiers[0].id;
    buildTierButtons();

    // Defaults follow the leaderboard: best AI model first, the next one as B. A link overrides them.
    const link = readLink();
    const order = state.leaderboard.rows.map((r) => r.id);
    if (manifest.tiers.some((t) => t.id === link.tier)) state.activeTier = link.tier;
    state.modelAId = getModelById(link.model) ? link.model : order[0];
    const base = getRow(state.modelAId)?.repeatOf || state.modelAId;
    state.modelBId = getModelById(link.b) ? link.b : order.find((id) => id !== base) || state.modelAId;

    populateModelSelects();
    if (link.compare) setMode("compare");
    await reloadVisibleSlots(true);
    if (link.frame && vpA.getTotalFrames() > 1) pauseAt((link.frame - vpA.clipFrameStart) / (vpA.getTotalFrames() - 1));
    state.ready = true;
    state.lastTickMs = performance.now();
    requestAnimationFrame(tick);
  } catch (err) {
    console.error("[viewer] Init failed:", err);
    window.__VIEWER_ERRORS__.push({ type: "init", message: String(err) });
    dom.inspector.textContent = `Viewer failed to initialize: ${err.message || err}`;
  }
}

init();
