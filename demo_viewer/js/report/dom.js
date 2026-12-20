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
