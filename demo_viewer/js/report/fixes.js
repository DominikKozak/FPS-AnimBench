// The correction round under the results: every model got its first attempt back with the grader's notes and one run to fix it.
// Reads data/corrections.json: { model id: { task id: { before, after, kept?, timeout? } } }, scores 0-10. A second number, it never changes the ranking.

import { append, clear, el, plural } from "./dom.js";
import { familyIcon } from "./data.js";

const mean = (list) => list.reduce((a, v) => a + v, 0) / list.length;

// Only models with every task on both sides.
export function fixRows(corrections, rows, tiers) {
  return rows
    .filter((row) => corrections?.[row.id] && tiers.every((t) => Number.isFinite(corrections[row.id][t.id]?.before) && Number.isFinite(corrections[row.id][t.id]?.after)))
    .map((row) => {
      const tasks = tiers.map((t) => ({ tier: t, ...corrections[row.id][t.id] }));
      const sent = tasks.filter((t) => !t.kept);
      return {
        row, tasks, sent: sent.length,
        better: sent.filter((t) => t.after > t.before).length,
        worse: sent.filter((t) => t.after < t.before).length,
        before: mean(tasks.map((t) => t.before)), after: mean(tasks.map((t) => t.after)),
      };
    });
}

export function fixHeadline(list) {
  const up = list.filter((r) => r.after - r.before >= 0.05).length;
  return up === list.length ? "Every model scored higher after feedback" : `${up} of ${list.length} models scored higher after feedback`;
}

function nameCell(row, config, note) {
  const name = el("div", "lead-name");
  const label = el("strong");
  const icon = familyIcon(row, config);
  if (icon) label.appendChild(Object.assign(el("img", "model-icon"), { src: icon, alt: "" }));
  append(label, row.shortLabel);
  return append(name, label, el("span", "", note));
}

const outcome = (r) => [r.better ? `${r.better} better` : null, r.worse ? `${r.worse} worse` : null, r.sent - r.better - r.worse ? `${r.sent - r.better - r.worse} the same` : null].filter(Boolean).join(", ");

export function renderFixes(chart, table, list, { tiers, config }) {
  clear(chart);
  clear(table);
  const from = Math.max(0, Math.floor(Math.min(...list.flatMap((r) => [r.before, r.after]))));
  const x = (v) => ((v - from) / (10 - from)) * 100;
  const rows = el("ol", "lead-list");
  for (const r of list) {
    const item = el("li", "lead-row fix-row");
    const track = el("div", "fix-track");
    const text = `${r.before.toFixed(1)} before the notes, ${r.after.toFixed(1)} after`;
    track.title = text;
    const line = el("i", "fix-line");
    line.style.left = `${x(Math.min(r.before, r.after))}%`;
    line.style.width = `${Math.abs(x(r.after) - x(r.before))}%`;
    const dots = [["fix-dot is-before", r.before], ["fix-dot", r.after]].map(([cls, v]) => {
      const dot = el("i", cls);
      dot.style.left = `${x(v)}%`;
      return dot;
    });
    track.append(line, ...dots);
    const score = el("div", "fix-score num");
    score.append(el("span", "", r.before.toFixed(1)), el("strong", "", r.after.toFixed(1)));
    score.setAttribute("aria-label", text);
    item.append(nameCell(r.row, config, `${plural(r.sent, "task")} to fix: ${outcome(r)}`), track, score);
    rows.appendChild(item);
  }
  const scale = el("div", "lead-scale fix-scale");
  scale.setAttribute("aria-hidden", "true");
  for (let v = from; v <= 10; v++) {
    const tick = el("span", "num", String(v));
    tick.style.left = `${x(v)}%`;
    scale.appendChild(tick);
  }
  chart.append(rows, scale);

  const head = el("tr");
  head.appendChild(Object.assign(el("th", "", "Model"), { scope: "col" }));
  tiers.forEach((t, i) => head.appendChild(Object.assign(el("th", "", `T${i + 1}`), { scope: "col", title: t.title })));
  const body = el("tbody");
  for (const r of list) {
    const tr = el("tr");
    tr.appendChild(Object.assign(el("th", "", r.row.shortLabel), { scope: "row" }));
    for (const t of r.tasks) {
      const td = el("td", t.kept ? "num is-kept" : "num", t.kept ? t.before.toFixed(1) : `${t.before.toFixed(1)} → ${t.after.toFixed(1)}`);
      td.title = `${t.tier.title}${t.kept ? ", already good, not sent back" : ""}${t.timeout ? ", ran out of time" : ""}`;
      if (t.timeout) td.append("*");
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
  table.append(append(el("thead"), head), body);
}
