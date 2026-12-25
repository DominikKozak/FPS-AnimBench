import { Film, mixView, ease, clamp, mix } from "../film.js";

// Time and frame pairs, straight lines between them.
const along = (keys, t) => {
  const i = keys.findIndex(([at]) => at > t);
  if (i < 1) return i ? keys.at(-1)[1] : keys[0][1];
  const [t0, f0] = keys[i - 1], [t1, f1] = keys[i];
  return mix(f0, f1, (t - t0) / (t1 - t0));
};

export async function create({ cfg, data, page }) {
  const film = new Film(cfg, data, page);
  const { ctx, c } = film, { w: W, h: H } = page, { at } = cfg;
  const reload = cfg.task;
  const open = await film.actor(cfg.open.model, reload);
  const coder = await film.actor(cfg.code.model, reload);
  const tasks = [];
  for (const task of cfg.tasks) tasks.push({ ...task, actor: await film.actor(task.model, task.task) });
  const x = cfg.xrayPart, checked = await film.actor(x.model, reload);
  const ending = cfg.end[cfg.end.use], scene = ending.scene; // scene: hands next to the last words, may be left out
  const last = scene && (await film.actor(scene.model, scene.task));
  const beat = (at.xray - at.tasks) / tasks.length;

  film.listen(open, (t) => along(cfg.open.frames, t), 0, at.logo - 0.02, 1);
  film.listen(coder, (t) => along(cfg.code.frames, t - at.code), at.code, at.tasks, 0.7);
  tasks.forEach((s, i) => {
    const t0 = at.tasks + i * beat;
    s.frame = (t) => mix(...s.frames, clamp((t - t0) / beat));
    film.listen(s.actor, s.frame, t0, t0 + beat - 0.01, 0.9);
  });
  film.listen(checked, (t) => along(x.frames, t - at.xray), at.xray, at.end, 0.7);
  page.slabs.forEach((_, i) => film.cue(at.logo + i * 0.125, i ? "tick" : "hit", i ? 0.7 : 1));
  film.cue(at.xray + x.wipe[0], "scan");
  film.cue(at.end, "hit", 0.8);

  // The logo arrives frame by frame: every slab slides in from the left.
  function logo(left, top, height, t) {
    const scale = height / 274;
    page.slabs.forEach(({ path, color }, i) => {
      const k = ease((t - i * 0.125) / 0.32);
      page.faded(k, () => {
        ctx.translate(left - (1 - k) * 260 - 40 * scale, top - 66 * scale); // the drawing starts at 40, 66
        ctx.scale(scale, scale);
        ctx.fillStyle = color;
        ctx.fill(path);
      });
    });
  }

  function caption(text, t, y = H - 84) {
    page.faded(clamp(t / 0.25), () => page.text(text, 72, y, { size: 60, weight: 600, font: "Archivo", track: -0.02 }));
  }

  function code(t) {
    const { lines, active, size, step, top, typing, rest } = cfg.code; // rest: opacity of the lines that are not running
    const frame = along(cfg.code.frames, t);
    const [, from, to] = active.filter(([f]) => frame >= f).at(-1);
    let left = Math.floor(t * typing); // letters typed so far
    lines.forEach((line, i) => {
      const shown = line.slice(0, Math.max(0, left));
      left -= line.length;
      const on = i >= from && i <= to;
      ctx.font = `500 ${size}px "JetBrains Mono"`;
      ctx.letterSpacing = "0px";
      ctx.textAlign = "left";
      const cut = line.trimStart().startsWith("#") ? 0 : shown.indexOf("  #");
      const parts = cut === 0 ? [["", c.ink], [shown, c.soft]] : cut > 0 ? [[shown.slice(0, cut), c.ink], [shown.slice(cut), c.soft]] : [[shown, c.ink]];
      let px = 72;
      page.faded(on ? 1 : rest, () => {
        for (const [part, color] of parts) {
          ctx.fillStyle = color;
          ctx.fillText(part, px, top + i * step);
          px += ctx.measureText(part).width;
        }
      });
    });
    ctx.fillStyle = c.accent;
    ctx.fillRect(44, top + from * step - 26, 6, (to - from + 1) * step - 10);
  }

  function draw(t) {
    film.backdrop();
    if (t < at.logo) {
      const cutAt = cfg.open.frames.at(-1)[0];
      if (t < cutAt) film.hands(open, along(cfg.open.frames, t), mixView(...cfg.open.views, t / cutAt), { xray: 1 });
      else { ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H); }
    } else if (t < at.code) {
      const s = t - at.logo, height = 250, wide = height * (320 / 274);
      const size = 150;
      ctx.font = `600 ${size}px Archivo`;
      ctx.letterSpacing = `${-0.02 * size}px`;
      const nameWide = ctx.measureText(cfg.logo.name).width, left = (W - wide - 56 - nameWide) / 2;
      logo(left, H / 2 - height / 2, height, s);
      page.faded(ease((s - 0.45) / 0.35), () => page.text(cfg.logo.name, left + wide + 56, H / 2 + 84, { size, weight: 600, font: "Archivo", track: -0.02 }));
      page.faded(ease((s - 0.1) / 0.35), () => page.text(cfg.logo.small, left + wide + 62, H / 2 - 62, { size: 56, color: c.soft }));
    } else if (t < at.tasks) {
      const s = t - at.code;
      film.hands(coder, along(cfg.code.frames, s), cfg.code.view, { fade: cfg.code.fade });
      code(s);
      caption(cfg.code.caption, s);
      page.model(coder.model, W - 72, 110, 40, "right");
    } else if (t < at.xray) {
      const i = Math.min(tasks.length - 1, Math.floor((t - at.tasks) / beat)), s = tasks[i], k = (t - at.tasks) / beat - i;
      film.hands(s.actor, s.frame(t), { ...s.view, zoom: s.view.zoom * (1 + 0.05 * k) }, { flash: true, fade: s.view.eye ? { left: 0, bottom: 0 } : undefined });
      page.text(s.name, 72, H - 84, { size: 96, weight: 600, font: "Archivo", track: -0.02 });
      page.model(s.actor.model, W - 72, 110, 40, "right");
      tasks.forEach((_, j) => page.slab(72 + j * 84, 78, 66, 24, j <= i ? c.accent : c.line));
    } else if (t < at.end) {
      const s = t - at.xray, frame = along(x.frames, s), xray = ease((s - x.wipe[0]) / x.wipe[1]);
      film.hands(checked, frame, mixView(...x.views, clamp(s / (at.end - at.xray))), { xray });
      caption(x.caption, s);
      page.model(checked.model, W - 72, 110, 40, "right");
      const depth = film.depth(checked, frame);
      page.faded(clamp((s - x.wipe[0]) / 0.3), () => {
        page.text(`${depth.toFixed(1)} mm`, 72, 190, { size: 130, weight: 600, font: "Archivo", track: -0.03, color: depth > 1.5 ? c.bad : c.ink });
        page.text(x.label, 78, 250, { size: 40, color: c.soft });
        film.legend(W - 72, H - 84, 32);
      });
    } else {
      const s = t - at.end;
      if (scene) film.hands(last, along(scene.frames, s), mixView(...scene.views, s / (at.stop - at.end)), { xray: scene.xray ? 1 : 0, fade: scene.fade, light: scene.light });
      page.faded(ease(s / 0.4), () => {
        logo(72, 96, 130, 9);
        page.text(cfg.logo.name, 72 + 184, 190, { size: 84, weight: 600, font: "Archivo", track: -0.02 });
      });
      ending.lines.forEach((line, i) => page.faded(ease((s - 0.3 - i * 0.35) / 0.4), () => page.text(line, 72, 560 + i * 118, { size: 100, weight: 600, font: "Archivo", track: -0.025 })));
      page.faded(ease((s - 1.1) / 0.4), () => page.text(ending.footer, 72, H - 84, { size: 46, weight: 600, color: c.accent }));
    }
  }
  return { duration: at.stop, draw, cues: film.cues, film };
}
