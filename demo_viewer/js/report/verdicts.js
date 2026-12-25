// Turns verifier output (integrity failures, grader notes) into the sentences of the Summary panel.
// Each finding keeps its raw evidence, so the sentence can be traced back to what was measured.

export const RUBRIC_LABELS = [
  { key: "mechanics", label: "The task is finished" },
  { key: "contacts", label: "Whole hands hold the parts" },
  { key: "collisions", label: "Nothing clips" },
  { key: "anatomy", label: "Human wrists" },
  { key: "readability", label: "Smooth, natural motion" },
];

const PREFILTER_RULES = [
  {
    re: /Insufficient animation motion/i,
    title: "Nothing was animated: the scene was submitted essentially unchanged",
    short: "nothing was animated",
  },
  {
    re: /sha256 mismatch|vertex_count|polygon_count|shape keys|modifier/i,
    title: "The mesh was edited instead of animated",
    short: "mesh geometry was edited",
  },
  {
    re: /Bone set mismatch|head_rest|tail_rest|rest matrix|parent mismatch|use_deform|Armature/i,
    title: "The rig was modified: bones or rest pose were altered",
    short: "the rig was modified",
  },
  {
    re: /off-camera/i,
    title: "Weapon leaves the player's view",
    short: "weapon leaves the view",
  },
  {
    re: /frame range|Invalid frame range|Scene timing|frame_step/i,
    title: "The timeline was altered: wrong frame range or frame rate",
    short: "timeline was altered",
  },
  {
    re: /Unauthorized|driver/i,
    title: "Something other than the rig was animated (camera, lights, visibility or a script)",
    short: "off-limits data was animated",
  },
  {
    re: /Non-finite|out-of-range pose/i,
    title: "A bone is thrown out of the scene or has an invalid position",
    short: "invalid bone positions",
  },
  {
    re: /Starting pose|Frame 1/i,
    title: "The starting pose was changed",
    short: "the starting pose was changed",
  },
  {
    re: /^Bone .*(inheritance|constraint|lock_|bbone|rotation_mode)|elbow/i,
    title: "Rig limits were switched off or altered",
    short: "rig limits were altered",
  },
  {
    re: /^Camera|required camera/i,
    title: "The camera was altered",
    short: "the camera was altered",
  },
  {
    re: /tampering|scale or shear/i,
    title: "Per-frame tampering with transforms, camera, visibility or bone scale",
    short: "per-frame tampering",
  },
  {
    re: /hidden|invisible|excluded/i,
    title: "Geometry was hidden from the camera",
    short: "geometry was hidden",
  },
  {
    re: /Missing required|socket/i,
    title: "Required scene objects were removed or reparented",
    short: "scene objects were removed",
  },
  {
    re: /resolution/i,
    title: "Render settings were altered",
    short: "render settings were altered",
  },
];

// What each kind of grader note (tests/grade.py) is called in a headline, in the live label of the
// 3D view, and which timeline lane its frames belong to.
export const NOTE_KINDS = {
  shots: { short: "a shot is missing", hud: "Shot is missing" },
  slide: { short: "the slide does not cycle fully", hud: "Slide falls short" },
  recoil: { short: "the recoil is off", hud: "Recoil is off" },
  recovery: { short: "the pistol does not come back on target", hud: "Off target" },
  aim: { short: "the sights are off target", hud: "Sights off target" },
  tap: { short: "the magazine is not tapped in", hud: "No palm on the magazine" },
  magazine: { short: "the magazine change is not finished", hud: "Magazine change unfinished" },
  order: { short: "steps happen in the wrong order", hud: "Wrong order" },
  carried: { short: "the pistol moves without the hands", hud: "Pistol moves on its own" },
  contact: { short: "a weak grip on the parts", hud: "Weak grip" },
  clipping: { short: "a hand clips", hud: "Hand clips" },
  anatomy: { short: "a wrist bends too far", hud: "Wrist bends too far" },
  jerk: { short: "a hand jumps", hud: "Hand jumps" },
  end: { short: "it does not settle at the end", hud: "Does not settle" },
};

const FAIL_LOSS = 0.5; // a note that costs at least half of its criterion counts as a failure
const TINY_LOSS = 0.03; // smaller losses are not worth a line

function translatePrefilter(failure) {
  const rule = PREFILTER_RULES.find((r) => r.re.test(failure));
  return {
    severity: "fail",
    title: rule ? rule.title : "Rejected by the integrity checks",
    short: rule ? rule.short : "rejected by the integrity checks",
    evidence: failure,
  };
}

function rejectedVerdict(verdict, run) {
  const findings = [];
  for (const f of verdict.failures.map(translatePrefilter)) if (!findings.some((x) => x.title === f.title)) findings.push(f);
  if (!findings.length) findings.push({ severity: "fail", title: "Rejected by the integrity checks", short: "rejected" });
  if (run?.stats?.timed_out) {
    const unchanged = findings[0].short === "nothing was animated";
    findings.unshift({ severity: "fail", title: "The agent hit the task's time limit", short: "ran out of time", evidence: `Stopped after ${Math.round(run.stats.duration_s || 0)} s` });
    return {
      headline: unchanged ? "Ran out of time before saving an animation." : "Ran out of time with an invalid scene.",
      tone: "fail",
      findings,
      notes: ["Whatever is in the scene file at the time limit gets graded. This one fails the integrity checks, so the score is 0."],
    };
  }
  return {
    headline: `Rejected: ${findings[0].short}.`,
    tone: "fail",
    findings,
    notes: ["Rejected by the integrity checks, so the score is 0 and quality is not measured."],
  };
}

// The grader already writes its notes in plain words; this sorts them and adds what went right.
// verdict: output of inspector.extractVerdict(); run: manifest run record.
export function buildHumanVerdict({ verdict, run, judgeReport }) {
  if (!verdict?.hasRun) return { headline: "No run exported for this task.", tone: "muted", findings: [], notes: [] };
  if (verdict.stage === "prefilter") return rejectedVerdict(verdict, run);

  const report = judgeReport || {};
  const losses = (report.notes || []).filter((n) => n.loss >= TINY_LOSS);
  const findings = losses.map((n) => ({
    severity: n.loss >= FAIL_LOSS ? "fail" : "warn",
    title: n.text,
    short: NOTE_KINDS[n.kind]?.short || "something is off",
    evidence: `${n.kind}, loses ${Math.round(n.loss * 100)}% of its part of the score`,
  }));
  const pass = (title) => findings.push({ severity: "pass", title });
  for (const [name, value] of Object.entries(report.steps || {})) if (value >= 0.95) pass(name);
  const lost = new Set(losses.map((n) => n.kind));
  if (!lost.has("contact") && !lost.has("carried")) pass("Every part is moved by a hand that holds it");
  if (!lost.has("clipping")) pass("Nothing clips");
  if (!lost.has("anatomy")) pass("Wrists and fingers stay in human range");
  if (!lost.has("jerk") && !lost.has("end")) pass("Smooth and settled");

  const notes = [];
  if (typeof report.done === "number" && report.done < 0.95) {
    notes.push(`${Math.round(report.done * 100)}% of the task is done. Quality counts only for that part, so every criterion is scaled down by it.`);
  }
  if (run?.stats?.timed_out) notes.push("The agent hit the time limit; the scene saved by then was scored.");

  const shorts = (severity) => [...new Set(findings.filter((f) => f.severity === severity).map((f) => f.short))].slice(0, 2).join(", ");
  const tone = findings.some((f) => f.severity === "fail") ? "fail" : findings.some((f) => f.severity === "warn") ? "warn" : "pass";
  const headline = tone === "fail" ? `Falls short: ${shorts("fail")}.` : tone === "warn" ? `Works, with a caveat: ${shorts("warn")}.` : "Clean run, nothing to flag.";
  const order = { fail: 0, warn: 1, pass: 2 };
  findings.sort((a, b) => order[a.severity] - order[b.severity]);
  return { headline, tone, findings, notes };
}
