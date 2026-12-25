import { Film, mixView, ease, clamp, mix } from "../film.js";

export async function create({ cfg, data, page }) {
  const film = new Film(cfg, data, page);
  const { ctx, c } = film, { w: W, h: H } = page, half = W / 2;
  const { pace, wipe, views } = cfg;
  const actors = [];
  for (const id of cfg.pair) actors.push(await film.actor(id, cfg.task));
  const last = pace.at(-1)[0], duration = last + cfg.hold;
  const frameAt = (t) => {
    const i = pace.findIndex(([s]) => s > t);
    if (i < 1) return i ? pace.at(-1)[1] : pace[0][1];
    const [t0, f0] = pace[i - 1], [t1, f1] = pace[i];
    return mix(f0, f1, (t - t0) / (t1 - t0));
  };

  // Each model is heard on its own side, so two slides closing a moment apart do not sound like a mistake.
  actors.forEach((actor, i) => film.listen(actor, frameAt, 0, duration, 0.75, i ? cfg.pan : -cfg.pan));
  film.cue(wipe[0], "scan");
  film.cue(cfg.endAt, "hit", 0.5);

  function line(alpha, value, label, x, hot) {
    page.faded(alpha, () => {
      const w = page.text(value, x, H - 56, { size: 44, weight: 600, color: hot ? c.bad : c.ink });
      page.text(label, x + w + 16, H - 56, { size: 36, color: c.soft });
    });
  }

  function draw(t) {
    film.backdrop();
    const frame = frameAt(t), view = mixView(...views, clamp(t / last));
    const xray = ease((t - wipe[0]) / wipe[1]), leaving = clamp((t - cfg.endAt) / 0.2), ended = ease((t - cfg.endAt - 0.2) / 0.4);
    actors.forEach((actor, i) => {
      const x = i * half, depth = film.depth(actor, frame), clipped = film.clipped(actor, cfg.clipMm);
      film.hands(actor, frame, view, { xray, box: [x, 0, half, H - 150], fade: cfg.fade });
      page.model(actor.model, x + 72, H - 118, 52);
      line(clamp((t - wipe[0]) / 0.4) * (1 - leaving), `${depth.toFixed(1)} mm`, cfg.depthLabel, x + 72, depth > cfg.clipMm);
      line(ended, `${clipped} of ${actor.telemetry.length}`, cfg.endLabel, x + 72, clipped > 0);
    });
    ctx.fillStyle = c.line;
    ctx.fillRect(half - 1, 150, 2, H - 210);
    page.text(cfg.heading, 72, 104, { size: 40, weight: 600, font: "Archivo" });
    page.faded(clamp((t - wipe[0]) / 0.4), () => film.legend(half + 330, 102, 30));
    page.brand(W - 72, 104, 36);
  }
  return { duration, draw, cues: film.cues };
}
