import { Film } from "../film.js";

// One picture per task for the cards on the site. The time is the number of the picture.
export async function create({ cfg, data, page }) {
  const film = new Film(cfg, data, page), { ctx, c } = film, actors = [];
  for (const { model, task } of cfg.tiles) actors.push(await film.actor(model, task));
  function draw(t) {
    const i = Math.min(cfg.tiles.length - 1, Math.floor(t)), { frame, paper, view } = cfg.tiles[i];
    film.backdrop();
    if (paper !== "dark") {
      ctx.fillStyle = paper === "orange" ? c.accent : c.white;
      ctx.fillRect(0, 0, page.w, page.h);
    }
    ctx.save();
    if (paper !== "dark") ctx.filter = "grayscale(1) contrast(1.35) brightness(1.2)";
    film.hands(actors[i], frame, view);
    ctx.restore();
  }
  return { duration: cfg.tiles.length, draw, film };
}
