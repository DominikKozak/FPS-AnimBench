// Blind A/B voting: two animations of the same task side by side, one click, then the reveal.
// Once every model has enough votes they join the grader in the overall ranking; the grader's own
// scores never change.

import { safeRelativeUrl } from "../inspector.js";
import { cellScore, familyIcon } from "./data.js";
import { append, clear, el, plural } from "./dom.js";
import { DuelBox, SIDES } from "./duel-box.js";
import { blindDuels, buildDuels, duelsOfTasks, pickDuel } from "./duels.js";
import { VoteStore } from "./votes.js";

const $ = (id) => document.getElementById(id);

export class Arena {
  constructor({ manifest, config, leaderboard }) {
    this.manifest = manifest;
    this.config = config;
    this.settings = config.arena || {};
    this.leaderboard = leaderboard;
    this.duels = buildDuels(manifest, config);
    this.store = new VoteStore(this.settings);
    this.duel = null; // { key, tier, left, right } with clip ids per side
    this.next = null;
    this.pairVotes = {}; // votes of all visitors per pair, from the vote server
    this.seenKey = `fpsbench.seen.${this.settings.round}`;
    this.known = this.readKnown(); // "task|configuration" whose name the visitor has seen, oldest first
  }

  init() {
    const section = $("vote");
    if (!this.duels.size) {
      section.hidden = true;
      return;
    }
    this.box = new DuelBox($("duel"), this.settings, { name: "arena", onVote: (side) => this.vote(side), onPhase: (phase) => this.onPhase(phase) });
    $("duel-skip").addEventListener("click", () => this.show(this.draw(this.duel?.key)));
    $("duel-next").addEventListener("click", () => this.advance());
    $("duel-again").addEventListener("click", () => {
      this.store.reset();
      this.advance();
    });
    for (const btn of document.querySelectorAll("[data-duel-view]")) {
      btn.addEventListener("click", () => {
        this.box.setView(btn.dataset.duelView);
        this.renderView();
      });
    }
    $("duel-slow").addEventListener("click", () => {
      this.box.setSlow(!this.box.slow);
      $("duel-slow").setAttribute("aria-pressed", String(this.box.slow));
    });
    window.addEventListener("keydown", (ev) => this.onKey(ev));
    if (!this.known.length) for (const key of this.store.judged) this.learnDuel(key);
    this.renderProgress();
    this.renderStandings();

    // The two 3D windows start only when the visitor gets near them.
    new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting || this.box.sides) return;
        this.advance();
      },
      { rootMargin: "700px" }
    ).observe(section);
    new IntersectionObserver(
      ([entry]) => {
        this.box.visible = entry.isIntersecting;
        document.body.classList.toggle("is-voting", entry.isIntersecting);
      },
      { rootMargin: "0px 0px -20% 0px" }
    ).observe(section);
  }

  onKey(ev) {
    if (!this.box.visible || ev.defaultPrevented || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(ev.target?.tagName || "") || $("stage-frame").contains(ev.target)) return;
    const key = ev.key.toLowerCase();
    if (this.box.phase === "voting" && (key === "a" || key === "b")) this.vote(key === "a" ? "left" : "right");
    else if (this.box.phase === "revealed" && key === "enter" && ev.target?.tagName !== "BUTTON") this.advance();
  }

  // ---------- Choosing and loading a pair ----------

  // `skip` avoids showing the pair that was just skipped again right away.
  draw(skip = null) {
    const judged = this.store.judged;
    if (skip && this.duels.size - judged.size > 1) judged.add(skip);
    return this.deal(this.openingDuels(judged) || this.duels, judged);
  }

  // A pair for the game out of the tasks it uses, or null when the visitor judged them all.
  drawForGame(tiers, skip = null) {
    const pool = duelsOfTasks(this.duels, tiers);
    return this.deal(new Map([...pool].filter(([key]) => key !== skip)), this.store.judged) || this.deal(pool, this.store.judged);
  }

  // The visitor has seen this AI's name together with its animations of these tasks.
  learn(group, tiers) {
    const keys = tiers.map((tier) => `${tier}|${group}`);
    this.known = [...this.known.filter((k) => !keys.includes(k)), ...keys];
    try {
      window.localStorage.setItem(this.seenKey, JSON.stringify(this.known));
    } catch {
      /* private window: remembered until the page closes */
    }
    if (this.next && this.recognizable(this.next)) this.next = null;
    const waiting = this.duel && ["loading", "watching", "voting"].includes(this.box.phase);
    if (!waiting || !this.recognizable(this.duel)) return;
    const fresh = this.draw();
    if (fresh && !this.recognizable(fresh)) this.show(fresh);
  }

  readKnown() {
    try {
      const list = JSON.parse(window.localStorage.getItem(this.seenKey) || "[]");
      return Array.isArray(list) ? list : [];
    } catch {
      return [];
    }
  }

  learnDuel(key) {
    const duel = this.duels.get(key);
    for (const clip of duel?.clips || []) this.learn(clip.group, [duel.tier]);
  }

  recognizable({ key, tier }) {
    return this.duels.get(key).clips.some((c) => this.known.includes(`${tier}|${c.group}`));
  }

  deal(pool, judged) {
    const duel = pickDuel(blindDuels(pool, judged, this.known), judged, this.settings.tier_weights, this.pairVotes, Math.random, this.duels);
    if (!duel) return null;
    const [a, b] = Math.random() < 0.5 ? duel.clips : [...duel.clips].reverse();
    return { key: duel.key, tier: duel.tier, left: a.id, right: b.id };
  }

  // A first-time visitor starts with one of the tasks that have the highest weight.
  openingDuels(judged) {
    if (judged.size) return null;
    const weights = this.settings.tier_weights || {};
    const top = Math.max(...Object.values(weights));
    const pool = duelsOfTasks(this.duels, Object.keys(weights).filter((tier) => weights[tier] === top));
    return pool.size ? pool : null;
  }

  advance() {
    const ready = this.next && !this.store.judged.has(this.next.key) ? this.next : null;
    return this.show(ready || this.draw());
  }

  // What a DuelBox needs to play a pair.
  runs({ tier, ...duel }) {
    const run = (clipId) => {
      const found = this.manifest.models.find((m) => m.id === clipId).runs[tier];
      return { ...found, glbUrl: safeRelativeUrl(found.paths?.glb) };
    };
    return { left: run(duel.left), right: run(duel.right) };
  }

  taskTitle(tier) {
    return this.manifest.tiers.find((t) => t.id === tier).title.replace(/^Tier \d+:\s*/, "");
  }

  async show(duel) {
    this.next = null;
    this.duel = duel;
    if (!duel) {
      this.box.close("done");
      return;
    }
    $("duel-task").textContent = this.taskTitle(duel.tier);
    $("duel-hint").textContent = this.settings.task_hints?.[duel.tier] || "";
    const shown = this.box.show(duel.tier, this.runs(duel));
    this.renderView();
    await shown;
  }

  // Downloads the following pair while the visitor reads the reveal, so "Next" is instant.
  preload() {
    this.next = this.draw();
    if (!this.next) return;
    for (const { glbUrl } of Object.values(this.runs(this.next))) fetch(glbUrl).catch(() => {});
  }

  renderView() {
    for (const btn of document.querySelectorAll("[data-duel-view]")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.duelView === this.box.view));
    }
  }

  // ---------- Vote and reveal ----------

  // One vote, no matter in which box it was made: shows the names there, sends it and remembers what the visitor now knows.
  // details: { source, room, lead }, see votes.js. -> { agreed, names, result: Promise<{ status, tally, share, total }> }
  castVote(box, duel, side, details) {
    const names = Object.fromEntries(SIDES.map((s) => {
      const row = this.row(duel[s]);
      return [s, { label: row.fullLabel, short: row.shortLabel, icon: familyIcon(row, this.config), points: cellScore(row.cells[duel.tier]) }];
    }));
    const other = side === "left" ? "right" : "left";
    const agreed = names.left.points === names.right.points ? null : names[side].points > names[other].points;
    const ms = Math.round(box.watched);
    box.reveal(side, names);
    const sent = this.store.submit({ duel, winner: duel[side], agreed, side: side === "left" ? "A" : "B", ms, ...details });
    this.learnDuel(duel.key);
    this.renderProgress();
    const result = sent.then(({ status, tally }) => {
      if (status === "counted") this.renderStandings();
      const total = tally ? SIDES.reduce((sum, s) => sum + (tally[duel[s]] || 0), 0) : 0;
      const share = total > 1 ? Object.fromEntries(SIDES.map((s) => [s, Math.round((100 * (tally[duel[s]] || 0)) / total)])) : null;
      return { status, tally, total, share };
    });
    return { agreed, names, result };
  }

  async vote(side) {
    const duel = this.duel;
    const { agreed, names, result } = this.castVote(this.box, duel, side, { source: "pairs" });
    const verdict = $("duel-verdict");
    verdict.textContent = verdictText(agreed, names);
    verdict.dataset.tone = agreed === null ? "tie" : agreed ? "yes" : "no";
    $("duel-tally").textContent = this.store.isShared ? "Counting votes…" : "";
    this.preload();
    const counted = await result;
    if (this.duel !== duel) return;
    this.box.renderShares(counted.share);
    $("duel-tally").textContent = tallyText(counted);
  }

  row(clipId) {
    return this.leaderboard.allRows.find((r) => r.id === clipId);
  }

  renderProgress() {
    const { votes } = this.store;
    const decided = votes.filter((v) => v.agreed !== null);
    const agreed = decided.filter((v) => v.agreed).length;
    $("duel-progress").textContent = votes.length ? `${votes.length} of ${this.duels.size} pairs judged` : "";
    $("duel-agreement").textContent = decided.length ? `You and the grader agree ${agreed} of ${decided.length} times` : "";
    $("duel-done-text").textContent = decided.length
      ? `You judged every pair and agreed with the grader ${agreed} of ${decided.length} times.`
      : "You judged every pair.";
  }

  async renderStandings() {
    const card = $("people-card");
    const data = await this.store.standings();
    if (data?.pairs) this.pairVotes = data.pairs;
    $("vote-local-note").hidden = this.store.isShared;
    card.hidden = true;
    if (!data) return;
    const need = Number(this.settings.min_votes_per_model) || 0;
    const weight = Number(this.settings.people_weight) || 0;
    const votes = new Map(data.rows.map((r) => [r.id, r]));
    const ranked = this.leaderboard.rows.filter((r) => r.rank !== null);
    const least = Math.min(...ranked.map((r) => votes.get(r.id)?.duels || 0));
    $("people-progress").textContent = least < need ? `${plural(data.total, "vote")} so far. At ${need} per model, people decide ${Math.round(weight * 100)}% of the ranking.` : "";
    if (this.settings.ranking_waits_for) {
      $("people-progress").textContent = `${plural(data.total, "vote")} so far. ${this.settings.ranking_waits_for}`;
      return;
    }
    if (!ranked.length || least < need) return;

    card.hidden = false;
    $("people-total").textContent = `${plural(data.total, "vote")}. ${Math.round(weight * 100)}% people (share of duels won), ${Math.round((1 - weight) * 100)}% grader.`;
    const list = emptied($("people-list"));
    const rows = ranked.map((row) => {
      const { wins, duels } = votes.get(row.id);
      const [people, grader] = [(10 * wins) / duels, row.mean * 10];
      return { row, people, grader, overall: weight * people + (1 - weight) * grader };
    });
    for (const { row, people, grader, overall } of rows.sort((a, b) => b.overall - a.overall)) {
      const item = el("li", "people-row");
      const bar = el("span", "people-bar");
      const fill = el("span");
      fill.style.width = `${overall * 10}%`;
      bar.appendChild(fill);
      append(item, el("strong", "", row.fullLabel), bar, el("span", "num", overall.toFixed(1)), el("small", "", `people ${people.toFixed(1)} · grader ${grader.toFixed(1)}`));
      list.appendChild(item);
    }
  }

  onPhase(phase) {
    // The task is a player's view, so the other camera opens only after the vote.
    const side = document.querySelector('[data-duel-view="side"]');
    side.disabled = phase !== "revealed";
    side.title = side.disabled ? "Opens after you vote" : "";
    if (phase === "revealed") $("duel-next").focus({ preventScroll: true });
  }

  getDebugState() {
    const { phase, seen, watched } = this.box || {};
    return { phase, duel: this.duel, votes: this.store.votes.length, pairs: this.duels.size, seen, watched };
  }
}

export function verdictText(agreed, names) {
  if (agreed === null) return `The grader calls it a tie, ${names.left.points}/10 each. Your eye decides.`;
  return agreed ? "The grader agrees with you." : "The grader disagrees with you.";
}

export function tallyText({ status, tally, total }) {
  if (status === "failed") return "The vote server did not answer, so this vote was not counted.";
  if (!tally) return "";
  if (total <= 1) return "You are the first to judge this pair.";
  return `${plural(total, "vote")} on this pair so far.${status === "repeat" ? " Your connection already voted on it today." : ""}`;
}

function emptied(node) {
  clear(node);
  return node;
}
