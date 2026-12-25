// The picture a player can share: the score in tiles, every shot of the round as one square, and the hands they picked
// dissolving from pixels into the picture. Drawn in the browser, nothing is sent anywhere.
// Texts and moments come from report_config.json -> try_it.share.

const [W, H] = [1200, 675];
const C = { night: "#0a0b0e", orange: "#f0682a", white: "#ffffff", quiet: "#9aa1ac", empty: "#3a414d" };
const CELL = 15; // one pixel of the dissolve
const clamp = (v) => Math.max(0, Math.min(1, v));
const smooth = (t) => clamp(t) ** 2 * (3 - 2 * clamp(t));
const rand = (n) => {
  const x = Math.sin(n * 12.9898) * 43758.5453;
  return x - Math.floor(x);
};

function image(url) {
  return new Promise((done) => {
    const img = new Image();
    img.onload = () => done(img);
    img.onerror = () => done(null);
    img.src = url;
  });
}

// A square with a small hole, the building block of our films.
function tile(ctx, x, y, size, color, hole) {
  ctx.fillStyle = color;
  ctx.fillRect(x - size / 2, y - size / 2, size, size);
  if (!hole || size < 5) return;
  ctx.fillStyle = hole;
  ctx.beginPath();
  ctx.arc(x, y, Math.max(0.8, size * 0.11), 0, 7);
  ctx.fill();
}

function font(ctx, px, weight = 600) {
  ctx.font = `${weight} ${px}px "Archivo", sans-serif`;
}

// Writes text, smaller when it would not fit. -> its width
function write(ctx, text, x, y, px, color, { width = 1e4, align = "left" } = {}) {
  font(ctx, px);
  for (let size = px; size > 12 && ctx.measureText(text).width > width; size -= 1) font(ctx, size);
  ctx.fillStyle = color;
  ctx.textAlign = align;
  ctx.fillText(text, x, y);
  return ctx.measureText(text).width;
}

// Text made of tiles; `high` is the height of the digits, y their base.
function tileText(ctx, text, x, y, high, cell, color, hole) {
  const small = document.createElement("canvas");
  const s = small.getContext("2d", { willReadFrequently: true });
  const scale = 4;
  const rows = Math.round(high / cell);
  const px = (rows * scale) / 0.7; // a digit is about 0.7 of the font size
  font(s, px, 700);
  const cols = Math.ceil(s.measureText(text).width / scale) + 1;
  [small.width, small.height] = [cols * scale, (rows + 1) * scale];
  font(s, px, 700); // a new size clears the settings
  s.fillText(text, 0, rows * scale);
  const data = s.getImageData(0, 0, small.width, small.height).data;
  const on = [];
  for (let r = 0; r <= rows; r += 1) {
    for (let c = 0; c < cols; c += 1) {
      let sum = 0;
      for (let i = 0; i < scale * scale; i += 1) sum += data[((r * scale + Math.floor(i / scale)) * small.width + c * scale + (i % scale)) * 4 + 3];
      if (sum / (scale * scale) > 120) on.push([c, r]);
    }
  }
  const first = Math.min(...on.map(([c]) => c)); // the first tile stands exactly at x
  for (const [c, r] of on) tile(ctx, x + (c - first + 0.5) * cell, y - high + (r + 0.5) * cell, cell * 0.9, color, hole);
}

// Gray hands on orange paper, as on the site after a vote. By hand, because not every browser has ctx.filter.
function poster(picture) {
  const out = Object.assign(document.createElement("canvas"), { width: W, height: H });
  const ctx = out.getContext("2d");
  ctx.drawImage(picture, 0, 0, W, H);
  const data = ctx.getImageData(0, 0, W, H);
  const px = data.data;
  for (let i = 0; i < px.length; i += 4) {
    const gray = ((0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2] - 128) * 1.35 + 128) * 1.2;
    px[i] = px[i + 1] = px[i + 2] = Math.max(0, Math.min(255, gray));
  }
  ctx.putImageData(data, 0, 0);
  return out;
}

const TEXT = { x: 760, y: 40, w: 410, h: 172 }; // the names on the orange side

// Do the hands leave the names free? picture: canvas with the hands, W x H
export function leavesRoom(picture) {
  const { data } = picture.getContext("2d").getImageData(TEXT.x, TEXT.y, TEXT.w, TEXT.h);
  for (let i = 3; i < data.length; i += 4 * 7) if (data[i] > 60) return false;
  return true;
}

// How far the picture has come together at a place: 0 = only night, 1 = orange paper and the real hands.
const formed = (x, y) => smooth((x - 545 - (H / 2 - y) * 0.22) / 300);

function drawHands(ctx, picture) {
  const [cols, rows] = [W / CELL, H / CELL];
  const small = Object.assign(document.createElement("canvas"), { width: cols, height: rows }).getContext("2d", { willReadFrequently: true });
  small.imageSmoothingQuality = "high";
  small.drawImage(picture, 0, 0, cols, rows);
  const cells = small.getImageData(0, 0, cols, rows).data;
  const gray = poster(picture);
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < cols; c += 1) {
      const [x, y] = [(c + 0.5) * CELL, (r + 0.5) * CELL];
      const k = formed(x, y);
      const dice = rand(c * 7.3 + r * 131.9);
      const i = (r * cols + c) * 4;
      if (dice < k * 1.08 - 0.04) {
        ctx.fillStyle = C.orange; // finished
        ctx.fillRect(c * CELL, r * CELL, CELL, CELL);
        ctx.drawImage(gray, c * CELL, r * CELL, CELL, CELL, c * CELL, r * CELL, CELL, CELL);
      } else if (cells[i + 3] > 110 && rand(c * 3.1 + r * 57.7) < smooth((x - 470) / 90)) { // the left column stays free
        tile(ctx, x, y, CELL * 0.86, `rgb(${cells[i]},${cells[i + 1]},${cells[i + 2]})`, C.night); // the hands in pixels
      } else if (k > 0.004 && dice < k * 1.7 + 0.05) {
        tile(ctx, x, y, CELL * (0.2 + 0.65 * k), C.orange, C.night); // paper on its way
      }
    }
  }
}

// One square per shot: orange with the picked AI, white with the other, empty for a miss. -> height
function drawShots(ctx, shots, pickedSide, x, y, width) {
  const step = Math.max(16, Math.min(30, Math.floor(width / Math.max(12, Math.ceil(shots.length / 2)))));
  const perRow = Math.floor(width / step);
  const size = step - 5;
  const shown = shots.slice(0, perRow * 3);
  shown.forEach(({ side, hit }, i) => {
    const cx = x + (i % perRow) * step + size / 2;
    const cy = y + Math.floor(i / perRow) * step + size / 2;
    if (hit) {
      tile(ctx, cx, cy, size, side === pickedSide ? C.orange : C.white, C.night);
      return;
    }
    ctx.strokeStyle = C.empty;
    ctx.lineWidth = 2;
    ctx.strokeRect(cx - size / 2 + 1, cy - size / 2 + 1, size - 2, size - 2);
  });
  return Math.ceil(shown.length / perRow) * step;
}

// card: { hits, seconds, shots: [{ side, hit }], pickedSide, picked: { label, icon, hits }, other: { label, hits },
//         picture: canvas with the hands, fact, challenge, address }
export async function drawShareCard(card) {
  await Promise.all([600, 700].map((w) => document.fonts?.load(`${w} 100px "Archivo"`))).catch(() => {});
  const [logo, icon] = await Promise.all([image("./icons/logo-light.svg"), card.picked.icon ? image(card.picked.icon) : null]);
  const canvas = Object.assign(document.createElement("canvas"), { width: W, height: H });
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = C.night;
  ctx.fillRect(0, 0, W, H);
  drawHands(ctx, card.picture);

  if (logo) ctx.drawImage(logo, 48, 38, 42, 36);
  write(ctx, "FPS-AnimBench", 104, 66, 27, C.white);
  tileText(ctx, String(card.hits), 48, 336, 210, 10, C.white, C.night);
  write(ctx, `hits in ${card.seconds} seconds`, 48, 392, 38, C.white);

  const legend = [[C.orange, card.picked], [C.white, card.other]].map(([color, { label, hits }]) => [color, `${hits} with ${label}`]);
  let size = 22;
  for (; size > 14; size -= 1) {
    font(ctx, size);
    if (legend.reduce((sum, [, text]) => sum + ctx.measureText(text).width + 28, 24) <= 450) break;
  }
  const line = 424 + drawShots(ctx, card.shots, card.pickedSide, 48, 424, 450) + 30;
  let at = 48;
  for (const [color, text] of legend) {
    tile(ctx, at + 9, line - 7, 18, color, C.night);
    at += 28 + write(ctx, text, at + 28, line, size, C.white) + 24;
  }

  write(ctx, card.challenge, 48, 592, 34, C.orange);
  write(ctx, card.address, 48, 628, 20, C.quiet);

  write(ctx, "I picked", 1152, 72, 26, C.night, { align: "right" });
  const name = write(ctx, card.picked.label, 1152, 126, 54, C.night, { align: "right", width: 330 });
  if (icon) {
    ctx.fillStyle = C.white;
    ctx.beginPath();
    ctx.arc(1112 - name, 107, 25, 0, 7);
    ctx.fill();
    ctx.drawImage(icon, 1097 - name, 92, 30, 30);
  }
  write(ctx, `over ${card.other.label}`, 1152, 162, 26, C.night, { align: "right", width: 380 });
  if (card.fact) write(ctx, card.fact, 1152, 194, 20, C.night, { align: "right", width: 380 });
  return canvas;
}

export const toBlob = (canvas) =>
  new Promise((done, fail) => canvas.toBlob((blob) => (blob ? done(blob) : fail(new Error("no picture"))), "image/png"));

export function savePicture(blob, name) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

// -> true when the picture is in the clipboard
export async function copyPicture(blob) {
  try {
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    return true;
  } catch {
    return false;
  }
}

// Phones have their own share menu, with the picture in it.
export function canShareFiles() {
  if (!matchMedia("(hover: none)").matches) return false;
  return Boolean(navigator.canShare?.({ files: [new File([], "score.png", { type: "image/png" })] }));
}
