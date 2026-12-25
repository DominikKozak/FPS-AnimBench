// Saves a clip as video. Run in the project folder:
//   uv run python -m http.server 8793 --bind 127.0.0.1                 (in a second window)
//   deno run -A brand/clip/render.ts <style> out.mp4 [time,time,...]   (styles: intro, hype, inspect, duel, results; with times: only those pictures)
//   deno run -A brand/clip/render.ts hype docs/duel.gif 18.95-23.1     (part of a film as a small picture for the README)
import { chromium } from "npm:playwright-core@1.49.1";
const [style = "intro", out = "clip.mp4", range] = Deno.args;
const gif = out.endsWith(".gif") && { fps: 16, width: 800 }, times = gif ? undefined : range;
const b = await chromium.launch({ channel: "msedge", headless: true, args: ["--use-angle=d3d11", "--ignore-gpu-blocklist"] });
const p = await b.newPage({ viewport: { width: 1920, height: 1080 } });
p.on("pageerror", (e) => console.log("PAGE ERROR", e.message));
p.on("console", (m) => m.type() === "error" && console.log("CONSOLE", m.text().slice(0, 400)));
await p.goto(`http://127.0.0.1:8793/brand/clip/clip.html?render&style=${style}`);
await p.waitForFunction("window.film", null, { timeout: 60000 });
const { duration, fps, crf, size, cues, sound } = await p.evaluate("({ duration: film.duration, fps: film.fps, crf: film.crf, size: film.size, cues: film.cues, sound: film.sound })");
await p.setViewportSize({ width: size[0], height: size[1] });
const dir = await Deno.makeTempDir();
if (gif) await p.evaluate("Object.assign(film.film.cfg.screen, { grain: 0, lines: 0, fringe: 0 })"); // noise would make the file several times bigger
const [from, to] = gif ? range.split("-").map(Number) : [];
const list = gif ? Array.from({ length: Math.round((to - from) * gif.fps) }, (_, i) => from + i / gif.fps) : times ? times.split(",").map(Number) : Array.from({ length: Math.round(duration * fps) }, (_, i) => i / fps);
console.log(style, "seconds", duration.toFixed(1), "pictures", list.length);
const began = Date.now();
for (const [i, t] of list.entries()) {
  // The picture comes straight from the canvas: page screenshots are slow and fail on some graphics cards.
  const picture = await p.evaluate(([x, type]) => { (window as any).film.drawAt(x); return (document.querySelector("#page") as HTMLCanvasElement).toDataURL(type as string, 0.97).split(",")[1]; }, [t, times ? "image/png" : "image/jpeg"]);
  await Deno.writeFile(times ? `${out}_${t}.png` : `${dir}/${String(i).padStart(5, "0")}.jpg`, Uint8Array.from(atob(picture), (c) => c.charCodeAt(0)));
  if (i % 60 === 59) console.log(i + 1, "of", list.length, Math.round((Date.now() - began) / 1000), "s");
}
await b.close();
if (!times) {
  const ff = await new Deno.Command("uv", { args: ["run", "--no-project", "--with", "imageio-ffmpeg", "python", "-c", "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"] }).output();
  const exe = new TextDecoder().decode(ff.stdout).trim();
  if (gif) {
    const made = await new Deno.Command(exe, { args: ["-y", "-loglevel", "error", "-framerate", String(gif.fps), "-i", `${dir}/%05d.jpg`, "-vf", `scale=${gif.width}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle`, "-loop", "0", out] }).output();
    console.log(made.success ? `saved ${out}` : new TextDecoder().decode(made.stderr));
    await Deno.remove(dir, { recursive: true });
    Deno.exit();
  }
  // Films with a sound setting get their soundtrack from sound.py, which places every sound on its cue.
  let audio: string[] = [];
  if (sound) {
    await Deno.writeTextFile(`${dir}/cues.json`, JSON.stringify({ duration, cues, ...sound }));
    const made = await new Deno.Command("uv", { args: ["run", "--no-project", "--with", "numpy", "--with", "scipy", "--with", "soundfile", "--with", "pyloudnorm", "python", "brand/clip/sound.py", `${dir}/cues.json`, `${dir}/sound.wav`], stdout: "inherit", stderr: "inherit" }).output();
    if (made.success) audio = ["-i", `${dir}/sound.wav`, "-c:a", "aac", "-b:a", "256k", "-ar", "48000"];
  }
  const run = await new Deno.Command(exe, { args: ["-y", "-loglevel", "error", "-framerate", String(fps), "-i", `${dir}/%05d.jpg`, ...audio.slice(0, 2), "-vf", "scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:v", "libx264", "-preset", "slow", "-crf", String(crf), ...audio.slice(2), "-movflags", "+faststart", out] }).output();
  console.log(run.success ? `saved ${out}` : new TextDecoder().decode(run.stderr));
}
await Deno.remove(dir, { recursive: true });
