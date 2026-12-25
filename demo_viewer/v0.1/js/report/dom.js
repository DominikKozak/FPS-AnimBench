// Safe DOM builders for the research report. Text always goes through textContent;
// no HTML string sinks are used anywhere in the report.

const SVG_NS = "http://www.w3.org/2000/svg";

export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

export function svg(tag, attrs = {}, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null) continue;
    node.setAttribute(key, String(value));
  }
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

export function clear(node) {
  while (node && node.firstChild) node.removeChild(node.firstChild);
}

export function append(parent, ...children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    parent.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return parent;
}

export function badge(text, tone = "muted") {
  return el("span", `badge badge-${tone}`, text);
}

export function fmtReward(reward) {
  return typeof reward === "number" && Number.isFinite(reward) ? reward.toFixed(2) : "—";
}

// Human distance: centimetres above 1 cm, millimetres below.
export function fmtDistanceMm(mm) {
  if (typeof mm !== "number" || !Number.isFinite(mm)) return "—";
  const abs = Math.abs(mm);
  if (abs >= 10) return `${(abs / 10).toFixed(1)} cm`;
  return `${abs.toFixed(1)} mm`;
}

export function fmtDeg(deg) {
  if (typeof deg !== "number" || !Number.isFinite(deg)) return "—";
  return `${Math.abs(deg) >= 10 ? deg.toFixed(0) : deg.toFixed(1)}°`;
}

export function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

// Score on the primary 0-10 scale: whole numbers stay whole, means get one decimal.
export function fmtScore(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const rounded = Math.round(value * 10) / 10;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
}

export function scoreTone(reward, stage) {
  if (typeof reward !== "number") return "muted";
  if (stage === "prefilter" || reward < 0.5) return "fail";
  return reward < 0.75 ? "warn" : "pass";
}

export function fmtDuration(seconds) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds)) return "—";
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
  return `${Math.floor(s / 3600)} h ${String(Math.round((s % 3600) / 60)).padStart(2, "0")} min`;
}

export function fmtUsd(usd) {
  if (typeof usd !== "number" || !Number.isFinite(usd)) return "—";
  return usd > 0 && usd < 0.01 ? "< $0.01" : `≈ $${usd.toFixed(2)}`;
}

export function fmtTokens(n) {
  if (typeof n !== "number" || !Number.isFinite(n)) return "—";
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 1 : 2)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(n >= 1e5 ? 0 : 1)}k`;
  return String(n);
}
