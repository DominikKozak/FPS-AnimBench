// Model picker above the 3D stage: one compact button that opens a grouped, filterable list.
// AI configurations and synthetic grader demos are kept in separate sections.

import { append, clear, el, scoreTone } from "./dom.js";
import { cellScore, isAiRow } from "./data.js";

const FILTER_MIN_ROWS = 6; // search and filters only appear once the list needs them

export class ModelPicker {
  // opts: { root, leaderboard, tiers, onPick(modelId, tierId|null) }
  constructor({ root, leaderboard, tiers, onPick }) {
    this.root = root;
    this.leaderboard = leaderboard;
    this.tiers = tiers;
    this.onPick = onPick;
    this.aiRows = leaderboard.rows.filter(isAiRow);
    this.demoRows = leaderboard.rows.filter((r) => !isAiRow(r));
    this.filter = { text: "", family: null, effort: null };
    this.selected = { modelId: null, tierId: null };
    this.build();
  }

  build() {
    clear(this.root);
    const step = (dir, label, glyph) => {
      const b = el("button", "picker-step", glyph);
      b.type = "button";
      b.title = `${label} (${dir < 0 ? "[" : "]"})`;
      b.setAttribute("aria-label", label);
      b.addEventListener("click", () => this.step(dir));
      return b;
    };
    this.button = el("button", "picker-btn");
    this.button.type = "button";
    this.button.setAttribute("aria-haspopup", "dialog");
    this.button.setAttribute("aria-expanded", "false");
    this.button.addEventListener("click", () => (this.pop.hidden ? this.open() : this.close()));
    this.pop = el("div", "picker-pop");
    this.pop.hidden = true;
    this.pop.setAttribute("role", "dialog");
    this.pop.setAttribute("aria-label", "Choose a model");
    append(this.root, step(-1, "Previous model", "‹"), this.button, step(1, "Next model", "›"), this.pop);
    const single = this.aiRows.length < 2;
    for (const b of this.root.querySelectorAll(".picker-step")) b.hidden = single;

    if (this.aiRows.length >= FILTER_MIN_ROWS) this.pop.appendChild(this.buildFilters());
    this.list = el("div", "picker-list");
    this.list.style.setProperty("--tasks", this.tiers.length);
    this.pop.appendChild(this.list);

    document.addEventListener("pointerdown", (ev) => {
      if (!this.pop.hidden && !this.root.contains(ev.target)) this.close();
    });
    this.root.addEventListener("keydown", (ev) => this.onKey(ev));
  }

  buildFilters() {
    const box = el("div", "picker-filters");
    this.search = el("input", "picker-search");
    this.search.type = "search";
    this.search.placeholder = "Search models, harness, effort…";
    this.search.setAttribute("aria-label", "Search models");
    this.search.addEventListener("input", () => {
      this.filter.text = this.search.value.trim().toLowerCase();
      this.renderList();
    });
    box.appendChild(this.search);
    for (const key of ["family", "effort"]) {
      const values = [...new Set(this.aiRows.map((r) => r[key]).filter(Boolean))];
      if (values.length < 2) continue;
      const group = el("div", "picker-chips");
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", key === "family" ? "Model family" : "Effort");
      group.appendChild(el("span", "picker-chips-label", key === "family" ? "Family" : "Effort"));
      for (const value of [null, ...values]) {
        const chip = el("button", "picker-chip", value || "All");
        chip.type = "button";
        chip.setAttribute("aria-pressed", value === null ? "true" : "false");
        chip.addEventListener("click", () => {
          this.filter[key] = value;
          for (const c of group.querySelectorAll(".picker-chip")) c.setAttribute("aria-pressed", c === chip ? "true" : "false");
          this.renderList();
        });
        group.appendChild(chip);
      }
      box.appendChild(group);
    }
    return box;
  }

  matches(row) {
    const f = this.filter;
    if (f.family && row.family !== f.family) return false;
    if (f.effort && row.effort !== f.effort) return false;
    return !f.text || `${row.displayName} ${row.family} ${row.metaText} ${row.id}`.toLowerCase().includes(f.text);
  }

  renderList() {
    clear(this.list);
    const rows = this.aiRows.filter((r) => this.matches(r));
    const head = el("div", "picker-row picker-head");
    append(head, el("span", "", "AI models"), ...this.tiers.map((_, i) => el("span", "num", `T${i + 1}`)), el("span", "num picker-mean", "Mean"));
    this.list.appendChild(head);
    const families = [...new Set(rows.map((r) => r.family))];
    for (const family of families) {
      if (families.length > 1 && rows.length >= FILTER_MIN_ROWS) this.list.appendChild(el("div", "picker-group", family));
      for (const row of rows.filter((r) => r.family === family)) {
        for (const attempt of row.attempts) this.list.appendChild(this.buildOption(attempt, row));
      }
    }
    if (!rows.length) this.list.appendChild(el("p", "picker-empty", "No model matches these filters."));

    if (this.demoRows.length && !this.filter.text && !this.filter.family && !this.filter.effort) {
      const box = el("div", "picker-demos");
      box.appendChild(el("div", "picker-head", "Grader sanity demos (synthetic)"));
      box.appendChild(el("p", "picker-note", "Hand-made test clips, not AI models. They show that the grader catches floating parts, clipping and untouched scenes."));
      for (const row of this.demoRows) {
        this.tiers.forEach((t, i) => {
          const cell = row.cells[t.id];
          if (!cell) return;
          const btn = el("button", "picker-row picker-option picker-demo");
          btn.type = "button";
          btn.appendChild(el("span", "picker-name", `${row.runLabels[t.id] || row.shortName} · T${i + 1}`));
          btn.appendChild(el("span", "num", `${cellScore(cell)}/${cell.maxScore}`));
          this.markSelected(btn, row.id === this.selected.modelId && t.id === this.selected.tierId);
          btn.addEventListener("click", () => this.pick(row.id, t.id));
          box.appendChild(btn);
        });
      }
      this.list.appendChild(box);
    }
  }

  buildOption(row, base) {
    const btn = el("button", `picker-row picker-option${row === base ? "" : " is-repeat"}`);
    btn.type = "button";
    const name = el("span", "picker-name");
    const repeats = base.attempts.length > 1;
    name.appendChild(el("span", "", row === base ? row.displayName : `Attempt ${row.attempt}`));
    const meta = row === base ? [row.metaText, repeats ? `attempt ${row.attempt} of ${base.attempts.length}` : ""].filter(Boolean).join(" · ") : "";
    if (meta) name.appendChild(el("span", "picker-meta", meta));
    btn.appendChild(name);
    for (const t of this.tiers) {
      const cell = row.cells[t.id];
      const s = el("span", "num", cell ? String(cellScore(cell)) : "–");
      s.dataset.tone = cell ? scoreTone(cell.reward, cell.stage) : "muted";
      btn.appendChild(s);
    }
    btn.appendChild(el("span", "num picker-mean", row === base && base.mean !== null ? (base.mean * 10).toFixed(1) : ""));
    this.markSelected(btn, row.id === this.selected.modelId);
    btn.addEventListener("click", () => this.pick(row.id, null));
    return btn;
  }

  markSelected(btn, on) {
    btn.classList.toggle("is-selected", on);
    if (on) btn.setAttribute("aria-current", "true");
  }

  pick(modelId, tierId) {
    this.close();
    this.onPick(modelId, tierId);
  }

  // Cycles through AI configurations; a demo or a repeat steps from its own place in the list.
  step(dir) {
    const n = this.aiRows.length;
    if (!n) return;
    const at = this.aiRows.findIndex((r) => r.attempts.some((a) => a.id === this.selected.modelId));
    this.onPick(this.aiRows[at < 0 ? 0 : (at + dir + n) % n].id, null);
  }

  update(modelId, tierId) {
    this.selected = { modelId, tierId };
    const row = this.leaderboard.allRows.find((r) => r.id === modelId);
    clear(this.button);
    if (!row) return;
    const ai = isAiRow(row);
    const text = el("span", "picker-current");
    text.appendChild(el("span", "picker-current-name", ai ? row.displayName : row.runLabels[tierId] || row.displayName));
    const attempt = row.repeatOf || row.attempts.length > 1 ? `attempt ${row.attempt}` : "";
    text.appendChild(el("span", "picker-meta", ai ? [row.metaText, attempt].filter(Boolean).join(" · ") : "Synthetic grader demo, not an AI model"));
    append(this.button, text, el("span", "picker-caret", "▾"));
    this.button.setAttribute("aria-label", `Model: ${row.displayName}. Change model`);
    if (!this.pop.hidden) this.renderList();
  }

  open() {
    this.renderList();
    this.pop.hidden = false;
    this.button.setAttribute("aria-expanded", "true");
    (this.search || this.list.querySelector(".is-selected") || this.list.querySelector(".picker-option"))?.focus();
  }

  close({ refocus = false } = {}) {
    if (this.pop.hidden) return;
    this.pop.hidden = true;
    this.button.setAttribute("aria-expanded", "false");
    if (refocus) this.button.focus();
  }

  onKey(ev) {
    if (this.pop.hidden) return;
    if (ev.key === "Escape") {
      ev.preventDefault();
      ev.stopPropagation();
      this.close({ refocus: true });
      return;
    }
    if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
    ev.preventDefault();
    const options = [...this.list.querySelectorAll(".picker-option")];
    const at = options.indexOf(document.activeElement);
    const next = ev.key === "ArrowDown" ? at + 1 : at - 1;
    if (next < 0 && this.search) this.search.focus();
    else options[Math.max(0, Math.min(options.length - 1, next))]?.focus();
  }
}
