// Data layer for the research report: loads runs_manifest.json + report_config.json,
// classifies every run by evidence class, and aggregates the leaderboard.
// Pure functions where possible; never fabricates scores.

import { safeRelativeUrl } from "../inspector.js";

export const EVIDENCE = {
  verified: { label: "Verified", tone: "accent", rankable: true },
  provisional: { label: "Provisional", tone: "warn", rankable: false },
  fixture: { label: "Grader demo", tone: "muted", rankable: false },
  baseline: { label: "Grader demo", tone: "muted", rankable: false },
};

const DEFAULT_CONFIG = {
  official_judge_model: "geometry-grader-v2",
  provider_classes: { "pilot-fixture": "fixture", "baseline-nop": "baseline" },
  provider_families: { anthropic: "Claude", google: "Gemini", openai: "GPT" },
  model_overrides: {},
  api_prices: { models: {} },
  featured_cases: [],
  default_case: null,
  breakdown_tier: null,
  family_icons: {},
};

async function fetchJson(url) {
  const resp = await fetch(url, { cache: "no-store" });
  if (!resp.ok) throw new Error(`HTTP ${resp.status} loading ${url}`);
  return resp.json();
}

async function fetchJsonOptional(relPath) {
  const url = safeRelativeUrl(relPath);
  if (!url) return null;
  return fetchJson(url);
}

export async function loadManifest() {
  const manifest = await fetchJson("./data/runs_manifest.json");
  if (!manifest || !Array.isArray(manifest.models) || !Array.isArray(manifest.tiers)) {
    throw new Error("runs_manifest.json is empty or malformed.");
  }
  return manifest;
}

// The correction round is optional: without the file its part of the page stays hidden.
export async function loadCorrections() {
  try {
    return await fetchJson("./data/corrections.json");
  } catch {
    return null;
  }
}

export async function loadConfig() {
  try {
    const cfg = await fetchJson("./data/report_config.json");
    return { ...DEFAULT_CONFIG, ...cfg };
  } catch (err) {
    console.warn("[report] report_config.json unavailable, using defaults:", err);
    return DEFAULT_CONFIG;
  }
}

const detailCache = new Map();

// Loads (and caches) all JSON artifacts of one run. Missing optional files resolve to null.
export function loadRunDetails(modelId, tierId, run) {
  const key = `${modelId}::${tierId}`;
  if (!detailCache.has(key)) {
    const paths = run?.paths || {};
    const promise = Promise.all([
      fetchJsonOptional(paths.telemetry),
      fetchJsonOptional(paths.reward_details),
      fetchJsonOptional(paths.judge_report),
      fetchJsonOptional(paths.prefilter_report),
    ]).then(([telemetry, rewardDetails, judgeReport, prefilterReport]) => ({
      telemetry,
      rewardDetails,
      judgeReport,
      prefilterReport,
    }));
    promise.catch(() => detailCache.delete(key));
    detailCache.set(key, promise);
  }
  return detailCache.get(key);
}

export function modelDisplayName(model, config) {
  const o = config.model_overrides?.[model.id] || {};
  return o.display_name || model.name || model.id;
}

export function modelShortName(model, config) {
  const all = config.model_overrides || {};
  const o = all[model.id] || all[model.repeat_of] || {}; // a repeated attempt uses its first attempt's name
  const name = o.short_name || o.display_name || model.name || model.id;
  return name.length > 24 ? `${name.slice(0, 23)}…` : name;
}

// Family, harness and effort come from the manifest (export_to_viewer.py --family/--harness/--effort);
// report_config.json -> model_overrides can correct any of them.
export function modelMeta(model, config) {
  const o = config.model_overrides?.[model.id] || {};
  const pick = (key) => o[key] || model[key] || null;
  return {
    family: pick("family") || config.provider_families?.[model.provider] || model.provider || "Other",
    harness: pick("harness"),
    effort: pick("effort"),
    repeatOf: model.repeat_of || null,
    attempt: Number(model.attempt || 1),
  };
}

// "Claude Code · high effort", or "" when nothing is known.
export function metaLine({ harness, effort }) {
  return [harness, effort ? `${effort} effort` : null].filter(Boolean).join(" · ");
}

// Company icon of a row (report_config.json -> family_icons), or null.
export function familyIcon(row, config) {
  return safeRelativeUrl(config.family_icons?.[row.family]) || null;
}

// Private tasks (`private: true` in the manifest) have scores only: no brief, no animation, nothing to play or vote on.
export function publicTiers(manifest) {
  return manifest.tiers.filter((t) => !t.private);
}

export function isAiRow(row) {
  return row.evidence === "verified" || row.evidence === "provisional";
}

export function cellScore(cell) {
  return cell.totalScore !== null ? cell.totalScore : Math.round((cell.reward ?? 0) * cell.maxScore * 10) / 10;
}

export function modelNote(model, config) {
  const o = config.model_overrides?.[model.id] || {};
  return o.note || model.notes || "";
}

// Resolve judge provenance for a run: summary_cache (new exports) or reward/judge JSON (older exports).
async function resolveJudge(modelId, tierId, run) {
  const sc = run.summary_cache || {};
  if (typeof sc.judge_mode === "string") {
    return { mode: sc.judge_mode, model: sc.judge_model || null, locked: sc.judge_locked ?? null };
  }
  if (sc.stage === "prefilter" || sc.prefilter_passed === false) {
    return { mode: "deterministic", model: null };
  }
  try {
    const d = await loadRunDetails(modelId, tierId, run);
    const src = d.rewardDetails || d.judgeReport || {};
    if (typeof src.mode === "string") return { mode: src.mode, model: src.model || null };
    if (d.prefilterReport?.passed === false) return { mode: "deterministic", model: null };
  } catch (err) {
    console.warn(`[report] Could not read judge provenance for ${modelId}/${tierId}:`, err);
  }
  return { mode: "unknown", model: null };
}

// A run is leaderboard-grade (Verified) only when it was scored by the one official grader
// (report_config.official_judge_model, i.e. the deterministic geometry-grader-v2) without
// fallbacks, or rejected by the deterministic pre-filter. Heuristic dry-runs and the optional
// VLM layer stay Provisional so every ranked score comes from the same judge.
function runEvidenceClass(providerClass, judge, config) {
  if (providerClass) return providerClass;
  const official = config.official_judge_model || null;
  if (judge.locked === false) return "provisional";
  if (judge.mode === "deterministic") {
    if (!judge.model) return "verified"; // pre-filter rejection: no scoring model involved
    return !official || judge.model === official ? "verified" : "provisional";
  }
  if (judge.mode === "live") {
    return official && judge.model === official ? "verified" : "provisional";
  }
  return "provisional";
}

export function judgeLabel(judge) {
  if (!judge) return "—";
  if (judge.mode === "live") return judge.model ? `${judge.model} · VLM` : "VLM · live";
  if (judge.mode === "dry-run") return "Heuristic dry-run";
  if (judge.mode === "deterministic") return judge.model || "Pre-filter only";
  return "Unknown";
}

// Per-tier mean over attempts, overall mean (0-1) and summed cost of one leaderboard row.
// List prices for a model id. Keys are matched as id prefixes, longest first, so "claude-opus-5-6"
// also covers "claude-opus-5-6-high" and "claude-opus-5-6-high-r2".
function apiPrice(modelId, config) {
  const prices = config.api_prices?.models || {};
  const key = Object.keys(prices)
    .filter((k) => modelId === k || modelId.startsWith(`${k}-`))
    .sort((a, b) => b.length - a.length)[0];
  return key ? prices[key] : null;
}

// API-equivalent cost of one run in USD: the harness's own figure when recorded, otherwise tokens at
// list prices. Null when the cached share is unknown, because it changes the result several times over.
function runCostUsd(stats, price) {
  if (typeof stats?.cost_usd === "number") return stats.cost_usd;
  const { tokens_in: input, tokens_cached: cached, tokens_out: output } = stats || {};
  if (!price || ![input, cached, output].every((v) => typeof v === "number")) return null;
  return ((input - cached) * price.input + cached * price.cached_input + output * price.output) / 1e6;
}

// How far the mean over all tasks can be off by chance (standard error), from how much the attempts at the same task differ.
function meanError(row, tierIds) {
  let sum = 0;
  for (const id of tierIds) {
    const rewards = row.attempts.map((a) => a.cells[id]?.reward).filter((v) => typeof v === "number");
    if (rewards.length < 2) continue;
    const mean = rewards.reduce((a, v) => a + v, 0) / rewards.length;
    sum += rewards.reduce((a, v) => a + (v - mean) ** 2, 0) / (rewards.length - 1) / rewards.length;
  }
  return Math.sqrt(sum) / tierIds.length;
}

function aggregateRow(row, tierIds) {
  row.scores = {};
  const totals = { duration: 0, tokensIn: 0, tokensOut: 0, hasDuration: false, hasTokens: false, cost: 0, costTasks: 0 };
  for (const tierId of tierIds) {
    const cells = row.attempts.map((r) => r.cells[tierId]).filter((c) => c && c.reward !== null);
    if (!cells.length) continue;
    const values = cells.map((c) => c.reward * 10);
    row.scores[tierId] = {
      values,
      n: values.length,
      mean: values.reduce((a, v) => a + v, 0) / values.length,
      min: Math.min(...values),
      max: Math.max(...values),
    };
    const avg = (pick) => {
      const known = cells.map(pick).filter((v) => typeof v === "number");
      return known.length ? known.reduce((a, v) => a + v, 0) / known.length : null;
    };
    const [d, ti, to] = ["model_s", "tokens_in", "tokens_out"].map((key) => avg((c) => c.stats?.[key]));
    const usd = avg((c) => c.costUsd);
    row.scores[tierId].costUsd = usd;
    if (usd !== null) {
      totals.cost += usd;
      totals.costTasks += 1;
    }
    if (d !== null) {
      totals.duration += d;
      totals.hasDuration = true;
    }
    if (ti !== null || to !== null) {
      totals.tokensIn += ti || 0;
      totals.tokensOut += to || 0;
      totals.hasTokens = true;
    }
  }
  const scored = Object.values(row.scores);
  row.coverage = scored.length;
  row.mean = scored.length ? scored.reduce((a, s) => a + s.mean, 0) / scored.length / 10 : null;
  row.totals = totals;
}

// Classify every run, then aggregate per model. Returns { rows, allRows, tiers, counts }: `rows` are
// leaderboard rows (one per configuration), `allRows` also lists every repeated attempt.
export async function buildLeaderboard(manifest, config) {
  const tiers = manifest.tiers;
  const tierIds = tiers.map((t) => t.id);
  const allRows = await Promise.all(
    manifest.models.map(async (model, order) => {
      const providerClass = config.provider_classes?.[model.provider] || null;
      const cells = {};
      for (const tierId of tierIds) {
        const run = model.runs?.[tierId];
        if (!run) continue;
        const judge = await resolveJudge(model.id, tierId, run);
        const sc = run.summary_cache || {};
        cells[tierId] = {
          run,
          reward: typeof sc.reward === "number" ? sc.reward : null,
          totalScore: typeof sc.total_score === "number" ? sc.total_score : null,
          maxScore: typeof sc.max_score === "number" ? sc.max_score : 10,
          stage: sc.stage || null,
          done: typeof sc.done === "number" ? sc.done : null,
          criteria: sc.criteria || null,
          maxPoints: sc.max_points || null,
          stats: run.stats || null,
          timedOut: run.stats?.timed_out === true,
          costUsd: runCostUsd(run.stats, apiPrice(model.id, config)),
          judge,
          evidence: runEvidenceClass(providerClass, judge, config),
        };
      }
      const cellList = Object.values(cells);
      let evidence = providerClass;
      if (!evidence) {
        evidence = cellList.length && cellList.every((c) => c.evidence === "verified") ? "verified" : "provisional";
      }
      const meta = modelMeta(model, config);
      return {
        id: model.id,
        order, // position in the manifest: keeps a color with its model when scores change
        model,
        displayName: modelDisplayName(model, config),
        shortName: modelShortName(model, config),
        note: modelNote(model, config),
        runLabels: config.model_overrides?.[model.id]?.run_labels || {},
        ...meta,
        metaText: metaLine(meta),
        provider: model.provider || "unknown",
        evidence,
        cells,
        attempts: [],
        rank: null,
        tied: false,
      };
    })
  );

  // The same model at several effort levels needs the effort in its label to be told apart.
  for (const row of allRows) {
    const twins = allRows.filter((r) => r.shortName === row.shortName && r.effort !== row.effort);
    const suffix = twins.length && row.effort ? `\u00a0·\u00a0${row.effort}` : "";
    row.shortLabel = row.shortName + suffix;
    row.fullLabel = row.displayName + suffix;
  }

  // Repeated attempts (manifest `repeat_of`) fold into the first attempt's row and are averaged there.
  const byId = new Map(allRows.map((r) => [r.id, r]));
  const rows = [];
  for (const row of allRows) {
    const base = row.repeatOf ? byId.get(row.repeatOf) : null;
    if (base && base !== row && !base.repeatOf) base.attempts.push(row);
    else {
      row.repeatOf = null;
      rows.push(row);
    }
  }
  for (const row of rows) {
    row.attempts = [row, ...row.attempts.sort((a, b) => a.attempt - b.attempt)];
    if (EVIDENCE[row.evidence]?.rankable && row.attempts.some((r) => r.evidence !== "verified")) row.evidence = "provisional";
    aggregateRow(row, tierIds);
  }

  // Rank only verified models with full tier coverage. A place is 1 + the number of models that are ahead by more than
  // chance explains (config.ranking.tie_errors standard errors of the gap), so models too close to call share a place.
  const rankable = rows
    .filter((r) => EVIDENCE[r.evidence]?.rankable && r.coverage === tierIds.length && r.mean !== null)
    .sort((a, b) => b.mean - a.mean);
  const tieErrors = Number(config.ranking?.tie_errors) || 0;
  for (const row of rankable) row.error = meanError(row, tierIds);
  const ahead = (a, b) => a.mean - b.mean > Math.max(1e-9, tieErrors * Math.hypot(a.error, b.error));
  for (const row of rankable) row.rank = 1 + rankable.filter((other) => ahead(other, row)).length;
  const rankCounts = new Map();
  for (const row of rankable) rankCounts.set(row.rank, (rankCounts.get(row.rank) || 0) + 1);
  for (const row of rankable) row.tied = (rankCounts.get(row.rank) || 0) > 1;

  const order = { verified: 0, provisional: 1, fixture: 2, baseline: 3 };
  rows.sort((a, b) => {
    const oa = order[a.evidence] ?? 9;
    const ob = order[b.evidence] ?? 9;
    if (oa !== ob) return oa - ob;
    if (a.rank !== null && b.rank !== null) return b.mean - a.mean;
    if (a.rank !== null) return -1;
    if (b.rank !== null) return 1;
    return (b.mean ?? -1) - (a.mean ?? -1);
  });

  const allCells = allRows.flatMap((r) => Object.values(r.cells));
  const counts = {
    models: rows.length,
    runs: allCells.length,
    verifiedModels: rows.filter((r) => r.evidence === "verified").length,
    verifiedRuns: allCells.filter((c) => c.evidence === "verified").length,
    provisionalRuns: allCells.filter((c) => c.evidence === "provisional").length,
    calibrationRuns: allCells.filter((c) => c.evidence === "fixture" || c.evidence === "baseline").length,
  };
  return { rows, allRows, tiers, counts };
}

// Why a run got 0 without being scored, or null when it was scored.
export function unscoredReason(cell) {
  if (cell?.stage !== "prefilter") return null;
  return cell.timedOut ? "out of time" : "rejected";
}

// What cost this run the most points: "timeout", "prefilter", "unfinished", a criterion name, or "clean".
export function runOutcome(cell) {
  if (cell.stage === "prefilter") return cell.timedOut ? "timeout" : "prefilter";
  if (cell.done !== null && cell.done < UNFINISHED) return "unfinished";
  const lost = Object.entries(cell.maxPoints || {}).map(([key, max]) => [key, max - (cell.criteria?.[key] ?? 0)]);
  const [key, points] = lost.sort((a, b) => b[1] - a[1])[0] || [null, 0];
  return points >= WORTH_NAMING ? key : "clean";
}

const UNFINISHED = 0.9; // share of the task done below which "not finished" is the main story
const WORTH_NAMING = 0.2; // points a criterion must lose to be named as the reason
