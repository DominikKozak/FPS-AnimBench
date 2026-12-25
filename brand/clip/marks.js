// Moving type and measuring marks: typed text, letters on an arc, words built from tiles, boxes and paths that follow the hands.
import * as THREE from "three";
import { ease, clamp, mix } from "./engine.js";

export const rand = (n) => { const x = Math.sin(n * 127.1 + 11.7) * 43758.5453; return x - Math.floor(x); };
export const outBack = (k) => { const x = clamp(k) - 1; return 1 + 2.4 * x * x * x + 1.4 * x * x; };
const MONO = '500 20px "JetBrains Mono"';

export class Marks {
  constructor(film) { Object.assign(this, { film, page: film.page, ctx: film.page.ctx, c: film.c, words: new Map() }); }

  setFont(size, font = "Archivo", weight = 600, track = -0.025) {
    this.ctx.font = `${weight} ${size}px ${font}`;
    this.ctx.letterSpacing = `${size * track}px`;
    this.ctx.textAlign = "left";
    this.ctx.textBaseline = "alphabetic";
  }

  wide(text, size, ...rest) { this.setFont(size, ...rest); return this.ctx.measureText(text).width; }

  // shown: letters on screen, the newest one is still faint. Returns the x where the text ends.
  typed(text, shown, x, y, { size, color = this.c.ink, font, weight, caret = false } = {}) {
    const { ctx } = this, whole = Math.floor(clamp(shown / text.length) * text.length), part = text.slice(0, whole);
    this.setFont(size, font, weight);
    ctx.fillStyle = color;
    ctx.fillText(part, x, y);
    const end = x + ctx.measureText(part).width;
    this.page.faded(clamp(shown - whole) * 0.7, () => ctx.fillText(text[whole] ?? "", end, y));
    if (caret) { ctx.fillStyle = this.c.accent; ctx.fillRect(end + (shown > whole && text[whole] ? ctx.measureText(text[whole]).width : 0) + size * 0.06, y - size * 0.76, size * 0.07, size * 0.92); }
    return end;
  }

  label(text, x, y, color = this.c.ink, size = 20, align = "left") {
    const { ctx } = this;
    ctx.font = MONO.replace("20px", `${size}px`);
    ctx.letterSpacing = "0px";
    ctx.textAlign = align;
    ctx.fillStyle = color;
    ctx.fillText(text, x, y);
  }

  // A label on a dark plate, readable on top of bright skin.
  plate(lines, x, y, size = 26) {
    const { ctx } = this;
    ctx.font = MONO.replace("20px", `${size}px`);
    ctx.letterSpacing = "0px";
    const w = Math.max(...lines.map(([text]) => ctx.measureText(text).width)) + 20, h = lines.length * size * 1.22 + 10;
    ctx.fillStyle = "rgba(6,7,9,.78)";
    ctx.fillRect(x, y - h, w, h);
    lines.forEach(([text, color], i) => this.label(text, x + 10, y - h + (i + 0.92) * size * 1.22 + 2, color, size));
  }

  // A mouse pointer whose tip is at x, y. click: beats since it pressed.
  pointer(x, y, size, click = -1) {
    const { ctx, c } = this, night = c.night ?? "#0a0b0e", white = c.white ?? "#ffffff", push = click < 0 ? 0 : Math.exp(-click / 0.12);
    if (click > 0 && click < 0.6) this.page.faded(1 - click / 0.6, () => { ctx.strokeStyle = white; ctx.lineWidth = 6; ctx.beginPath(); ctx.arc(x, y, size * (0.3 + 2.2 * ease(click / 0.9)), 0, 7); ctx.stroke(); });
    const s = size / 24 * (1 - 0.25 * push);
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(s, s);
    ctx.beginPath();
    [[0, 0], [0, 21], [5, 16.4], [8.4, 24], [12, 22.4], [8.7, 15], [15.4, 14.6]].forEach(([px, py], i) => (i ? ctx.lineTo(px, py) : ctx.moveTo(px, py)));
    ctx.closePath();
    ctx.fillStyle = white;
    ctx.strokeStyle = night;
    ctx.lineWidth = 2.2;
    ctx.lineJoin = "round";
    ctx.stroke();
    ctx.fill();
    ctx.restore();
  }

  dot(x, y, r = 6, color = this.c.mark) { const { ctx } = this; ctx.fillStyle = color; ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill(); }

  // A dashed line through points with an arrow in the middle. done: how much of it is drawn.
  path(points, { color = this.c.ink, done = 1, width = 3.5 } = {}) {
    const { ctx } = this, n = Math.max(2, Math.round(points.length * clamp(done)));
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.setLineDash([12, 9]);
    ctx.beginPath();
    points.slice(0, n).forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.stroke();
    const i = Math.floor(n * 0.55), a = points[Math.max(0, i - 1)], b = points[i];
    if (Math.hypot(b[0] - a[0], b[1] - a[1]) > 0.5) {
      ctx.setLineDash([]);
      ctx.translate(...b);
      ctx.rotate(Math.atan2(b[1] - a[1], b[0] - a[0]));
      ctx.beginPath();
      ctx.moveTo(-13, -9); ctx.lineTo(0, 0); ctx.lineTo(-13, 9);
      ctx.stroke();
    }
    ctx.restore();
  }

  curve(a, b, lift) { // from a to b, bulging by lift pixels
    return Array.from({ length: 41 }, (_, i) => { const k = i / 40; return [mix(a[0], b[0], k), mix(a[1], b[1], k) + lift * 4 * k * (1 - k)]; });
  }

  // Letters bent over a circle. boxes: how visible the frames around them are, lines: how much of the dashed arcs is drawn.
  arc(text, cx, cy, size, { bow = 0, k = 1, accent = [], boxes = 1, lines = 0, names = false } = {}) {
    const { ctx, c } = this, total = this.wide(text, size), centers = [];
    let run = 0;
    [...text].forEach((letter, i) => {
      this.setFont(size);
      const w = ctx.measureText(letter).width, off = run + w / 2 - total / 2;
      run += w;
      if (letter === " ") return;
      const angle = -off * bow, x = cx + (bow ? Math.sin(-angle) / bow : off), y = cy - (bow ? (1 - Math.cos(angle)) / bow : 0);
      const pop = outBack(k * 1.8 - (i / text.length) * 0.8);
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(angle);
      ctx.scale(pop, pop);
      const lit = i >= (accent[0] ?? 99) && i < (accent[1] ?? 99);
      ctx.strokeStyle = c.accent;
      ctx.lineWidth = 2;
      this.page.faded(boxes, () => ctx.strokeRect(-w / 2, -size * 0.8, w * 0.985, size * 1.06));
      ctx.fillStyle = lit ? c.accent : c.ink;
      ctx.fillText(letter, -w / 2, 0);
      if (names && w > size * 0.5) this.label(`x: ${Math.round(x)}`, -w / 2, -size * 0.8 - 12, c.ink, 24);
      ctx.restore();
      const up = size * 0.28;
      centers.push([x + Math.sin(angle) * up, y - Math.cos(angle) * up]);
    });
    if (!lines || centers.length < 4) return;
    const go = clamp(lines), n = centers.length;
    this.path(this.curve(centers[1], centers[n - 2], size * 1.5), { done: go });
    this.path(this.curve(centers[n - 1], centers[0], -size * 1.35), { done: go });
  }

  // A drawing turned into a list of square tiles. draw(ctx, w, h) paints it on a small canvas, one pixel a tile.
  tiles(key, w, h, draw) {
    if (this.words.has(key)) return this.words.get(key);
    const small = Object.assign(document.createElement("canvas"), { width: w * 4, height: h * 4 }), s = small.getContext("2d");
    draw(s, w * 4, h * 4);
    const px = s.getImageData(0, 0, w * 4, h * 4).data, list = [];
    for (let y = 0; y < h; y += 1) for (let x = 0; x < w; x += 1) {
      const i = ((y * 4 + 2) * w * 4 + x * 4 + 2) * 4;
      if (px[i + 3] > 128) list.push({ x, y, color: `rgb(${px[i]},${px[i + 1]},${px[i + 2]})`, r: rand(x * 7.3 + y * 131.9), q: rand(x * 3.1 + y * 57.7) });
    }
    this.words.set(key, list);
    return list;
  }

  // k 0..1 flies the tiles in from everywhere; burst > 0 blows them apart again.
  drawTiles(list, left, top, cell, { k = 1, burst = 0, dots = true, cx = 960, cy = 540, color, hole = "rgba(0,0,0,.75)" } = {}) {
    const { ctx } = this;
    for (const t of list) {
      const go = ease(k * 1.7 - t.r * 0.7);
      if (go <= 0) continue;
      const x1 = left + (t.x + 0.5) * cell, y1 = top + (t.y + 0.5) * cell;
      const a = t.q * 6.283, far = 260 + 620 * t.r, spin = (1 - go) * (t.q - 0.5) * 9 + burst * (t.r - 0.5) * 6;
      const x = mix(cx + Math.cos(a) * far * 1.5, x1, go) + (x1 - cx) * burst * (1 + 2 * t.q), y = mix(cy + Math.sin(a) * far, y1, go) + (y1 - cy) * burst * (1 + 2 * t.r);
      const size = cell * 0.9 * mix(2.6 * t.q, 1, go) * (1 + burst * t.q * 2);
      ctx.save();
      ctx.globalAlpha *= clamp(go * 3);
      ctx.translate(x, y);
      if (spin) ctx.rotate(spin);
      ctx.fillStyle = color ?? t.color;
      ctx.fillRect(-size / 2, -size / 2, size, size);
      if (dots) { ctx.fillStyle = hole; ctx.beginPath(); ctx.arc(0, 0, size * 0.1, 0, 7); ctx.fill(); }
      ctx.restore();
    }
  }

  // Where a bone is on screen at a frame, in pixels of the whole picture.
  where(actor, frame, view, bone) {
    const { studio } = this.film, p = new THREE.Vector3();
    studio.pose(actor, frame);
    actor.bones[bone.replace(".", "")].getWorldPosition(p).project(studio.camera(actor, view));
    return [(p.x + 1) / 2 * this.page.w, (1 - p.y) / 2 * this.page.h];
  }

  // Boxes on joints with their names and positions, and the real way one joint has gone in the last frames.
  track(actor, frame, view, { boxes = [], trail, back = 14, size = 92, k = 1, color = this.c.accent } = {}) {
    const { ctx } = this;
    if (trail) {
      const from = Math.max(1, frame - back), points = Array.from({ length: 40 }, (_, i) => this.where(actor, mix(from, frame, i / 39), view, trail));
      if (Math.hypot(points[0][0] - points[39][0], points[0][1] - points[39][1]) > 30) { this.path(points); this.dot(...points[0], 5, this.c.ink); }
    }
    boxes.forEach((bone, i) => {
      const [x, y] = this.where(actor, frame, view, bone), go = outBack(k * 2 - i * 0.25), s = size * mix(2.2, 1, go);
      if (go <= 0) return;
      ctx.strokeStyle = color;
      ctx.lineWidth = 4;
      ctx.strokeRect(x - s / 2, y - s / 2, s, s);
      this.dot(x, y);
      this.plate([[bone, "#ffffff"], [`x: ${Math.round(x)} y: ${Math.round(y)}`, "#b4bac4"]], x - s / 2 - 1, y - s / 2 - 6);
    });
  }
}
