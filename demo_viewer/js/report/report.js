// Entry point of the research report (index.html).

import { EVIDENCE, buildLeaderboard, judgeLabel, loadConfig, loadManifest } from "./data.js";
import { badge, clear, el, fmtReward } from "./dom.js";
import { renderOutcomes, renderSlopeChart, renderSlopeLegend } from "./charts.js";
import { ReportStage } from "./stage.js";

const $ = (id) => document.getElementById(id);
const state = { ready: false, manifest: null, config: null, leaderboard: null, stage: null, showCalibration: true };

function setText(id, text) {
  const node = $(id);
  if (node) node.textContent = text;
}

function renderStats({ manifest, leaderboard }) {
  const { counts } = leaderboard;
  const frames = manifest.tiers.reduce((a, t) => a + Number(t.frame_count || 0), 0);
  setText("stat-tasks", String(manifest.tiers.length));
  setText("stat-tasks-sub", `${frames} keyframed frames in total`);
  setText("stat-runs", String(counts.runs));
  setText("stat-runs-sub", `${counts.calibrationRuns} calibration · ${counts.provisionalRuns} provisional`);
  setText("stat-verified", String(counts.verifiedRuns));
  setText("stat-verified-sub", counts.verifiedRuns ? `${counts.verifiedModels} fully verified models` : "First live-judge runs pending");
  const updated = manifest.updated_at ? new Date(manifest.updated_at) : null;
  if (updated && !Number.isNaN(updated.getTime())) {
    setText("stat-updated", updated.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }));
  }
}

function scrollToStage() {
  const target = $("playtest");
  if (!target) return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  target.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
}

function selectRun(modelId, tierId) {
  state.stage?.select(modelId, tierId, { autoplay: true });
  scrollToStage();
}

function renderLeaderboard({ leaderboard }) {
  const { rows, tiers, counts } = leaderboard;
  const empty = $("leaderboard-empty");
  empty.hidden = counts.verifiedModels > 0;

  const table = $("leaderboard-table");
  clear(table);
  const thead = el("thead");
  const hr = el("tr");
  const heads = [
    ["#", "col-rank num"],
    ["Model", "col-model"],
    ["Evidence", "col-evidence"],
    ...tiers.map((t, i) => [`T${i + 1} · ${t.title.replace(/^Tier \d+:\s*/, "")}`, "col-tier num"]),
    ["Mean", "col-mean num"],
    ["Judge", "col-judge"],
  ];
  for (const [label, cls] of heads) {
    const th = el("th", cls, label);
    th.scope = "col";
    hr.appendChild(th);
  }
  thead.appendChild(hr);
  table.appendChild(thead);

  const tbody = el("tbody");
  let lastGroup = null;
  for (const row of rows) {
    const group = row.evidence === "fixture" || row.evidence === "baseline" ? "calibration" : row.evidence;
    if (group !== lastGroup) {
      const gr = el("tr", "group-row");
      const td = el(
        "td",
        "",
        group === "verified"
          ? "Verified runs · real agent, scored by the deterministic geometry grader (or rejected by the pre-filter)"
          : group === "provisional"
            ? "Provisional · real agent, scored by a non-official judge (heuristic dry-run or the optional VLM layer)"
            : "Calibration samples · synthetic fixtures and baselines used to validate the grader"
      );
      td.colSpan = heads.length;
      gr.appendChild(td);
      tbody.appendChild(gr);
      lastGroup = group;
    }
    const tr = el("tr", `lb-row ev-${row.evidence}`);
    tr.appendChild(el("td", "col-rank num", row.rank !== null ? String(row.rank) : "—"));
    const modelTd = el("td", "col-model");
    modelTd.appendChild(el("span", "lb-model-name", row.displayName));
    modelTd.appendChild(el("span", "lb-model-provider", row.provider));
    tr.appendChild(modelTd);
    const evTd = el("td", "col-evidence");
    evTd.appendChild(badge(EVIDENCE[row.evidence]?.label || row.evidence, EVIDENCE[row.evidence]?.tone || "muted"));
    tr.appendChild(evTd);

    for (const t of tiers) {
      const td = el("td", "col-tier num");
      const c = row.cells[t.id];
      if (!c) {
        td.appendChild(el("span", "lb-missing", "not run"));
      } else {
        const btn = el("button", "lb-cell");
        btn.type = "button";
        btn.setAttribute("aria-label", `Play ${row.displayName} on ${t.title}: reward ${fmtReward(c.reward)}`);
        btn.appendChild(el("span", "lb-score", fmtReward(c.reward)));
        const bar = el("span", "lb-bar");
        const fill = el("span", `lb-bar-fill${c.stage === "prefilter" ? " is-rejected" : ""}`);
        fill.style.width = `${Math.max(0, Math.min(1, c.reward ?? 0)) * 100}%`;
        bar.appendChild(fill);
        btn.appendChild(bar);
        if (c.stage === "prefilter") btn.appendChild(el("span", "lb-sub tone-fail", "rejected"));
        btn.addEventListener("click", () => selectRun(row.id, t.id));
        td.appendChild(btn);
      }
      tr.appendChild(td);
    }
    const meanTd = el("td", "col-mean num");
    meanTd.appendChild(el("span", "lb-score", fmtReward(row.mean)));
    meanTd.appendChild(el("span", "lb-sub", `${row.coverage}/${tiers.length} tiers`));
    tr.appendChild(meanTd);
    const judges = [...new Set(Object.values(row.cells).map((c) => judgeLabel(c.judge)))];
    tr.appendChild(el("td", "col-judge", judges.join(", ")));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
}

function renderCharts() {
  const { leaderboard } = state;
  const host = $("chart-slope");
  renderSlopeLegend($("chart-slope-legend"), leaderboard.rows, state.showCalibration);
  renderSlopeChart(host, {
    rows: leaderboard.rows,
    tiers: leaderboard.tiers,
    showCalibration: state.showCalibration,
    onSelect: selectRun,
  });
  renderOutcomes($("chart-outcomes"), leaderboard.rows, leaderboard.tiers, state.config);
}

function wireCharts() {
  const toggle = $("chart-calibration");
  const auto = state.config.chart_show_calibration;
  state.showCalibration = auto === "auto" ? state.leaderboard.counts.verifiedModels === 0 : Boolean(auto);
  toggle.checked = state.showCalibration;
  toggle.addEventListener("change", () => {
    state.showCalibration = toggle.checked;
    renderCharts();
  });
  let raf = 0;
  let lastWidth = 0;
  const ro = new ResizeObserver((entries) => {
    const w = Math.round(entries[0].contentRect.width);
    if (w === lastWidth) return;
    lastWidth = w;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => renderCharts());
  });
  ro.observe($("chart-slope"));
}

function fillTierBindings(manifest) {
  for (const node of document.querySelectorAll("[data-tier-frames]")) {
    const t = manifest.tiers.find((x) => x.id === node.dataset.tierFrames);
    if (t) node.textContent = `${t.frame_count} frames @ ${t.fps} fps`;
  }
  for (const node of document.querySelectorAll("[data-tier-desc]")) {
    const t = manifest.tiers.find((x) => x.id === node.dataset.tierDesc);
    if (t?.description) node.textContent = t.description;
  }
}

window.__FPS_BENCH_REPORT__ = {
  getState: () => ({
    ready: state.ready,
    errors: window.__VIEWER_ERRORS__,
    counts: state.leaderboard?.counts || null,
    rows: (state.leaderboard?.rows || []).map((r) => ({ id: r.id, evidence: r.evidence, rank: r.rank, mean: r.mean })),
    stage: state.stage?.getDebugState() || null,
  }),
  select: (modelId, tierId) => state.stage?.select(modelId, tierId, { autoplay: false }),
  setTab: (tab) => state.stage?.setTab(tab),
  setCamera: (mode) => state.stage?.setCamera(mode),
  setProgress: (p) => {
    if (!state.stage) return;
    state.stage.state.playing = false;
    state.stage.applyProgress(p);
  },
  sampleBonePositions: () => state.stage?.vp?.sampleBoneWorldPositions() || {},
};

async function init() {
  try {
    const [manifest, config] = await Promise.all([loadManifest(), loadConfig()]);
    state.manifest = manifest;
    state.config = config;
    state.leaderboard = await buildLeaderboard(manifest, config);
    fillTierBindings(manifest);
    renderStats(state);
    renderLeaderboard(state);
    wireCharts();
    renderCharts();
    state.stage = new ReportStage({ manifest, config, leaderboard: state.leaderboard });
    await state.stage.init();
    state.ready = true;
    document.documentElement.dataset.ready = "true";
  } catch (err) {
    console.error("[report] Init failed:", err);
    window.__VIEWER_ERRORS__.push({ type: "init", message: String(err) });
    const box = $("report-error");
    if (box) {
      box.hidden = false;
      box.textContent = `The report could not load its data: ${err.message || err}`;
    }
  }
}

init();
