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
  const aiCount = counts.verifiedRuns + counts.provisionalRuns;
  setText(
    "stat-runs-sub",
    `${aiCount} AI runs · ${counts.calibrationRuns} grader demos${counts.provisionalRuns ? ` (${counts.provisionalRuns} prov.)` : ""}`
  );
  setText("stat-verified", String(counts.verifiedRuns));
  setText("stat-verified-sub", counts.verifiedRuns ? `${counts.verifiedModels} verified AI models` : "First live-judge runs pending");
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

function buildLeaderboardTable(table, rows, tiers, { includeCompute = true } = {}) {
  clear(table);
  const thead = el("thead");
  const hr = el("tr");
  const heads = [
    ["#", "col-rank num"],
    ["Model", "col-model"],
    ...tiers.map((t, i) => [`T${i + 1} · ${t.title.replace(/^Tier \d+:\s*/, "")}`, "col-tier num"]),
    ["Mean", "col-mean num"],
    ...(includeCompute ? [["Time / Tokens", "col-compute"]] : [["Notes", "col-judge"]]),
  ];
  for (const [label, cls] of heads) {
    const th = el("th", cls, label);
    th.scope = "col";
    hr.appendChild(th);
  }
  thead.appendChild(hr);
  table.appendChild(thead);

  const tbody = el("tbody");
  for (const row of rows) {
    const tr = el("tr", `lb-row ev-${row.evidence}`);
    const rankText = row.rank !== null ? (row.tied ? `=${row.rank}` : String(row.rank)) : "—";
    tr.appendChild(el("td", `col-rank num${row.tied ? " lb-tied" : ""}`, rankText));
    const modelTd = el("td", "col-model");
    const nameRow = el("span", "lb-model-name", row.displayName);
    if (row.evidence === "provisional") {
      nameRow.appendChild(document.createTextNode(" "));
      nameRow.appendChild(badge(EVIDENCE.provisional.label, EVIDENCE.provisional.tone));
    }
    modelTd.appendChild(nameRow);
    modelTd.appendChild(el("span", "lb-model-provider", row.provider));
    tr.appendChild(modelTd);

    for (const t of tiers) {
      const td = el("td", "col-tier num");
      const c = row.cells[t.id];
      if (!c) {
        td.appendChild(el("span", "lb-missing", "not run"));
      } else {
        const score10 = c.totalScore !== null ? c.totalScore : Math.round((c.reward ?? 0) * 10);
        const btn = el("button", "lb-cell");
        btn.type = "button";
        btn.setAttribute("aria-label", `Play ${row.displayName} on ${t.title}: ${score10}/${c.maxScore}`);
        btn.appendChild(el("span", "lb-score", `${score10}/${c.maxScore}`));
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
    meanTd.appendChild(el("span", "lb-score", row.mean !== null ? `${(row.mean * 10).toFixed(1)}/10` : "—"));
    meanTd.appendChild(el("span", "lb-sub", row.mean !== null ? `${fmtReward(row.mean)} reward` : `${row.coverage}/${tiers.length}`));
    tr.appendChild(meanTd);
    if (includeCompute) {
      tr.appendChild(el("td", "col-compute num", row.compute || "—"));
    } else {
      tr.appendChild(el("td", "col-judge", row.note || "Synthetic grader test"));
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
}

function renderLeaderboard({ leaderboard }) {
  const { rows, tiers, counts } = leaderboard;
  const empty = $("leaderboard-empty");
  empty.hidden = counts.verifiedModels > 0;

  const aiRows = rows.filter((r) => r.evidence === "verified" || r.evidence === "provisional");
  const calibRows = rows.filter((r) => r.evidence === "fixture" || r.evidence === "baseline");

  const table = $("leaderboard-table");
  buildLeaderboardTable(table, aiRows.length ? aiRows : rows, tiers, { includeCompute: aiRows.length > 0 });

  const details = $("calib-details");
  const calibTable = $("calib-table");
  const calibSummary = $("calib-summary");
  if (details && calibTable && calibSummary) {
    if (aiRows.length && calibRows.length) {
      const demoRunCount = calibRows.reduce((acc, r) => acc + Object.keys(r.cells).length, 0);
      calibSummary.textContent = `Show ${demoRunCount} synthetic grader demos (not AI models)`;
      buildLeaderboardTable(calibTable, calibRows, tiers, { includeCompute: false });
      details.hidden = false;
    } else {
      details.hidden = true;
    }
  }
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
