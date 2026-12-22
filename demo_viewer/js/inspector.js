// Pure DOM inspector builder (zero innerHTML with untrusted/JSON strings).

const RUBRIC_ITEMS = [
  { key: "mechanics", code: "M", label: "Mechanics" },
  { key: "contacts", code: "C", label: "Contacts" },
  { key: "collisions", code: "Col", label: "Collisions" },
  { key: "anatomy", code: "A", label: "Anatomy" },
  { key: "readability", code: "R", label: "Readability" },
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
          ? "vlm_judge"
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

export function renderInspectorSingle(container, slotState, currentFrame, onOpenXray, tierId = null) {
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
  } else if (verdict.stage === "vlm_judge") {
    const judgeTag = verdict.modelLabel ? `${verdict.modelLabel}` : "Grader";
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
  rh.appendChild(el("h3", "card-title", "5-Point Rubric (M / C / Col / A / R)"));
  rubricCard.appendChild(rh);

  if (verdict.evalMap) {
    const rlist = el("div", "rubric-list");
    for (const item of RUBRIC_ITEMS) {
      const score = Number(verdict.evalMap[item.key] ?? 0);
      const reason = verdict.evalMap[`${item.key}_reason`] || "";
      const row = el("div", "rubric-item");
      const top = el("div", "rubric-top");
      top.appendChild(el("span", "", `${item.code} · ${item.label}`));
      top.appendChild(el("span", "rubric-score", `${score} / 2`));
      row.appendChild(top);

      const bar = el("div", "rubric-bar");
      const fill = el("div", `rubric-fill s${Math.max(0, Math.min(2, Math.round(score)))}`);
      fill.style.width = `${Math.max(0, Math.min(100, (score / 2) * 100))}%`;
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
  th.appendChild(el("h3", "card-title", "Telemetry Summary"));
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

  const colFrames = Number(summary.frames_with_collisions ?? 0);
  const maxPolys = Number(summary.max_colliding_polygons ?? 0);
  const slideM = Number(summary.max_slide_travel_m ?? 0);
  const magM = Number(summary.max_mag_extract_m ?? 0);
  const magOffM = Number(summary.max_mag_off_axis_m ?? 0);
  const trigDeg = Number(summary.max_trigger_pull_deg ?? 0);
  const idleErrM = Number(summary.idle_return_max_pos_err_m ?? 0);
  const idleRotDeg = Number(summary.idle_return_max_rot_err_deg ?? 0);
  const wristViol = Number(summary.frames_with_wrist_overbend ?? 0);
  const isTier1 =
    tierId === "tier1_trigger_discipline" ||
    (!tierId && Boolean(slotState.run?.paths?.glb?.includes("tier1_trigger_discipline")));
  const colTone = maxPolys === 0 ? "ok" : maxPolys <= 30 ? "warn" : "danger";
  const colFramesTone = colFrames === 0 ? "ok" : maxPolys <= 30 ? "warn" : "danger";

  const grid = el("div", "metrics-grid");
  grid.appendChild(buildMetricBox("Collision Frames", String(colFrames), colFramesTone));
  grid.appendChild(buildMetricBox("Max Col. Polygons", String(maxPolys), colTone));
  if (typeof summary.max_hand_weapon_depth_m === "number") {
    grid.appendChild(buildMetricBox("Max Depth In Weapon", fmtMm(summary.max_hand_weapon_depth_m)));
  }
  grid.appendChild(buildMetricBox("Slide Travel", fmtMm(slideM)));
  grid.appendChild(buildMetricBox("Mag Extract", fmtMm(magM)));
  grid.appendChild(buildMetricBox("Mag Off-Axis", fmtMm(magOffM), magOffM > 0.02 ? "warn" : "ok"));
  grid.appendChild(buildMetricBox("Trigger Pull", fmtDeg(trigDeg)));
  if (isTier1) {
    const framesArr = Array.isArray(telem?.frames) ? telem.frames : [];
    const lastFrame = framesArr.length > 0 ? framesArr[framesArr.length - 1] : null;
    const endGripM = lastFrame?.contacts?.left_hand_to_grip_m;
    const hasGrip = typeof endGripM === "number" && !Number.isNaN(endGripM);
    grid.appendChild(
      buildMetricBox(
        "Support Grip (End)",
        hasGrip ? fmtMm(endGripM) : "—",
        hasGrip ? (endGripM <= 0.0706 ? "ok" : "warn") : ""
      )
    );
  } else {
    const idleTone =
      idleErrM <= 0.005 && idleRotDeg <= 3.0
        ? "ok"
        : idleErrM <= 0.025 && idleRotDeg <= 15.0
          ? "warn"
          : "danger";
    grid.appendChild(
      buildMetricBox("Idle Return Err", `${fmtMm(idleErrM)} / ${fmtDeg(idleRotDeg)}`, idleTone)
    );
  }
  grid.appendChild(
    buildMetricBox("Wrist Overbend", `${wristViol} f`, wristViol > 0 ? "warn" : "ok")
  );
  telemCard.appendChild(grid);

  const live = getFrameTelemetry(telem, currentFrame);
  if (live) {
    const strip = el("div", "live-strip");
    const cPolys = Number(live.collisions?.total_colliding_polygons ?? 0);
    const cell1 = el("div", "live-cell", `F${live.frame} Polys`);
    cell1.appendChild(el("strong", cPolys === 0 ? "" : cPolys <= 30 ? "warn" : "danger", String(cPolys)));
    strip.appendChild(cell1);

    const cell2 = el("div", "live-cell", "Idx → Trig");
    cell2.appendChild(el("strong", "", fmtMm(live.contacts?.index_to_trigger_m)));
    strip.appendChild(cell2);

    const showGripLive = isTier1 && typeof live.contacts?.left_hand_to_grip_m === "number";
    const cell3 = el("div", "live-cell", showGripLive ? "LH → Grip" : "LH → Mag");
    cell3.appendChild(
      el("strong", "", fmtMm(showGripLive ? live.contacts.left_hand_to_grip_m : live.contacts?.left_hand_to_mag_m))
    );
    strip.appendChild(cell3);

    const cell4 = el("div", "live-cell", "Slide / Mag");
    cell4.appendChild(
      el(
        "strong",
        "",
        `${Math.round((live.mechanics?.slide_travel_m || 0) * 1000)}/${Math.round((live.mechanics?.mag_axis_disp_m || 0) * 1000)}mm`
      )
    );
    strip.appendChild(cell4);

    const cell5 = el("div", "live-cell", "Trig / Recoil");
    cell5.appendChild(
      el(
        "strong",
        "",
        `${(live.mechanics?.trigger_pull_deg || 0).toFixed(0)}°/${(live.mechanics?.recoil_pitch_deg || 0).toFixed(0)}°`
      )
    );
    strip.appendChild(cell5);

    const cell6 = el("div", "live-cell", "Wrist L/R");
    cell6.appendChild(
      el(
        "strong",
        "",
        `${Math.round(live.anatomy?.wrist_bend_deg?.L || 0)}°/${Math.round(live.anatomy?.wrist_bend_deg?.R || 0)}°`
      )
    );
    strip.appendChild(cell6);

    telemCard.appendChild(strip);
  }
  container.appendChild(telemCard);

  // 4) X-Ray Card
  container.appendChild(buildXraySection(slotState, onOpenXray, "a"));
}

export function renderInspectorCompare(container, slotA, slotB, onOpenXray, tierId = null) {
  clear(container);
  const vA = extractVerdict(slotA);
  const vB = extractVerdict(slotB);

  // Score Header Card
  const headCard = el("div", "card");
  const hh = el("div", "card-header");
  hh.appendChild(el("h3", "card-title", "Score, A next to B"));
  if (typeof vA.totalScore === "number" && typeof vB.totalScore === "number") {
    const delta = vA.totalScore - vB.totalScore;
    const points = `${Math.abs(delta)} point${Math.abs(delta) === 1 ? "" : "s"}`;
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
  rCard.appendChild(el("h3", "card-title", "Rubric Comparison (0–2)"));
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
    tr.appendChild(el("td", "", `${item.code} · ${item.label}`));
    const sA = vA.evalMap ? `${vA.evalMap[item.key]}/2` : "—";
    const sB = vB.evalMap ? `${vB.evalMap[item.key]}/2` : "—";
    tr.appendChild(el("td", "num", sA));
    tr.appendChild(el("td", "num", sB));
    rBody.appendChild(tr);
  }
  rTable.appendChild(rBody);
  rCard.appendChild(rTable);
  container.appendChild(rCard);

  // Telemetry Diff Table
  const tCard = el("div", "card");
  tCard.appendChild(el("h3", "card-title", "Telemetry Comparison"));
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
  const isTier1 =
    tierId === "tier1_trigger_discipline" ||
    (!tierId &&
      Boolean(
        slotA?.run?.paths?.glb?.includes("tier1_trigger_discipline") ||
          slotB?.run?.paths?.glb?.includes("tier1_trigger_discipline")
      ));
  const rows = [
    ["Collision frames", (s) => (s.frames_with_collisions ?? "—").toString()],
    ["Max col. polygons", (s) => (s.max_colliding_polygons ?? "—").toString()],
    ["Max depth in weapon", (s) => fmtMm(s.max_hand_weapon_depth_m)],
    ["Slide travel", (s) => fmtMm(s.max_slide_travel_m)],
    ["Mag extract", (s) => fmtMm(s.max_mag_extract_m)],
    ["Trigger pull", (s) => fmtDeg(s.max_trigger_pull_deg)],
    [
      "Idle return err",
      (s) =>
        isTier1
          ? "N/A (one-way)"
          : `${fmtMm(s.idle_return_max_pos_err_m)} / ${fmtDeg(s.idle_return_max_rot_err_deg)}`,
    ],
    ["Wrist overbend", (s) => `${s.frames_with_wrist_overbend ?? 0} f`],
    ["Contact problems", (_s, v) => String(v.telekinesisFlags.length)],
  ];
  const tBody = document.createElement("tbody");
  for (const [label, fn] of rows) {
    const tr = document.createElement("tr");
    tr.appendChild(el("td", "", label));
    tr.appendChild(el("td", "num", slotA?.run ? fn(sA, vA) : "—"));
    tr.appendChild(el("td", "num", slotB?.run ? fn(sB, vB) : "—"));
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
