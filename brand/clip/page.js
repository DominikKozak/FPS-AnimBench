// The flat part of every clip: text, logo, model names and the bars shaped like the logo's frames.
import { ease } from "./engine.js";

const image = (src) => new Promise((ok, no) => Object.assign(new Image(), { onload() { ok(this); }, onerror: no, src }));

export class Page {
  constructor(canvas, cfg) {
    [canvas.width, canvas.height] = cfg.size;
    [this.w, this.h] = cfg.size;
    this.cfg = cfg;
    this.colors = cfg.colors;
    this.ctx = canvas.getContext("2d");
    this.icons = {};
  }

  async loadImages(models) {
    const file = `../../demo_viewer/icons/${this.colors.logo}.svg`;
    this.logo = await image(file);
    const svg = new DOMParser().parseFromString(await fetch(file).then((r) => r.text()), "image/svg+xml");
    this.slabs = [...svg.querySelectorAll("path")].map((p) => ({ path: new Path2D(p.getAttribute("d")), color: p.getAttribute("fill") })); // the logo's frames, top to bottom
    for (const m of models) this.icons[m.id] = await image(m.icon);
  }

  clear() {
    this.ctx.globalAlpha = 1;
    this.ctx.fillStyle = this.colors.paper;
    this.ctx.fillRect(0, 0, this.w, this.h);
  }

  faded(alpha, draw) {
    if (alpha <= 0) return;
    this.ctx.save();
    this.ctx.globalAlpha *= alpha;
    draw();
    this.ctx.restore();
  }

  // A picture whose left and bottom edges melt into the paper, so arms never end in a hard cut.
  soft(image, x, y, w, h, { left = 0, bottom = 0 } = {}) {
    const pad = (this.pad ||= document.createElement("canvas"));
    if (pad.width !== w || pad.height !== h) Object.assign(pad, { width: w, height: h });
    const c = pad.getContext("2d");
    c.globalCompositeOperation = "copy";
    c.drawImage(image, 0, 0, w, h);
    c.globalCompositeOperation = "destination-out";
    for (const [size, line] of [[left, [0, 0, left, 0]], [bottom, [0, h, 0, h - bottom]]]) {
      if (!size) continue;
      const g = c.createLinearGradient(...line);
      g.addColorStop(0, "#000");
      g.addColorStop(0.25, "#000");
      g.addColorStop(1, "transparent");
      c.fillStyle = g;
      c.fillRect(0, 0, w, h);
    }
    this.ctx.drawImage(pad, x, y, w, h);
  }

  text(str, x, y, { size = 40, weight = 500, font = "Inter", color = this.colors.ink, align = "left", track = -0.012 } = {}) {
    const { ctx } = this;
    ctx.font = `${weight} ${size}px ${font}`;
    ctx.letterSpacing = `${size * track}px`;
    ctx.textAlign = align;
    ctx.textBaseline = "alphabetic";
    ctx.fillStyle = color;
    ctx.fillText(str, x, y);
    return ctx.measureText(str).width;
  }

  title(lines, x, y, size = 76, color = this.colors.ink) {
    lines.forEach((line, i) => this.text(line, x, y + i * size * 1.1, { size, weight: 600, font: "Archivo", track: -0.02, color }));
  }

  brand(x, y, size = 38) { // x is the right edge
    const w = this.text("FPS-AnimBench", x, y, { size, weight: 600, font: "Archivo", align: "right" });
    const h = size * 1.25;
    this.ctx.drawImage(this.logo, x - w - h - size * 0.35, y - h * 0.84, h * (this.logo.width / this.logo.height), h);
  }

  model(m, x, y, size = 42, align = "left") {
    const { ctx } = this;
    ctx.font = `600 ${size}px Inter`;
    ctx.letterSpacing = `${size * -0.012}px`;
    const icon = size * 0.95, gap = size * 0.35;
    const left = align === "right" ? x - ctx.measureText(m.name).width - icon - gap : x;
    ctx.drawImage(this.icons[m.id], left, y - size * 0.83, icon, icon);
    this.text(m.name, left + icon + gap, y, { size, weight: 600 });
  }

  // A bar like the frames in the logo: slanted on the left, round on the right.
  slab(x, y, w, h, color) {
    const { ctx } = this;
    const s = h * 0.27, r = Math.min(h / 2, w / 2);
    if (w <= 0) return;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(x + s, y);
    ctx.lineTo(x + Math.max(s, w - r), y);
    ctx.arc(x + Math.max(s, w - r), y + h / 2, h / 2, -Math.PI / 2, Math.PI / 2);
    ctx.lineTo(x, y + h);
    ctx.closePath();
    ctx.fill();
  }

  // One row per model on a scale from..to: a dot for every attempt, the average as a number on the right.
  attempts(models, index, { x, y, w, row, from, to, k, best, dot, line, soft }) {
    const list = models.filter((m) => m.attempts[index].length).sort((a, b) => b.scores[index] - a.scores[index]);
    const left = x + 470, at = (v) => left + ((v - from) / (to - from)) * (w - 470), end = y + list.length * row;
    for (let v = from; v <= to; v++) {
      this.ctx.fillStyle = line;
      this.ctx.fillRect(at(v) - 1, y, 2, end - y);
      this.text(String(v), at(v), end + 54, { size: 34, color: soft, align: "center" });
    }
    list.forEach((m, i) => {
      const mid = y + (i + 0.5) * row, grow = ease(k * 1.4 - i * 0.12), color = i ? dot : best, mean = m.scores[index];
      this.model(m, x, mid + 15, 46);
      this.faded(grow, () => {
        m.attempts[index].forEach((v) => {
          this.ctx.fillStyle = color;
          this.ctx.beginPath();
          this.ctx.arc(at(from + (v - from) * grow), mid, 15, 0, Math.PI * 2);
          this.ctx.fill();
        });
        this.text(mean.toFixed(1), x + w + 60, mid + 21, { size: 62, weight: 600, font: "Archivo" });
      });
    });
  }

  // Rows of slabs, best first. value(model) gives the score out of 10; k runs from 0 to 1 and grows the bars.
  scores(models, value, { x, y, w, row, h, k, best, rest, track }) {
    const list = models.filter((m) => value(m) !== null).sort((a, b) => value(b) - value(a));
    list.forEach((m, i) => {
      const at = ease((k * (1 + 0.12 * list.length) - i * 0.12));
      const top = y + i * row;
      this.model(m, x, top + h * 0.5 + 15, 44);
      if (track) this.slab(x + 440, top, w - 440, h, track);
      this.slab(x + 440, top, Math.max(h, (w - 440) * (value(m) / 10) * at), h, i ? rest : best);
      this.text((value(m) * at).toFixed(1), x + w + 36, top + h * 0.5 + 21, { size: 60, weight: 600, font: "Archivo" });
    });
  }
}
