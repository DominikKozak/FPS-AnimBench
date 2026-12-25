// Blind A/B voting: two animations of the same task side by side, one click, then the reveal.
// Once every model has enough votes they join the grader in the overall ranking; the grader's own
// scores never change.

import { PlaytestViewport } from "../viewport.js";
import { safeRelativeUrl } from "../inspector.js";
import { cellScore, familyIcon } from "./data.js";
import { append, clear, el, plural } from "./dom.js";
import { buildDuels, pickDuel } from "./duels.js";
import { VoteStore } from "./votes.js";

const $ = (id) => document.getElementById(id);
const SIDES = ["left", "right"];
const HOLD_MS = 700; // pause on the last frame before both clips start over
const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)");

export class Arena {
  constructor({ manifest, config, leaderboard }) {
    this.manifest = manifest;
    this.config = config;
    this.settings = config.arena || {};
    this.leaderboard = leaderboard;
    this.duels = buildDuels(manifest, config);
    this.store = new VoteStore(this.settings);
    this.view = "fps";
    this.slow = false; // stays on for the following pairs until switched off
    this.duel = null; // { key, tier, left, right } with clip ids per side
    this.next = null;
    this.pairVotes = {}; // votes of all visitors per pair, from the vote server
    this.phase = "idle"; // idle -> loading -> voting -> revealed, or done
    this.started = 0;
    this.visible = false;
    this.sides = null;
  }

  init() {
    const section = $("vote");
    if (!this.duels.size) {
      section.hidden = true;
      return;
    }
    for (const side of SIDES) {
      $(`duel-pick-${side}`).addEventListener("click", () => this.vote(side));
      $(`duel-view-${side}`).addEventListener("click", () => this.vote(side));
    }
    $("duel-skip").addEventListener("click", () => this.show(this.draw(this.duel?.key)));
    $("duel-next").addEventListener("click", () => this.advance());
    $("duel-again").addEventListener("click", () => {
      this.store.reset();
      this.advance();
    });
    for (const btn of document.querySelectorAll("[data-duel-view]")) {
      btn.addEventListener("click", () => this.setView(btn.dataset.duelView));
    }
    $("duel-slow").addEventListener("click", () => this.setSlow(!this.slow));
    window.addEventListener("keydown", (ev) => this.onKey(ev));
    this.renderProgress();
    this.renderStandings();

    // The two 3D windows start only when the visitor gets near them.
    new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting || this.sides) return;
        this.build();
        this.advance();
        requestAnimationFrame((t) => this.tick(t));
      },
      { rootMargin: "700px" }
    ).observe(section);
    new IntersectionObserver(
      ([entry]) => {
        this.visible = entry.isIntersecting;
        document.body.classList.toggle("is-voting", entry.isIntersecting);
      },
      { rootMargin: "0px 0px -20% 0px" }
    ).observe(section);
  }

  build() {
    this.sides = {};
    for (const side of SIDES) {
      const vp = new PlaytestViewport($(`duel-canvas-${side}`), $(`duel-view-${side}`), `duel-${side}`, {
        background: null, // film.css paints the paper behind the hands
        gridMajor: 0x3a414d,
        gridMinor: 0x2b313b,
        cover: true,
        zoom: this.settings.framing?.zoom,
        shift: this.settings.framing?.shift,
      });
      this.sides[side] = vp;
    }
  }

  onKey(ev) {
    if (!this.visible || ev.defaultPrevented || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(ev.target?.tagName || "") || $("stage-frame").contains(ev.target)) return;
    const key = ev.key.toLowerCase();
    if (this.phase === "voting" && (key === "a" || key === "b")) this.vote(key === "a" ? "left" : "right");
    else if (this.phase === "revealed" && key === "enter" && ev.target?.tagName !== "BUTTON") this.advance();
  }

  // ---------- Choosing and loading a pair ----------

  // `skip` avoids showing the pair that was just skipped again right away.
  draw(skip = null) {
    const judged = this.store.judged;
    if (skip && this.duels.size - judged.size > 1) judged.add(skip);
    const duel = pickDuel(this.openingDuels(judged) || this.duels, judged, this.settings.tier_weights, this.pairVotes);
    if (!duel) return null;
    const [a, b] = Math.random() < 0.5 ? duel.clips : [...duel.clips].reverse();
    return { key: duel.key, tier: duel.tier, left: a.id, right: b.id };
  }

  // A first-time visitor starts with the task that has the highest weight.
  openingDuels(judged) {
    if (judged.size) return null;
    const weights = this.settings.tier_weights || {};
    const top = Object.keys(weights).sort((a, b) => weights[b] - weights[a])[0];
    const pool = [...this.duels].filter(([, duel]) => duel.tier === top);
    return pool.length ? new Map(pool) : null;
  }

  advance() {
    const ready = this.next && !this.store.judged.has(this.next.key) ? this.next : null;
    return this.show(ready || this.draw());
  }

  run(clipId, tier) {
    const run = this.manifest.models.find((m) => m.id === clipId).runs[tier];
    return { ...run, glbUrl: safeRelativeUrl(run.paths?.glb) };
  }

  async show(duel) {
    this.next = null;
    this.duel = duel;
    this.setView("fps");
    this.setPhase(duel ? "loading" : "done");
    if (!duel) return;
    const tier = this.manifest.tiers.find((t) => t.id === duel.tier);
    $("duel-task").textContent = tier.title.replace(/^Tier \d+:\s*/, "");
    $("duel-hint").textContent = this.settings.task_hints?.[duel.tier] || "";
    try {
      const loads = SIDES.map((side) => this.sides[side].loadRun(this.run(duel[side], duel.tier), null));
      await Promise.all(loads);
      if (this.duel !== duel) return; // skipped while loading
      this.applyView();
      this.started = 0;
      this.setProgress(REDUCED.matches ? 0.5 : 0);
      this.setPhase("voting");
    } catch (err) {
      if (this.duel !== duel) return;
      console.error("[arena] Could not load a pair:", err);
      this.setPhase("failed");
    }
  }

  // Downloads the following pair while the visitor reads the reveal, so "Next" is instant.
  preload() {
    this.next = this.draw();
    if (!this.next) return;
    for (const side of SIDES) fetch(this.run(this.next[side], this.next.tier).glbUrl).catch(() => {});
  }

  // ---------- Playback ----------

  setProgress(p) {
    for (const side of SIDES) this.sides[side].setNormalizedProgress(p);
  }

  tick(now) {
    requestAnimationFrame((t) => this.tick(t));
    if (!this.visible || REDUCED.matches || (this.phase !== "voting" && this.phase !== "revealed")) return;
    const duration = this.loopMs();
    if (!this.started || now - this.started > duration + HOLD_MS) this.started = now;
    this.setProgress((now - this.started) / duration);
  }

  // Length of one pass of the current pair. Both sides always play at the same speed.
  loopMs() {
    const speed = Number(this.settings.playback_speed?.[this.duel.tier]) || 1;
    const slow = this.slow ? Number(this.settings.slow_motion) || 0.4 : 1;
    return (this.sides.left.getDurationSec() * 1000) / (speed * slow);
  }

  setSlow(on) {
    const playing = this.started && (this.phase === "voting" || this.phase === "revealed");
    const now = performance.now();
    const progress = playing ? Math.min(1, (now - this.started) / this.loopMs()) : 0;
    this.slow = on;
    $("duel-slow").setAttribute("aria-pressed", String(on));
    if (playing) this.started = now - progress * this.loopMs(); // carry on from the same moment
  }

  setView(view) {
    this.view = view === "side" ? "side" : "fps";
    for (const btn of document.querySelectorAll("[data-duel-view]")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.duelView === this.view));
    }
    this.applyView();
  }

  applyView() {
    if (!this.sides) return;
    for (const side of SIDES) {
      const vp = this.sides[side];
      vp.setCameraMode(this.view === "side" ? "orbit" : "fps");
      if (this.view === "side") vp.frameWeapon(Number(this.settings.framing?.side_distance) || 2);
      vp.controls.enabled = false; // a click anywhere on the picture is a vote
      vp.canvas.style.touchAction = "auto";
    }
  }

  // ---------- Vote and reveal ----------

  async vote(side) {
    if (this.phase !== "voting") return;
    const duel = this.duel;
    const winner = duel[side];
    const points = Object.fromEntries(SIDES.map((s) => [s, cellScore(this.row(duel[s]).cells[duel.tier])]));
    const other = side === "left" ? "right" : "left";
    const agreed = points.left === points.right ? null : points[side] > points[other];
    this.renderReveal(duel, side, points, agreed);
    this.setPhase("revealed");
    this.preload();
    const result = this.store.submit({ duel, winner, agreed });
    this.renderProgress();
    const { status, tally } = await result;
    if (this.duel !== duel) return;
    this.renderTally(duel, status, tally);
    if (status === "counted") this.renderStandings();
  }

  row(clipId) {
    return this.leaderboard.allRows.find((r) => r.id === clipId);
  }

  renderReveal(duel, picked, points, agreed) {
    for (const side of SIDES) {
      const row = this.row(duel[side]);
      const host = emptied($(`duel-reveal-${side}`));
      const icon = familyIcon(row, this.config);
      if (icon) {
        const img = el("img", "duel-icon");
        img.src = icon;
        img.alt = "";
        host.appendChild(img);
      }
      append(host, el("strong", "", row.fullLabel), el("span", "duel-score num", `grader ${points[side]}/10`));
      $(`duel-card-${side}`).classList.toggle("is-picked", side === picked);
    }
    const text = agreed === null
      ? `The grader calls it a tie, ${points.left}/10 each. Your eye decides.`
      : agreed
        ? "The grader agrees with you."
        : "The grader disagrees with you.";
    const verdict = $("duel-verdict");
    verdict.textContent = text;
    verdict.dataset.tone = agreed === null ? "tie" : agreed ? "yes" : "no";
    $("duel-tally").textContent = this.store.isShared ? "Counting votes…" : "";
    this.renderShares(null);
  }

  renderTally(duel, status, tally) {
    const host = $("duel-tally");
    if (status === "failed") {
      host.textContent = "The vote server did not answer, so this vote was not counted.";
      return;
    }
    if (!tally) {
      host.textContent = "";
      return;
    }
    const total = SIDES.reduce((sum, side) => sum + (tally[duel[side]] || 0), 0);
    if (total <= 1) {
      host.textContent = "You are the first to judge this pair.";
      return;
    }
    const share = Object.fromEntries(SIDES.map((s) => [s, Math.round((100 * (tally[duel[s]] || 0)) / total)]));
    this.renderShares(share);
    host.textContent = `${plural(total, "vote")} on this pair so far.${status === "repeat" ? " Your connection already voted on it today." : ""}`;
  }

  renderShares(share) {
    for (const side of SIDES) {
      const node = $(`duel-share-${side}`);
      node.hidden = !share;
      if (share) node.textContent = `${share[side]}% chose this`;
    }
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

  setPhase(phase) {
    this.phase = phase;
    $("duel").dataset.phase = phase;
    const voting = phase === "voting";
    for (const side of SIDES) {
      $(`duel-pick-${side}`).disabled = !voting;
      if (phase !== "revealed") $(`duel-card-${side}`).classList.remove("is-picked");
    }
    // The task is a player's view, so the other camera opens only after the vote.
    const side = document.querySelector('[data-duel-view="side"]');
    side.disabled = phase !== "revealed";
    side.title = side.disabled ? "Opens after you vote" : "";
    if (phase === "revealed") $("duel-next").focus({ preventScroll: true });
  }

  getDebugState() {
    return { phase: this.phase, duel: this.duel, votes: this.store.votes.length, pairs: this.duels.size };
  }
}

function emptied(node) {
  clear(node);
  return node;
}
