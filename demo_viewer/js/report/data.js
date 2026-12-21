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
  official_judge_model: "geometry-grader-v1",
  provider_classes: { "pilot-fixture": "fixture", "baseline-nop": "baseline" },
  model_overrides: {},
  featured_cases: [],
  default_case: null,
  chart_show_calibration: "auto",
  verdict_rules: {
    idle_return: {
      tiers: ["tier2_fire_and_recoil", "tier3_empty_reload"],
      max_pos_err_mm: 5.0,
      warn_pos_err_mm: 25.0,
      max_rot_err_deg: 3.0,
      warn_rot_err_deg: 15.0,
    },
    tier1_grip: null,
    tier_expectations: {},
    collision_severity: {
      minor_max_polys: 30,
      severe_max_polys: 80,
      severe_sustained_frame_ratio: 0.3,
    },
  },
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

export async function loadConfig() {
  try {
    const cfg = await fetchJson("./data/report_config.json");
    return {
      ...DEFAULT_CONFIG,
      ...cfg,
      verdict_rules: { ...DEFAULT_CONFIG.verdict_rules, ...(cfg.verdict_rules || {}) },
    };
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
  const o = config.model_overrides?.[model.id] || {};
  const name = o.short_name || o.display_name || model.name || model.id;
  return name.length > 24 ? `${name.slice(0, 23)}…` : name;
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
// (report_config.official_judge_model, i.e. the deterministic geometry-grader-v1) without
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

// Classify every run, then aggregate per model. Returns { rows, tiers, counts }.
export async function buildLeaderboard(manifest, config) {
  const tiers = manifest.tiers;
  const tierIds = tiers.map((t) => t.id);
  const rows = await Promise.all(
    manifest.models.map(async (model) => {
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
          framesWithCollisions: Number(sc.frames_with_collisions ?? 0),
          maxCollidingPolygons: Number(sc.max_colliding_polygons ?? 0),
          collisionBand: typeof sc.collision_band === "number" ? sc.collision_band : null,
          collisionSevere: typeof sc.collision_severe === "boolean" ? sc.collision_severe : null,
          supportGripSeated: typeof sc.support_grip_seated === "boolean" ? sc.support_grip_seated : null,
          mechanicsScore: typeof sc.mechanics_score === "number" ? sc.mechanics_score : null,
          telekinesisCount: Number(sc.telekinesis_count ?? 0),
          judge,
          evidence: runEvidenceClass(providerClass, judge, config),
        };
      }
      const cellList = Object.values(cells);
      const scored = cellList.filter((c) => c.reward !== null);
      const mean = scored.length ? scored.reduce((a, c) => a + c.reward, 0) / scored.length : null;
      let evidence = providerClass;
      if (!evidence) {
        evidence = cellList.length && cellList.every((c) => c.evidence === "verified") ? "verified" : "provisional";
      }
      return {
        id: model.id,
        model,
        displayName: modelDisplayName(model, config),
        shortName: modelShortName(model, config),
        note: modelNote(model, config),
        compute: config.model_overrides?.[model.id]?.compute || null,
        provider: model.provider || "unknown",
        evidence,
        cells,
        coverage: scored.length,
        mean,
        rank: null,
        tied: false,
      };
    })
  );

  // Rank only verified models with full tier coverage; ties share a rank.
  const rankable = rows
    .filter((r) => EVIDENCE[r.evidence]?.rankable && r.coverage === tierIds.length && r.mean !== null)
    .sort((a, b) => b.mean - a.mean);
  let lastMean = null;
  let lastRank = 0;
  rankable.forEach((row, i) => {
    if (lastMean === null || Math.abs(row.mean - lastMean) > 1e-9) lastRank = i + 1;
    row.rank = lastRank;
    lastMean = row.mean;
  });
  const rankCounts = new Map();
  for (const row of rankable) rankCounts.set(row.rank, (rankCounts.get(row.rank) || 0) + 1);
  for (const row of rankable) row.tied = (rankCounts.get(row.rank) || 0) > 1;

  const order = { verified: 0, provisional: 1, fixture: 2, baseline: 3 };
  rows.sort((a, b) => {
    const oa = order[a.evidence] ?? 9;
    const ob = order[b.evidence] ?? 9;
    if (oa !== ob) return oa - ob;
    if (a.rank !== null && b.rank !== null) return a.rank - b.rank;
    if (a.rank !== null) return -1;
    if (b.rank !== null) return 1;
    return (b.mean ?? -1) - (a.mean ?? -1);
  });

  const allCells = rows.flatMap((r) => Object.values(r.cells));
  const counts = {
    models: rows.length,
    runs: allCells.length,
    verifiedModels: rows.filter((r) => r.evidence === "verified").length,
    verifiedRuns: allCells.filter((c) => c.evidence === "verified").length,
    provisionalRuns: allCells.filter((c) => c.evidence === "provisional").length,
    calibrationRuns: allCells.filter((c) => c.evidence === "fixture" || c.evidence === "baseline").length,
  };
  return { rows, tiers, counts };
}

// Exclusive "where did this run end" category, aligned with geometry-grader-v1 bands.
export function runOutcome(cell, config) {
  if (cell.stage === "prefilter") return "prefilter";
  const minor = Number(config?.verdict_rules?.collision_severity?.minor_max_polys ?? 30);
  const severe = cell.collisionSevere === true;
  const heavyCollision = cell.collisionBand !== null ? cell.collisionBand === 0 : cell.maxCollidingPolygons > minor;
  if (severe || heavyCollision) return "collision";
  if (cell.telekinesisCount > 0) return "telekinesis";
  if (cell.supportGripSeated === false || cell.mechanicsScore === 0) return "incomplete";
  return "clean";
}
