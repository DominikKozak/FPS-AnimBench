// "Try it yourself": shoot, aim and reload with the animations one AI made. Never part of any score.
// Settings live in report_config.json -> try_it.

import * as THREE from "three";
import { PlaytestViewport } from "../viewport.js";
import { safeRelativeUrl } from "../inspector.js";
import { clear, el } from "./dom.js";
import { duelClips } from "./duels.js";
import { GunSounds } from "./gun-sounds.js";
import { applyPose, bakeClip, findReloadSounds, findShots, mixPoses, restOf, samplePose } from "./playground-clips.js";
import { Range } from "./range.js";

const $ = (id) => document.getElementById(id);
const ACTIONS = { ready_up: "raise", controlled_pair: "shoot", aimed_shot: "aim", empty_reload: "reload" };

function muzzleFlash(offset = [0, 0, 0]) {
  const flash = new THREE.Group();
  const material = new THREE.MeshBasicMaterial({ color: 0xffc46b, transparent: true, opacity: 0.85, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide });
  for (const [size, turn] of [[0.03, 0], [0.018, Math.PI / 4]]) {
    const star = new THREE.Mesh(new THREE.OctahedronGeometry(size), material);
    star.rotation.y = turn;
    flash.add(star);
  }
  flash.position.fromArray(offset);
  flash.visible = false;
  return flash;
}

export class Playground {
  constructor({ manifest, config, leaderboard }) {
    this.manifest = manifest;
    this.settings = config.try_it || {};
    this.fps = manifest.tiers[0]?.fps || 30;
    this.frame = $("try-stage");
    this.models = this.playable(manifest, config, leaderboard);
    this.sounds = new GunSounds(Number(this.settings.volume) || 0.3);
    this.kits = new Map(); // baked animations per model id
    this.active = false; // the visitor is playing right now
    this.kit = null;
    this.now = null; // the animation on screen: { clip, frame, end, speed, events, then }
    this.aimed = false; // the sights are up
    this.wantAim = false;
    this.wantShot = false;
    this.hits = 0;
    this.shots = 0;
    this.level = 1; // 1 = looking straight ahead, 0 = the camera of the tasks
  }

  // Best-ranked AI first. The clips are the ones people vote on: the first valid attempt of each task.
  playable(manifest, config, leaderboard) {
    const actionOf = Object.fromEntries(manifest.tiers.map((t) => [t.id, ACTIONS[t.task_type]]));
    const sets = new Map();
    for (const { id, group, tier } of duelClips(manifest, config)) {
      if (!actionOf[tier]) continue;
      if (!sets.has(group)) sets.set(group, {});
      sets.get(group)[actionOf[tier]] = safeRelativeUrl(manifest.models.find((m) => m.id === id).runs[tier].paths?.glb);
    }
    return leaderboard.rows.filter((r) => sets.get(r.id)?.shoot).map((r) => ({ id: r.id, name: r.shortLabel, urls: sets.get(r.id) }));
  }

  init() {
    if (!this.models.length) {
      $("try").hidden = true;
      return;
    }
    this.buttons = this.models.map((model, i) => {
      const btn = el("button", "try-model");
      btn.type = "button";
      btn.append(el("kbd", "", String(i + 1)), el("span", "", model.name));
      btn.addEventListener("click", () => this.choose(model));
      $("try-models").appendChild(btn);
      return btn;
    });
    $("try-start").addEventListener("click", (ev) => this.start(ev.pointerType === "touch"));
    $("try-sound").addEventListener("click", () => {
      this.sounds.setMuted(!this.sounds.muted);
      $("try-sound").textContent = this.sounds.muted ? "Sound off" : "Sound on";
      $("try-sound").setAttribute("aria-pressed", String(!this.sounds.muted));
    });
    this.wireControls();
    new IntersectionObserver(
      ([entry]) => {
        this.visible = entry.isIntersecting;
        if (entry.isIntersecting && !this.vp) this.build();
        if (!entry.isIntersecting && this.active) this.stop();
      },
      { rootMargin: "400px" }
    ).observe(this.frame);
  }

  async build() {
    this.vp = new PlaytestViewport($("try-canvas"), this.frame, "try", { background: 0x232931, cover: true });
    this.range = new Range(this.settings.range || {});
    await this.choose(this.models[0]);
    requestAnimationFrame((t) => this.tick(t));
  }

  // ---------- Models ----------

  async choose(model) {
    if (!this.vp || this.model === model) return;
    this.model = model;
    this.buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(this.models[i] === model)));
    this.say(`Loading ${model.name}…`);
    try {
      if (!this.kits.has(model.id)) this.kits.set(model.id, this.loadKit(model));
      const kit = await this.kits.get(model.id);
      if (this.model !== model) return; // switched again while loading
      if (!this.vp.modelRoot) {
        await this.vp.loadRun({ glbUrl: model.urls.shoot }, null);
        this.taskView = this.vp.fpsCamera.quaternion.clone();
        this.range.attach(this.vp.scene, this.vp.fpsCamera);
        this.look(0);
        this.flash = muzzleFlash(this.settings.muzzle_m);
        this.vp.bonesByName.get("wpn_root").add(this.flash);
        this.vp.canvas.style.touchAction = "auto"; // the page scrolls over the picture until the game starts
      }
      this.equip(kit);
    } catch (err) {
      this.kits.delete(model.id);
      if (this.model !== model) return;
      console.warn("[try] Could not load a model:", err);
      this.model = null;
      this.say(`${model.name} could not be loaded. Pick it again to retry.`);
    }
  }

  async loadKit(model) {
    const names = Object.keys(model.urls);
    const clips = await Promise.all(names.map((n) => bakeClip(model.urls[n], this.fps)));
    const kit = { model, ...Object.fromEntries(names.map((n, i) => [n, clips[i]])) };
    const rest = restOf(kit.shoot);
    // The same short trigger press for every AI, so none feels slower only because of a long squeeze.
    const lead = Number(this.settings.trigger_frames ?? 2);
    const cut = (clip) => findShots(clip, rest).map((s, i, all) => ({
      clip,
      from: Math.max(0, s.fire - lead),
      fire: s.fire,
      ready: s.ready,
      end: all[i + 1] ? Math.max(s.ready, all[i + 1].fire - lead) : clip.count - 1,
    }));
    kit.hipShots = cut(kit.shoot);
    kit.aimShots = kit.aim ? cut(kit.aim).slice(0, 1) : [];
    kit.reloadSounds = kit.reload ? findReloadSounds(kit.reload, rest) : [];
    return kit;
  }

  equip(kit) {
    this.kit = kit;
    this.aimed = false;
    this.wantShot = false;
    this.nextHip = 0;
    this.rounds = this.magazine;
    this.hits = 0;
    this.shots = 0;
    this.say("");
    this.renderScore();
    this.pose = null;
    if (this.active && kit.raise) this.play({ clip: kit.raise, blend: 0 });
    else this.idle(0);
  }

  get magazine() {
    return Number(this.settings.rounds) || 8;
  }

  // ---------- Animation ----------

  // Plays part of a clip, easing in from whatever pose is on screen.
  play({ clip, from = 0, end = clip.count - 1, speed = 1, blend = 90, events = [], ready = null, then = null }) {
    this.now = { clip, frame: from, end, speed, events: [...events], ready, then };
    this.blend = this.pose && blend ? { from: Float32Array.from(this.pose), ms: blend, t: 0 } : null;
  }

  idle(blend = Number(this.settings.settle_ms) || 160) {
    this.now = null;
    this.hold(this.kit.shoot, 0, blend);
  }

  hold(clip, frame, blend) {
    this.play({ clip, from: frame, end: frame, blend });
    this.now.holding = true;
  }

  get busy() {
    const n = this.now;
    return Boolean(n && !n.holding && !(n.ready !== null && n.frame >= n.ready));
  }

  step(ms) {
    const n = this.now;
    if (!n) return;
    if (!n.holding) {
      n.frame += (ms / 1000) * this.fps * n.speed;
      while (n.events.length && n.frame >= n.events[0].frame) this.onEvent(n.events.shift());
    }
    const buffer = this.buffer?.length === n.clip.poses[0].length ? this.buffer : (this.buffer = new Float32Array(n.clip.poses[0].length));
    const past = n.speed > 0 ? n.frame >= n.end : n.frame <= n.end;
    samplePose(n.clip, past ? n.end : n.frame, buffer);
    if (this.blend) {
      this.blend.t += ms;
      const t = Math.min(1, this.blend.t / this.blend.ms);
      mixPoses(this.blend.from, buffer, t * t * (3 - 2 * t), buffer);
      if (t >= 1) this.blend = null;
    }
    this.pose = buffer;
    applyPose(n.clip.names, buffer, this.vp.bonesByName);
    if (past && !n.holding) (n.then || (() => this.idle()))();
  }

  // The camera of the tasks looks slightly down, so a level pistol seems to point above the target.
  // Between shots the player looks straight ahead instead; aiming and reloading use the view the AI animated for.
  get wantLevel() {
    return this.aimed || (this.kit?.reload && this.now?.clip === this.kit.reload) ? 0 : 1;
  }

  look(ms) {
    const step = ms / (Number(this.settings.look_ms) || 220);
    this.level = this.wantLevel ? Math.min(1, this.level + step) : Math.max(0, this.level - step);
    const t = this.level * this.level * (3 - 2 * this.level);
    const up = THREE.MathUtils.degToRad((Number(this.settings.hip_look_up_deg) || 0) * t);
    this.vp.fpsCamera.quaternion.copy(this.taskView).multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), up));
    this.range.update();
  }

  onEvent({ sound, shot }) {
    if (sound) this.sounds.play(sound);
    if (!shot) return;
    this.sounds.play("shot");
    this.shots += 1;
    this.rounds -= 1;
    if (this.range.shoot()) {
      this.hits += 1;
      this.sounds.play("hit");
      this.frame.classList.remove("is-hit");
      requestAnimationFrame(() => this.frame.classList.add("is-hit"));
    }
    this.flashUntil = performance.now() + 45;
    if (!this.rounds) this.say(this.touch ? "Empty. Tap Reload." : "Empty. Press R to reload.");
    this.renderScore();
  }

  // What the visitor asked for, as soon as the current animation allows it.
  decide() {
    // Raising and lowering the sights can be turned around halfway.
    if (this.now?.aimMove && this.wantAim !== this.aimed) this.setAim(this.wantAim, this.now.frame);
    if (this.busy) {
      if (this.now.clip === this.kit.reload || this.now.clip === this.kit.raise) this.wantShot = false;
      return;
    }
    if (this.wantReload) {
      this.wantReload = false;
      this.reload();
    } else if (this.wantShot) {
      this.wantShot = false;
      this.shoot();
    } else if (this.wantAim !== this.aimed && (!this.now || this.now.holding || this.now.ready !== null)) {
      this.setAim(this.wantAim);
    }
  }

  shoot() {
    if (!this.rounds) {
      this.sounds.play("empty");
      return;
    }
    const list = this.aimed ? this.kit.aimShots : this.kit.hipShots;
    if (!list.length) return;
    const shot = list[this.aimed ? 0 : this.nextHip++ % list.length];
    this.play({
      clip: shot.clip,
      from: shot.from,
      end: shot.end,
      ready: shot.ready,
      blend: Number(this.settings.shot_blend_ms) || 50,
      events: [{ frame: shot.fire, shot: true }],
      then: () => (this.aimed ? this.hold(this.kit.aim, this.kit.aimShots[0].from, 120) : this.idle()),
    });
  }

  setAim(on, frame = null) {
    const shot = this.kit.aimShots[0];
    if (!shot) {
      this.wantAim = false;
      this.say("This AI has no valid aimed shot.");
      return;
    }
    this.aimed = on;
    const blend = frame === null ? 90 : 0;
    this.play(on
      ? { clip: shot.clip, from: frame ?? 0, end: shot.from, blend, then: () => this.hold(shot.clip, shot.from, 0) }
      : { clip: shot.clip, from: frame ?? shot.from, end: 0, blend, speed: -(Number(this.settings.lower_speed) || 1.5) });
    this.now.aimMove = true;
  }

  reload() {
    if (this.rounds === this.magazine) return;
    this.aimed = false;
    this.nextHip = 0;
    this.say(this.kit.reload ? "" : "This AI has no valid reload, so the pistol was simply refilled.");
    if (!this.kit.reload) {
      this.rounds = this.magazine;
      this.renderScore();
      this.idle();
      return;
    }
    this.play({
      clip: this.kit.reload,
      events: this.kit.reloadSounds,
      then: () => {
        this.rounds = this.magazine;
        this.renderScore();
        this.idle();
      },
    });
  }

  tick(now) {
    requestAnimationFrame((t) => this.tick(t));
    const ms = Math.min(100, now - (this.last || now)); // a hidden tab must not skip a whole animation
    this.last = now;
    if (!this.visible || !this.kit) return;
    if (!this.active && this.now?.holding && !this.blend && this.level === this.wantLevel && this.settled === this.kit) return;
    this.settled = this.kit;
    if (this.active) this.decide();
    this.step(ms);
    if (this.level !== this.wantLevel) this.look(ms);
    this.range.tick(now);
    this.frame.classList.toggle("is-aiming", this.aimed);
    this.flash.visible = now < (this.flashUntil || 0);
    this.vp.render();
  }

  // ---------- Controls ----------

  start(touch = false) {
    if (!this.kit) return;
    this.sounds.unlock();
    this.active = true;
    this.touch = touch;
    this.frame.classList.toggle("is-touch", touch);
    this.vp.canvas.style.touchAction = "none";
    this.frame.classList.add("is-active");
    document.body.classList.add("is-playing"); // hides the vote bar on phones
    this.frame.scrollIntoView({ block: "center" });
    this.frame.focus({ preventScroll: true });
    if (!touch) this.lockPointer();
    this.equip(this.kit);
  }

  // Without the lock (some embedded browsers) the game still works while the mouse is over it.
  lockPointer() {
    try {
      this.frame.requestPointerLock?.()?.catch?.(() => {});
    } catch {
      /* not available */
    }
  }

  stop() {
    this.active = false;
    if (this.vp) this.vp.canvas.style.touchAction = "auto";
    $("try-aim").setAttribute("aria-pressed", "false");
    this.wantAim = false;
    this.wantShot = false;
    this.wantReload = false;
    this.frame.classList.remove("is-active");
    document.body.classList.remove("is-playing");
    if (document.pointerLockElement === this.frame) document.exitPointerLock();
    if (this.kit) {
      this.aimed = false;
      this.idle();
    }
  }

  wireControls() {
    const view = $("try-view");
    document.addEventListener("pointerlockchange", () => {
      if (document.pointerLockElement === this.frame) this.locked = true;
      else if (this.locked) {
        this.locked = false;
        this.stop();
      }
    });
    const speed = () => (Number(this.settings.mouse_speed) || 0.0022) * (this.aimed ? Number(this.settings.aim_mouse_factor) || 0.6 : 1);
    let finger = null;
    this.frame.addEventListener("pointermove", (ev) => {
      if (!this.active || !this.range) return;
      if (ev.pointerType === "touch") {
        if (finger?.id !== ev.pointerId) return;
        this.range.turn((ev.clientX - finger.x) * speed() * 2, (ev.clientY - finger.y) * speed() * 2);
        finger = { id: ev.pointerId, x: ev.clientX, y: ev.clientY };
      } else this.range.turn(ev.movementX * speed(), ev.movementY * speed());
    });
    view.addEventListener("pointerdown", (ev) => {
      if (!this.active) return;
      ev.preventDefault();
      if (ev.pointerType === "touch") finger = { id: ev.pointerId, x: ev.clientX, y: ev.clientY };
    });
    // Mouse events, because a second button pressed while the first is held sends no new pointerdown.
    this.frame.addEventListener("mousedown", (ev) => {
      if (!this.active || this.touch || ev.target.closest("button")) return;
      ev.preventDefault();
      if (ev.button === 0) this.wantShot = true;
      if (ev.button === 2) this.wantAim = true;
    });
    window.addEventListener("mouseup", (ev) => {
      if (ev.button === 2 && !this.touch) this.wantAim = false;
    });
    this.frame.addEventListener("contextmenu", (ev) => this.active && ev.preventDefault());
    window.addEventListener("blur", () => this.active && this.stop());

    $("try-fire").addEventListener("pointerdown", () => (this.wantShot = true));
    $("try-aim").addEventListener("click", () => {
      this.wantAim = !this.wantAim;
      $("try-aim").setAttribute("aria-pressed", String(this.wantAim));
    });
    $("try-reload").addEventListener("click", () => (this.wantReload = true));
    $("try-exit").addEventListener("click", () => this.stop());

    // First in line, so the other 3D windows on the page do not react to the same keys.
    window.addEventListener(
      "keydown",
      (ev) => {
        if (!this.active || ev.metaKey || ev.ctrlKey || ev.altKey) return;
        const key = ev.key.toLowerCase();
        if (key === "escape") this.stop();
        else if (key === "r") this.wantReload = true;
        else if (/^[1-9]$/.test(key) && this.models[key - 1]) this.choose(this.models[key - 1]);
        else return;
        ev.preventDefault();
        ev.stopImmediatePropagation();
      },
      true
    );
  }

  // ---------- Texts ----------

  say(text) {
    $("try-message").textContent = text;
  }

  renderScore() {
    $("try-name").textContent = this.kit.model.name;
    $("try-hits").textContent = this.shots ? `${this.hits} of ${this.shots} on target` : "";
    const rounds = $("try-rounds");
    clear(rounds);
    rounds.setAttribute("aria-label", `${this.rounds} of ${this.magazine} rounds left`);
    for (let i = 0; i < this.magazine; i += 1) rounds.appendChild(el("i", i < this.rounds ? "is-left" : ""));
  }

  getDebugState() {
    return {
      model: this.model?.id, active: this.active, aimed: this.aimed, rounds: this.rounds, hits: this.hits, shots: this.shots,
      busy: this.busy, frame: this.now?.frame, holding: Boolean(this.now?.holding),
      hipShots: this.kit?.hipShots.map(({ clip, ...s }) => s), aimShots: this.kit?.aimShots.map(({ clip, ...s }) => s), reload: this.kit?.reloadSounds,
    };
  }
}
