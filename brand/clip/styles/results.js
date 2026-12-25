// One chart and nothing else. Render the last moment as a picture: render.ts results out 3
export async function create({ cfg, data, page }) {
  const { colors: c, w: W, h: H } = page;
  const index = data.tiers.indexOf(cfg.task);
  const draw = (t) => {
    page.title(cfg.title, 72, 132);
    page.text(cfg.sub, 72, 200, { size: 40, color: c.soft });
    page.brand(W - 72, 122, 42);
    page.attempts(data.models, index, { x: 72, y: 290, w: 1600, row: 140, from: cfg.from, to: cfg.to, k: t / 1.5, best: c.best, dot: c.dot, line: c.line, soft: c.soft });
    page.text(cfg.url, 72, H - 64, { size: 38, weight: 600 });
  };
  return { duration: 4, draw };
}
