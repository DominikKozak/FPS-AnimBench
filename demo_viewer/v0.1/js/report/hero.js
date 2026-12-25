// Opening scene: the featured run plays on a loop behind the headline.

import { PlaytestViewport } from "../viewport.js";
import { safeRelativeUrl } from "../inspector.js";
import { cellScore } from "./data.js";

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
    this.visible = true;
    this.started = 0;
  }

  // Leaves room for the headline: beside it on a wide screen, above it on a phone or an upright tablet.
  framing() {
    return this.config.hero?.[this.narrow.matches ? "narrow" : "wide"] || {};
  }

  async init() {
    const wanted = (this.config.featured_cases || []).find((c) => c.id === this.config.default_case);
    const run = this.manifest.models.find((m) => m.id === wanted?.model)?.runs?.[wanted?.tier];
    if (!run) return null;
    await this.vp.loadRun({ ...run, glbUrl: safeRelativeUrl(run.paths?.glb) }, null);
    this.vp.setNormalizedProgress(REDUCED.matches ? 0.5 : 0);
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
  }
}
