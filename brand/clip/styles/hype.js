import { Film, mixView, ease, clamp, mix } from "../film.js";
import { Marks, outBack, rand } from "../marks.js";
import { Post } from "../post.js";

// Beat and value pairs, straight lines between them.
const along = (keys, b) => {
  const i = keys.findIndex(([at]) => at > b);
  if (i < 1) return i ? keys.at(-1)[1] : keys[0][1];
  const [b0, v0] = keys[i - 1], [b1, v1] = keys[i];
  return mix(v0, v1, (b - b0) / (b1 - b0));
};
const fall = (b, length) => (b < 0 ? 0 : Math.exp(-b / length)); // a jolt that dies out

export async function create({ cfg, data, page }) {
  const film = new Film(cfg, data, page), marks = new Marks(film), post = new Post(page.w, page.h);
  const { ctx, c } = film, { w: W, h: H } = page, { at, beat } = cfg;
  const dark = { ...c }, light = { ...c, ink: c.night, soft: "#6a6f78" };
  const colors = (set) => { Object.assign(page.colors, set); marks.c = film.c = page.colors; };
  const source = (await fetch(`./styles/${cfg.code.file}`).then((r) => r.text())).trimEnd().split("\n");
  Object.assign(cfg.sound, { at, beat, words: cfg.say.wordAt, turn: cfg.logo.turnAt, ask: cfg.feel.ask, crack: cfg.feel.crack, click: cfg.duel.click }); // the music follows the same plan as the picture
  const load = (s) => film.actor(s.model, s.task ?? cfg.task);
  const open = await load(cfg.open), asked = await load(cfg.ask), coder = await load(cfg.code), checked = await load(cfg.check), felt = await load(cfg.feel);
  const pair = [];
  for (const model of cfg.duel.pair) pair.push(await load({ ...cfg.duel, model }));
  let start = at.drop;
  const drop = [];
  for (const s of cfg.drop) { drop.push({ ...s, start, actor: await load(s) }); start += s.beats; }
  const modelOf = (id) => data.models.find((m) => m.id === id);
  const blur = Object.assign(document.createElement("canvas"), { width: W, height: H }).getContext("2d");

  // People who vote after the first click: when they come, which side they pick, where they point (0..1 inside that side; the gap is for the line under the big number).
  const crowd = Array.from({ length: cfg.duel.crowd }, (_, i) => {
    const far = i / cfg.duel.crowd, y = 0.24 + 0.54 * rand(i * 9.3 + 5);
    return { at: cfg.duel.click + 0.35 + 3.3 * far ** 0.75, side: rand(i * 3.7 + 1) < cfg.duel.left ? 0 : 1, x: 0.07 + 0.84 * rand(i * 5.1 + 2), y: y > 0.67 ? y + 0.12 : y, a: rand(i * 2.3 + 8) * 6.283 };
  });

  // ---------- sound: every click and shot comes from the run, the rest marks what appears on screen ----------
  const listen = (actor, frames, from, to, gain) => film.listen(actor, (t) => along(frames, t / beat - from), from * beat, to * beat - 0.004, gain);
  const cue = (b, sound, gain) => film.cue(b * beat, sound, gain);
  const typing = (b0, b1, letters, gain) => { for (let i = 0; i < letters; i += 1) cue(mix(b0, b1, i / letters), "key", gain * (0.75 + 0.5 * rand(i + b0))); };
  const blip = (b, note, gain = 1, pan = 0) => film.cue(b * beat, "blip", gain, { note, pan });
  const tune = [74, 77, 79, 81, 84, 86, 89, 91, 93]; // D minor without the two notes that could clash
  listen(open, cfg.open.frames, at.open, at.say + 0.3, 1.7);
  [0, 0.5, 1, 1.25, 1.5, 1.75].forEach((b, i) => blip(b, [62, 65, 62, 65, 69, 72][i], 0.5));
  typing(at.say + 0.35, at.say + 1.35, 20, 0.3);
  [0.4, 0.65, 0.9, 1.15].forEach((b, i) => blip(at.say + b, tune[i], 0.9, i * 0.2 - 0.3));
  const games = at.say + cfg.say.wordAt.at(-1);
  [0.9, 1, 1.125, 1.25, 1.375, 1.5].forEach((b, i) => blip(games + b, tune[i + 2], 0.6, i * 0.2 - 0.5)); // the frames around the letters
  cue(games + 2.3, "glitch", 0.5);
  cfg.say.wordAt.slice(1).forEach((b, i, all) => { cue(at.say + b, i === all.length - 1 ? "hit" : "flip", i === all.length - 1 ? 0.4 : 0.8); blip(at.say + b, 86, 1); blip(at.say + b + 0.25, 89, 0.7); });
  typing(at.ask + 0.1, at.ask + 1.5, cfg.ask.text.length, 0.3);
  [0.1, 0.35, 0.6, 0.85, 1.1, 1.35].forEach((b, i) => blip(at.ask + b, [74, 77, 79, 81, 79, 86][i], 0.9, i * 0.15 - 0.4));
  cfg.ask.looks.forEach(([b], i) => i && cue(at.ask + b, "flip", 0.7));
  cue(at.word, "hit", 0.4);
  cue(at.drop, "hit", 0.6);
  cue(at.word + 1, "flip", 0.8);
  cue(at.word + 1.5, "glitch", 0.6);
  cfg.prompt.cuts.forEach((_, i) => { cue(at.prompt + i, "pop", 0.8); [0, 0.25, 0.5].forEach((b, j) => blip(at.prompt + i + b, [86, 89, 91, 93][i] - [0, 5, 0][j] - (j ? 12 : 0), 0.8, j * 0.3 - 0.3)); });
  typing(at.prompt + 0.1, at.prompt + 1.2, cfg.prompt.text.length, 0.3);
  // one note for every phase the model planned in its code, at the moment the animation gets there
  cfg.code.phases.forEach(([, frame], i) => { for (let b = 0; b < 6; b += 0.01) if (along(cfg.code.frames, b) >= frame) { if (b) { blip(at.code + b, tune[i], 1, i * 0.1 - 0.4); cue(at.code + b, "tick", 0.5); } break; } });
  listen(coder, cfg.code.frames, at.code, at.drop, 0.9);
  drop.forEach((s) => { listen(s.actor, s.frames, s.start, s.start + s.beats, 1); cue(s.start, "whoosh", 0.5); cue(s.start + 1, "flip", 0.6); [0.25, 0.5, 1.25, 1.5].forEach((b, j) => blip(s.start + b, tune[[2, 4, 3, 6][j]], 0.7, j % 2 ? 0.4 : -0.4)); });
  listen(checked, cfg.check.frames, at.check, at.feel, 0.6);
  cue(at.check + cfg.check.wipe[0], "scan", 1);
  cue(at.check, "hit", 0.6);
  // the bars of all frames play as they grow: the deeper the skin, the higher the note
  for (let i = 0; i < 24; i += 1) blip(at.check + 0.9 + i / 16, 62 + Math.round(film.depth(checked, 1 + i * 4) / 13.3 * 24), 0.35, i / 12 - 1);
  for (let b = 2; b < at.feel - at.check; b += 1) { blip(at.check + b, 86, 0.8); blip(at.check + b + 0.25, 87, 0.5); }
  // the number breaks, the question is typed, and from here on the weapon sounds are the players' ones again
  const q = at.feel + cfg.feel.ask;
  cue(at.feel, "flip", 0.9), cue(at.feel + cfg.feel.crack, "hit", 0.6), cue(at.feel + cfg.feel.crack, "swarm", 0.5);
  typing(q + 0.05, q + 1.15, cfg.feel.text.length, 0.3);
  [0.1, 0.35, 0.6, 0.85, 1.1].forEach((b, i) => blip(q + b, [74, 77, 79, 81, 86][i], 0.9, i * 0.15 - 0.3));
  cue(q + 2, "flip", 0.7), blip(q + 2, 89, 1);
  listen(felt, cfg.feel.frames, q, at.felt, 0.9);
  cue(at.felt, "hit", 0.4), cue(at.felt + 1, "flip", 0.8), cue(at.felt + 1.5, "glitch", 0.6);
  // the duel: both reloads at real speed, one on each ear; then every vote is a click and a note
  const vote = at.duel + cfg.duel.click;
  cue(at.duel, "whoosh", 0.6);
  typing(at.duel + 0.1, at.duel + 1.1, cfg.duel.text.length, 0.25);
  pair.forEach((a, i) => film.listen(a, (t) => along(cfg.duel.frames, t / beat - at.duel), at.duel * beat, at.share * beat - 0.004, 0.75, i ? 0.7 : -0.7));
  cue(vote, "tick", 1.4), cue(vote, "hit", 0.6), cue(vote, "pop", 1);
  crowd.forEach((p, i) => { const pan = (p.side ? 0.5 : -0.9) + p.x * 0.4; film.cue((at.duel + p.at) * beat, "tick", 0.5, { pan }); if (i % 2) blip(at.duel + Math.round(p.at * 8) / 8, tune[(i * 5 + Math.floor(i / 6)) % tune.length], 0.45, pan); });
  cue(at.share, "whoosh", 0.8), cue(at.share, "hit", 0.6);
  [0, 0.125, 0.25, 0.375, 0.5, 0.75].forEach((b, i) => blip(at.share + b, tune[i + 2], 0.8, i * 0.2 - 0.5));
  cue(at.share + 2, "flip", 0.6), blip(at.share + 2, 86, 0.9), blip(at.share + 2.25, 91, 0.7);
  cfg.bento.forEach((_, i) => { cue(at.bento + i * 0.25, "pop", 0.8); blip(at.bento + i * 0.25, tune[i], 1, i % 3 * 0.4 - 0.4); });
  cue(at.logo, "swarm", 0.8);
  cue(at.logo + cfg.logo.turnAt, "hit", 0.6);
  typing(at.logo + cfg.logo.lineAt, at.logo + cfg.logo.lineAt + 1.2, cfg.logo.line.length, 0.35);
  [0, 0.125, 0.25, 0.375, 0.5, 0.8].forEach((b, i) => blip(at.logo + cfg.logo.turnAt + b, tune[i + 1], 0.8));
  [0, 0.5, 1].forEach((b, i) => blip(at.logo + cfg.logo.lineAt + b, [81, 84, 86][i], 0.9));
  const callAt = cfg.logo.lineAt + 1.7;
  typing(at.logo + callAt, at.logo + callAt + 0.8, cfg.logo.call.length, 0.35);
  [0, 0.5, 0.8].forEach((b, i) => blip(at.logo + callAt + b, [84, 86, 93][i], 0.9));

  const fill = (color) => { ctx.fillStyle = color; ctx.fillRect(0, 0, W, H); };
  // Hands with real motion blur: the average of nine moments inside one picture. inBeats: how long the shutter is open.
  // paper: a flat colour instead of the dark room; the hands turn black and white on it, like a poster.
  const poster = (draw) => { ctx.save(); ctx.filter = "grayscale(1) contrast(1.35) brightness(1.2)"; draw(); ctx.restore(); };
  function blurred(n, inBeats, draw) {
    for (let i = 0; i < n; i += 1) {
      draw((i / n - 0.5) * inBeats);
      blur.globalAlpha = 1 / (i + 1);
      blur.drawImage(ctx.canvas, 0, 0);
    }
    ctx.drawImage(blur.canvas, 0, 0);
  }
  function moving(actor, frames, b, view, options, inBeats = 0.025, paper) {
    blurred(9, inBeats, (d) => {
      const hands = () => film.hands(actor, along(frames, b + d), view(b + d), options);
      if (paper) { fill(paper); poster(hands); } else { film.backdrop(); hands(); }
    });
  }

  // Everyone who has voted by beat b; edge is the x where side A ends. gather 0..1: those on side A move over to the people's side.
  function voters(b, edge, gather = 0) {
    for (const p of crowd) {
      const go = ease((b - p.at + 0.45) / 0.45), left = p.side ? edge : 0, wide = p.side ? W - edge : edge;
      if (go <= 0) continue;
      const x = mix(left + p.x * wide, p.side ? 0 : edge + p.x * (W - edge), p.side ? 0 : ease(gather * 1.5 - p.x * 0.5)), y = p.y * H, off = (1 - go) * 900;
      marks.pointer(x + Math.cos(p.a) * off, y + Math.sin(p.a) * off, 58, b - p.at);
    }
  }

  // One word built from tiles, on black and then on orange.
  function tileWord(what, b) {
    colors(dark);
    const flipped = b >= 1; // black tiles on orange for the second beat
    fill(flipped ? c.accent : "#000");
    const { text, cells: [w, h], cell } = what, left = (W - w * cell) / 2, top = (H - h * cell) / 2;
    const list = marks.tiles(text, w, h, (s, sw, sh) => { s.font = `700 ${sh * 0.92}px Archivo`; s.textAlign = "center"; s.fillStyle = "#f1f0ec"; s.fillText(text, sw / 2, sh * 0.84); });
    const k = clamp(b / 0.45), burst = Math.max(0, b - 1.55) ** 2 * 9;
    marks.drawTiles(list, left, top, cell, { k, burst, color: flipped ? c.night : undefined, hole: flipped ? c.accent : undefined });
    if (b > 0.4 && b < 1) {
      const go = clamp((b - 0.4) / 0.4), xs = [0.13, 0.38, 0.62, 0.87].map((x) => left + x * w * cell);
      xs.forEach((x, i) => { marks.dot(x, H / 2, 13, c.accent); if (i) marks.path(marks.curve([xs[i - 1], H / 2], [x, H / 2], i % 2 ? 330 : -330), { done: go, color: c.accent, width: 5 }); });
    }
    return { bend: 0.1, glow: flipped ? 0 : 1.1, zoom: mix(1.9, 1, ease(b / 0.5)) + 0.04 * b + 0.12 * fall(b - 1, 0.15), turn: mix(-0.14, 0, ease(b / 0.55)) + 0.03 * fall(b - 1, 0.2), fringe: 3 + 10 * fall(b - 0.4, 0.2) + 10 * fall(b - 1, 0.15) };}

  // ---------- scenes: b = beats since the scene began; each one returns changes to the screen effects ----------
  const scenes = {
    open(b) {
      const view = mixView(...cfg.open.views, ease(b / 2.4)), on = 1 - ease(b / 0.9);
      film.backdrop();
      film.hands(open, along(cfg.open.frames, b), view, { xray: 1, flash: true });
      if (on > 0) post.symbols(ctx, b, { cell: 20, cover: on * 1.15, under: 1, gain: 1.7 });
      const shot = b - 2;
      return { glow: 0.9 + 2 * fall(shot, 0.3), zoom: 1 + 0.1 * fall(shot, 0.2) + 0.05 * b, fringe: 2 + 14 * fall(shot, 0.2), flash: clamp((shot - 0.12) / (cfg.open.until - 2.14)), paper: [0.945, 0.94, 0.925], turn: -0.02 + 0.01 * b };
    },

    say(b) {
      const { start: first, words, wordAt, size } = cfg.say, i = wordAt.filter((x) => b >= x).length - 1, last = i === words.length - 1;
      const s = b - wordAt[i];
      if (last) {
        colors(dark);
        fill("#000");
        const text = first + words[i]; // first only the sentence, the marks around it come once it has been read
        marks.arc(text, W / 2, H / 2 + 60, 176, { bow: mix(0, 0.00036, ease((s - 0.6) / 1.4)), k: clamp(s / 0.45), accent: [first.length, 99], boxes: ease((s - 0.9) / 0.3), names: s > 1.2, lines: ease((s - 1) / 0.9) });
        if ((s > 2.3 && s < 2.45) || s > 2.75) post.symbols(ctx, b, { cell: s > 2.75 ? 22 : 34, cover: 1, gain: 1.4 });
        return { bend: 0.08, soft: 0, glow: 0.8, zoom: 1 + 0.1 * fall(s, 0.18) + 0.02 * s, fringe: 1.2 + 9 * fall(s, 0.2) + 6 * fall(s - 2.3, 0.15) };
      }
      colors(light);
      fill(i ? c.accent : c.white);
      const left = (W - marks.wide(first + words[0], size)) / 2, y = H / 2 + size * 0.34, shown = (b - 0.35) / 1 * (first + words[0]).length;
      if (i === 0) marks.typed(first + words[0], shown, left, y, { size, color: c.night, caret: true });
      else {
        const x = marks.typed(first, 99, left, y, { size, color: c.night }), k = ease(s / 0.34); // words roll like a counter
        ctx.save();
        ctx.beginPath();
        ctx.rect(x - 20, y - size * 1.25, W, size * 1.75);
        ctx.clip();
        for (const [word, move] of [[words[i - 1], -k], [words[i], 1 - k]]) page.faded(1 - Math.abs(move), () => { marks.setFont(size); ctx.fillStyle = c.white; ctx.fillText(word, x, y + move * size * 1.3); });
        ctx.restore();
      }
      return { bend: 0.04, soft: 0, glow: 0, fringe: 0.4, lines: 0.04, corner: 0.18, zoom: 1 + 0.06 * fall(i ? s : 9, 0.15) + 0.008 * b, smear: [0, 0.05 * fall(i ? s : 9, 0.08)], flash: 1 - clamp((b - cfg.open.until + 2) / 0.3), paper: [0.945, 0.94, 0.925] };
    },

    ask(b) {
      colors(dark);
      const s = cfg.ask, long = at.word - at.ask, view = mixView(...s.views, b / long), at1 = s.looks.findLast(([x]) => b >= x), [since, look] = at1, clear = look === "xray"; // looks: the picture behind the question changes on the beat, calm while it is typed
      film.backdrop();
      film.hands(asked, along(s.frames, b), view, { xray: clear ? 1 : 0, fade: { left: 0, bottom: 0 } });
      if (!clear) post.symbols(ctx, since ? b : 0, { cell: look, cover: 1, gain: 2 });
      const shade = ctx.createLinearGradient(0, 0, 0, H); // darkest right behind the words
      for (const [place, dark1] of [[0, 0.15], [0.36, 0.68], [0.64, 0.68], [1, 0.15]]) shade.addColorStop(place, `rgba(6,7,9,${dark1})`);
      fill(shade);
      const left = (W - marks.wide(s.text, s.size)) / 2;
      marks.typed(s.text, (b - 0.05) / 1.45 * s.text.length, left, H / 2 + s.size * 0.34, { size: s.size, caret: b < 2 });
      const jolt = since ? fall(b - since, 0.18) : 0;
      return { bend: 0.07, soft: 0, glow: 0.6, zoom: 1 + 0.07 * jolt + 0.01 * b, turn: 0.012 * jolt * (clear ? 1 : -1), fringe: 0.8 + 9 * jolt };
    },

    word: (b) => tileWord(cfg.word, b),
    felt: (b) => tileWord(cfg.felt, b),

    prompt(b) {
      colors(dark);
      const { text, size, cuts, chips } = cfg.prompt, i = Math.min(cuts.length - 1, Math.floor(b)), s = b - i, cut = cuts[i], model = modelOf(cut.model);
      fill("#08090b");
      const g = ctx.createRadialGradient(620, 420, 0, 620, 420, 1200);
      g.addColorStop(0, cut.glow);
      g.addColorStop(1, "rgba(0,0,0,0)");
      fill(g);
      page.model(model, 200, 330, 120);
      ctx.fillStyle = "#17191e";
      ctx.strokeStyle = i === 1 ? "#4a78ff" : "#3a3f48";
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.roundRect(200, 420, 1900, 350, 40);
      ctx.fill();
      ctx.stroke();
      marks.typed(text, (b - 0.05) / 1.15 * text.length, 264, 568, { size, font: "Inter", weight: 500, caret: b < 1.6 });
      let x = 264;
      for (const chip of chips) {
        const w = marks.wide(chip, 40, "Inter", 500) + 60;
        ctx.strokeStyle = "#3a3f48";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.roundRect(x, 654, w, 74, 37);
        ctx.stroke();
        page.text(chip, x + 30, 705, { size: 40, color: c.soft });
        x += w + 20;
      }
      if (i && s < 0.09) post.symbols(ctx, b, { cell: 26, cover: 0.85, under: 1, gain: 1.6 });
      return { bend: 0.09, soft: 1.8, glow: 0.4, zoom: 1.02 + 0.09 * fall(s, 0.12) + 0.02 * s, turn: (i % 2 ? -1 : 1) * (0.02 - 0.012 * s), move: [0.008 * b, 0], smear: [0, (i ? 0.08 : 0) * fall(s, 0.07)], fringe: 1.4 + 8 * fall(s, 0.14) };
    },

    code(b) {
      colors(dark);
      const s = cfg.code, frame = along(s.frames, b), end = 5.6, out = clamp((b - end) / 0.25);
      moving(coder, s.frames, b, (x) => mixView(...s.views, ease(x / 6)), { fade: { left: 1300, bottom: 170 } }, 0.06);
      const p = s.phases.filter(([, f]) => frame >= f).length - 1, [from, f0] = s.phases[p], [to, f1] = s.phases[p + 1] ?? [source.length, 100];
      const line = mix(from, to, clamp((frame - f0) / (f1 - f0))), top = 500 - line * s.step;
      ctx.save();
      ctx.beginPath();
      ctx.rect(0, 0, 1180, 880);
      ctx.clip();
      source.forEach((text, i) => {
        const y = top + i * s.step;
        if (y < -40 || y > 920) return;
        const on = i >= from && i < to, note = text.trimStart().startsWith("#");
        page.faded((on ? 1 : s.rest) * clamp((y - 20) / 140) * clamp((900 - y) / 160), () => marks.label(text, 92, y, note ? (on ? c.accent : c.soft) : c.ink, s.size));
      });
      ctx.restore();
      ctx.fillStyle = c.accent;
      ctx.fillRect(60, top + from * s.step - 28, 7, (to - from) * s.step - 8);
      marks.track(coder, frame, mixView(...s.views, ease(b / 6)), { boxes: ["hand_ik.L"], trail: "hand_ik.L", back: 10, k: clamp(b / 0.5) });
      page.text(s.caption, 72, H - 84, { size: 64, weight: 600, font: "Archivo", track: -0.02 });
      page.model(coder.model, W - 72, 110, 44, "right");
      const near = ease((b - 3) / 3);
      if (b > 4.6) post.symbols(ctx, b, { cell: 22, cover: clamp((b - 4.6) / 0.9), under: 1 - out, gain: 1.3 });
      if (out >= 1) fill("#000"); // a breath of black before the drop
      return { zoom: 1 + 0.16 * near * near + 0.06 * fall(b, 0.2), turn: -0.02 * near, fringe: 1.6 + 5 * near, soft: 1 + near };
    },

    drop(b) {
      const now = b + at.drop, i = Math.max(0, drop.findLastIndex((s) => now >= s.start)), s = drop[i], q = now - s.start, half = q >= s.beats / 2 ? 1 : 0, r = q - half * (s.beats / 2);
      const [v0, v1] = s.views, view = (x) => { const base = half ? v1 : v0; return { ...base, zoom: base.zoom * (1.02 + 0.07 * (x - half * (s.beats / 2))) }; };
      const eye = v0.eye, frame = along(s.frames, q), paper = half ? [c.accent, c.white][i % 2] : null, ink = paper ? c.night : "#ffffff";
      colors(paper ? light : dark);
      moving(s.actor, s.frames, q, view, { flash: true, light: !eye && view(q).from[2] < -0.3 ? cfg.frontLight : undefined, fade: paper ? { left: 260, bottom: 120 } : eye ? { left: 0, bottom: 380 } : cfg.fade }, 0.025, paper);
      marks.track(s.actor, frame, view(q), { boxes: s.boxes, trail: s.trail, k: clamp(r / 0.4), color: paper ? c.night : c.accent });
      // The list of tasks rolls to the next name on every cut.
      const place = i - 1 + outBack(q / 0.4);
      drop.forEach((other, j) => {
        const far = j - place, near = clamp(1 - Math.abs(far));
        if (Math.abs(far) < 1.6) page.faded(mix(paper ? 0.22 : 0.16, 1, near), () => page.text(other.name, 72, H - 190 + far * 150, { size: mix(110, 156, near), weight: 600, font: "Archivo", track: -0.03, color: ink }));
      });
      drop.forEach((_, j) => page.slab(72 + j * 104, 74, 84, 30, j <= i ? (paper ? c.night : c.accent) : paper ? "rgba(10,11,14,.2)" : c.line));
      page.model(s.actor.model, W - 72, 110, 44, "right");
      if (half && r < 0.1) post.symbols(ctx, now, { cell: 30, cover: 0.5, under: 1, gain: 1.2 });
      const shot = s.actor.events.filter((e) => e.sound === "shot" && frame >= e.frame).map((e) => e.frame).at(-1);
      const kick = shot ? Math.exp(-(frame - shot) / 2.2) : 0, side = i % 2 ? -1 : 1;
      return { zoom: 1 + 0.09 * fall(r, 0.12) + 0.09 * kick, fringe: 1.6 + 7 * fall(r, 0.12) + 12 * kick, glow: paper ? 0 : 0.35 + 1.2 * kick, corner: paper ? 0.12 : 0.35, smear: [half ? 0 : side * 0.22 * (i ? fall(q, 0.08) : 0), 0], move: [0.004 * kick * Math.sin(now * 90), 0.006 * kick], turn: 0.014 * kick * side + 0.03 * side * fall(r, 0.16) };
    },

    check(b) {
      colors(dark);
      const s = cfg.check, frame = along(s.frames, b), long = at.feel - at.check, view = mixView(...s.views, ease(b / (long - 1))), xray = ease((b - s.wipe[0]) / s.wipe[1]);
      film.backdrop();
      film.hands(checked, frame, view, { xray, fade: { left: 420, bottom: 420 } });
      const depth = film.depth(checked, frame), bad = depth > 3, k = clamp((b - s.wipe[0]) / 0.5);
      if (bad) marks.track(checked, frame, view, { boxes: s.boxes, k: clamp((b - 1.6) / 0.8), color: c.bad, size: 84 });
      page.faded(k, () => {
        page.text(`${depth.toFixed(1)} mm`, 72, 226, { size: 200, weight: 600, font: "Archivo", track: -0.035, color: bad ? c.bad : c.ink });
        page.text(s.label, 82, 292, { size: 46, color: c.soft });
      });
      // The depth of all frames of this run, one bar each; the bright one is on screen now.
      const all = checked.telemetry.length, step = (W - 144) / all, deepest = Math.max(...checked.telemetry.map((_, i) => film.depth(checked, i + 1)));
      for (let i = 1; i <= all; i += 1) {
        const mm = film.depth(checked, i), go = ease((b - 0.8) * 1.1 - i / all), h = 6 + (mm / deepest) * 120 * go, here = Math.round(frame) === i;
        page.faded(clamp(b * 2 - i / all) * (here ? 1 : 0.75), () => { ctx.fillStyle = mm > 3 ? c.bad : here ? c.ink : c.dim; ctx.fillRect(72 + (i - 1) * step, H - 60 - h, step * 0.62, h); });
      }
      page.faded(clamp(b / 0.4), () => page.text(s.caption, 72, H - 226, { size: 84, weight: 600, font: "Archivo", track: -0.025 }));
      page.model(checked.model, W - 72, 110, 44, "right");
      const alarm = bad ? 0.5 + 0.5 * Math.cos((b % 1) * 6.283) : 0, out = clamp((b - long + 0.6) / 0.5), pulse = bad ? fall(b % 1, 0.15) : 0;
      if (b < 0.12 || out > 0) post.symbols(ctx, b, { cell: 24, cover: b < 0.12 ? 1 : out, under: 1, gain: 1.6 });
      return { glow: 0.6 + 0.5 * alarm, zoom: 1 + 0.08 * fall(b, 0.2) + 0.045 * pulse + 0.25 * out * out, fringe: 1.6 + 8 * fall(b, 0.2) + 7 * pulse + 8 * out };
    },

    // The number was not the verdict: it breaks apart and the player's view comes back.
    feel(b) {
      colors(dark);
      const s = cfg.feel, q = b - s.ask, view = mixView(...s.views, b / (at.felt - at.feel));
      if (q < 0) fill("#000");
      else {
        blurred(5, 0.05, (d) => { film.backdrop(); film.hands(felt, along(s.frames, b + d), view, { fade: { left: 0, bottom: 0 } }); });
        const shade = ctx.createLinearGradient(0, 0, 0, H); // darkest right behind the words
        for (const [place, dark1] of [[0, 0.05], [0.36, 0.62], [0.64, 0.62], [1, 0.05]]) shade.addColorStop(place, `rgba(6,7,9,${dark1})`);
        fill(shade);
        const left = (W - marks.wide(s.text, s.size)) / 2, y = H / 2 + s.size * 0.34, word = s.text.indexOf(s.accent);
        marks.typed(s.text, (q - 0.05) / 1.1 * s.text.length, left, y, { size: s.size, caret: q < 1.6 });
        if (q >= 2) { const x = left + marks.wide(s.text.slice(0, word), s.size); ctx.fillStyle = c.accent; ctx.fillText(s.accent, x, y); }
      }
      if (b < s.ask + 0.5) {
        const text = `${film.depth(checked, cfg.share.frame).toFixed(1)} mm`, [w, h] = s.cells;
        const list = marks.tiles(text, w, h, (m, sw, sh) => { m.font = `700 ${sh * 0.92}px Archivo`; m.textAlign = "center"; m.fillStyle = c.bad; m.fillText(text, sw / 2, sh * 0.84); });
        marks.drawTiles(list, (W - w * s.cell) / 2, (H - h * s.cell) / 2, s.cell, { k: clamp(0.7 + b / 0.5), burst: Math.max(0, b - s.crack) ** 2 * 13 });
      }
      const jolt = fall(q - 2, 0.16), crack = fall(b - s.crack, 0.15);
      return { bend: 0.07, soft: 0, glow: q < 0 ? 1.2 : 0.5, zoom: (q < 0 ? mix(1.5, 1, ease(b / 0.4)) : 1) + 0.12 * crack + 0.06 * jolt + 0.008 * b, turn: 0.03 * crack - 0.01 * jolt, fringe: 1 + 14 * crack + 8 * jolt };
    },

    // Two runs without names at real speed; one person picks, then everybody does.
    duel(b) {
      colors(dark);
      const s = cfg.duel, half = W / 2, r = b - s.click, chosen = r >= 0;
      blurred(5, 0.05, (d) => {
        film.backdrop();
        pair.forEach((a, i) => {
          const show = () => film.hands(a, along(s.frames, b + d), { ...s.views[i], zoom: s.views[i].zoom * (1 + 0.05 * clamp(r / 4) * i) }, { box: [i * half, 0, half, H], fade: { left: 0, bottom: 0 } });
          if (i && chosen) { ctx.fillStyle = c.accent; ctx.fillRect(half, 0, half, H); poster(show); } else page.faded(chosen ? 0.4 : 1, show);
        });
      });
      ctx.fillStyle = chosen ? c.accent : c.line;
      ctx.fillRect(half - 2, 0, 4, H);
      const top = ctx.createLinearGradient(0, 0, 0, 300);
      top.addColorStop(0, "rgba(6,7,9,.8)");
      top.addColorStop(1, "rgba(6,7,9,0)");
      if (!chosen) { ctx.fillStyle = top; ctx.fillRect(0, 0, W, 300); }
      // The first voter looks at A, then at B, and clicks.
      const hover = b < 1.4 ? -1 : b < 2.7 ? 0 : 1, look = [[half - 60, H + 120], [half * 0.5, H * 0.62], [half * 1.42, H * 0.6]];
      if (hover >= 0 && !chosen) { ctx.strokeStyle = c.accent; ctx.lineWidth = 10; ctx.strokeRect(hover * half + 34, 34, half - 68, H - 68); }
      ["A", "B"].forEach((name, i) => page.faded(chosen && !i ? 0.45 : 1, () => page.text(name, i * half + 70, H - 80, { size: 210 * (1 + (i ? 0.35 * fall(r, 0.2) : 0)), weight: 600, font: "Archivo", color: i && chosen ? c.night : c.ink })));
      voters(b, half);
      const k1 = ease((b - 0.7) / 0.7), k2 = ease((b - 2.2) / 0.7), spot = [0, 1].map((j) => mix(mix(look[0][j], look[1][j], k1), look[2][j], k2));
      marks.pointer(...spot, 110, r);
      marks.typed(s.text, (b - 0.05) / 1.05 * s.text.length, (W - marks.wide(s.text, s.size)) / 2, 166, { size: s.size, caret: b < 1.4 });
      const more = clamp(r / 4), beatNow = chosen ? fall(b % 1, 0.12) : 0;
      return { bend: 0.06, soft: 0.6, glow: chosen ? 0.1 : 0.4, corner: 0.25, zoom: 1 + 0.08 * fall(b, 0.15) + 0.11 * fall(r, 0.16) + 0.02 * beatNow * (1 + more), turn: 0.022 * fall(r, 0.2), smear: [0.2 * fall(b, 0.08), 0], fringe: 1.2 + 6 * fall(b, 0.12) + 14 * fall(r, 0.18) + 3 * beatNow };
    },

    // The line between the two moves to where it stands in the final ranking.
    share(b) {
      colors(dark);
      const s = cfg.share, k = outBack(b / 0.7), people = mix(50, s.people, ease(b / 0.8)), edge = W * (1 - mix(50, s.people, k) / 100), num = (v) => `${Math.round(v)}%`;
      const wide = Math.round(W * (1 - s.people / 100)) + 60;
      film.backdrop();
      page.faded(0.55, () => film.hands(checked, s.frame, { ...cfg.check.views[1], shift: [0, -0.02], zoom: 1.15 }, { box: [0, 0, wide, H], xray: 1, fade: { left: 0, bottom: 300 } }));
      const all = checked.telemetry.length, step = (edge - 110) / all, deepest = Math.max(...checked.telemetry.map((_, i) => film.depth(checked, i + 1)));
      for (let i = 1; i <= all; i += 1) { const mm = film.depth(checked, i), h = 6 + mm / deepest * 90; ctx.fillStyle = mm > 3 ? c.bad : c.dim; ctx.fillRect(72 + (i - 1) * step, H - 60 - h, step * 0.62, h); }
      page.text(s.names[0], 72, 190, { size: 84, weight: 600, font: "Archivo", track: -0.025 });
      page.text(num(100 - people), 64, 420, { size: 230, weight: 600, font: "Archivo", track: -0.04 });
      ctx.fillStyle = c.accent;
      ctx.fillRect(edge, 0, W - edge, H);
      voters(9 + b, edge, b / 0.9);
      const x = edge + 76, grow = 1 + 0.12 * fall(b - 2, 0.15);
      page.text(s.names[1], x, 226, { size: 150, weight: 600, font: "Archivo", track: -0.03, color: c.night });
      page.text(num(people), x - 16, 690, { size: 500 * grow, weight: 600, font: "Archivo", track: -0.045, color: c.night });
      page.faded(ease((b - 0.8) / 0.4), () => page.text(s.line, x + 4, 850, { size: 84, weight: 600, font: "Archivo", track: -0.025, color: c.night }));
      const out = clamp((b - 3.6) / 0.4);
      if (out > 0) post.symbols(ctx, b, { cell: 30, cover: out, under: 1, gain: 1.3 });
      return { bend: 0.06, soft: 0, glow: 0.1, corner: 0.2, zoom: 1 + 0.09 * fall(b, 0.18) + 0.05 * fall(b - 2, 0.15) + 0.2 * out * out, turn: -0.02 * fall(b, 0.2), smear: [0.14 * fall(b, 0.1), 0], fringe: 1.2 + 10 * fall(b, 0.18) + 8 * fall(b - 2, 0.15) };
    },

    // Every task once more, all at the same time, each in its own field.
    bento(b) {
      colors(dark);
      fill("#000");
      const w = W / 3, h = H / 2, gap = 8;
      cfg.bento.forEach((cell, i) => {
        const k = outBack((b - i * 0.25) / 0.3);
        if (b < i * 0.25) return;
        const x = (i % 3) * w, y = Math.floor(i / 3) * h, paper = { orange: c.accent, white: c.white, dark: "#14171d" }[cell.paper];
        ctx.save();
        ctx.translate(x + w / 2, y + h / 2);
        ctx.scale(k, k);
        ctx.translate(-x - w / 2, -y - h / 2);
        ctx.beginPath();
        ctx.rect(x + gap / 2, y + gap / 2, w - gap, h - gap);
        ctx.clip();
        fill(paper);
        if (cell.task === undefined) {
          const scale = 300 / 274;
          ctx.translate(x + w / 2 - 200 * scale, y + h / 2 - 203 * scale);
          ctx.scale(scale, scale);
          page.slabs.forEach(({ path, color }, j) => { ctx.fillStyle = j ? c.white : color; ctx.fill(path); });
        } else {
          const s = drop[cell.task], show = () => film.hands(s.actor, mix(s.frames[0][1], s.frames.at(-1)[1], clamp(b / 3)), { ...s.views[cell.view], shift: [0, 0], zoom: s.views[cell.view].zoom * 0.95 }, { box: [x, y, w, h], fade: { left: 0, bottom: 0 }, flash: true });
          cell.paper === "dark" ? show() : poster(show);
        }
        ctx.restore();
      });
      const s = b % 0.25, out = clamp((b - 2.6) / 0.4);
      if (out > 0) post.symbols(ctx, b, { cell: 30, cover: out, under: 1, gain: 1.4 });
      return { bend: 0.07, glow: 0.2, zoom: 1 + 0.025 * fall(b < 1.5 ? s : 9, 0.08) + 0.3 * out * out, turn: -0.02 + 0.015 * b, fringe: 1.5 + 5 * fall(s, 0.07) + 8 * out };
    },

    logo(b) {
      const { name, line, call, footer, turnAt, lineAt } = cfg.logo, s = b - turnAt;
      const mark = (small, sw, sh) => { small.scale(sh / 294, sh / 294); small.translate((sw * 294 / sh - 320) / 2 - 40, 10 - 66); for (const { path, color } of page.slabs) { small.fillStyle = color; small.fill(path); } };
      if (s < 0) {
        colors(dark);
        fill("#000");
        const glow = ctx.createRadialGradient(W / 2, H + 700, 700, W / 2, H + 700, 1150); // an orange horizon
        glow.addColorStop(0, c.accent);
        glow.addColorStop(1, "rgba(240,104,42,0)");
        page.faded(0.75 * ease(b / 1.5), () => fill(glow));
        const cell = 26, w = 40, h = 35;
        marks.drawTiles(marks.tiles("logo", w, h, mark), (W - w * cell) / 2, (H - h * cell) / 2, cell, { k: clamp(0.2 + b / 2.3), burst: Math.max(0, b - turnAt + 0.35) ** 2 * 26 });
        return { bend: 0.1, glow: 1, zoom: mix(1.6, 1, ease(b / 2.1)) + 0.02 * b, turn: mix(0.6, 0, ease(b / 2.1)), fringe: 3 + 8 * fall(b - 1.8, 0.3) };
      }
      colors(light);
      fill(c.white);
      const height = 196, scale = height / 274, wide = height * (320 / 274), size = 150, nameWide = marks.wide(name, size), left = (W - wide - 56 - nameWide) / 2, up = ease((b - lineAt + 0.3) / 0.6) * 170, mid = H / 2 - up;
      page.slabs.forEach(({ path, color }, i) => {
        const k = outBack((s - i * 0.09) / 0.5);
        page.faded(clamp((s - i * 0.09) / 0.15), () => { ctx.translate(left - (1 - k) * 420 - 40 * scale, mid - height / 2 - 66 * scale); ctx.scale(scale, scale); ctx.fillStyle = i ? c.night : color; ctx.fill(path); });
      });
      const x = left + wide + 56, y = mid + size * 0.35, grow = outBack((s - 0.15) / 0.5);
      page.faded(clamp((s - 0.15) / 0.2), () => { marks.setFont(size); ctx.fillStyle = c.night; ctx.fillText(name, x + (1 - grow) * 200, y); });
      if (s > 0.8) { // a selection box is drawn around the name
        const k = ease((s - 0.8) / 0.6), bw = nameWide + 40, bh = size * 1.12;
        ctx.strokeStyle = c.accent;
        ctx.lineWidth = 3;
        ctx.strokeRect(x - 20, y - size * 0.86, bw * k, bh);
        marks.dot(x - 20 + bw * k, y - size * 0.86 + bh, 9, c.accent);
        page.faded(k, () => marks.label(`x: ${Math.round(x)} y: ${Math.round(y)}`, x - 20, y - size * 0.86 - 14, c.night, 24));
      }
      const lineLeft = (W - marks.wide(line, 104)) / 2;
      if (b > lineAt) marks.typed(line, (b - lineAt) / 1.2 * line.length, lineLeft, H / 2 + 120, { size: 104, color: c.night, caret: b < lineAt + 1.6 });
      if (b > callAt) marks.typed(call, (b - callAt) / 0.8 * call.length, (W - marks.wide(call, 150)) / 2, H / 2 + 290, { size: 150, color: c.accent, caret: b < callAt + 1.4 });
      page.faded(ease((b - callAt - 1) / 0.6), () => page.text(footer, W / 2, H - 90, { size: 50, weight: 600, color: c.soft, align: "center" }));
      return { bend: 0.05, glow: 0, lines: 0.04, corner: 0.16, grain: 0.02, zoom: 1 + 0.12 * fall(s, 0.2) + 0.004 * s, turn: 0.02 * fall(s, 0.25), fringe: 1 + 12 * fall(s, 0.2) };
    },
  };

  const names = ["open", "say", "ask", "word", "prompt", "code", "drop", "check", "feel", "felt", "duel", "share", "bento", "logo"];
  function draw(t) {
    const b = t / beat + 1e-6, name = b < cfg.open.until ? "open" : names.findLast((n) => b >= at[n]); // the first shot rings on for a moment
    colors(dark);
    const change = scenes[name](b - at[name]);
    post.screen(ctx, t, { ...cfg.screen, ...change });
  }
  return { duration: at.stop * beat, draw, cues: film.cues, film };
}
