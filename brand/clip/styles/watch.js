import { Film, clamp } from "../film.js";

export async function create({ cfg, data, page }) {
  const film = new Film(cfg, data, page);
  const { ctx, c } = film, { w: W, h: H } = page, half = W / 2;
  const model = data.manifest.models.find((m) => m.id === cfg.show);
  const parts = [];
  let duration = 0;
  for (const task of cfg.tasks.filter((id) => model.runs[id])) {
    const actor = await film.actor(cfg.show, task), tier = data.manifest.tiers.find((t) => t.id === task), count = actor.telemetry.length;
    for (const [pass, speed] of [1, cfg.slow].entries()) {
      const start = duration, frameAt = (t) => clamp((t - start) * tier.fps * speed / (count - 1)) * (count - 1) + 1;
      duration += (count - 1) / (tier.fps * speed) + cfg.rest;
      film.listen(actor, frameAt, start, duration, pass ? 0.5 : 1);
      parts.push({ actor, title: tier.title, pass, frameAt, end: duration });
    }
  }

  function draw(t) {
    const { actor, title, pass, frameAt } = parts.find((p) => t < p.end) ?? parts.at(-1), frame = frameAt(t);
    film.backdrop();
    cfg.views.forEach((view, i) => {
      film.hands(actor, frame, view, { box: [i * half, 130, half, H - 130] });
      page.text(cfg.labels[i], i * half + 72, 176, { size: 32, color: c.soft });
    });
    ctx.fillStyle = c.line;
    ctx.fillRect(half - 1, 170, 2, H - 230);
    const w = page.text(`${model.name}: ${title}`, 72, 104, { size: 44, weight: 600, font: "Archivo" });
    page.text(cfg.speeds[pass], 72 + w + 28, 104, { size: 36, color: c.accent });
    page.text(`${actor.score.toFixed(1)} / 10`, W - 72, 104, { size: 44, weight: 600, align: "right" });
  }
  return { duration, draw, cues: film.cues };
}
