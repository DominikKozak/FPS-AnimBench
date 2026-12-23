// Entry point of the research report (index.html).

import { EVIDENCE, buildLeaderboard, cellScore, isAiRow, loadConfig, loadManifest, unscoredReason } from "./data.js";
import { badge, clear, el, fmtDuration, fmtReward, fmtScore, fmtTokens, fmtUsd, plural, scoreTone } from "./dom.js";
import { chartIdentity, renderOutcomes, renderScoreChart, renderScoreLegend } from "./charts.js";
import { readLink } from "./links.js";
import { ReportStage } from "./stage.js";

const $ = (id) => document.getElementById(id);
const state = {
  ready: false,
  manifest: null,
  config: null,
  leaderboard: null,
  stage: null,
  identity: null, // colors or letters per configuration, shared by the chart and the table
  highlightId: null,
  activeRowId: null,
  sort: { key: "rank", dir: 1 },
  showCalibration: true,
};

function setText(id, text) {
  const node = $(id);
  if (node) node.textContent = text;
}

// One line of numbers under the headline.
function renderFacts({ manifest, leaderboard }) {
  const { counts, rows } = leaderboard;
  const aiCount = counts.verifiedRuns + counts.provisionalRuns;
  const aiRows = rows.filter(isAiRow);
  setText("fact-tasks", plural(manifest.tiers.length, "task"));
  setText("fact-runs", plural(aiCount, "AI run"));
  setText("fact-configs", plural(aiRows.length, "configuration"));
  setText("results-count", plural(aiCount, "AI run"));
  if (aiRows.some((r) => r.attempts.length > 1)) setText("results-attempts", "with repeated attempts averaged");
  const updated = manifest.updated_at ? new Date(manifest.updated_at) : null;
  if (updated && !Number.isNaN(updated.getTime())) {
    setText("fact-updated", `Updated ${updated.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}`);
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

// ---------- Leaderboard ----------

function shortTitle(tier) {
  return (tier.title || tier.id).replace(/^Tier \d+:\s*/, "");
}

function scoreButton(text, reward, stage, label, onClick) {
  const btn = el("button", "lb-cell");
  btn.type = "button";
  btn.setAttribute("aria-label", label);
  btn.appendChild(el("span", "lb-score", text));
  const bar = el("span", "lb-bar");
  const fill = el("span", `lb-bar-fill${stage === "prefilter" ? " is-rejected" : ""}`);
  fill.style.width = `${Math.max(0, Math.min(1, reward ?? 0)) * 100}%`;
  bar.appendChild(fill);
  btn.appendChild(bar);
  btn.addEventListener("click", onClick);
  return btn;
}

function tierCell(row, tier) {
  const td = el("td", "col-tier num");
  td.dataset.label = shortTitle(tier); // shown on phones, where each row is a card without column heads
  const score = row.scores[tier.id];
  // The first attempt that has this task is the one a click plays; the picker lists the others.
  const attempt = row.attempts.find((r) => r.cells[tier.id]);
  if (!score || !attempt) {
    td.appendChild(el("span", "lb-missing", "not run"));
    return td;
  }
  const cell = attempt.cells[tier.id];
  const text = `${fmtScore(score.mean)}/10`;
  const usd = score.costUsd === null ? null : fmtUsd(score.costUsd);
  const label = `Play ${row.fullLabel} on ${tier.title}: ${text}${usd ? `, API cost ${usd}` : ""}`;
  const btn = scoreButton(text, score.mean / 10, cell.stage, label, () => selectRun(attempt.id, tier.id));
  btn.dataset.tone = scoreTone(score.mean / 10, cell.stage); // not for grader demos: there a low score is the right result
  if (score.n > 1) btn.appendChild(el("span", "lb-sub lb-attempts", `runs: ${score.values.map(fmtScore).join(", ")}`));
  const reasons = row.attempts.map((r) => unscoredReason(r.cells[tier.id])).filter(Boolean);
  for (const reason of new Set(reasons)) {
    const count = reasons.filter((r) => r === reason).length;
    btn.appendChild(el("span", "lb-sub lb-attempts tone-fail", score.n > 1 ? `${count}× ${reason}` : reason));
  }
  if (usd) btn.appendChild(el("span", "lb-sub lb-usd num", usd));
  td.appendChild(btn);
  return td;
}

// What the same tokens would cost on the paid API; the runs themselves may have used a subscription.
function priceCell(row) {
  const td = el("td", "col-price num");
  td.dataset.label = "API cost";
  const { cost, costTasks } = row.totals;
  if (!costTasks) {
    td.appendChild(el("span", "lb-missing", "unknown"));
    return td;
  }
  td.appendChild(el("span", "lb-price", fmtUsd(cost)));
  const partial = costTasks < row.coverage;
  td.appendChild(el("span", "lb-sub", partial ? `${costTasks} of ${row.coverage} tasks` : `for ${plural(costTasks, "task")}`));
  return td;
}

function costCell(row) {
  const td = el("td", "col-cost");
  td.dataset.label = "Time / Tokens";
  const t = row.totals;
  td.appendChild(el("span", "lb-cost num", t.hasDuration ? fmtDuration(t.duration) : "not recorded"));
  if (t.hasTokens) td.appendChild(el("span", "lb-meta", `${fmtTokens(t.tokensIn)} in / ${fmtTokens(t.tokensOut)} out`));
  td.title = `Sum over ${plural(row.coverage, "task")}${row.attempts.length > 1 ? ", averaged over attempts" : ""}`;
  return td;
}

const SORTS = {
  rank: { value: (r) => (r.rank === null ? null : -r.rank) },
  mean: { value: (r) => r.mean },
  price: { value: (r) => (r.totals.costTasks ? -r.totals.cost : null) }, // cheapest first
  cost: { value: (r) => (r.totals.hasDuration ? -r.totals.duration : null) }, // fastest first
};

// Best value first; rows without a value always stay last.
function sortedRows(rows) {
  const { key, dir } = state.sort;
  if (key === "rank" && dir === 1) return rows;
  if (key === "name") return [...rows].sort((a, b) => dir * a.displayName.localeCompare(b.displayName));
  const value = SORTS[key]?.value || ((r) => r.scores[key]?.mean ?? null);
  return [...rows].sort((a, b) => {
    const [va, vb] = [value(a), value(b)];
    if (va === null || vb === null) return (va === null) - (vb === null);
    return dir * (vb - va);
  });
}

function renderPriceDate(config) {
  const asOf = new Date(config.api_prices?.as_of || "");
  if (Number.isNaN(asOf.getTime())) return;
  setText("price-date", `Prices as of ${asOf.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}.`);
}

function renderLeaderboard() {
  const { rows, tiers, counts } = state.leaderboard;
  $("leaderboard-empty").hidden = counts.verifiedModels > 0;
  const aiRows = rows.filter(isAiRow);
  const table = $("leaderboard-table");
  clear(table);

  const hr = el("tr");
  const heads = [
    ["rank", "#", "col-rank num"],
    ["name", "Model", "col-model"],
    ...tiers.map((t, i) => [t.id, `T${i + 1} · ${shortTitle(t)}`, "col-tier num"]),
    ["mean", "Mean", "col-mean num"],
    ["price", "API cost", "col-price num"],
    ["cost", "Time / Tokens", "col-cost"],
  ];
  for (const [key, label, cls] of heads) {
    const th = el("th", cls);
    th.scope = "col";
    const on = state.sort.key === key;
    if (on) th.setAttribute("aria-sort", state.sort.dir === 1 ? "descending" : "ascending");
    const btn = el("button", "lb-sort", label);
    btn.type = "button";
    btn.appendChild(el("span", "lb-sort-mark", on ? (state.sort.dir === 1 ? "▾" : "▴") : ""));
    btn.addEventListener("click", () => {
      state.sort = { key, dir: on ? -state.sort.dir : 1 };
      renderLeaderboard();
    });
    th.appendChild(btn);
    hr.appendChild(th);
  }
  const thead = el("thead");
  thead.appendChild(hr);
  table.appendChild(thead);

  const tbody = el("tbody");
  for (const row of sortedRows(aiRows)) {
    const tr = el("tr", `lb-row${row.id === state.activeRowId ? " is-active" : ""}`);
    const rankTd = el("td", "col-rank num", row.rank !== null ? (row.tied ? `=${row.rank}` : String(row.rank)) : "—");
    if (row.tied) rankTd.appendChild(el("span", "lb-tie", " (tie)"));
    tr.appendChild(rankTd);
    const modelTd = el("td", "col-model");
    const name = el("span", "lb-model-name", row.fullLabel);
    const key = state.identity?.styles.get(row.id)?.key;
    if (key) name.prepend(el("span", "legend-key", key));
    else if (state.identity) {
      const dot = el("span", "lb-dot"); // same color as this model's dots in the chart
      dot.style.background = state.identity.styles.get(row.id)?.color;
      name.prepend(dot);
    }
    if (row.evidence === "provisional") name.appendChild(badge(EVIDENCE.provisional.label, EVIDENCE.provisional.tone));
    modelTd.appendChild(name);
    if (row.metaText) modelTd.appendChild(el("span", "lb-meta", row.metaText));
    if (row.attempts.length > 1) modelTd.appendChild(el("span", "lb-meta", `mean of ${row.attempts.length} attempts`));
    else if (aiRows.some((r) => r.attempts.length > 1)) modelTd.appendChild(el("span", "lb-meta", "single attempt"));
    tr.appendChild(modelTd);
    for (const t of tiers) tr.appendChild(tierCell(row, t));
    const meanTd = el("td", "col-mean num");
    meanTd.dataset.label = "Mean";
    meanTd.dataset.tone = scoreTone(row.mean);
    meanTd.appendChild(el("span", "lb-score", row.mean !== null ? `${(row.mean * 10).toFixed(1)}/10` : "—"));
    const partial = row.coverage < tiers.length;
    meanTd.appendChild(el("span", "lb-sub", partial ? `${row.coverage} of ${tiers.length} tasks` : `reward ${fmtReward(row.mean)}`));
    tr.appendChild(meanTd);
    tr.appendChild(priceCell(row));
    tr.appendChild(costCell(row));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
}

// Synthetic demos: one line per clip, saying what it proves about the grader.
function renderDemos() {
  const { rows, tiers } = state.leaderboard;
  const demos = rows.filter((r) => !isAiRow(r));
  const list = demos.flatMap((row) => tiers.map((tier, i) => ({ row, tier, i, cell: row.cells[tier.id] }))).filter((d) => d.cell);
  $("calib-details").hidden = !list.length;
  $("calib-summary").textContent = `Grader sanity demos (synthetic) · ${list.length}`;
  const table = $("calib-table");
  clear(table);
  const hr = el("tr");
  for (const label of ["Demo", "Task", "Score", "What it checks"]) {
    const th = el("th", "", label);
    th.scope = "col";
    hr.appendChild(th);
  }
  const thead = el("thead");
  thead.appendChild(hr);
  const tbody = el("tbody");
  for (const { row, tier, i, cell } of list) {
    const tr = el("tr", "lb-row is-demo");
    const label = row.runLabels[tier.id] || row.shortName;
    tr.appendChild(el("td", "lb-model-name", label));
    tr.appendChild(el("td", "", `T${i + 1} · ${shortTitle(tier)}`));
    const td = el("td", "col-tier num");
    const text = `${cellScore(cell)}/${cell.maxScore}`;
    const btn = scoreButton(text, cell.reward, cell.stage, `Play grader demo ${label}: ${text}`, () => selectRun(row.id, tier.id));
    if (cell.stage === "prefilter") btn.appendChild(el("span", "lb-sub tone-fail", "rejected"));
    td.appendChild(btn);
    tr.appendChild(td);
    tr.appendChild(el("td", "col-note", row.note));
    tbody.appendChild(tr);
  }
  table.appendChild(thead);
  table.appendChild(tbody);
}

// ---------- Charts ----------

function setHighlight(rowId) {
  state.highlightId = rowId;
  renderCharts();
}

function renderCharts() {
  const { leaderboard, identity, showCalibration, highlightId } = state;
  const shared = { rows: leaderboard.rows, identity, showCalibration, highlightId, onHighlight: setHighlight };
  renderScoreLegend($("chart-slope-legend"), shared);
  renderScoreChart($("chart-slope"), { ...shared, tiers: leaderboard.tiers, onSelect: selectRun });
  renderOutcomes($("chart-outcomes"), $("chart-outcomes-sub"), {
    allRows: leaderboard.allRows,
    tiers: leaderboard.tiers,
    config: state.config,
    onSelect: selectRun,
  });
  setText(
    "chart-foot",
    [
      identity.many ? "Pick a model in the legend to trace it across tasks." : "",
      "Click a point to play that run.",
      showCalibration ? "Dashed grey lines are synthetic grader demos." : "",
    ]
      .filter(Boolean)
      .join(" ")
  );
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

// The model on the stage is the one marked in the table and traced in a crowded chart.
function onStageSelect(modelId) {
  const picked = state.leaderboard.allRows.find((r) => r.id === modelId);
  if (!picked || !isAiRow(picked)) return;
  const rowId = picked.repeatOf || picked.id;
  if (rowId === state.activeRowId) return;
  state.activeRowId = rowId;
  state.highlightId = rowId;
  renderLeaderboard();
  renderCharts();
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
    renderFacts(state);
    state.identity = chartIdentity(state.leaderboard.rows, manifest);
    renderLeaderboard();
    renderPriceDate(config);
    renderDemos();
    wireCharts();
    renderCharts();
    state.stage = new ReportStage({ manifest, config, leaderboard: state.leaderboard, onSelect: onStageSelect });
    await state.stage.init(readLink());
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
