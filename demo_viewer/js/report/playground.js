// "Try it yourself": shoot, aim and reload with the animations of the AIs. In the blind game two hidden AIs take turns
// and the visitor then votes on that pair without leaving the game (game-vote.js); hits never count towards any score.
// Settings live in report_config.json -> try_it.

import * as THREE from "three";
import { PlaytestViewport } from "../viewport.js";
import { safeRelativeUrl } from "../inspector.js";
import { BlindGame } from "./blind.js";
import { clear, el } from "./dom.js";
import { duelClips } from "./duels.js";
import { GameVote } from "./game-vote.js";
import { GunSounds } from "./gun-sounds.js";
import { applyPose, bakeClip, findReloadSounds, findShots, mixPoses, restOf, samplePose } from "./playground-clips.js";
import { Range } from "./range.js";
import { Round } from "./round.js";
import { TryEffects } from "./try-effects.js";

const $ = (id) => document.getElementById(id);
const ACTIONS = { ready_up: "raise", controlled_pair: "shoot", aimed_shot: "aim", empty_reload: "reload", tap_rack: "clear" };

// Numbers remembered on this device, only for the visitor: the best round and the mouse sensitivity.
const saved = (key) => ({
  get() { try { return Number(localStorage.getItem(key)) || 0; } catch { return 0; } },
  set(value) { try { localStorage.setItem(key, String(value)); } catch { /* private window */ } },
});
const sensitivity = saved("fps-animbench-try-sensitivity");

export class Playground {
  constructor({ manifest, config, leaderboard, arena }) {
    this.manifest = manifest;
    this.arena = arena;
    this.blind = null; // the BlindGame on screen, or null when one named AI plays
    this.settings = config.try_it || {};
    this.fps = manifest.tiers[0]?.fps || 30;
    this.frame = $("try-stage");
    this.models = this.playable(manifest, config, leaderboard);
    this.sounds = new GunSounds(Number(this.settings.volume) || 0.5, this.settings.sounds);
    this.kits = new Map(); // baked animations per model id
    this.active = false; // the visitor is playing right now
    this.kit = null;
    this.now = null; // the animation on screen: { clip, frame, end, speed, events, then }
    this.aimed = false; // the sights are up
    this.wantAim = false;
    this.wantShot = false;
    this.round = new Round(Number(this.settings.round_s) || 30);
    const best = `fps-animbench-try-best-${this.round.length / 1000}s`; // another length of a round = another record
    this.best = saved(best);
    this.bestBlind = saved(`${best}-blind`); // smaller magazine, so not comparable
    this.calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.ending = 0; // milliseconds the game still stands still after the last second of a blind round
    this.level = 1; // 1 = looking straight ahead, 0 = the camera of the tasks
  }

  // Best-ranked AI first. The clips are the ones people vote on: the first valid attempt of each task.
  playable(manifest, config, leaderboard) {
    const actionOf = Object.fromEntries(manifest.tiers.map((t) => [t.id, ACTIONS[t.task_type]]));
    this.taskOf = Object.fromEntries(Object.entries(actionOf).filter(([, action]) => action).map(([tier, action]) => [action, tier]));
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
    const settings = this.settings.blind;
    if (settings && this.arena?.drawForGame(this.blindTasks())) {
      this.judge = new GameVote({ arena: this.arena, share: this.settings.share, onNext: (ev) => this.start(ev.pointerType === "touch") });
      $("try-models").hidden = true; // see openBlind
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
    this.wireSensitivity();
    this.wireControls();
    new IntersectionObserver(
      ([entry]) => {
        this.visible = entry.isIntersecting;
        this.judge?.setVisible(entry.isIntersecting);
        if (entry.isIntersecting && !this.vp) this.build();
        if (!entry.isIntersecting && this.active) this.stop();
      },
      { rootMargin: "400px" }
    ).observe(this.frame);
  }

  // Tasks a round can be about: report_config.json names the actions.
  blindTasks() {
    return Object.keys(this.settings.blind.actions).map((a) => this.taskOf[a]).filter(Boolean);
  }

  // The visitor has seen this AI's name together with these moves, so they are no longer blind.
  learn(model, action = "reload") {
    this.arena?.learn(model.id, ["raise", "shoot", "aim", action].map((a) => this.taskOf[a]).filter(Boolean));
  }

  async build() {
    this.sounds.preload();
    this.vp = new PlaytestViewport($("try-canvas"), this.frame, "try", { background: 0x0a0b0e, cover: true });
    this.range = new Range(this.settings.range || {}, this.settings.papers, this.calm);
    if (this.judge) await this.chooseBlind();
    if (!this.kit) await this.choose(this.models[0]);
    const loop = (now) => {
      requestAnimationFrame(loop);
      this.tick(now);
    };
    requestAnimationFrame(loop);
  }

  // ---------- Models ----------

  kitOf(model) {
    if (!this.kits.has(model.id)) {
      const kit = this.loadKit(model);
      kit.catch(() => this.kits.delete(model.id)); // the next click tries again
      this.kits.set(model.id, kit);
    }
    return this.kits.get(model.id);
  }

  async setStage(model) {
    if (this.vp.modelRoot) return;
    await this.vp.loadRun({ glbUrl: model.urls.shoot }, null);
    this.taskView = this.vp.fpsCamera.quaternion.clone();
    this.range.attach(this.vp.scene, this.vp.fpsCamera);
    this.look(0);
    this.dress();
    this.vp.canvas.style.touchAction = "auto"; // the page scrolls over the picture until the game starts
  }

  markChoice() {
    this.buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(this.models[i] === this.model)));
    this.frame.classList.toggle("is-blind", !this.model);
  }

  clearResult() {
    if (this.judge?.open) this.judge.close();
    this.frame.classList.remove("is-judging");
    $("try-result").hidden = true;
    $("try-vote").hidden = true;
    $("try-start").textContent = "Play";
  }

  // Two AIs whose names stay hidden until the vote. The same pair stays until it is judged or skipped.
  chooseBlind() {
    if (!this.wanted) this.choosing = this.openBlind(); // otherwise a pair is already on its way
    return this.choosing;
  }

  async openBlind() {
    if (!this.vp) return;
    if (this.active) this.stop();
    if (this.blind && !this.blind.finished) return;
    const duel = this.arena.drawForGame(this.blindTasks(), this.blind?.duel.key);
    if (!duel) {
      if (this.judge.open) return; // the visitor still reads the last names
      // Only now can the visitor choose an AI by name: before that it would spoil the blind votes.
      $("try-models").hidden = false;
      if (!this.model) await this.choose(this.models[0]);
      return;
    }
    this.model = null;
    this.blind = null;
    this.markChoice();
    if (!this.judge.open) this.clearResult(); // after a vote the next pair loads behind the names
    this.say("Loading two AIs…");
    const wanted = (this.wanted = duel);
    try {
      const groupOf = (id) => this.manifest.models.find((m) => m.id === id).repeat_of || id;
      const models = [duel.left, duel.right].map((id) => this.models.find((m) => m.id === groupOf(id)));
      const kits = await Promise.all(models.map((m) => this.kitOf(m)));
      await this.setStage(models[0]);
      if (this.wanted !== wanted) return; // something else was picked while loading
      const action = Object.keys(this.taskOf).find((a) => this.taskOf[a] === duel.tier);
      this.blind = new BlindGame({ duel, action, rules: this.settings.blind.actions[action], kits, rooms: this.drawRooms() });
      this.wanted = null;
      this.newRound();
      this.equip(this.blind.kit);
    } catch (err) {
      if (this.wanted !== wanted) return;
      this.wanted = null;
      console.warn("[try] Could not load a pair:", err);
      this.say("The pair could not be loaded. Press Play to retry.");
    }
  }

  // Which room belongs to A is a coin toss, so that a color cannot help one letter.
  drawRooms() {
    const rooms = this.settings.blind.rooms.map((name) => ({ name, index: Math.max(0, this.settings.papers.findIndex((p) => p.name === name)) }));
    return Math.random() < 0.5 ? rooms : rooms.reverse();
  }

  async choose(model) {
    if (!this.vp || this.model === model) return;
    const wasBlind = !this.model;
    if (wasBlind && this.active) this.stop();
    this.model = model;
    this.blind = null;
    this.wanted = null;
    if (this.active) this.learn(model);
    this.markChoice();
    if (wasBlind || this.judge?.open) this.clearResult();
    this.say(`Loading ${model.name}…`);
    try {
      const kit = await this.kitOf(model);
      if (this.model !== model) return; // switched again while loading
      await this.setStage(model);
      if (this.model !== model) return;
      if (wasBlind) this.newRound();
      this.equip(kit);
    } catch (err) {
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
    kit.clearSounds = kit.clear ? findReloadSounds(kit.clear, rest) : [];
    return kit;
  }

  // Muzzle, effects and the colors of the pistol and the hands.
  dress() {
    const muzzle = new THREE.Object3D(), bones = this.vp.bonesByName;
    muzzle.position.fromArray(this.settings.muzzle_m || [0, 0.15, 0.04]);
    bones.get("wpn_root").add(muzzle);
    this.effects = new TryEffects({ scene: this.vp.scene, range: this.range, camera: this.vp.fpsCamera, muzzle, slide: bones.get("wpn_slide"), settings: this.settings.effects || {}, calm: this.calm });
    this.materials = new Map();
    this.vp.modelRoot.traverse((o) => o.isMesh && this.materials.set(o.material.name, o.material));
    this.usePaper(0);
  }

  // The room changes its color, and with it the hands, the pistol and the texts.
  usePaper(index, wave = false) {
    this.range.setPaper(index, wave);
    const { paper } = this.range;
    for (const [name, color] of Object.entries({ ...this.settings.materials, ...paper.materials })) this.materials.get(name)?.color.set(color);
    this.frame.style.setProperty("--try-ink", paper.ink);
    this.frame.style.setProperty("--try-ring", paper.ring);
  }

  // Everything back to the start of a round.
  newRound() {
    this.round.reset();
    this.range.reset();
    this.blind?.reset();
    this.usePaper(this.blind ? this.blind.room.index : 0);
  }

  // Another AI may take over in the middle of a round: the hits stay.
  equip(kit) {
    this.kit = kit;
    this.aimed = false;
    this.wantShot = false;
    this.nextHip = 0;
    this.rounds = this.magazine;
    const start = this.active && !this.round.running ? "Shoot to start the clock" : "";
    this.say([this.blind?.text("intro"), start].filter(Boolean).join(". "));
    this.renderScore();
    this.pose = null;
    if (this.active && kit.raise) this.play({ clip: kit.raise, blend: 0 });
    else this.idle(0);
  }

  get magazine() {
    return Number((this.blind?.rules || this.settings).rounds) || 8;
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
    return this.aimed || this.handling ? 0 : 1;
  }

  // The hands are reloading or clearing a jam right now.
  get handling() {
    return Boolean(this.now && [this.kit?.reload, this.kit?.clear].includes(this.now.clip));
  }

  // Time to watch: the first moves of each AI in a round. Later ones cost time, or a round would take twice as long.
  get watching() {
    return Boolean(this.blind && this.handling && this.blind.turn < 2 * (Number(this.settings.blind.free_looks) || 0));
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
    if (sound === "slide") this.refill(); // the slide is home: the pistol is ready and the room turns over
    if (!shot) return;
    this.sounds.play("shot");
    this.rounds -= 1;
    const color = this.range.paper.ball, result = this.range.shoot();
    this.effects.shot(result, color);
    this.blind?.shot(result.hit);
    this.round.shot(result.hit);
    this.say("");
    if (result.hit) {
      this.sounds.hit(this.round.streak);
      this.frame.classList.remove("is-hit");
      requestAnimationFrame(() => this.frame.classList.add("is-hit"));
    }
    if (!this.rounds) {
      if (this.settings.auto_reload) this.wantReload = true;
      else this.say(this.touch ? "Empty. Tap Reload." : "Empty. Press R to reload.");
    }
    this.renderScore();
  }

  // What the visitor asked for, as soon as the current animation allows it.
  decide() {
    // Raising and lowering the sights can be turned around halfway.
    if (this.now?.aimMove && this.wantAim !== this.aimed) this.setAim(this.wantAim, this.now.frame);
    if (this.busy) {
      if (this.handling || this.now.clip === this.kit.raise) this.wantShot = false;
      return;
    }
    if (this.wantReload) {
      this.wantReload = false;
      if (!this.jamIn) this.reload();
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
    if (this.jamIn && this.magazine - this.rounds >= this.jamIn) {
      this.sounds.play("empty"); // the trigger clicks, nothing fires
      this.handle("clear");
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

  // After how many shots the pistol jams; 0 in rounds without a jam. Such a round has no reload, so that the player
  // sees only what the vote is about.
  get jamIn() {
    return Number(this.blind?.rules.jam_after) || 0;
  }

  reload() {
    if (this.rounds === this.magazine) return;
    if (this.kit.reload) {
      this.handle("reload");
      return;
    }
    this.aimed = false;
    this.nextHip = 0;
    this.say("This AI has no valid reload, so the pistol was simply refilled.");
    this.reloading = true;
    this.refill();
    this.idle();
  }

  // The whole animation of a reload or of a cleared jam. In the blind game the other hands take over after it.
  handle(action) {
    this.aimed = false;
    this.nextHip = 0;
    this.reloading = true;
    this.play({
      clip: this.kit[action],
      events: this.kit[`${action}Sounds`],
      then: () => {
        this.refill(); // for a reload in which the slide never moved
        this.nextHands();
        this.idle();
      },
    });
    this.say(this.watching ? this.blind.text("watch") : "");
  }

  refill() {
    if (!this.reloading) return;
    this.reloading = false;
    this.rounds = this.magazine;
    if (!this.blind) this.turnRoom(this.range.paperIndex + 1);
    this.renderScore();
  }

  turnRoom(paper) {
    this.usePaper(paper, true);
    this.sounds.play("turn");
  }

  // Blind game: the whole reload belongs to one AI, then the other one takes over together with its room.
  nextHands() {
    if (!this.blind) return;
    this.blind.next();
    this.kit = this.blind.kit;
    this.turnRoom(this.blind.room.index);
    this.renderScore();
    this.say(`Hands ${this.blind.letter}`);
  }

  tick(now) {
    const ms = Math.min(100, now - (this.last || now)); // a hidden tab must not skip a whole animation
    this.last = now;
    if (!this.visible || !this.kit) return;
    if (!this.active && this.now?.holding && !this.blend && this.level === this.wantLevel && this.settled === this.kit && !this.range.moving && !this.effects.moving) return;
    this.settled = this.kit;
    if (this.active && !this.ending) this.decide();
    this.step(ms);
    if (this.level !== this.wantLevel) this.look(ms);
    this.range.tick(ms);
    this.effects.tick(ms);
    if (this.active) this.clock(ms);
    this.frame.classList.toggle("is-aiming", this.aimed);
    this.frame.classList.toggle("is-watching", Boolean(this.active && (this.watching || this.ending)));
    this.vp.render();
  }

  clock(ms) {
    if (this.ending) {
      this.ending = Math.max(0, this.ending - ms);
      if (!this.ending) this.askForVote();
      return;
    }
    if (this.watching) return; // the clock stands still
    const before = Math.ceil(this.round.left / 1000), over = this.round.tick(ms), after = Math.ceil(this.round.left / 1000);
    if (after < before && after <= 5 && after) this.sounds.play("tick");
    this.renderClock();
    // A trigger pulled in time still counts: that shot starts the clock again and the round ends right after it.
    if (over && !this.now?.events.some((e) => e.shot)) this.finish();
  }

  finish() {
    const book = this.blind ? this.bestBlind : this.best;
    const { hits, accuracy, best: streak } = this.round, record = book.get();
    if (hits > record) book.set(hits);
    this.sounds.play("over");
    const line = `hits in ${this.round.length / 1000} seconds. ${accuracy}% accuracy, best streak ${streak}.`;
    const news = hits > record && record ? "Your new record." : record ? `Your record: ${record}.` : "";
    if (this.blind) {
      this.resultLine = `${line} ${news}`;
      this.ending = Number(this.settings.blind.over_ms) || 1; // the mouse stays in the game, so a late shot clicks on nothing
      this.say(this.blind.text("over"));
      return;
    }
    this.stop();
    $("try-result").hidden = false;
    $("try-result-hits").textContent = String(hits);
    $("try-result-line").textContent = line;
    $("try-result-best").textContent = news;
    $("try-start").textContent = "Play again";
    $("try-vote").hidden = false;
  }

  // What the round was about plays side by side in the frame of the game. The names and the hits per AI come only after
  // the vote.
  askForVote() {
    this.ending = 0;
    this.stop();
    const game = this.blind;
    game.reveal = () => {
      game.finished = true;
      for (const kit of game.kits) this.learn(kit.model, game.action);
      if (this.blind === game) this.chooseBlind(); // the next pair gets ready while the visitor reads
    };
    this.frame.classList.add("is-judging");
    this.judge.show({ game, duel: game.duel, round: this.round, line: this.resultLine, question: game.text("question") });
    if (this.touch) this.frame.scrollIntoView({ block: "end" }); // on a phone the frame is taller now
  }

  // ---------- Controls ----------

  async start(touch = false) {
    this.sounds.unlock();
    // The visitor has meanwhile seen one of the two by name (Play any run, the voting section): another pair.
    if (this.blind && this.arena.recognizable(this.blind.duel)) this.blind.finished = true;
    if (!this.model) await this.chooseBlind(); // a new pair when the last one was judged or skipped
    if (!this.kit || (!this.model && !this.blind)) return;
    if (this.model) this.learn(this.model);
    this.active = true;
    this.clearResult();
    this.newRound();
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
  // First try the raw mouse, without the acceleration of the system: the hand learns the distance faster.
  lockPointer() {
    const lock = (options) => {
      try {
        return Promise.resolve(this.frame.requestPointerLock?.(options));
      } catch (err) {
        return Promise.reject(err);
      }
    };
    lock({ unadjustedMovement: true }).catch(() => lock()).catch(() => {});
  }

  wireSensitivity() {
    const slider = $("try-sens"), { min = 0.2, max = 3, step = 0.05 } = this.settings.sensitivity || {};
    Object.assign(slider, { min, max, step });
    this.setSensitivity = (value) => {
      this.sensitivity = Math.min(max, Math.max(min, Math.round(value / step) * step));
      slider.value = String(this.sensitivity);
      $("try-sens-value").textContent = this.sensitivity.toFixed(2);
      sensitivity.set(this.sensitivity.toFixed(2));
    };
    this.setSensitivity(sensitivity.get() || 1);
    slider.addEventListener("input", () => this.setSensitivity(Number(slider.value)));
  }

  stop() {
    if (this.ending) {
      this.askForVote(); // stopped after the last second: the round counts
      return;
    }
    this.active = false;
    if (this.vp) this.vp.canvas.style.touchAction = "auto";
    $("try-aim").setAttribute("aria-pressed", "false");
    this.wantAim = false;
    this.wantShot = false;
    this.wantReload = false;
    this.reloading = false;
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
    const speed = () => (Number(this.settings.mouse_speed) || 0.0022) * this.sensitivity * (this.aimed ? Number(this.settings.aim_mouse_factor) || 0.6 : 1);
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
        else if (["-", "+", "="].includes(key)) {
          this.setSensitivity(this.sensitivity + (key === "-" ? -1 : 1) * (Number(this.settings.sensitivity?.step) || 0.05));
          this.say(`Sensitivity ${this.sensitivity.toFixed(2)}`);
        }
        else if (/^[1-9]$/.test(key) && !this.blind && this.models[key - 1]) this.choose(this.models[key - 1]);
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
    $("try-who").textContent = this.blind ? "Whose hands?" : "Hands animated by";
    $("try-name").textContent = this.blind ? this.blind.letter : this.kit.model.name;
    this.range.write(String(this.round.hits));
    const streak = this.round.streak;
    $("try-streak").textContent = streak >= (Number(this.settings.streak_from) || 3) ? `×${streak}` : "";
    this.renderClock();
    const rounds = $("try-rounds");
    clear(rounds);
    rounds.setAttribute("aria-label", `${this.rounds} of ${this.magazine} rounds left`);
    for (let i = 0; i < this.magazine; i += 1) rounds.appendChild(el("i", i < this.rounds ? "is-left" : ""));
  }

  renderClock() {
    const { left, length } = this.round;
    const text = (left / 1000).toFixed(1);
    if ($("try-clock").textContent !== text) $("try-clock").textContent = text;
    this.frame.style.setProperty("--try-left", String(left / length));
  }

  getDebugState() {
    return {
      model: this.model?.id, blind: this.blind && { duel: this.blind.duel, letter: this.blind.letter, rooms: this.blind.rooms.map((r) => r.name), action: this.blind.action, names: this.blind.names, turn: this.blind.turn, hits: this.blind.hits }, judge: this.judge && { open: this.judge.open, phase: this.judge.box.phase, duel: this.judge.duel, card: Boolean(this.judge.blob) }, active: this.active, ending: this.ending, message: $("try-message").textContent, aimed: this.aimed, rounds: this.rounds, hits: this.round.hits, shots: this.round.shots, left: this.round.left, paper: this.range?.paper.name,
      busy: this.busy, frame: this.now?.frame, holding: Boolean(this.now?.holding),
      hipShots: this.kit?.hipShots.map(({ clip, ...s }) => s), aimShots: this.kit?.aimShots.map(({ clip, ...s }) => s), reload: this.kit?.reloadSounds,
    };
  }
}
