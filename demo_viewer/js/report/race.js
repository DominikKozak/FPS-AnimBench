// The chart at the top of the page: who leads. One bar per model for its average over all tasks,
// one dot for every attempt, so a small gap between two models can be told from luck.

import { append, clear, el, fmtDuration, fmtScore, fmtUsd, plural } from "./dom.js";
import { familyIcon } from "./data.js";
import { rankedRows } from "./charts.js";

const score = (mean) => (mean * 10).toFixed(1);

export function raceHeadline(rows) {
  const ranked = rankedRows(rows);
  if (!ranked.length) return "Who leads";
  const leaders = ranked.filter((r) => r.rank === 1).map((r) => r.shortLabel);
  if (leaders.length > 3) return `${leaders.length} models share first place on measurements`;
  const names = leaders.length > 1 ? `${leaders.slice(0, -1).join(", ")} and ${leaders[leaders.length - 1]}` : leaders[0];
  return `${names} ${leaders.length > 1 ? "share first place" : "leads"} on measurements`;
}

// Average of every attempt that ran all tasks. An unfinished attempt has no comparable average, so it gets no dot.
function attemptMeans(row, tiers) {
  return row.attempts
    .map((attempt, i) => ({ attempt, number: i + 1, rewards: tiers.map((t) => attempt.cells[t.id]?.reward ?? null) }))
    .filter(({ rewards }) => !rewards.includes(null))
    .map(({ attempt, number, rewards }) => ({ attempt, number, mean: rewards.reduce((a, v) => a + v, 0) / rewards.length }));
}

// "average of 3 attempts · ≈ $14.54 · 1 h 48 min": cost and time only when every task has them.
function facts(row, tiers) {
  const n = row.attempts.length;
  const { cost, costTasks, duration, hasDuration } = row.totals;
  return [n > 1 ? `average of ${plural(n, "attempt")}` : "single attempt", costTasks === tiers.length ? fmtUsd(cost) : null, hasDuration ? fmtDuration(duration) : null]
    .filter(Boolean)
    .join(" · ");
}

// opts: { rows, tiers, config, onSelect(modelId, tierId) }. Returns { shown, waiting, tied }:
// how many models are drawn, the names of those that still miss tasks, and whether any models share a place.
export function renderRace(host, { rows, tiers, config, onSelect }) {
  clear(host);
  const ranked = rankedRows(rows);
  const waiting = rows.filter((r) => r.evidence === "verified" && r.rank === null).map((r) => r.shortLabel);
  if (!ranked.length) {
    host.appendChild(el("p", "lead-empty", "No model has finished all tasks yet. The first bars appear here once one has."));
    return { shown: 0, waiting, tied: false };
  }

  const last = tiers.filter((t) => !t.private).pop();
  const list = el("ol", "lead-list");
  for (const [i, row] of ranked.entries()) {
    const item = el("li", row.rank === 1 ? "lead-row is-first" : "lead-row");
    const name = el("div", "lead-name");
    const label = el("strong");
    const icon = familyIcon(row, config);
    if (icon) {
      const img = el("img", "model-icon");
      img.src = icon;
      img.alt = "";
      label.appendChild(img);
    }
    append(label, row.shortLabel);
    append(name, label, el("span", "", facts(row, tiers)));

    const track = el("div", "lead-track");
    const bar = el("i", "lead-bar");
    bar.style.width = `${row.mean * 100}%`;
    bar.style.setProperty("--i", i);
    track.appendChild(bar);
    const dots = attemptMeans(row, tiers);
    for (const { attempt, number, mean } of dots) {
      const dot = el("button", "lead-dot");
      dot.type = "button";
      dot.style.left = `${mean * 100}%`;
      dot.title = `${row.fullLabel}, attempt ${number}: ${fmtScore(mean * 10)} out of 10. Play it.`;
      dot.setAttribute("aria-label", dot.title);
      dot.addEventListener("click", () => onSelect(attempt.id, last.id));
      track.appendChild(dot);
    }
    append(item, name, track, el("strong", "lead-score num", score(row.mean)));
    list.appendChild(item);
  }

  const scale = el("div", "lead-scale");
  scale.setAttribute("aria-hidden", "true");
  for (const v of [0, 2, 4, 6, 8, 10]) {
    const tick = el("span", "num", String(v));
    tick.style.left = `${v * 10}%`;
    scale.appendChild(tick);
  }
  host.append(list, scale);
  if ("IntersectionObserver" in window && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    host.classList.add("is-waiting");
    const seen = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      seen.disconnect();
      host.classList.remove("is-waiting");
    }, { threshold: 0.25 });
    seen.observe(host);
  }

  return { shown: ranked.length, waiting, tied: ranked.some((r) => r.tied) };
}
