// Pure DOM inspector builder (zero innerHTML with untrusted/JSON strings).

const RUBRIC_ITEMS = [
  { key: "mechanics", label: "Task finished" },
  { key: "contacts", label: "Whole hands" },
  { key: "collisions", label: "No clipping" },
  { key: "anatomy", label: "Human wrists" },
  { key: "readability", label: "Smooth motion" },
];

export function safeRelativeUrl(relPath) {
  if (typeof relPath !== "string" || !relPath.trim()) return null;
  const cleaned = relPath.trim();
  if (cleaned.startsWith("/") || cleaned.includes("\\")) return null;
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(cleaned)) return null;
  if (/%2e|%2f|%5c/i.test(cleaned)) return null;
  if (cleaned.split("/").includes("..")) return null;
  return `./${cleaned.replace(/^\.\//, "")}`;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function clear(node) {
  while (node.firstChild) {
    node.removeChild(node.firstChild);
  }
}

export function extractVerdict(slotState) {
  if (!slotState || !slotState.run) {
    return {
      hasRun: false,
      reward: null,
      totalScore: null,
      maxScore: 10,
      maxPoints: {},
      stage: "missing",
      prefilterPassed: null,
      failures: [],
      telekinesisFlags: [],
      overallSummary: "",
      evalMap: null,
      provider: null,
      modelLabel: null,
      mode: null,
    };
  }

  const details = slotState.rewardDetails || {};
  const judge = slotState.judgeReport || {};
  const prefilter = slotState.prefilterReport || {};
  const summary = slotState.run.summary_cache || {};

  const stage =
    typeof details.stage === "string"
      ? details.stage
      : prefilter.passed === false
        ? "prefilter"
        : judge.evaluation
          ? "grade"
          : summary.stage || "unknown";

  const prefilterPassed =
    typeof prefilter.passed === "boolean"
      ? prefilter.passed
      : typeof details.passed === "boolean"
        ? details.passed
        : typeof summary.prefilter_passed === "boolean"
          ? summary.prefilter_passed
          : stage !== "prefilter";

  const reward =
    typeof details.reward === "number"
      ? details.reward
      : typeof summary.reward === "number"
        ? summary.reward
        : null;

  const maxPoints = judge.max_points || {};
  const maxScore = typeof judge.max_score === "number" ? judge.max_score : summary.max_score || 10;
  const totalScore =
    typeof details.total_score === "number"
      ? details.total_score
      : typeof judge.total_score === "number"
        ? judge.total_score
        : stage === "prefilter"
          ? 0
          : summary.total_score;

  const failures = Array.isArray(prefilter.failures)
    ? prefilter.failures.map(String)
    : Array.isArray(details.failures)
      ? details.failures.map(String)
      : [];

  const telekinesisFlags = Array.isArray(details.telekinesis_flags)
    ? details.telekinesis_flags.map(String)
    : Array.isArray(judge.deterministic_telekinesis_flags)
      ? judge.deterministic_telekinesis_flags.map(String)
      : [];

  const overallSummary =
    typeof details.overall_summary === "string"
      ? details.overall_summary
      : typeof judge.evaluation?.overall_summary === "string"
        ? judge.evaluation.overall_summary
        : "";

  return {
    hasRun: true,
    reward,
    totalScore,
    maxScore,
    maxPoints,
    stage,
    prefilterPassed,
    failures,
    telekinesisFlags,
    overallSummary,
    evalMap: judge.evaluation || null,
    provider: details.provider || judge.provider || null,
    modelLabel: details.model || judge.model || null,
    mode: details.mode || judge.mode || null,
  };
}

export function toneForReward(reward, stage) {
  if (stage === "prefilter") return "danger";
  if (reward === null || reward === undefined) return "muted";
  if (reward >= 0.75) return "ok";
  if (reward >= 0.5) return "warn";
  return "danger";
}

export function getFrameTelemetry(telemetry, frameNumber) {
  const frames = telemetry && Array.isArray(telemetry.frames) ? telemetry.frames : [];
  if (frames.length === 0) return null;
  const exact = frames.find((f) => Number(f.frame) === Number(frameNumber));
  return exact || frames[0];
}

function fmtMm(meters) {
  if (typeof meters !== "number" || Number.isNaN(meters)) return "—";
  return `${(meters * 1000).toFixed(1)} mm`;
}

function fmtDeg(deg) {
  if (typeof deg !== "number" || Number.isNaN(deg)) return "—";
  return `${deg.toFixed(1)}°`;
}

function scoreText(verdict) {
  return typeof verdict.totalScore === "number" ? `${verdict.totalScore}/${verdict.maxScore}` : "—";
}

function rewardText(verdict) {
  return typeof verdict.reward === "number" ? `reward ${verdict.reward.toFixed(2)}` : "no reward";
}

function buildMetricBox(label, value, tone = "") {
  const box = el("div", "metric-box");
  box.appendChild(el("div", "metric-label", label));
  box.appendChild(el("div", `metric-val ${tone}`.trim(), value));
  return box;
}

function buildXraySection(slotState, onOpenXray, slotKey) {
  const card = el("div", "card");
  const header = el("div", "card-header");
  header.appendChild(el("h3", "card-title", "X-Ray Multi-Angle Preview"));
  if (slotState.run?.visual_fallback) {
    header.appendChild(el("span", "badge muted", "Rejected run, rendered for viewing only"));
  }
  card.appendChild(header);

  const sheetUrl = safeRelativeUrl(slotState.run?.paths?.xray_contact_sheet);
  const clipUrl = safeRelativeUrl(slotState.run?.paths?.xray_clip);

  if (sheetUrl) {
    const thumbBtn = el("button", "xray-thumb-btn");
    thumbBtn.type = "button";
    thumbBtn.title = "Open full X-Ray contact sheet";
    const img = document.createElement("img");
    img.className = "xray-thumb";
    img.src = sheetUrl;
    img.alt = "X-Ray contact sheet preview";
    thumbBtn.appendChild(img);
    thumbBtn.addEventListener("click", () => onOpenXray(slotKey, "sheet"));
    card.appendChild(thumbBtn);
  } else {
    card.appendChild(el("p", "run-meta", "No X-Ray contact sheet exported for this run."));
  }

  const actions = el("div", "card-actions");
  const btnSheet = el("button", "ctrl-btn", "Open Contact Sheet");
  btnSheet.type = "button";
  btnSheet.disabled = !sheetUrl;
  btnSheet.addEventListener("click", () => onOpenXray(slotKey, "sheet"));
  actions.appendChild(btnSheet);

  const btnClip = el("button", "ctrl-btn", "Watch X-Ray MP4");
  btnClip.type = "button";
  btnClip.disabled = !clipUrl;
  btnClip.addEventListener("click", () => onOpenXray(slotKey, "clip"));
  actions.appendChild(btnClip);

  card.appendChild(actions);
  return card;
}

export function renderInspectorSingle(container, slotState, currentFrame, onOpenXray) {
  clear(container);

  if (!slotState || !slotState.run) {
    const empty = el("div", "card");
    empty.appendChild(el("h3", "card-title", "No run of this task"));
    empty.appendChild(
      el(
        "p",
        "run-meta",
        "Pick another task or another model."
      )
    );
    container.appendChild(empty);
    return;
  }

  const verdict = extractVerdict(slotState);
  const tone = toneForReward(verdict.reward, verdict.stage);

  // 1) Verdict Card
  const verdictCard = el("div", "card");
  const vh = el("div", "card-header");
  vh.appendChild(el("h3", "card-title", "Score"));
  if (verdict.stage === "prefilter") {
    vh.appendChild(el("span", "badge danger", "Rejected before scoring"));
  } else if (verdict.stage === "grade") {
    const judgeTag = verdict.modelLabel || "Grader";
    vh.appendChild(el("span", `badge ${tone}`, judgeTag));
  } else {
    vh.appendChild(el("span", "badge muted", verdict.stage));
  }
  verdictCard.appendChild(vh);

  const scoreRow = el("div", "score-row");
  scoreRow.appendChild(el("div", `score-big ${tone}`, scoreText(verdict)));
  scoreRow.appendChild(el("div", "score-sub", rewardText(verdict)));
  verdictCard.appendChild(scoreRow);

  if (slotState.run.label) {
    verdictCard.appendChild(el("p", "run-meta", slotState.run.label));
  }
  const sceneInfo = slotState.telemetry?.scene;
  if (
    Array.isArray(slotState.run.clip_range) &&
    sceneInfo &&
    (slotState.run.clip_range[0] > Number(sceneInfo.frame_start ?? 1) ||
      slotState.run.clip_range[1] < Number(sceneInfo.frame_end ?? 1))
  ) {
    const notice = el(
      "div",
      "alert-item warn",
      `The 3D view plays F${slotState.run.clip_range[0]}–F${slotState.run.clip_range[1]}. Score, rubric and X-Ray cover the whole clip, F${sceneInfo.frame_start}–F${sceneInfo.frame_end}.`
    );
    verdictCard.appendChild(notice);
  }
  if (slotState.model?.notes) {
    verdictCard.appendChild(el("p", "run-meta", slotState.model.notes));
  }
  if (verdict.overallSummary) {
    verdictCard.appendChild(el("p", "summary-text", verdict.overallSummary));
  }

  if (verdict.failures.length > 0) {
    const flist = el("div", "alert-list");
    for (const f of verdict.failures) {
      flist.appendChild(el("div", "alert-item", `PREFILTER: ${f}`));
    }
    verdictCard.appendChild(flist);
  }
  if (verdict.telekinesisFlags.length > 0) {
    const tlist = el("div", "alert-list");
    for (const flag of verdict.telekinesisFlags) {
      tlist.appendChild(el("div", "alert-item warn", `CONTACT: ${flag}`));
    }
    verdictCard.appendChild(tlist);
  }
  container.appendChild(verdictCard);

  // 2) 5-Point Rubric Card
  const rubricCard = el("div", "card");
  const rh = el("div", "card-header");
  rh.appendChild(el("h3", "card-title", "Points by criterion"));
  rubricCard.appendChild(rh);

  if (verdict.evalMap) {
    const rlist = el("div", "rubric-list");
    for (const item of RUBRIC_ITEMS) {
      const score = Number(verdict.evalMap[item.key] ?? 0);
      const max = verdict.maxPoints[item.key] ?? 2;
      const reason = verdict.evalMap[`${item.key}_reason`] || "";
      const row = el("div", "rubric-item");
      const top = el("div", "rubric-top");
      top.appendChild(el("span", "", item.label));
      top.appendChild(el("span", "rubric-score", `${score} / ${max}`));
      row.appendChild(top);

      const bar = el("div", "rubric-bar");
      const fill = el("div", `rubric-fill s${Math.max(0, Math.min(2, Math.round((score / max) * 2)))}`);
      fill.style.width = `${Math.max(0, Math.min(100, (score / max) * 100))}%`;
      bar.appendChild(fill);
      row.appendChild(bar);

      if (reason) {
        row.appendChild(el("p", "rubric-reason", reason));
      }
      rlist.appendChild(row);
    }
    rubricCard.appendChild(rlist);
  } else {
    rubricCard.appendChild(
      el(
        "p",
        "run-meta",
        verdict.stage === "prefilter"
          ? "Skipped: rejected deterministically in prefilter.py before X-Ray and grading."
          : "No structured rubric report found."
      )
    );
  }
  container.appendChild(rubricCard);

  // 3) Telemetry Card
  const telem = slotState.telemetry;
  const summary = (telem && telem.summary) || {};
  const telemCard = el("div", "card");
  const th = el("div", "card-header");
  th.appendChild(el("h3", "card-title", "Measurements"));
  if (slotState.run.clip_range) {
    th.appendChild(
      el(
        "span",
        "badge muted",
        `Slice F${slotState.run.clip_range[0]}–F${slotState.run.clip_range[1]}`
      )
    );
  }
  telemCard.appendChild(th);

  const clipping = slotState.judgeReport?.clipping;
  const anatomy = slotState.judgeReport?.anatomy;
  const grid = el("div", "metrics-grid");
  const metric = (label, value, tone) => grid.appendChild(buildMetricBox(label, value, tone));
  if (clipping) {
    metric("Frames that clip", String(clipping.frames.length), clipping.frames.length ? "warn" : "ok");
    metric("Deepest overlap", `${clipping.deepest_mm.toFixed(1)} mm`, clipping.frames.length ? "warn" : "ok");
  }
  if (anatomy) {
    metric("Largest wrist bend", fmtDeg(anatomy.max_wrist_bend_deg), anatomy.frames.length ? "warn" : "ok");
    metric("Largest wrist twist", fmtDeg(anatomy.max_wrist_twist_deg), anatomy.frames.length ? "warn" : "ok");
  }
  metric("Slide travel", fmtMm(summary.max_slide_travel_m));
  metric("Magazine pulled out", fmtMm(summary.max_mag_extract_m));
  metric("Trigger pull", fmtDeg(summary.max_trigger_pull_deg));
  metric("Off the idle pose at the end", `${fmtMm(summary.idle_return_max_pos_err_m)} / ${fmtDeg(summary.idle_return_max_rot_err_deg)}`);
  telemCard.appendChild(grid);

  const live = getFrameTelemetry(telem, currentFrame);
  if (live) {
    const strip = el("div", "live-strip");
    const grasp = (g) => (g ? `${fmtMm(g.palm_gap_m)} · ${g.touching_fingers} f.` : "—");
    for (const [label, value] of [
      [`F${live.frame} overlap`, fmtMm(live.collisions?.hand_weapon_depth_m)],
      ["Palm to magazine", grasp(live.contacts?.left_mag_grasp)],
      ["Palm to slide", grasp(live.contacts?.left_slide_grasp)],
      ["Slide / magazine", `${Math.round((live.mechanics?.slide_travel_m || 0) * 1000)} / ${Math.round((live.mechanics?.mag_axis_disp_m || 0) * 1000)} mm`],
      ["Trigger / muzzle rise", `${(live.mechanics?.trigger_pull_deg || 0).toFixed(0)}° / ${(live.mechanics?.muzzle_rise_deg || 0).toFixed(0)}°`],
      ["Wrist bend L / R", `${Math.round(live.anatomy?.wrist_bend_deg?.L || 0)}° / ${Math.round(live.anatomy?.wrist_bend_deg?.R || 0)}°`],
    ]) {
      const cell = el("div", "live-cell", label);
      cell.appendChild(el("strong", "", value));
      strip.appendChild(cell);
    }
    telemCard.appendChild(strip);
  }
  container.appendChild(telemCard);

  // 4) X-Ray Card
  container.appendChild(buildXraySection(slotState, onOpenXray, "a"));
}

export function renderInspectorCompare(container, slotA, slotB, onOpenXray) {
  clear(container);
  const vA = extractVerdict(slotA);
  const vB = extractVerdict(slotB);

  // Score Header Card
  const headCard = el("div", "card");
  const hh = el("div", "card-header");
  hh.appendChild(el("h3", "card-title", "Score, A next to B"));
  if (typeof vA.totalScore === "number" && typeof vB.totalScore === "number") {
    const delta = vA.totalScore - vB.totalScore;
    const points = `${Math.abs(delta).toFixed(1)} points`;
    hh.appendChild(el("span", "badge muted", delta === 0 ? "Tie" : `${delta > 0 ? "A" : "B"} leads by ${points}`));
  }
  headCard.appendChild(hh);

  const pair = el("div", "compare-head");
  const makeBox = (slotTag, cls, slotState, verdict) => {
    const tone = toneForReward(verdict.reward, verdict.stage);
    const box = el("div", `compare-score-box ${cls}`);
    const name = slotState?.label || slotState?.model?.name || "—";
    const lbl = el("div", "compare-model-label", `${slotTag}: ${name}`);
    lbl.title = name;
    box.appendChild(lbl);
    box.appendChild(
      el("div", `score-big ${tone}`, scoreText(verdict))
    );
    box.appendChild(
      el(
        "div",
        "score-sub",
        !verdict.hasRun
          ? "No run of this task"
          : verdict.stage === "prefilter"
            ? "Rejected before scoring"
            : rewardText(verdict)
      )
    );
    return box;
  };
  pair.appendChild(makeBox("A", "slot-a", slotA, vA));
  pair.appendChild(makeBox("B", "slot-b", slotB, vB));
  headCard.appendChild(pair);

  const alerts = el("div", "alert-list");
  for (const flag of vA.telekinesisFlags) {
    alerts.appendChild(el("div", "alert-item warn", `[A] CONTACT: ${flag}`));
  }
  for (const flag of vB.telekinesisFlags) {
    alerts.appendChild(el("div", "alert-item warn", `[B] CONTACT: ${flag}`));
  }
  for (const fail of vA.failures) {
    alerts.appendChild(el("div", "alert-item", `[A] PREFILTER: ${fail}`));
  }
  for (const fail of vB.failures) {
    alerts.appendChild(el("div", "alert-item", `[B] PREFILTER: ${fail}`));
  }
  if (alerts.childNodes.length > 0) {
    headCard.appendChild(alerts);
  }
  container.appendChild(headCard);

  // Rubric Compare Table
  const rCard = el("div", "card");
  rCard.appendChild(el("h3", "card-title", "Points by criterion"));
  const rTable = el("table", "compare-table");
  const rHead = document.createElement("thead");
  const rHeadRow = document.createElement("tr");
  rHeadRow.appendChild(el("th", "", "Criterion"));
  rHeadRow.appendChild(el("th", "", "A"));
  rHeadRow.appendChild(el("th", "", "B"));
  rHead.appendChild(rHeadRow);
  rTable.appendChild(rHead);

  const rBody = document.createElement("tbody");
  for (const item of RUBRIC_ITEMS) {
    const tr = document.createElement("tr");
    tr.appendChild(el("td", "", item.label));
    const sA = vA.evalMap ? `${vA.evalMap[item.key]}/${vA.maxPoints[item.key]}` : "—";
    const sB = vB.evalMap ? `${vB.evalMap[item.key]}/${vB.maxPoints[item.key]}` : "—";
    tr.appendChild(el("td", "num", sA));
    tr.appendChild(el("td", "num", sB));
    rBody.appendChild(tr);
  }
  rTable.appendChild(rBody);
  rCard.appendChild(rTable);
  container.appendChild(rCard);

  // Telemetry Diff Table
  const tCard = el("div", "card");
  tCard.appendChild(el("h3", "card-title", "Measurements"));
  const tTable = el("table", "compare-table");
  const tHead = document.createElement("thead");
  const tHeadRow = document.createElement("tr");
  tHeadRow.appendChild(el("th", "", "Metric"));
  tHeadRow.appendChild(el("th", "", "A"));
  tHeadRow.appendChild(el("th", "", "B"));
  tHead.appendChild(tHeadRow);
  tTable.appendChild(tHead);

  const sA = slotA?.telemetry?.summary || {};
  const sB = slotB?.telemetry?.summary || {};
  const rows = [
    ["Frames that clip", (_s, slot) => String(slot.judgeReport?.clipping?.frames.length ?? "—")],
    ["Deepest overlap", (_s, slot) => (slot.judgeReport?.clipping ? `${slot.judgeReport.clipping.deepest_mm.toFixed(1)} mm` : "—")],
    ["Slide travel", (s) => fmtMm(s.max_slide_travel_m)],
    ["Magazine pulled out", (s) => fmtMm(s.max_mag_extract_m)],
    ["Trigger pull", (s) => fmtDeg(s.max_trigger_pull_deg)],
    ["Off the idle pose at the end", (s) => `${fmtMm(s.idle_return_max_pos_err_m)} / ${fmtDeg(s.idle_return_max_rot_err_deg)}`],
    ["Largest wrist bend", (_s, slot) => fmtDeg(slot.judgeReport?.anatomy?.max_wrist_bend_deg)],
  ];
  const tBody = document.createElement("tbody");
  for (const [label, fn] of rows) {
    const tr = document.createElement("tr");
    tr.appendChild(el("td", "", label));
    tr.appendChild(el("td", "num", slotA?.run ? fn(sA, slotA) : "—"));
    tr.appendChild(el("td", "num", slotB?.run ? fn(sB, slotB) : "—"));
    tBody.appendChild(tr);
  }
  tTable.appendChild(tBody);
  tCard.appendChild(tTable);
  container.appendChild(tCard);

  // X-Ray Modal Triggers
  const xCard = el("div", "card");
  xCard.appendChild(el("h3", "card-title", "X-Ray Inspection"));
  const xActions = el("div", "card-actions");
  const btnA = el("button", "ctrl-btn", "Open A X-Ray");
  btnA.type = "button";
  btnA.disabled = !safeRelativeUrl(slotA?.run?.paths?.xray_contact_sheet);
  btnA.addEventListener("click", () => onOpenXray("a", "sheet"));
  const btnB = el("button", "ctrl-btn", "Open B X-Ray");
  btnB.type = "button";
  btnB.disabled = !safeRelativeUrl(slotB?.run?.paths?.xray_contact_sheet);
  btnB.addEventListener("click", () => onOpenXray("b", "sheet"));
  xActions.appendChild(btnA);
  xActions.appendChild(btnB);
  xCard.appendChild(xActions);
  container.appendChild(xCard);
}
