// Opens one clip style (?style=intro|hype|inspect|duel|results) and draws it for any moment in time.
import { loadData } from "./engine.js";
import { Page } from "./page.js";

const query = new URLSearchParams(location.search);
const style = query.get("style") || "intro";
const json = (url) => fetch(url).then((r) => r.json());
const cfg = { ...(await json("./clip.json")), ...(await json(`./styles/${style}.json`)) };
const [{ create }, data] = await Promise.all([import(`./styles/${cfg.script ?? style}.js`), loadData(cfg)]);

await Promise.all(["600 40px Archivo", "500 40px Inter", "600 40px Inter", "500 27px JetBrains Mono"].map((f) => document.fonts.load(f)));
const page = new Page(document.querySelector("#page"), cfg);
await page.loadImages(data.models);
const { duration, draw, probe, film, cues = [] } = await create({ cfg, data, page });
const drawAt = (t) => { page.clear(); draw(t); };
drawAt(0);
window.film = { duration, fps: cfg.fps, crf: cfg.crf ?? 16, size: cfg.size, drawAt, probe, film, cues, sound: cfg.sound };

// Opened by hand, the page simply plays.
if (!query.has("render")) {
  const start = performance.now();
  const loop = () => { drawAt(((performance.now() - start) / 1000) % duration); requestAnimationFrame(loop); };
  loop();
}
