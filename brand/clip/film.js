// What the two films share: actors with telemetry, the slanted wipe, muzzle flash, small labels and sound cues.
import * as THREE from "three";
import { Studio, ease, clamp, mix } from "./engine.js";
import { addXray } from "./xray.js";

export const mixView = (a, b, k) => ({
  ...a,
  ...(a.from && b.from ? { from: a.from.map((v, i) => mix(v, b.from[i], k)), at: a.at.map((v, i) => mix(v, b.at[i], k)) } : {}),
  fov: mix(a.fov ?? 46, b.fov ?? 46, k),
  zoom: mix(a.zoom ?? 1, b.zoom ?? 1, k),
  shift: [0, 1].map((i) => mix(a.shift?.[i] ?? 0, b.shift?.[i] ?? 0, k)),
});

export class Film {
  constructor(cfg, data, page) {
    Object.assign(this, { cfg, data, page, ctx: page.ctx, c: page.colors, cues: [], actors: new Map() });
    this.studio = new Studio({ width: page.w, height: page.h, look: cfg.look });
  }

  async actor(id, task) {
    const key = `${id}/${task}`;
    if (!this.actors.has(key)) {
      const entry = this.data.manifest.models.find((m) => m.id === id);
      const run = entry.runs[task];
      const model = { ...this.data.models.find((m) => m.id === id), glb: this.cfg.data + run.paths.glb, frames: run.summary_cache.frame_count };
      const loaded = await this.studio.load(model), { solids } = this.cfg.xray;
      if (solids) loaded.solids = (await fetch(solids).then((r) => r.json())).solids;
      const actor = addXray(loaded, this.cfg);
      actor.score = run.summary_cache.total_score;
      actor.telemetry = (await fetch(this.cfg.data + run.paths.telemetry).then((r) => r.json())).frames;
      actor.events = eventsOf(actor.telemetry);
      this.actors.set(key, actor);
    }
    return this.actors.get(key);
  }

  backdrop() {
    const { ctx, c, page: { w, h } } = this;
    const g = ctx.createRadialGradient(w * 0.6, h * 0.42, 0, w * 0.6, h * 0.42, w * 0.75);
    g.addColorStop(0, c.glow);
    g.addColorStop(1, c.paper);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  }

  // One picture of the hands. xray: 0 = skin, 1 = x-ray, between = a slanted edge moving from left to right.
  hands(actor, frame, view, { xray = 0, box, fade, flash = false, light } = {}) {
    if (light) this.light(actor, light);
    const { ctx, page, studio, c } = this;
    const [x, y, w, h] = box ?? [0, 0, page.w, page.h];
    studio.setSize(w, h);
    const lean = h * 0.27, edge = mix(-lean - 20, w + 20, xray);
    const layer = (look, from, to) => {
      studio.pose(actor, frame);
      actor.wear(look);
      const image = studio.shoot(actor, frame, view);
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(x + Math.max(0, from + lean), y);
      ctx.lineTo(x + Math.min(w, to + lean), y);
      ctx.lineTo(x + Math.min(w, to), y + h);
      ctx.lineTo(x + Math.max(0, from), y + h);
      ctx.clip();
      page.soft(image, x, y, w, h, fade ?? this.cfg.fade);
      ctx.restore();
    };
    if (xray > 0) layer("xray", -9999, edge);
    if (xray < 1) layer("solid", edge, 9999);
    if (xray > 0 && xray < 1) {
      ctx.save();
      ctx.beginPath();
      ctx.rect(x, y, w, h); // the edge never reaches into the picture next to it
      ctx.clip();
      ctx.strokeStyle = c.accent;
      ctx.lineWidth = 5;
      ctx.beginPath();
      ctx.moveTo(x + edge + lean, y);
      ctx.lineTo(x + edge, y + h);
      ctx.stroke();
      ctx.restore();
    }
    if (flash) this.flash(actor, frame, view, x, y, w, h);
    if (light) this.light(actor, this.cfg.look);
  }

  // Lights of one scene, with the same names as in "look"; whatever is left out stays as it is there.
  light(actor, light) {
    const l = { ...this.cfg.look, ...light };
    actor.scene.environmentIntensity = l.ambient;
    actor.key.position.set(...l.keyFrom);
    actor.key.intensity = l.keyStrength;
    actor.rim.position.set(...l.rimFrom);
    actor.rim.intensity = l.rimStrength;
    actor.rim.color.set(l.rim);
  }

  // A short light at the muzzle in the first moments after the slide jumps back.
  flash(actor, frame, view, x, y, w, h) {
    const shot = actor.events.find((e) => e.sound === "shot" && frame >= e.frame - 0.2 && frame < e.frame + 1.8);
    if (!shot) return;
    const barrel = actor.meshes.Mat_Wpn_Barrel[0];
    const point = new THREE.Vector3();
    let far = -Infinity;
    const v = new THREE.Vector3(), cam = this.studio.camera(actor, view), forward = new THREE.Vector3(0, 0, -1);
    for (let i = 0; i < barrel.geometry.attributes.position.count; i += 1) {
      barrel.getVertexPosition(i, v).applyMatrix4(barrel.matrixWorld);
      if (v.dot(forward) > far) { far = v.dot(forward); point.copy(v); }
    }
    point.project(cam);
    const px = x + (point.x + 1) / 2 * w, py = y + (1 - point.y) / 2 * h, k = 1 - clamp((frame - shot.frame + 0.2) / 2);
    const { ctx } = this;
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    for (const [r, color] of [[520, `rgba(255,120,40,${0.35 * k})`], [170, `rgba(255,190,110,${0.9 * k})`], [70, `rgba(255,250,235,${k})`]]) {
      const g = ctx.createRadialGradient(px, py, 0, px, py, r);
      g.addColorStop(0, color);
      g.addColorStop(1, "rgba(255,120,40,0)");
      ctx.fillStyle = g;
      ctx.fillRect(px - r, py - r, 2 * r, 2 * r);
    }
    ctx.restore();
  }

  legend(xRight, y, size = 34) {
    let x = xRight;
    [...this.cfg.legend].reverse().forEach((label, i) => {
      const w = this.page.text(label, x, y, { size, color: this.c.soft, align: "right" });
      this.page.slab(x - w - size * 2.1, y - size * 0.78, size * 1.7, size * 0.9, i ? this.c.touch : this.c.bad);
      x -= w + size * 3.6;
    });
  }

  // Skin depth inside the weapon at this frame, as the grader measured it.
  depth(actor, frame) {
    return actor.telemetry[Math.max(0, Math.min(actor.telemetry.length, Math.round(frame)) - 1)].collisions.hand_weapon_depth_m * 1000;
  }

  // How many frames of the whole run have skin deeper in the weapon than mm.
  clipped(actor, mm) {
    return actor.telemetry.filter((f) => f.collisions.hand_weapon_depth_m * 1000 > mm).length;
  }

  // Finds when each event of the run happens on screen and adds its sound. pan: -1 left, 1 right.
  listen(actor, frameAt, from, to, gain = 1, pan = 0) {
    let before = frameAt(from);
    for (let t = from; t <= to; t += 1 / 240) {
      const now = frameAt(t);
      for (const e of actor.events) if (before < e.frame && now >= e.frame) this.cues.push({ t, sound: e.sound, gain, pan });
      before = now;
    }
  }

  cue(t, sound, gain = 1, more = {}) { this.cues.push({ t, sound, gain, ...more }); } // more: note and pan
}

// What the weapon does, read from the grader's telemetry: which frame needs which sound.
function eventsOf(frames) {
  const list = [], slide = frames.map((f) => f.mechanics.slide_travel_m * 1000), mag = frames.map((f) => f.mechanics.mag_axis_disp_m * 1000);
  for (let i = 1; i < frames.length; i += 1) {
    const jump = slide[i] - slide[i - 1];
    if (jump > 35) list.push({ frame: i + 1, sound: "shot" });
    else if (slide[i - 1] < 3 && slide[i] >= 3) list.push({ frame: i + 1, sound: "slideBack" });
    else if (slide[i - 1] >= 38 && slide[i - 1] < 39 && slide[i] >= 39) list.push({ frame: i + 1, sound: "slideBack" });
    if (slide[i] < 2 && slide[i - 1] >= 2 && !list.some((e) => e.sound === "shot" && i + 1 - e.frame < 6)) list.push({ frame: i + 1, sound: "slideHome" });
    if (mag[i - 1] < 4 && mag[i] >= 4) list.push({ frame: i + 1, sound: "magOut" });
    if (mag[i - 1] >= 3 && mag[i] < 3) list.push({ frame: i + 1, sound: "magIn" });
  }
  return list;
}

export { ease, clamp, mix };
