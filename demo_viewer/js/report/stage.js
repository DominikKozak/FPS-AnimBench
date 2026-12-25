// Interactive playtest stage for the research report: embeds PlaytestViewport in a dark
// frame with game-style controls and a Summary (plain language) / Technical panel.

import { PlaytestViewport } from "../viewport.js";
import { extractVerdict, renderInspectorSingle, safeRelativeUrl } from "../inspector.js";
import { badge, clear, el, fmtDuration, fmtReward, fmtScore, fmtTokens, fmtUsd, scoreTone } from "./dom.js";
import { EVIDENCE, cellScore, isAiRow, loadRunDetails, publicTiers, unscoredReason } from "./data.js";
import { RUBRIC_LABELS, buildHumanVerdict } from "./verdicts.js";
import { ModelPicker } from "./picker.js";
import { describeIssue, frameIssues, issueSummary, problemStarts } from "./issues.js";
import { absolute, copyWithFeedback, inspectorHref, reportHref, syncAddress } from "./links.js";

const $ = (id) => document.getElementById(id);
const SEVERITY_GLYPH = { fail: "✕", warn: "!", pass: "✓" };
const DRAG_THRESHOLD_PX = 6; // below this a press on the canvas is a click (fires)
const ZOOM_STEP = 0.8; // "+" multiplies the orbit distance by this, "−" divides by it
const DEMO_HOLD_MS = 900; // pause on the last frame while the opening run repeats
const DRAG_HINT_KEY = "fpsbench.dragHintSeen";

function readFlag(key) {
  try {
    return window.localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function writeFlag(key) {
  try {
    window.localStorage.setItem(key, "1");
  } catch {
    /* storage unavailable (private mode): the hint simply shows again next visit */
  }
}

export class ReportStage {
  // onSelect(modelId, tierId) runs after every selection change (the report highlights that model),
  // onWatch(modelId, tierId) when the visitor plays a run or opens one of its frames.
  constructor({ manifest, config, leaderboard, onSelect, onWatch }) {
    this.onSelect = onSelect;
    this.onWatch = onWatch;
    this.manifest = manifest;
    this.config = config;
    this.leaderboard = leaderboard;
    this.tiers = publicTiers(manifest);
    this.fireTier = this.tiers.find((t) => t.task_type === "controlled_pair")?.id; // what a click in the view plays
    this.reloadTier = this.tiers.find((t) => t.task_type === "empty_reload")?.id; // what R plays

    this.dom = {
      frame: $("stage-frame"),
      viewport: $("stage-viewport"),
      canvas: $("stage-canvas"),
      compareLink: $("case-compare-link"),
      copyLink: $("case-copy-link"),
      issues: $("stage-issues"),
      helpBtn: $("stage-help"),
      helpDialog: $("help-dialog"),
      helpClose: $("help-dialog-close"),
      hudName: $("hud-name"),
      hudEvidence: $("hud-evidence"),
      hudScore: $("hud-score"),
      hudCollision: $("hud-collision"),
      hudFrame: $("hud-frame"),
      crosshair: $("stage-crosshair"),
      overlay: $("stage-overlay"),
      overlayTitle: $("stage-overlay-title"),
      overlayDesc: $("stage-overlay-desc"),
      toast: $("stage-toast"),
      tierBtns: this.tiers.map((t) => this.buildTierButton(t)),
      play: $("stage-play"),
      loop: $("stage-loop"),
      scrubber: $("stage-scrubber"),
      ticks: $("stage-ticks"),
      viewSeg: $("view-seg"),
      camFps: $("stage-cam-fps"),
      camOrbit: $("stage-cam-orbit"),
      backFps: $("stage-back-fps"),
      resetOrbit: $("stage-reset-orbit"),
      zoomControls: $("zoom-controls"),
      zoomIn: $("stage-zoom-in"),
      zoomOut: $("stage-zoom-out"),
      dragHint: $("drag-hint"),
      hintFps: $("hud-hint-fps"),
      hintOrbit: $("hud-hint-orbit"),
      speedBtns: Array.from(document.querySelectorAll(".stage-speed")),
      tabSummary: $("tab-summary"),
      tabTechnical: $("tab-technical"),
      panelSummary: $("panel-summary"),
      panelTechnical: $("panel-technical"),
      inspectorLink: $("inspector-link"),
      dialog: $("xray-dialog"),
      dialogTitle: $("xray-dialog-title"),
      dialogBody: $("xray-dialog-body"),
      dialogSheet: $("xray-tab-sheet"),
      dialogClip: $("xray-tab-clip"),
      dialogClose: $("xray-dialog-close"),
    };

    this.picker = new ModelPicker({
      root: $("model-picker"),
      leaderboard,
      tiers: this.tiers,
      onPick: (modelId, tierId) => this.pickModel(modelId, tierId),
    });
    this.issues = new Map();

    this.vp = new PlaytestViewport(this.dom.canvas, this.dom.viewport, "stage", {
      background: 0x1c2027,
      gridMajor: 0x4a5160,
      gridMinor: 0x343a45,
      // Orbit zoom limits, relative to the rig's bounding sphere / default 3/4 framing.
      zoomLimits: { minRadiusFactor: 0.6, maxDefaultFactor: 2.5 },
    });
    this.vp.setWheelZoom(false); // wheel scrolls the page until the 3D view has focus

    this.state = {
      modelId: null,
      tierId: null,
      slot: null, // { model, run, telemetry, rewardDetails, judgeReport, prefilterReport }
      loadSeq: 0,
      playing: false,
      loop: false,
      demo: false, // opening playback: repeats until the visitor touches a control
      demoHoldUntil: 0,
      speed: 1,
      progress: 0,
      lastTick: 0,
      camera: "fps",
      tab: "summary",
      visible: true,
      lastFrame: -1,
      xrayTab: "sheet",
      ready: false,
      dragHintSeen: readFlag(DRAG_HINT_KEY),
      wheelHintShown: false,
    };
  }

  buildTierButton(tier) {
    const btn = el("button", "stage-tier");
    btn.type = "button";
    btn.dataset.tier = tier.id;
    btn.append(el("kbd", "", tier.hotkey), el("span", "stage-tier-name", tier.title), el("span", "stage-tier-score num"));
    $("stage-tiers").appendChild(btn);
    return btn;
  }

  getModel(id) {
    return this.manifest.models.find((m) => m.id === id) || null;
  }

  getRow(id) {
    return this.leaderboard.allRows.find((r) => r.id === id) || null;
  }

  // link: { model, tier, frame } from the page address, or an empty object.
  init(link = {}) {
    this.wire();
    this.dom.dragHint.hidden = this.state.dragHintSeen;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) this.state.visible = e.isIntersecting;
      },
      { threshold: [0, 0.01] }
    );
    observer.observe(this.dom.frame);
    requestAnimationFrame((t) => this.tick(t));

    const linked = this.getModel(link.model);
    if (linked?.runs && Object.keys(linked.runs).length) {
      const tier = linked.runs[link.tier] ? link.tier : Object.keys(linked.runs)[0];
      return this.select(linked.id, tier, { frame: link.frame, demo: !link.frame });
    }
    const cases = this.config.featured_cases || [];
    const valid = cases.filter((c) => this.getModel(c.model)?.runs?.[c.tier]);
    const def = valid.find((c) => c.id === this.config.default_case) || valid[0];
    if (def) return this.select(def.model, def.tier, { demo: true });
    const first = this.manifest.models.find((m) => m.runs && Object.keys(m.runs).length);
    if (first) return this.select(first.id, Object.keys(first.runs)[0], { demo: true });
    this.showOverlay("No runs exported yet", "Add a run with scripts/export_to_viewer.py.");
    return Promise.resolve();
  }

  // Keeps the current task when the new model has it.
  pickModel(modelId, tierId = null) {
    const runs = this.getModel(modelId)?.runs || {};
    const next = tierId || (runs[this.state.tierId] ? this.state.tierId : Object.keys(runs)[0]);
    if (next) this.select(modelId, next, { autoplay: true });
  }

  wire() {
    const d = this.dom;
    for (const btn of d.tierBtns) {
      btn.addEventListener("click", () => this.pressTier(btn.dataset.tier));
    }
    d.play.addEventListener("click", () => this.togglePlay());
    d.loop.addEventListener("change", () => {
      this.state.loop = d.loop.checked;
    });
    d.scrubber.addEventListener("input", () => {
      this.state.playing = false;
      this.applyProgress(Number(d.scrubber.value) / 1000);
    });
    d.camFps.addEventListener("click", () => this.setCamera("fps"));
    d.camOrbit.addEventListener("click", () => {
      this.setCamera("orbit");
      d.backFps.focus({ preventScroll: true }); // keeps focus in the stage, so wheel zoom works
    });
    d.backFps.addEventListener("click", () => {
      this.setCamera("fps");
      d.camOrbit.focus({ preventScroll: true });
    });
    d.resetOrbit.addEventListener("click", () => this.vp.flyToDefaultOrbit());
    d.zoomIn.addEventListener("click", () => this.zoom(ZOOM_STEP));
    d.zoomOut.addEventListener("click", () => this.zoom(1 / ZOOM_STEP));
    for (const btn of d.speedBtns) {
      btn.addEventListener("click", () => {
        this.state.speed = Number(btn.dataset.speed) || 1;
        for (const b of d.speedBtns) {
          const on = b === btn;
          b.classList.toggle("active", on);
          b.setAttribute("aria-pressed", on ? "true" : "false");
        }
      });
    }
    d.copyLink.addEventListener("click", () => this.copyLink());
    d.helpBtn.addEventListener("click", () => d.helpDialog.showModal());
    d.helpClose.addEventListener("click", () => d.helpDialog.close());
    d.helpDialog.addEventListener("click", (ev) => {
      if (ev.target === d.helpDialog) d.helpDialog.close();
    });
    d.tabSummary.addEventListener("click", () => this.setTab("summary"));
    d.tabTechnical.addEventListener("click", () => this.setTab("technical"));
    for (const tab of [d.tabSummary, d.tabTechnical]) {
      tab.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
          ev.preventDefault();
          const next = this.state.tab === "summary" ? "technical" : "summary";
          this.setTab(next);
          (next === "summary" ? d.tabSummary : d.tabTechnical).focus();
        }
      });
    }

    // FPS mode: a click fires; dragging past the threshold hands the same gesture
    // to OrbitControls ("drag to orbit"). OrbitControls registered its listener first and
    // ignores the press while disabled, so we replay it once orbit is enabled.
    let down = null;
    d.canvas.addEventListener("pointerdown", (ev) => {
      if (!ev.isTrusted) return; // our own replayed press
      d.canvas.focus({ preventScroll: true });
      this.dismissDragHint();
      if (ev.button !== 0 || this.state.camera !== "fps") return;
      down = { id: ev.pointerId, x: ev.clientX, y: ev.clientY };
      try {
        d.canvas.setPointerCapture(ev.pointerId);
      } catch {
        /* capture is a nicety; drags still work without it */
      }
    });
    d.canvas.addEventListener("pointermove", (ev) => {
      if (!down || !ev.isTrusted || ev.pointerId !== down.id || this.state.camera !== "fps") return;
      if (Math.hypot(ev.clientX - down.x, ev.clientY - down.y) <= DRAG_THRESHOLD_PX) return;
      down = null;
      this.setCamera("orbit", { source: "drag" });
      d.viewport.classList.add("is-dragging");
      d.canvas.dispatchEvent(
        new PointerEvent("pointerdown", {
          pointerId: ev.pointerId,
          pointerType: ev.pointerType,
          isPrimary: ev.isPrimary,
          button: 0,
          buttons: 1,
          clientX: ev.clientX,
          clientY: ev.clientY,
          screenX: ev.screenX,
          screenY: ev.screenY,
          bubbles: true,
          cancelable: true,
        })
      );
    });
    const endPress = (ev) => {
      d.viewport.classList.remove("is-dragging");
      if (!down || ev.pointerId !== down.id) return;
      const dist = Math.hypot(ev.clientX - down.x, ev.clientY - down.y);
      down = null;
      if (ev.type === "pointerup" && this.state.camera === "fps" && dist <= DRAG_THRESHOLD_PX) {
        this.pressTier(this.fireTier);
      }
    };
    d.canvas.addEventListener("pointerup", endPress);
    d.canvas.addEventListener("pointercancel", endPress);

    // Wheel zoom only in orbit and only while the 3D view (or its HUD buttons) has focus;
    // otherwise OrbitControls leaves the wheel alone and the page scrolls normally.
    d.viewport.addEventListener("focusin", () => this.updateWheelZoom(true));
    d.viewport.addEventListener("focusout", (ev) => this.updateWheelZoom(d.viewport.contains(ev.relatedTarget)));
    d.viewport.addEventListener(
      "wheel",
      () => {
        if (this.state.camera !== "orbit" || this.vp.controls.enableZoom || this.state.wheelHintShown) return;
        this.state.wheelHintShown = true;
        this.toast("Click the 3D view to zoom with the wheel — or use + / −");
      },
      { passive: true }
    );

    window.addEventListener("keydown", (ev) => this.onKey(ev));

    d.dialogClose.addEventListener("click", () => d.dialog.close());
    d.dialog.addEventListener("click", (ev) => {
      if (ev.target === d.dialog) d.dialog.close();
    });
    d.dialog.addEventListener("close", () => clear(d.dialogBody));
    d.dialogSheet.addEventListener("click", () => this.renderXray("sheet"));
    d.dialogClip.addEventListener("click", () => this.renderXray("clip"));
  }

  onKey(ev) {
    if (ev.defaultPrevented || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if (this.dom.dialog.open || this.dom.helpDialog.open) return;
    const tag = (ev.target && ev.target.tagName) || "";
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
    const key = ev.key.toLowerCase();
    if (key === "escape" && this.state.camera === "orbit" && this.dom.frame.contains(document.activeElement)) {
      this.setCamera("fps");
      this.dom.canvas.focus({ preventScroll: true });
      return;
    }
    // Space only when focus is inside the stage, so page scrolling keeps working.
    if (key === " ") {
      if (this.dom.frame.contains(document.activeElement) && document.activeElement.tagName !== "BUTTON") {
        ev.preventDefault();
        this.togglePlay();
      }
      return;
    }
    if (!this.state.visible) return;
    if (/^[1-9]$/.test(key) && this.tiers[key - 1]) this.pressTier(this.tiers[key - 1].id);
    else if (key === "r") this.pressTier(this.reloadTier);
    else if (key === "[") this.picker.step(-1);
    else if (key === "]") this.picker.step(1);
    else if (key === "arrowleft" || key === "arrowright") {
      ev.preventDefault();
      this.jumpToFrame(this.vp.currentFrame + (key === "arrowleft" ? -1 : 1));
    } else if (key === "n") this.nextProblem();
    else if (key === "v") this.setCamera(this.state.camera === "orbit" ? "fps" : "orbit");
    else if (key === "c") this.copyLink();
    else if (key === "?") this.dom.helpDialog.showModal();
  }

  pressTier(tierId) {
    const model = this.getModel(this.state.modelId);
    const tier = this.tiers.find((t) => t.id === tierId);
    if (!tier) return;
    if (!model?.runs?.[tierId]) {
      const row = this.getRow(this.state.modelId);
      this.toast(`${row?.shortName || "This model"} has no ${tier.title.replace(/^Tier \d+:\s*/, "")} run yet`);
      return;
    }
    if (tierId === this.state.tierId) {
      this.restart();
      return;
    }
    this.select(this.state.modelId, tierId, { autoplay: true });
  }

  jumpToFrame(frame) {
    if (!this.state.slot) return;
    const total = this.vp.getTotalFrames();
    this.state.playing = false;
    this.applyProgress(total > 1 ? (frame - this.vp.clipFrameStart) / (total - 1) : 0);
  }

  nextProblem() {
    const starts = problemStarts(this.issues, this.vp.clipFrameStart, this.vp.clipFrameEnd);
    if (!starts.length) {
      this.toast("No problems on this timeline");
      return;
    }
    this.jumpToFrame(starts.find((n) => n > this.vp.currentFrame) ?? starts[0]);
  }

  // A paused frame is part of the link, so a reviewer lands on the exact problem.
  copyLink() {
    const { modelId: model, tierId: tier, progress } = this.state;
    const frame = progress > 0 && progress < 1 ? this.vp.currentFrame : null;
    return copyWithFeedback(this.dom.copyLink, absolute(reportHref({ model, tier, frame })));
  }

  toast(text) {
    const t = this.dom.toast;
    t.textContent = text;
    t.hidden = false;
    clearTimeout(this.toastTimer);
    this.toastTimer = setTimeout(() => {
      t.hidden = true;
    }, 2200);
  }

  showOverlay(title, desc) {
    this.dom.overlayTitle.textContent = title;
    this.dom.overlayDesc.textContent = desc || "";
    this.dom.overlay.hidden = false;
  }

  async select(modelId, tierId, { autoplay = false, frame = null, sync = autoplay, demo = false } = {}) {
    const model = this.getModel(modelId);
    const runRaw = model?.runs?.[tierId];
    const seq = ++this.state.loadSeq;
    this.state.modelId = modelId;
    this.state.tierId = tierId;
    this.state.playing = false;
    this.state.demo = false;
    this.state.progress = 0;
    this.state.lastFrame = -1;
    this.updateSelectionUi();
    if (sync) syncAddress({ model: modelId, tier: tierId });
    this.onSelect?.(modelId, tierId);
    if (runRaw && frame) this.onWatch?.(modelId, tierId);
    if (!runRaw) {
      this.state.slot = null;
      this.renderTimeline();
      await this.vp.loadRun(null, null);
      this.showOverlay("No run for this task", "Export one with scripts/export_to_viewer.py.");
      this.renderPanels();
      return;
    }
    this.dom.frame.classList.add("is-loading");
    try {
      const details = await loadRunDetails(modelId, tierId, runRaw);
      if (seq !== this.state.loadSeq) return;
      const run = { ...runRaw, glbUrl: safeRelativeUrl(runRaw.paths?.glb) };
      this.state.slot = { model, run, ...details };
      const res = await this.vp.loadRun(run, details.telemetry);
      if (seq !== this.state.loadSeq || res.stale) return;
      this.dom.overlay.hidden = true;
      this.vp.setCameraMode(this.state.camera);
      this.renderTimeline();
      this.applyProgress(0);
      this.renderPanels();
      if (frame) this.jumpToFrame(frame);
      else if (autoplay) this.restart();
      else if (demo) this.playDemo();
    } catch (err) {
      if (seq !== this.state.loadSeq) return;
      console.error("[report] Failed to load run:", err);
      window.__VIEWER_ERRORS__.push({ type: "load", message: String(err) });
      this.state.slot = null;
      this.showOverlay("Couldn't load this run", String(err.message || err));
      this.renderPanels();
    } finally {
      if (seq === this.state.loadSeq) this.dom.frame.classList.remove("is-loading");
    }
  }

  updateSelectionUi() {
    const { modelId, tierId } = this.state;
    const model = this.getModel(modelId);
    const row = this.getRow(modelId);
    this.picker.update(modelId, tierId);
    for (const btn of this.dom.tierBtns) {
      const tId = btn.dataset.tier;
      const has = Boolean(model?.runs?.[tId]);
      const tCell = row?.cells?.[tId];
      btn.classList.toggle("active", tId === tierId);
      btn.classList.toggle("is-missing", !has);
      btn.setAttribute("aria-disabled", has ? "false" : "true");
      btn.title = has
        ? tId === this.fireTier
          ? "You can also click the picture to fire"
          : ""
        : "Not run for this model";
      const scoreEl = btn.querySelector(".stage-tier-score");
      if (scoreEl) {
        scoreEl.textContent = tCell ? `${cellScore(tCell)}/${tCell.maxScore}` : "not run";
        scoreEl.dataset.tone = tCell ? scoreTone(tCell.reward, tCell.stage) : "muted";
      }
    }
    const cell = row?.cells?.[tierId];
    this.dom.hudName.textContent = row?.fullLabel || model?.name || "—";
    clear(this.dom.hudEvidence);
    const ev = cell?.evidence || row?.evidence;
    // "Verified" needs no label and demos say so in their name; a provisional score must be marked.
    if (ev === "provisional") this.dom.hudEvidence.appendChild(badge(EVIDENCE[ev]?.label || ev, EVIDENCE[ev]?.tone || "muted"));
    this.dom.hudScore.textContent = !cell ? "Not run" : `${cellScore(cell)}/${cell.maxScore}${unscoredReason(cell) ? ` · ${unscoredReason(cell)}` : ""}`;
    this.dom.hudScore.dataset.tone = cell ? scoreTone(cell.reward, cell.stage) : "muted";
    const other = this.compareTarget(modelId, tierId);
    this.dom.inspectorLink.href = inspectorHref({ model: modelId, b: other, tier: tierId });
    this.dom.compareLink.href = inspectorHref({ model: modelId, b: other, tier: tierId, compare: true });
    const otherRow = this.getRow(other);
    this.dom.compareLink.title = otherRow ? `Side by side with ${otherRow.fullLabel}` : "";
  }

  // The best-ranked other AI model with a run for this task; the inspector can change both sides.
  compareTarget(modelId, tierId) {
    const base = this.getRow(modelId)?.repeatOf || modelId;
    const others = this.leaderboard.rows.filter((r) => isAiRow(r) && r.id !== base);
    return (others.find((r) => r.cells[tierId]) || others[0])?.id || modelId;
  }

  // source: "button" glides to the 3/4 inspection view; "drag" keeps the player's view as
  // the starting pose so the drag rotates immediately; "api" switches without animation.
  setCamera(mode, { source = "button" } = {}) {
    const next = mode === "orbit" ? "orbit" : "fps";
    if (next === this.state.camera) return;
    this.state.camera = next;
    this.dismissDragHint();
    if (next === "orbit") {
      if (source === "api") {
        this.vp.resetOrbit();
        this.vp.setCameraMode("orbit");
      } else {
        this.vp.enterOrbitFromFps({ flyToDefault: source !== "drag" });
      }
    } else if (source === "api") {
      this.vp.setCameraMode("fps");
    } else {
      this.vp.returnToFps();
    }
    this.updateCameraUi();
  }

  updateCameraUi() {
    const d = this.dom;
    const orbit = this.state.camera === "orbit";
    d.camFps.classList.toggle("active", !orbit);
    d.camOrbit.classList.toggle("active", orbit);
    d.camFps.setAttribute("aria-pressed", orbit ? "false" : "true");
    d.camOrbit.setAttribute("aria-pressed", orbit ? "true" : "false");
    d.viewSeg.hidden = orbit;
    d.backFps.hidden = !orbit;
    d.resetOrbit.hidden = !orbit;
    d.zoomControls.hidden = !orbit;
    d.hintFps.hidden = orbit;
    d.hintOrbit.hidden = !orbit;
    d.crosshair.hidden = orbit;
    d.viewport.classList.toggle("orbit-mode", orbit);
    this.updateWheelZoom(d.viewport.contains(document.activeElement));
    this.updateZoomButtons();
  }

  updateWheelZoom(focusInside) {
    this.vp.setWheelZoom(this.state.camera === "orbit" && Boolean(focusInside));
  }

  zoom(factor) {
    if (this.state.camera !== "orbit") return;
    this.vp.zoomBy(factor);
  }

  updateZoomButtons() {
    if (this.state.camera !== "orbit") return;
    // Judge by where the camera is heading, so a click at the limit disables at once.
    const z = this.vp.getZoomState();
    const anim = this.vp.camAnim;
    const dist = anim && anim.toDist !== null ? anim.toDist : z.distance;
    const atMin = dist <= z.min * 1.01;
    const atMax = dist >= z.max * 0.99;
    if (this.dom.zoomIn.disabled !== atMin) this.dom.zoomIn.disabled = atMin;
    if (this.dom.zoomOut.disabled !== atMax) this.dom.zoomOut.disabled = atMax;
  }

  dismissDragHint() {
    const hint = this.dom.dragHint;
    if (this.state.dragHintSeen) return;
    this.state.dragHintSeen = true;
    writeFlag(DRAG_HINT_KEY);
    hint.classList.add("is-leaving");
    setTimeout(() => {
      hint.hidden = true;
    }, 360);
  }

  setTab(tab) {
    this.state.tab = tab === "technical" ? "technical" : "summary";
    const tech = this.state.tab === "technical";
    this.dom.tabSummary.setAttribute("aria-selected", tech ? "false" : "true");
    this.dom.tabTechnical.setAttribute("aria-selected", tech ? "true" : "false");
    this.dom.tabSummary.tabIndex = tech ? -1 : 0;
    this.dom.tabTechnical.tabIndex = tech ? 0 : -1;
    this.dom.panelSummary.hidden = tech;
    this.dom.panelTechnical.hidden = !tech;
    this.renderPanels();
  }

  ensureVisibleIfOnScreen() {
    const r = this.dom.frame.getBoundingClientRect();
    if (r.bottom > 0 && r.top < window.innerHeight) {
      this.state.visible = true;
    }
  }

  // Plays the opening run on its own, so the page shows motion before anyone finds the Play button.
  playDemo() {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    this.state.demo = true;
    this.state.demoHoldUntil = 0;
    this.state.playing = true;
    this.state.lastTick = performance.now();
    this.updateTransport();
  }

  restart() {
    if (!this.state.slot) return;
    this.onWatch?.(this.state.modelId, this.state.tierId);
    this.state.demo = false;
    this.ensureVisibleIfOnScreen();
    this.state.progress = 0;
    this.state.playing = true;
    this.state.lastTick = performance.now();
    this.applyProgress(0);
  }

  togglePlay() {
    if (!this.state.slot) return;
    if (!this.state.playing && this.state.progress >= 1) this.state.progress = 0;
    this.state.demo = false;
    this.state.playing = !this.state.playing;
    if (this.state.playing) {
      this.onWatch?.(this.state.modelId, this.state.tierId);
      this.ensureVisibleIfOnScreen();
    }
    this.state.lastTick = performance.now();
    this.updateTransport();
  }

  applyProgress(p) {
    this.state.progress = Math.max(0, Math.min(1, Number(p) || 0));
    if (this.state.slot) this.vp.setNormalizedProgress(this.state.progress);
    this.updateFrameHud();
    this.updateTransport();
    if (this.vp.currentFrame !== this.state.lastFrame) {
      this.state.lastFrame = this.vp.currentFrame;
      if (this.state.tab === "technical") this.renderTechnical();
    }
  }

  updateTransport() {
    this.dom.scrubber.value = String(Math.round(this.state.progress * 1000));
    this.dom.play.textContent = this.state.playing ? "Pause" : "Play";
    this.dom.play.setAttribute("aria-pressed", this.state.playing ? "true" : "false");
  }

  updateFrameHud() {
    const vp = this.vp;
    const rel = vp.currentFrame - vp.clipFrameStart + 1;
    this.dom.hudFrame.textContent = this.state.slot ? `Frame ${rel} / ${vp.getTotalFrames()} · ${vp.fps} fps` : "—";
    const issue = this.state.slot ? this.issues.get(vp.currentFrame) : null;
    const chip = this.dom.hudCollision;
    chip.hidden = !issue;
    if (issue) {
      chip.textContent = describeIssue(issue);
      chip.dataset.tone = issue.clip ? "fail" : "contact";
    }
  }

  // Two thin lanes above the slider (clipping, contact problems) plus a clickable legend.
  renderTimeline() {
    const { ticks, issues: legend } = this.dom;
    clear(ticks);
    clear(legend);
    const slot = this.state.slot;
    this.issues = slot ? frameIssues(slot.telemetry, slot.judgeReport) : new Map();
    if (!slot) return;
    const vp = this.vp;
    const total = vp.getTotalFrames();
    const [first, last] = [vp.clipFrameStart, vp.clipFrameEnd];
    const lane = (test, tone) => {
      for (let n = first; n <= last; n += 1) {
        if (!test(this.issues.get(n))) continue;
        let end = n;
        while (end < last && test(this.issues.get(end + 1))) end += 1;
        const seg = el("span", `lane-seg lane-${tone}`);
        const half = 0.5 / Math.max(1, total - 1);
        const from = Math.max(0, (n - first) / Math.max(1, total - 1) - half);
        const to = Math.min(1, (end - first) / Math.max(1, total - 1) + half);
        seg.style.left = `${(from * 100).toFixed(2)}%`;
        seg.style.width = `${((to - from) * 100).toFixed(2)}%`;
        ticks.appendChild(seg);
        n = end;
      }
    };
    lane((i) => Boolean(i?.clip), "clip");
    lane((i) => Boolean(i?.contacts.length), "contact");

    const rows = issueSummary(this.issues, first, last);
    for (const row of rows) {
      const btn = el("button", "issue-btn");
      btn.type = "button";
      btn.title = `Go to frame ${row.frame}`;
      btn.appendChild(el("span", `issue-key lane-${row.tone}`));
      btn.appendChild(el("span", "", row.text));
      btn.addEventListener("click", () => this.jumpToFrame(row.frame));
      legend.appendChild(btn);
    }
    const starts = problemStarts(this.issues, first, last);
    if (starts.length) {
      const next = el("button", "issue-btn issue-next", "Next problem");
      next.type = "button";
      next.appendChild(el("kbd", "", "N"));
      next.addEventListener("click", () => this.nextProblem());
      legend.appendChild(next);
    } else if (!rows.length && slot.telemetry) {
      legend.appendChild(el("span", "issue-clean", "No problems on this timeline"));
    }
  }

  tick(now) {
    requestAnimationFrame((t) => this.tick(t));
    if (!this.state.visible) {
      this.state.lastTick = now;
      return;
    }
    if (this.state.playing && this.state.slot) {
      const dt = Math.min(0.1, Math.max(0, (now - this.state.lastTick) / 1000));
      this.state.lastTick = now;
      // Short fixtures (2–6 frames) get a minimum duration so they stay legible.
      const duration = Math.max(0.5, this.vp.getDurationSec());
      let next = this.state.progress + (dt * this.state.speed) / duration;
      if (next >= 1) {
        if (this.state.loop) {
          next %= 1;
        } else if (this.state.demo) {
          // Hold the last pose for a moment, then start over.
          if (!this.state.demoHoldUntil) this.state.demoHoldUntil = now + DEMO_HOLD_MS;
          next = now < this.state.demoHoldUntil ? 1 : 0;
          if (next === 0) this.state.demoHoldUntil = 0;
        } else {
          next = 1;
          this.state.playing = false; // hold the final pose (every task ends in a grip)
        }
      }
      this.applyProgress(next);
    } else if (this.vp.cameraMode === "orbit") {
      this.vp.render(); // damping, camera glides (incl. the glide back to FPS) and zoom tweens
    }
    if (this.state.camera === "orbit") this.updateZoomButtons();
  }

  // ---------- Panels ----------

  renderPanels() {
    if (this.state.tab === "technical") this.renderTechnical();
    else this.renderSummary();
  }

  renderSummary() {
    const panel = this.dom.panelSummary;
    clear(panel);
    const slot = this.state.slot;
    const row = this.getRow(this.state.modelId);
    const cell = row?.cells?.[this.state.tierId];
    const tier = this.tiers.find((t) => t.id === this.state.tierId);
    if (!slot || !cell) {
      panel.appendChild(el("p", "panel-empty", "No run exported for this model and task."));
      return;
    }
    const verdict = extractVerdict(slot);
    const human = buildHumanVerdict({
      verdict,
      run: slot.run,
      judgeReport: slot.judgeReport,
    });

    const head = el("div", "verdict-head");
    head.appendChild(el("p", "verdict-kicker", `${tier?.title || this.state.tierId}`));
    head.appendChild(el("h3", `verdict-headline tone-${human.tone}`, human.headline));
    const score = el("div", "verdict-score");
    score.appendChild(el("span", "verdict-reward num", `${cellScore(cell)}/${cell.maxScore}`));
    score.appendChild(el("span", "verdict-score-sub", unscoredReason(cell) ? (cell.timedOut ? "ran out of time" : "rejected before scoring") : `reward ${fmtReward(cell.reward)}`));
    head.appendChild(score);
    panel.appendChild(head);

    const list = el("ul", "findings");
    for (const f of human.findings) {
      const li = el("li", `finding sev-${f.severity}`);
      const glyph = el("span", "finding-glyph", SEVERITY_GLYPH[f.severity]);
      glyph.setAttribute("aria-label", f.severity === "fail" ? "Failure" : f.severity === "warn" ? "Warning" : "Pass");
      li.appendChild(glyph);
      const body = el("div", "finding-body");
      body.appendChild(el("p", "finding-title", f.title));
      li.appendChild(body);
      list.appendChild(li);
    }
    panel.appendChild(list);

    panel.appendChild(el("h4", "panel-subhead", "Score breakdown"));
    if (verdict.evalMap) {
      const rub = el("div", "rubric");
      for (const item of RUBRIC_LABELS) {
        const max = verdict.maxPoints[item.key] ?? 2;
        const s = Math.max(0, Math.min(max, Number(verdict.evalMap[item.key] ?? 0)));
        const r = el("div", "rubric-row");
        r.appendChild(el("span", "rubric-name", item.label));
        const track = el("span", "rubric-track");
        const fill = el("span", `rubric-fill score-${Math.round((s / max) * 2)}`);
        fill.style.width = `${(s / max) * 100}%`;
        track.appendChild(fill);
        r.appendChild(track);
        r.appendChild(el("span", "rubric-val num", `${fmtScore(s)}/${max}`));
        rub.appendChild(r);
      }
      panel.appendChild(rub);
    } else {
      panel.appendChild(
        el(
          "p",
          "panel-note",
          verdict.stage === "prefilter"
            ? "Skipped: the run was rejected before scoring."
            : "No structured rubric in this run's judge report."
        )
      );
    }

    for (const n of human.notes) panel.appendChild(el("p", "panel-note", n));
    if (row && !isAiRow(row)) panel.appendChild(el("p", "panel-note", row.note));
    const cost = cell.stats || {};
    const facts = [
      row?.metaText,
      typeof cost.model_s === "number" ? `${fmtDuration(cost.model_s)} of model time` : null,
      typeof cost.tokens_in === "number" ? `${fmtTokens(cost.tokens_in)} tokens in, ${fmtTokens(cost.tokens_out)} out` : null,
      typeof cell.costUsd === "number" ? `${fmtUsd(cell.costUsd)} at API prices` : null,
    ].filter(Boolean);
    if (facts.length) panel.appendChild(el("p", "panel-note", facts.join(" · ")));
  }

  // Raw measurement behind every Summary sentence, so each claim can be traced.
  buildEvidenceCard() {
    const slot = this.state.slot;
    const { findings } = buildHumanVerdict({
      verdict: extractVerdict(slot),
      run: slot.run,
      judgeReport: slot.judgeReport,
    });
    const withEvidence = findings.filter((f) => f.evidence);
    if (!withEvidence.length) return null;
    const card = el("div", "card");
    card.appendChild(el("h3", "card-title", "Evidence behind the summary"));
    for (const f of withEvidence) {
      card.appendChild(el("p", "evidence-title", f.title));
      card.appendChild(el("p", "finding-evidence", f.evidence));
    }
    return card;
  }

  renderTechnical() {
    const panel = this.dom.panelTechnical;
    if (!this.state.slot) {
      clear(panel);
      panel.appendChild(el("p", "panel-empty", "No run exported for this model and task."));
      return;
    }
    renderInspectorSingle(panel, this.state.slot, this.vp.currentFrame, (_slot, tab) => this.openXray(tab), this.state.tierId);
    const evidence = this.buildEvidenceCard();
    if (evidence) panel.insertBefore(evidence, panel.children[1] || null);
  }

  openXray(tab = "sheet") {
    const slot = this.state.slot;
    if (!slot) return;
    this.dom.dialogTitle.textContent = `X-Ray verification · ${this.getRow(this.state.modelId)?.displayName || ""}`;
    this.renderXray(tab);
    if (!this.dom.dialog.open) this.dom.dialog.showModal();
  }

  renderXray(tab) {
    const body = this.dom.dialogBody;
    clear(body);
    const paths = this.state.slot?.run?.paths || {};
    const sheet = safeRelativeUrl(paths.xray_contact_sheet);
    const clip = safeRelativeUrl(paths.xray_clip);
    let mode = tab === "clip" && clip ? "clip" : "sheet";
    if (mode === "sheet" && !sheet && clip) mode = "clip";
    this.dom.dialogSheet.disabled = !sheet;
    this.dom.dialogClip.disabled = !clip;
    this.dom.dialogSheet.setAttribute("aria-pressed", mode === "sheet" ? "true" : "false");
    this.dom.dialogClip.setAttribute("aria-pressed", mode === "clip" ? "true" : "false");
    if (mode === "clip" && clip) {
      const v = el("video");
      v.src = clip;
      v.controls = true;
      v.muted = true;
      v.loop = true;
      v.autoplay = true;
      v.playsInline = true;
      body.appendChild(v);
    } else if (sheet) {
      const img = el("img");
      img.src = sheet;
      img.alt = "X-Ray contact sheet: colliding polygons are highlighted in red";
      body.appendChild(img);
    } else {
      body.appendChild(el("p", "panel-note", "No X-Ray media exported for this run."));
    }
  }

  getDebugState() {
    return {
      modelId: this.state.modelId,
      tierId: this.state.tierId,
      playing: this.state.playing,
      progress: this.state.progress,
      camera: this.state.camera,
      dragHintVisible: !this.dom.dragHint.hidden,
      zoomInDisabled: this.dom.zoomIn.disabled,
      zoomOutDisabled: this.dom.zoomOut.disabled,
      tab: this.state.tab,
      visible: this.state.visible,
      viewport: this.vp.getDebugInfo(),
    };
  }
}
