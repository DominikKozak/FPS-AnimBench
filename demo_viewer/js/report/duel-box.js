// Two anonymous animations side by side: plays them in step, opens the buttons after the first pass and shows the names
// after the vote. The voting section and the game each have one. It knows nothing about who wins or where votes go.
// Markup: an element with class "duel" and two ".duel-card" inside (left, right), see index.html.

import { PlaytestViewport } from "../viewport.js";
import { clear, el } from "./dom.js";

export const SIDES = ["left", "right"];
const HOLD_MS = 700; // pause on the last frame before both clips start over
const STILL_MS = 900; // visitors who asked for less motion see a still picture; the buttons open after this
const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)");

export class DuelBox {
  // settings: report_config.json -> arena. onVote(side) comes from a click on a picture or its button.
  constructor(root, settings, { name, onVote, onPhase = () => {} }) {
    this.root = root;
    this.settings = settings;
    this.name = name;
    this.onPhase = onPhase;
    this.view = "fps";
    this.slow = false; // stays on for the following pairs until switched off
    this.phase = "idle"; // idle -> loading -> watching (first pass) -> voting -> revealed; or done, failed
    this.visible = false; // set from outside
    this.started = 0;
    this.seen = 0; // how much of the first pass was on screen, 1 = all of it
    this.watched = 0; // milliseconds the pair was on screen before the vote
    this.sides = null; // the two 3D windows
    this.cards = {};
    const cards = root.querySelectorAll(".duel-card");
    SIDES.forEach((side, i) => {
      const find = (cls) => cards[i].querySelector(cls);
      this.cards[side] = { card: cards[i], view: find(".duel-view"), canvas: find("canvas"), name: find(".duel-name"), share: find(".duel-share"), pick: find(".duel-pick") };
      for (const node of [this.cards[side].view, this.cards[side].pick]) node.addEventListener("click", () => this.phase === "voting" && onVote(side));
    });
  }

  build() {
    if (this.sides) return;
    this.sides = {};
    for (const side of SIDES) {
      this.sides[side] = new PlaytestViewport(this.cards[side].canvas, this.cards[side].view, `${this.name}-${side}`, {
        background: null, // film.css paints the paper behind the hands
        gridMajor: 0x3a414d,
        gridMinor: 0x2b313b,
        cover: true,
        zoom: this.settings.framing?.zoom,
        shift: this.settings.framing?.shift,
      });
    }
    requestAnimationFrame((t) => this.tick(t));
  }

  // runs: { left, right } with glbUrl. Resolves to false when another pair was opened meanwhile.
  async show(tier, runs) {
    this.build();
    const token = (this.token = {});
    this.tier = tier;
    this.setView("fps");
    this.setPhase("loading");
    try {
      await Promise.all(SIDES.map((side) => this.sides[side].loadRun(runs[side], null)));
      if (this.token !== token) return false;
      this.applyView();
      this.started = 0;
      this.watched = 0;
      this.setSeen(0);
      this.setProgress(REDUCED.matches ? 0.5 : 0);
      this.setPhase("watching");
      return true;
    } catch (err) {
      if (this.token !== token) return false;
      console.error(`[${this.name}] Could not load a pair:`, err);
      this.setPhase("failed");
      return false;
    }
  }

  close(phase = "idle") {
    this.token = null;
    this.setPhase(phase);
  }

  setPhase(phase) {
    this.phase = phase;
    this.root.dataset.phase = phase;
    for (const side of SIDES) {
      const { card, pick } = this.cards[side];
      pick.disabled = phase !== "voting";
      if (phase !== "revealed") card.classList.remove("is-picked");
    }
    this.onPhase(phase);
  }

  // ---------- Playback ----------

  setProgress(p) {
    for (const side of SIDES) this.sides[side].setNormalizedProgress(p);
  }

  get playing() {
    return ["watching", "voting", "revealed"].includes(this.phase);
  }

  tick(now) {
    requestAnimationFrame((t) => this.tick(t));
    const ms = Math.min(100, now - (this.last || now)); // time in a hidden tab does not count
    this.last = now;
    if (!this.visible || !this.playing) return;
    if (this.phase !== "revealed") this.watched += ms;
    const duration = REDUCED.matches ? STILL_MS : this.loopMs();
    if (this.phase === "watching") {
      this.setSeen(this.seen + ms / duration);
      if (this.seen >= 1) this.setPhase("voting"); // both animations played once
    }
    if (REDUCED.matches) return;
    if (!this.started || now - this.started > duration + HOLD_MS) this.started = now;
    this.setProgress((now - this.started) / duration);
  }

  // The buttons fill up during the first pass and then start to work.
  setSeen(seen) {
    this.seen = seen;
    this.root.style.setProperty("--seen", `${Math.min(100, seen * 100).toFixed(1)}%`);
  }

  // Length of one pass of the current pair. Both sides always play at the same speed.
  loopMs() {
    const speed = Number(this.settings.playback_speed?.[this.tier]) || 1;
    const slow = this.slow ? Number(this.settings.slow_motion) || 0.4 : 1;
    return (this.sides.left.getDurationSec() * 1000) / (speed * slow);
  }

  setSlow(on) {
    const playing = this.started && this.playing;
    const now = performance.now();
    const progress = playing ? Math.min(1, (now - this.started) / this.loopMs()) : 0;
    this.slow = on;
    if (playing) this.started = now - progress * this.loopMs(); // carry on from the same moment
  }

  setView(view) {
    this.view = view === "side" ? "side" : "fps";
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

  // ---------- Reveal ----------

  // names: { left: { label, icon, points }, right }
  reveal(picked, names) {
    for (const side of SIDES) {
      const { card, name } = this.cards[side], { label, icon, points } = names[side];
      clear(name);
      if (icon) {
        const img = el("img", "duel-icon");
        img.src = icon;
        img.alt = "";
        name.appendChild(img);
      }
      name.append(el("strong", "", label), el("span", "duel-score num", `grader ${points}/10`));
      card.classList.toggle("is-picked", side === picked);
    }
    this.renderShares(null);
    this.setPhase("revealed");
    this.cards[picked].card.classList.add("is-picked");
  }

  // share: { left, right } in percent of all votes on this pair, or null
  renderShares(share) {
    for (const side of SIDES) {
      const node = this.cards[side].share;
      node.hidden = !share;
      if (share) node.textContent = `${share[side]}% chose this`;
    }
  }
}
