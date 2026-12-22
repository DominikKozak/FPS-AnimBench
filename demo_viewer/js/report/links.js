// Shareable deep links: ?model=<id>&tier=<id>[&frame=<n>] for one run on the report page and
// ?model=<a>&b=<b>&tier=<id>&mode=compare[&frame=<n>] for an A/B comparison in the inspector.

export function readLink() {
  const q = new URLSearchParams(window.location.search);
  const frame = Number(q.get("frame"));
  return {
    model: q.get("model"),
    b: q.get("b"),
    tier: q.get("tier"),
    compare: q.get("mode") === "compare",
    frame: Number.isInteger(frame) && frame > 0 ? frame : null,
  };
}

function query({ model, b, tier, compare, frame }) {
  const q = new URLSearchParams();
  if (model) q.set("model", model);
  if (b) q.set("b", b);
  if (tier) q.set("tier", tier);
  if (compare) q.set("mode", "compare");
  if (frame && frame > 1) q.set("frame", String(frame));
  return q.toString();
}

export function reportHref(sel) {
  return `./index.html?${query(sel)}#playtest`;
}

export function inspectorHref(sel) {
  return `./inspector.html?${query(sel)}`;
}

export function absolute(href) {
  return new URL(href, window.location.href).href;
}

// Keeps the address bar shareable without adding history entries.
export function syncAddress(sel) {
  try {
    window.history.replaceState(null, "", `${window.location.pathname}?${query(sel)}${window.location.hash}`);
  } catch {
    /* file:// or sandboxed frames: the copy button still works */
  }
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const box = document.createElement("textarea");
    box.value = text;
    box.style.position = "fixed";
    box.style.opacity = "0";
    document.body.appendChild(box);
    box.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    box.remove();
    return ok;
  }
}

// Shows the result on the button itself, so feedback works for mouse, keyboard and screen readers.
export async function copyWithFeedback(button, text) {
  const ok = await copyText(text);
  const label = button.dataset.label || button.textContent;
  button.dataset.label = label;
  button.textContent = ok ? "Link copied ✓" : "Copy failed";
  clearTimeout(Number(button.dataset.timer));
  button.dataset.timer = String(
    setTimeout(() => {
      button.textContent = label;
    }, 1800)
  );
  return ok;
}
