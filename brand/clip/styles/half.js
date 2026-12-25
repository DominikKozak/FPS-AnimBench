import { Film, mixView, ease, clamp, mix } from "../film.js";
import { Marks, outBack, rand } from "../marks.js";
import { Post } from "../post.js";

const along = (keys, t) => {
  const i = keys.findIndex(([at]) => at > t);
  if (i < 1) return i ? keys.at(-1)[1] : keys[0][1];
  const [t0, v0] = keys[i - 1], [t1, v1] = keys[i];
  return mix(v0, v1, (t - t0) / (t1 - t0));
};
const fall = (t, length) => (t < 0 ? 0 : Math.exp(-t / length)); // a jolt that dies out

export async function create({ cfg, data, page }) {
  const film = new Film(cfg, data, page), marks = new Marks(film), post = new Post(page.w, page.h);
  const { ctx, c } = film, { w: W, h: H } = page, { at } = cfg, half = W / 2;
  const pair = [], models = cfg.pair.map((id) => data.models.find((m) => m.id === id));
  for (const id of cfg.pair) pair.push(await film.actor(id, cfg.task));
  cfg.sound.at = at;
  const middle = (text, size) => (W - marks.wide(text, size)) / 2;

  // Each side is heard on its own ear.
  pair.forEach((actor, i) => {
    const pan = i ? 0.7 : -0.7;
    film.listen(actor, (t) => along(cfg.play.frames, t), 0, at.close - 0.01, 0.8, pan);
    film.listen(actor, (t) => along(cfg.close.frames[i], t - at.close), at.close, at.guess - 0.01, 0.8, pan);
  });
  const typing = (t0, t1, letters, gain) => { for (let i = 0; i < letters; i += 1) film.cue(mix(t0, t1, i / letters), "key", gain * (0.75 + 0.5 * rand(i + t0))); };
  const blip = (t, n, gain = 1, pan = 0) => film.cue(t, "blip", gain, { note: n, pan });
  typing(0.1, 1.3, 40, 0.3);
  film.cue(at.close, "flip", 0.9), typing(at.close + 0.1, at.close + 0.6, 12, 0.3);
  film.cue(at.guess, "hit", 0.6);
  for (let i = 0; i < cfg.guess.count; i += 1) film.cue(at.guess + i * 0.5, "tick", 1), blip(at.guess + i * 0.5, 74 + i * 3, 0.9);
  if (at.price !== undefined) { // the blind duel (blind.json) leaves the price and the grader out
    film.cue(at.price, "hit", 0.8), film.cue(at.price, "pop", 1);
    [0, 0.125, 0.25, 0.375, 0.5].forEach((d, i) => blip(at.price + d, [74, 77, 81, 86, 89][i], 0.8, i * 0.2 - 0.4));
    film.cue(at.grader, "whoosh", 0.7), film.cue(at.grader, "flip", 0.8), typing(at.grader + 0.1, at.grader + 0.9, cfg.grader.text.length, 0.3);
  }
  film.cue(at.end, "hit", 0.5), typing(at.end + 0.1, at.end + 0.8, cfg.end.text.length, 0.3), film.cue(at.end + 1.2, "pop", 1);

  // Papers as in the trailer: orange or off-white, black and white hands on them.
  const dark = { ...c }, light = { ...c, ink: c.night, soft: "#5d626b" }, flat = { bend: 0.04, soft: 0, glow: 0, lines: 0.04, corner: 0.12 };
  const colors = (set) => Object.assign(page.colors, set);
  const fill = (color) => { ctx.fillStyle = color; ctx.fillRect(0, 0, W, H); };
  function paper(i, color) {
    ctx.fillStyle = color;
    ctx.fillRect(i * half, 0, half, H);
    ctx.save();
    ctx.filter = "grayscale(1) contrast(1.35) brightness(1.2)";
    film.hands(pair[i], lastClose(i), cfg.side[1], { box: [i * half, 0, half, H], fade: cfg.fade });
    ctx.restore();
  }
  const posters = (papers) => papers.forEach((color, i) => paper(i, color));
  // Pointers fly in one after another; gap: a band (0..1 of the height) kept free for the words.
  const crowd = Array.from({ length: cfg.crowd }, (_, i) => ({ at: 0.05 + 1.5 * i / cfg.crowd, x: 0.03 + 0.93 * rand(i * 5.1 + 2), y: rand(i * 9.3 + 5), a: rand(i * 2.3 + 8) * 6.283 }));
  function voters(t, [g0, g1] = [0.34, 0.66]) {
    for (const p of crowd) {
      const go = ease((t - p.at + 0.3) / 0.3), off = (1 - go) * 900, y0 = 0.05 + p.y * (0.87 - g1 + g0), y = y0 > g0 - 0.05 ? y0 + g1 - g0 : y0;
      if (y > 0.78 && p.x > 0.2 && p.x < 0.8) continue; // the address is there
      if (go > 0) marks.pointer(p.x * W + Math.cos(p.a) * off, y * H + Math.sin(p.a) * off, 58, t - p.at);
    }
  }
  crowd.forEach((p) => film.cue(at.guess + p.at, "tick", 0.4, { pan: p.x * 1.6 - 0.8 }));

  // Both sides; marked: the side that is lit, others stay darker.
  function both(frames, view, { marked, dim = 1, blur = 0.0 } = {}) {
    film.backdrop();
    pair.forEach((actor, i) => page.faded(marked === undefined || marked === i ? dim : dim * 0.45, () => film.hands(actor, frames(i) + blur, view(i), { box: [i * half, 0, half, H], fade: cfg.fade })));
    ctx.fillStyle = c.line;
    ctx.fillRect(half - 2, 0, 4, H);
  }
  function shade(top, bottom) {
    for (const [y0, y1, k] of [[0, top, 0.85], [H, H - bottom, 0.8]]) {
      const g = ctx.createLinearGradient(0, y0, 0, y1);
      g.addColorStop(0, `rgba(6,7,9,${k})`);
      g.addColorStop(1, "rgba(6,7,9,0)");
      ctx.fillStyle = g;
      ctx.fillRect(0, Math.min(y0, y1), W, Math.abs(y1 - y0));
    }
  }
  const letters = (size = 190) => ["A", "B"].forEach((name, i) => page.text(name, i * half + 64, H - 72, { size, weight: 600, font: "Archivo" }));

  const lastClose = (i) => cfg.close.frames[i].at(-1)[1];
  const scenes = {
    play(t) {
      const s = cfg.play;
      both(() => along(s.frames, t), (i) => cfg.eye[i]);
      shade(330, 260);
      letters();
      let shown = t < 0.02 ? 99 : (t - 0.05) / 1.2 * 40; // the very first picture has the whole line, it is the preview on X
      for (const [i, line] of s.text.entries()) {
        marks.typed(line, shown, middle(line, s.size), 150 + i * s.size * 1.08, { size: s.size, color: i ? c.accent : c.ink });
        shown -= line.length;
      }
      return { zoom: 1 + 0.05 * fall(t, 0.15) };
    },
    close(t) {
      const s = cfg.close, long = at.guess - at.close, view = mixView(...cfg.side, ease(t / long));
      both((i) => along(s.frames[i], t), () => view);
      shade(240, 260);
      letters();
      marks.typed(s.text, (t - 0.05) / 0.5 * s.text.length, middle(s.text, s.size), 130, { size: s.size, caret: t < 0.9 });
      return { zoom: 1 + 0.08 * fall(t, 0.12), fringe: 1.4 + 8 * fall(t, 0.1) };
    },
    // The room is gone: two papers that swap on every beat, and the voters come in from all sides.
    guess(t) {
      const s = cfg.guess, step = Math.floor(t / 0.5), since = t - step * 0.5;
      colors(light);
      posters([0, 1].map((i) => ((i + step) % 2 ? c.white : c.accent)));
      const size = s.size * (1 + 0.12 * fall(since, 0.09)), wide = marks.wide(s.text, size);
      voters(t);
      ctx.fillStyle = c.night;
      ctx.fillRect((W - wide) / 2 - 70, H / 2 - size * 0.62, wide + 140, size * 1.24);
      marks.setFont(size);
      ctx.fillStyle = "#ffffff";
      ctx.fillText(s.text, (W - wide) / 2, H / 2 + size * 0.34);
      return { ...flat, zoom: 1 + 0.05 * fall(since, 0.1) + 0.02 * t, turn: (step % 2 ? -1 : 1) * 0.012 * fall(since, 0.12), fringe: 0.6 + 6 * fall(since, 0.08) };
    },
    price(t) {
      const s = cfg.price, k = outBack(t / 0.45), x0 = s.cheap * half;
      both(lastClose, () => cfg.side[1], { marked: s.cheap });
      shade(200, 760);
      page.faded(clamp(t / 0.08), () => paper(s.cheap, c.accent));
      const g = ctx.createLinearGradient(0, H - 640, 0, H - 330); // the words need calm paper under them
      g.addColorStop(0, "rgba(240,104,42,0)");
      g.addColorStop(1, c.accent);
      ctx.fillStyle = g;
      ctx.fillRect(x0, H - 640, half, 640);
      models.forEach((m, i) => {
        const cheap = i === s.cheap, x = i * half + 64, show = clamp((t - (cheap ? 0 : 0.35)) / 0.2);
        page.colors.ink = cheap ? c.night : "#ffffff";
        page.faded(show, () => {
          if (cheap) ctx.filter = "brightness(0)"; // an orange logo would vanish on orange
          page.model(m, x, H - 350, 74);
          ctx.filter = "none";
          page.text(s.prices[cheap ? 0 : 1], x, H - 160 + (1 - (cheap ? k : 1)) * 60, { size: cheap ? 210 : 150, weight: 600, font: "Archivo", track: -0.035, color: cheap ? c.night : "#ffffff" });
          page.text(s.line, x, H - 80, { size: 42, weight: 500, color: cheap ? c.night : c.soft });
        });
      });
      return { zoom: 1 + 0.1 * fall(t, 0.16), turn: 0.015 * fall(t, 0.2), glow: 0.1, fringe: 1.2 + 12 * fall(t, 0.15) };
    },
    grader(t) {
      const s = cfg.grader;
      colors(light);
      fill(c.white);
      marks.typed(s.text, (t - 0.05) / 0.85 * s.text.length, 150, 290, { size: s.size, color: c.night, caret: t < 1.2 });
      models.forEach((m, i) => {
        const y = 440 + i * 250, grow = ease((t - 0.35 - i * 0.12) / 0.8), left = 160, wide = 1270;
        page.model(m, left, y + 4, 64);
        page.slab(left, y + 44, wide, 92, "#dcdad3");
        page.slab(left, y + 44, Math.max(92, wide * (m.score / 10) * grow), 92, c.accent);
        page.text((m.score * grow).toFixed(1), W - 150, y + 138, { size: 190, weight: 600, font: "Archivo", track: -0.04, align: "right", color: c.night });
      });
      page.faded(ease((t - 0.9) / 0.4), () => page.text(s.line, 160, H - 110, { size: 44, color: c.soft }));
      return { ...flat, zoom: 1 + 0.06 * fall(t, 0.15), smear: [0.16 * fall(t, 0.07), 0] };
    },
    end(t) {
      const s = cfg.end, pop = outBack((t - 1.2) / 0.4);
      colors(light);
      fill(c.accent);
      voters(t * 1.3, [0.34, 0.86]);
      marks.typed(s.text, (t - 0.05) / 0.75 * s.text.length, middle(s.text, s.size), H / 2 - 20, { size: s.size, color: c.night, caret: t < 1.1 });
      page.faded(clamp((t - 1.2) / 0.12), () => {
        const size = 130 * (0.7 + 0.3 * pop), wide = marks.wide(s.call, size) + 140, tall = 210 * (0.7 + 0.3 * pop);
        page.slab((W - wide) / 2, 740 - tall / 2, wide, tall, c.night);
        page.text(s.call, W / 2 - 8, 740 + size * 0.34, { size, weight: 600, font: "Archivo", color: "#ffffff", align: "center" });
      });
      page.faded(ease((t - 1.5) / 0.4), () => page.text(cfg.url, W / 2, H - 80, { size: 50, weight: 600, align: "center", color: c.night }));
      marks.pointer(...[0, 1].map((j) => mix([W + 100, H + 100][j], [W / 2 + 330, 770][j], ease((t - 0.5) / 0.7))), 110, t - 1.2);
      return { ...flat, zoom: 1 + 0.05 * fall(t, 0.15) + 0.04 * fall(t - 1.2, 0.12) };
    },
  };
  const names = ["play", "close", "guess", "price", "grader", "end"].filter((n) => at[n] !== undefined);
  function draw(t) {
    colors(dark);
    const name = names.findLast((n) => t + 1e-6 >= at[n]);
    post.screen(ctx, t, { ...cfg.screen, ...scenes[name](t - at[name]) });
  }
  return { duration: at.stop, draw, cues: film.cues, film };
}
