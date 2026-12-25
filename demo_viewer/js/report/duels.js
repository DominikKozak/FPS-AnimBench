// Which pairs of animations people can vote on. Pure functions with no page or network access:
// the vote server (vote_worker/) imports this same file, so both sides agree on the valid pairs.

// One clip per configuration and task: its first attempt that passed the integrity checks.
// Later attempts are not used, so the votes of a pair are not split between near-identical clips.
export function duelClips(manifest, config) {
  const clips = new Map();
  for (const model of manifest.models) {
    if (config.provider_classes?.[model.provider]) continue; // synthetic grader demos
    const group = model.repeat_of || model.id;
    for (const [tier, run] of Object.entries(model.runs || {})) {
      if (!run.paths?.glb) continue; // private tasks have scores only
      const summary = run.summary_cache || {};
      if (summary.stage === "prefilter" || summary.prefilter_passed === false) continue;
      const key = `${tier}|${group}`;
      const attempt = Number(model.attempt || 1);
      if (clips.has(key) && clips.get(key).attempt <= attempt) continue;
      clips.set(key, { id: model.id, group, tier, attempt });
    }
  }
  return [...clips.values()];
}

export function duelKey(tier, idA, idB) {
  return [tier, ...[idA, idB].sort()].join("|");
}

// Every pair of different configurations on the same task: Map(key -> { key, tier, clips: [a, b] }).
export function buildDuels(manifest, config) {
  const clips = duelClips(manifest, config);
  const duels = new Map();
  for (let i = 0; i < clips.length; i += 1) {
    for (let j = i + 1; j < clips.length; j += 1) {
      const [a, b] = [clips[i], clips[j]];
      if (a.tier !== b.tier || a.group === b.group) continue;
      const key = duelKey(a.tier, a.id, b.id);
      duels.set(key, { key, tier: a.tier, clips: [a, b] });
    }
  }
  return duels;
}

export function duelsOfTasks(duels, tiers) {
  return new Map([...duels].filter(([, duel]) => tiers.includes(duel.tier)));
}

const clipKey = (tier, group) => `${tier}|${group}`;

// Pairs in which the visitor can recognize nobody: `known` are "task|configuration" in the order their names were shown.
// When no such pair is left, only the last few names are avoided, and after that nothing.
export function blindDuels(duels, judged, known, recent = 6) {
  const open = [...duels].filter(([key]) => !judged.has(key));
  for (const names of [known, known.slice(-recent)]) {
    const avoid = new Set(names);
    const pool = open.filter(([, d]) => !d.clips.some((c) => avoid.has(clipKey(d.tier, c.group))));
    if (pool.length) return new Map(pool);
  }
  return new Map(open);
}

// A random pair the visitor has not judged yet. A task comes up more often when it has a higher weight and fewer votes
// for that weight, and within a task the pairs with the fewest votes so far (`votes`: { key: n }), so that every model
// and task collects votes even when most visitors judge only a few pairs. Who won never matters here.
export function pickDuel(duels, judged, weights = {}, votes = {}, random = Math.random, all = duels) {
  const open = [...duels.values()].filter((d) => !judged.has(d.key));
  const count = (d) => Number(votes[d.key]) || 0;
  const need = (d) => 1 / (1 + count(d)) ** 2;
  const share = (tier) => Math.max(0.01, Number(weights[tier] ?? 1));
  const tierNeed = {};
  const openNeed = {};
  for (const d of open) openNeed[d.tier] = (openNeed[d.tier] || 0) + need(d);
  for (const tier of Object.keys(openNeed)) {
    const pairs = [...all.values()].filter((d) => d.tier === tier);
    const mean = pairs.reduce((sum, d) => sum + count(d), 0) / pairs.length;
    tierNeed[tier] = share(tier) / (1 + mean / share(tier)) ** 2;
  }
  const weight = (d) => (tierNeed[d.tier] * need(d)) / openNeed[d.tier];
  let left = random() * open.reduce((sum, d) => sum + weight(d), 0);
  for (const d of open) {
    left -= weight(d);
    if (left <= 0) return d;
  }
  return open[open.length - 1] || null;
}

// Wins and duels per configuration from raw counts: [{ tier, winner, loser, n }] with clip ids.
export function standings(counts, manifest) {
  const groupOf = new Map(manifest.models.map((m) => [m.id, m.repeat_of || m.id]));
  const rows = new Map();
  const add = (id, wins, n) => {
    const group = groupOf.get(id);
    if (!group) return;
    const row = rows.get(group) || { id: group, wins: 0, duels: 0 };
    row.wins += wins;
    row.duels += n;
    rows.set(group, row);
  };
  for (const { winner, loser, n } of counts) {
    add(winner, n, n);
    add(loser, 0, n);
  }
  return [...rows.values()].sort((a, b) => b.wins / b.duels - a.wins / a.duels || b.duels - a.duels);
}
