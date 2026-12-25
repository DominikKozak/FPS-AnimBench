import { Film } from "../film.js";
import { Marks } from "../marks.js";
import { Post } from "../post.js";

// One still picture in the look of the hype film: dark side with words, orange side with black and white hands, voting pointers.
// Used by share.json (links and GitHub), banner.json and avatar.json (X). Positions are parts of the width and height, 0..1.
export async function create({ cfg, data, page }) {
  const film = new Film(cfg, data, page), marks = new Marks(film), post = new Post(page.w, page.h), { ctx, c } = film, { w: W, h: H } = page;
  const actor = cfg.hands && (await film.actor(cfg.hands.model, cfg.hands.task));
  const fill = (color) => { ctx.fillStyle = color; ctx.fillRect(0, 0, W, H); };

  // high: height of the logo in pixels, left and top: its corner, bars: other colours for the first bar and for the rest.
  function logo({ high, left, top, bars }) {
    ctx.save();
    ctx.translate(left * W, top * H);
    ctx.scale(high / 274, high / 274);
    ctx.translate(-40, -66);
    page.slabs.forEach(({ path, color }, i) => { ctx.fillStyle = bars?.[i ? 1 : 0] ?? color; ctx.fill(path); });
    ctx.restore();
  }

  function orange({ edge, lean }) {
    ctx.beginPath();
    ctx.moveTo(edge * W + lean * H, 0);
    ctx.lineTo(W + 9, 0);
    ctx.lineTo(W + 9, H);
    ctx.lineTo(edge * W, H);
    ctx.closePath();
  }

  function draw() {
    cfg.field === "orange" ? fill(c.accent) : film.backdrop();
    if (cfg.hands) {
      const { view, frame, boxes = [], trail, back } = cfg.hands;
      const show = () => film.hands(actor, frame, view, { fade: { left: 0, bottom: 0 } });
      show();
      ctx.save();
      orange(cfg.split);
      ctx.clip();
      fill(c.accent);
      ctx.filter = "grayscale(1) contrast(1.35) brightness(1.2)";
      show();
      ctx.restore();
      marks.track(actor, frame, view, { boxes, trail, back, color: c.night, size: 78 });
    }
    for (const [x, y, size, click] of cfg.pointers ?? []) marks.pointer(x * W, y * H, size, click);
    if (cfg.logo) logo(cfg.logo);
    for (const { text, x, y, size, color = "ink", accent } of cfg.text ?? []) {
      const look = { size, weight: 600, font: "Archivo", track: -0.03 };
      page.text(text, x * W, y * H, { ...look, color: c[color] });
      if (accent) { const from = ctx.measureText(text.slice(0, text.indexOf(accent))).width; page.text(accent, x * W + from, y * H, { ...look, color: c.accent }); }
    }
    post.screen(ctx, 0, cfg.screen);
  }
  return { duration: 1, draw, film };
}
