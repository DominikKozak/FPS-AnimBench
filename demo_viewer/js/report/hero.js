// Opening scene: the featured run plays on a loop behind the headline.

import { PlaytestViewport } from "../viewport.js";
import { safeRelativeUrl } from "../inspector.js";
import { cellScore, isAiRow, publicTiers } from "./data.js";

const $ = (id) => document.getElementById(id);
const HOLD_MS = 1100; // pause on the last frame before the run starts over
const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)");

export class HeroScene {
  constructor({ manifest, config, leaderboard }) {
    this.manifest = manifest;
    this.config = config;
    this.leaderboard = leaderboard;
    this.frame = $("hero-stage");
    this.narrow = window.matchMedia("(max-width: 760px), (max-aspect-ratio: 5/4)");
    this.vp = new PlaytestViewport($("hero-canvas"), this.frame, "hero", {
      background: null,
      cover: true,
      ...this.framing(),
    });
    this.narrow.addEventListener("change", () => this.vp.setFraming(this.framing()));
    this.poster = $("hero-poster");
    this.visible = true;
    this.started = 0;
  }

  // Leaves room for the headline: beside it on a wide screen, above it on a phone or an upright tablet.
  framing() {
    return this.config.hero?.[this.narrow.matches ? "narrow" : "wide"] || {};
  }

  runOf({ model, tier }) {
    return this.manifest.models.find((m) => m.id === model)?.runs?.[tier];
  }

  // hero.play "best": the highest score in the task of default_case, whoever made it. Otherwise the run from default_case;
  // until it is exported, the best run of the same task, then of any task.
  pick() {
    const chosen = (this.config.featured_cases || []).find((c) => c.id === this.config.default_case);
    if (chosen && this.config.hero?.play !== "best" && this.runOf(chosen)) return chosen;
    const tiers = [chosen?.tier, ...publicTiers(this.manifest).map((t) => t.id).reverse()];
    for (const tier of tiers) {
      const best = this.leaderboard.allRows
        .filter((r) => isAiRow(r) && r.cells[tier]?.reward > 0)
        .sort((a, b) => b.cells[tier].reward - a.cells[tier].reward)[0];
      if (best) return { model: best.id, tier };
    }
    return null;
  }

  async init() {
    const wanted = this.pick();
    if (!wanted) return null;
    const run = this.runOf(wanted);
    await this.vp.loadRun({ ...run, glbUrl: safeRelativeUrl(run.paths?.glb) }, null);
    this.vp.setNormalizedProgress(REDUCED.matches ? 0.5 : 0);
    this.copyToPaper();
    this.frame.classList.add("is-ready");
    this.renderCaption(wanted);
    new IntersectionObserver(([entry]) => {
      this.visible = entry.isIntersecting;
    }).observe(this.frame);
    requestAnimationFrame((t) => this.tick(t));
    return wanted;
  }

  renderCaption({ model, tier }) {
    const row = this.leaderboard.allRows.find((r) => r.id === model);
    const cell = row?.cells[tier];
    if (!cell) return;
    const title = this.manifest.tiers.find((t) => t.id === tier).title.replace(/^Tier \d+:\s*/, "");
    $("hero-caption-text").textContent = `${row.fullLabel} · ${title} · ${cellScore(cell)}/${cell.maxScore}`;
    $("hero-caption").hidden = false;
  }

  tick(now) {
    requestAnimationFrame((t) => this.tick(t));
    if (REDUCED.matches || !this.visible) return;
    const duration = (this.vp.getDurationSec() * 1000) / (Number(this.config.hero?.speed) || 1);
    if (!this.started || now - this.started > duration + HOLD_MS) this.started = now;
    this.vp.setNormalizedProgress((now - this.started) / duration);
    this.copyToPaper();
  }

  // The same picture again on the orange half, where film.css turns it black and white.
  copyToPaper() {
    const from = $("hero-canvas"), to = this.poster;
    if (to.width !== from.width || to.height !== from.height) Object.assign(to, { width: from.width, height: from.height });
    const ctx = to.getContext("2d");
    ctx.clearRect(0, 0, to.width, to.height);
    if (from.width && from.height) ctx.drawImage(from, 0, 0);
  }
}
