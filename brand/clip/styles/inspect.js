// The measuring film: one reload at full speed, then the same reload slowly under the x-ray until the mistake shows.
import * as THREE from "three";
import { Film, mixView, ease, clamp, mix } from "../film.js";
import { Marks } from "../marks.js";

const at2 = (keys, t) => { // the two neighbours of a moment and how far between them it is
  const i = keys.findIndex(([s]) => s > t);
  if (i < 1) { const k = i ? keys.at(-1) : keys[0]; return [k[1], k[1], 0]; }
  return [keys[i - 1][1], keys[i][1], (t - keys[i - 1][0]) / (keys[i][0] - keys[i - 1][0])];
};
const along = (keys, t) => mix(...at2(keys, t));

export async function create({ cfg, data, page }) {
  const film = new Film(cfg, data, page), marks = new Marks(film);
  const { ctx, c } = film, { w: W, h: H } = page, { at, text } = cfg;
  const actor = await film.actor(cfg.model, cfg.task), total = actor.telemetry.length;
  const pair = [];
  for (const id of cfg.vote.pair) pair.push(await film.actor(id, cfg.task));
  const frameAt = (t) => along(cfg.frames, t);
  const inSlide = actor.telemetry.filter(({ collisions: q }) => q.hand_weapon_depth_m * 1000 > cfg.grid.limitMm && q.hand_weapon_depth_pair.startsWith("slide")).length;
  const row = (frame) => actor.telemetry[Math.min(total, Math.max(1, Math.round(frame))) - 1];
  // Cameras with "follow" are counted from the left hand, so they travel with it.
  const placed = (view, frame) => {
    if (!view.follow) return view;
    film.studio.pose(actor, frame);
    const hand = actor.bones.hand_ikL.getWorldPosition(new THREE.Vector3()).toArray(), at = view.at.map((v, i) => v + hand[i]);
    return { ...view, at, from: view.from.map((v, i) => v + at[i]) };
  };
  const viewAt = (t) => { const [a, b, k] = at2(cfg.views, t), frame = frameAt(t); return mixView(placed(a, frame), placed(b, frame), ease(k)); };
  const headline = (str, x, y, size, color) => page.text(str, x, y, { size, weight: 600, font: "Archivo", track: -0.025, color });
  const inOut = (t, a, b, edge = 0.25) => clamp((t - a) / edge) * clamp((b - t) / edge);

  // ---------- sound ----------
  film.listen(actor, frameAt, at.play, at.again, 1.1);
  film.listen(actor, frameAt, at.grip, at.hush, 0.35);
  for (let i = 0, n = Math.round((cfg.tick[1] - cfg.tick[0]) / 0.25); i <= n; i += 1) film.cue(cfg.tick[0] + i * 0.25, "tick", 1.3 + 0.9 * (i / n));
  film.cue(cfg.wipe[0], "scan");
  film.cue(at.rewind + 0.35, "whoosh", 0.9);
  const fingerAt = (i) => at.grip + 0.75 + i * 0.25;
  [62, 65, 69, 74, 77].forEach((note, i) => film.cue(fingerAt(i), "blip", 0.8, { note, pan: (i - 2) * 0.15 }));
  film.cue(at.wrist + 1, "blip", 0.8, { note: 70 });
  film.cue(at.wrist + 1.25, "blip", 0.8, { note: 74 });
  film.cue(at.found, "hit", 1.05);
  film.cue(at.grid + 0.3, "whoosh", 1);
  const [sweepAt, sweepFor] = cfg.grid.sweep;
  for (let i = 0; i < total; i += 4) film.cue(at.grid + sweepAt + (i / total) * sweepFor, "blip", 0.42, { note: 62 + [0, 3, 7, 10, 12][(i / 4) % 5] + 12 * Math.floor(i / 50), pan: ((i % 10) / 9 - 0.5) * 0.9 });
  film.cue(at.vote, "flip", 0.9);
  const voteFrame = (t) => along(cfg.vote.frames, t - at.vote);
  pair.forEach((a, i) => film.listen(a, voteFrame, at.vote, at.logo - 0.05, 0.5, i ? 0.7 : -0.7));
  page.slabs.forEach((_, i) => film.cue(at.logo + i * 0.125, i ? "tick" : "hit", i ? 0.7 : 0.8));

  // ---------- the hundred small pictures ----------
  const { columns, thumb, view: gridView, limitMm } = cfg.grid, cellW = W / columns, cellH = H / Math.ceil(total / columns);
  const thumbs = [];
  function shootAll() {
    for (let f = 1; f <= total; f += 1) {
      film.studio.setSize(...thumb);
      film.studio.pose(actor, f);
      actor.wear("xray");
      const small = Object.assign(document.createElement("canvas"), { width: thumb[0], height: thumb[1] });
      small.getContext("2d").drawImage(film.studio.shoot(actor, f, gridView), 0, 0, ...thumb);
      thumbs.push(small);
    }
  }

  // ---------- marks ----------
  // The deepest point of the skin as measured in the picture just drawn, in pixels.
  function deepest(view) {
    const v = actor.deepest.clone().project(film.studio.camera(actor, view));
    return [(v.x + 1) / 2 * W, (1 - v.y) / 2 * H];
  }

  // The same two directions the grader compares: the forearm carried on past the wrist, and the hand.
  function wristMark(view, frame, k) {
    const { studio } = film, cam = studio.camera(actor, view), wrist = new THREE.Vector3(), p = new THREE.Vector3();
    studio.pose(actor, frame);
    actor.bones.hand_ikL.getWorldPosition(wrist);
    const way = (bone, sign) => new THREE.Vector3(0, sign, 0).transformDirection(actor.bones[bone].matrixWorld);
    const arm = way("forearmL", -1), hand = way("hand_ikL", 1), angle = arm.angleTo(hand);
    const px = (dir, far) => { p.copy(wrist).addScaledVector(dir, far).project(cam); return [(p.x + 1) / 2 * W, (1 - p.y) / 2 * H]; };
    const line = (points, color, width, dash = []) => { ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash); ctx.beginPath(); points.forEach((q, i) => (i ? ctx.lineTo(...q) : ctx.moveTo(...q))); ctx.stroke(); };
    ctx.save();
    ctx.lineCap = "round";
    line([px(arm, -0.13 * k), px(arm, 0)], c.ink, 6);
    line([px(arm, 0), px(arm, 0.13 * k)], c.ink, 4, [4, 14]);
    line([px(hand, 0), px(hand, 0.13 * k)], c.accent, 6);
    const sweep = Array.from({ length: 25 }, (_, i) => { const a = (i / 24) * k; return px(arm.clone().multiplyScalar(Math.sin((1 - a) * angle)).addScaledVector(hand, Math.sin(a * angle)).normalize(), 0.085); });
    line(sweep, c.accent, 6);
    ctx.restore();
    marks.dot(...px(arm, 0), 11, c.ink);
  }

  // One tick per frame along the bottom; the red ones are the frames with skin deeper than the limit.
  function strip(frame, alpha) {
    page.faded(alpha, () => {
      const x0 = 72, step = (W - 144) / total, now = Math.round(frame);
      for (let f = 1; f <= total; f += 1) {
        const here = f === now;
        ctx.fillStyle = here ? c.ink : f < now ? c.soft : c.line;
        ctx.fillRect(x0 + (f - 1) * step, H - (here ? 78 : 60), here ? 6 : 4, here ? 44 : 26);
      }
      marks.label(`frame ${String(now).padStart(3, " ")} / ${total}`, W - 72, H - 100, c.soft, 28, "right");
    });
  }

  function question(str, t, from, to) {
    page.faded(inOut(t, from, to), () => headline(str, 72, 150, 84));
  }
  function reading(value, label, color = c.ink, y = 330) {
    headline(value, 72, y, 170, color);
    page.text(label, 80, y + 66, { size: 42, color: c.soft });
  }

  // ---------- parts ----------
  function normal(t) { // real speed
    film.hands(actor, frameAt(t), viewAt(t));
    page.faded(inOut(t, -1, at.play + 0.35, 0.3), () => headline(text.open, 72, 170, 130));
    page.faded(clamp((t - at.again) / 0.12), () => headline(text.again, 72, 170, 130));
  }

  function measured(t) {
    const frame = frameAt(t), view = viewAt(t), found = t >= at.found, r = row(frame);
    film.hands(actor, frame, view, { xray: ease((t - cfg.wipe[0]) / cfg.wipe[1]) });
    if (t < at.grip - 0.2) page.faded(clamp((at.rewind + 0.5 - t) / 0.2), () => headline(text.again, 72, 170, 130));
    question(text.grip.ask, t, at.grip - 0.2, at.wrist - 0.05);
    if (t >= fingerAt(0) && t < at.wrist) page.faded(clamp((at.wrist - t) / 0.2), () => {
      const n = Math.min(r.contacts.left_mag_grasp.touching_fingers, 1 + Math.floor((t - fingerAt(0)) / 0.25));
      reading(`${n} of 5`, text.grip.label);
      for (let i = 0; i < 5; i += 1) page.slab(78 + i * 92, 440, 76, 30, i < n ? c.touch : c.line);
    });
    question(text.wrist.ask, t, at.wrist, at.slide);
    if (t > at.wrist + 0.5 && t < at.slide) {
      const k = ease((t - at.wrist - 0.5) / 0.6);
      page.faded(clamp((at.slide - t) / 0.2), () => {
        wristMark(view, frame, k);
        page.faded(k, () => reading(`${Math.round(r.anatomy.wrist_bend_deg.L)}°`, text.wrist.label.replace("{limit}", text.wrist.limit)));
      });
    }
    question(text.slide.ask, t, at.slide, at.found - 0.1);
    const depth = r.collisions.hand_weapon_depth_m * 1000;
    if (t > at.slide + 0.6) page.faded(clamp((t - at.slide - 0.6) / 0.25), () => {
      const late = t > at.found + 1.8;
      reading(`${depth.toFixed(1)} mm`, late ? text.slide.late.replace("{time}", (inSlide / 30).toFixed(1)) : text.slide.label, depth > cfg.grid.limitMm ? c.bad : c.ink);
    });
    if (found) {
      const [px, py] = deepest(view), k = ease((t - at.found) / 0.35), x0 = 72 + marks.wide(`${depth.toFixed(1)} mm`, 170) + 28, y0 = 272;
      ctx.strokeStyle = c.ink;
      ctx.lineWidth = 4;
      ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(mix(x0, px, k), mix(y0, py, k)); ctx.stroke();
      page.faded(k, () => { ctx.beginPath(); ctx.arc(px, py, mix(90, 26, k), 0, 7); ctx.stroke(); });
      page.faded(clamp((t - at.found - 0.8) / 0.3), () => headline(text.found, 72, 150, 84));
    }
    strip(frame, clamp((t - at.grip + 0.6) / 0.4));
  }

  function grid(t) {
    const s = t - at.grid, k = ease(s / cfg.grid.out), shown = Math.round(frameAt(at.found + 1));
    const zoom = columns ** (1 - k), col = (shown - 1) % columns, line = Math.floor((shown - 1) / columns);
    const cx = (col + 0.5) * cellW, cy = (line + 0.5) * cellH;
    const lit = ((s - sweepAt) / sweepFor) * total, quiet = ease((s - sweepAt - sweepFor) / 0.4);
    ctx.save();
    ctx.translate(mix(W / 2, cx, k), mix(H / 2, cy, k));
    ctx.scale(zoom, zoom);
    ctx.translate(-cx, -cy);
    thumbs.forEach((small, i) => {
      const x = (i % columns) * cellW, y = Math.floor(i / columns) * cellH, live = i === shown - 1 && k < 0.98;
      const deep = actor.telemetry[i].collisions.hand_weapon_depth_m * 1000 > limitMm, done = i < lit, now = clamp(1 - Math.abs(i - lit) / 4);
      ctx.fillStyle = done && deep ? "#3d101d" : "#191d24";
      ctx.fillRect(x + 2, y + 2, cellW - 4, cellH - 4);
      if (live) { // the big picture itself becomes one of the small ones
        ctx.save(); ctx.beginPath(); ctx.rect(x, y, cellW, cellH); ctx.clip();
        film.studio.setSize(W, H); film.studio.pose(actor, shown); actor.wear("xray");
        ctx.drawImage(film.studio.shoot(actor, shown, mixView(cfg.views.at(-1)[1], gridView, k)), x, y, cellW, cellH);
        ctx.restore();
      } else page.faded(mix(0.75, 1, now), () => ctx.drawImage(small, x, y, cellW, cellH));
      if (done || now > 0) { ctx.strokeStyle = deep ? c.bad : now > 0 ? c.ink : c.dim; ctx.lineWidth = deep ? 3 : 1.5 + 2 * now; ctx.strokeRect(x + 3, y + 3, cellW - 6, cellH - 6); }
    });
    ctx.restore();
    page.faded(quiet * 0.8, () => { ctx.fillStyle = c.paper; ctx.fillRect(0, 0, W, H); });
    page.faded(quiet, () => text.grid.forEach((str, i) => headline(str, 72, H / 2 - 20 + i * 160, 150, i ? c.accent : c.ink)));
    page.faded(ease((quiet - 0.5) * 2), () => { page.slab(76, H / 2 + 222, 58, 32, c.bad); page.text(text.red.replace("{limit}", limitMm), 154, H / 2 + 251, { size: 42, color: c.soft }); });
  }

  function vote(t) {
    const half = W / 2;
    pair.forEach((a, i) => {
      film.hands(a, voteFrame(t), cfg.vote.view, { box: [i * half, 0, half, H], fade: { left: 240, bottom: 260 } });
      headline("AB"[i], i * half + 72, H - 90, 150, c.ink);
    });
    ctx.fillStyle = c.line;
    ctx.fillRect(half - 1, 200, 2, H - 270);
    page.faded(clamp((t - at.vote) / 0.2), () => headline(text.vote, 72, 140, 84));
  }

  function logo(t) {
    const s = t - at.logo, height = 230, wide = height * (320 / 274), size = 150, scale = height / 274, { name, line, footer } = text.logo;
    const left = (W - wide - 56 - marks.wide(name, size)) / 2, top = 250;
    page.slabs.forEach(({ path, color }, i) => {
      const k = ease((s - i * 0.125) / 0.32);
      page.faded(k, () => { ctx.translate(left - (1 - k) * 260 - 40 * scale, top - 66 * scale); ctx.scale(scale, scale); ctx.fillStyle = color; ctx.fill(path); });
    });
    page.faded(ease((s - 0.45) / 0.35), () => headline(name, left + wide + 56, top + height / 2 + 52, size));
    page.faded(ease((s - 1) / 0.35), () => page.text(line, W / 2, 690, { size: 100, weight: 600, font: "Archivo", track: -0.025, align: "center" }));
    page.faded(ease((s - 1.5) / 0.35), () => page.text(footer, W / 2, 800, { size: 50, weight: 600, color: c.accent, align: "center" }));
  }

  function draw(t) {
    film.backdrop();
    if (t < at.rewind) normal(t);
    else if (t < at.grid) measured(t);
    else if (t < at.vote) { if (!thumbs.length) shootAll(); grid(t); }
    else if (t < at.logo) vote(t);
    else logo(t);
    if (t >= at.play && t < at.grid) page.model(actor.model, W - 72, 110, 38, "right");
  }
  cfg.sound.at = at; // the music follows the same times
  return { duration: at.stop, draw, cues: film.cues, film };
}
