// Translates raw verifier output (prefilter failures, telekinesis flags, telemetry)
// into plain-language findings. Each finding keeps its raw evidence string so the
// human sentence can always be traced back to what the verifier measured.

import { fmtDeg, fmtDistanceMm, plural } from "./dom.js";

export const RUBRIC_LABELS = [
  { key: "mechanics", label: "Weapon parts move correctly" },
  { key: "contacts", label: "Hands touch what they move" },
  { key: "collisions", label: "No interpenetration" },
  { key: "anatomy", label: "Natural joints" },
  { key: "readability", label: "Readable from the player's view" },
];

const MESH_NAMES = {
  mesh_hand_L: "left hand",
  mesh_hand_R: "right hand",
  mesh_wpn_frame: "frame",
  mesh_wpn_slide: "slide",
  mesh_wpn_mag: "magazine",
  mesh_wpn_trigger: "trigger",
};

const BONE_NAMES = {
  "hand_ik.L": "Left hand",
  "hand_ik.R": "Right hand",
  wpn_root: "Weapon",
  wpn_slide: "Slide",
  wpn_mag: "Magazine",
  wpn_trigger: "Trigger",
};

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

function parseKv(text) {
  const out = {};
  const re = /([a-z_]+)=(-?\d+(?:\.\d+)?)/gi;
  let m;
  while ((m = re.exec(text)) !== null) out[m[1]] = Number(m[2]);
  return out;
}

// Every contact flag the grader can raise (tests/vlm_judge.py -> KNOWN_FLAG_PREFIXES).
// `title` gets the numbers parsed from the flag; `hud` is the short live label in the 3D view.
export const CONTACT_KINDS = {
  telekinetic_trigger: {
    hud: "Trigger moves on its own",
    short: "trigger moves on its own",
    title: (kv) => `Trigger moves on its own: the index finger is ${fmtDistanceMm(kv.idx_to_trig_mm)} away`,
  },
  telekinetic_magazine: {
    hud: "Magazine not held",
    short: "floating magazine",
    title: (kv) =>
      kv.slip_mm !== undefined
        ? `Magazine slides through the hand: ${fmtDistanceMm(kv.slip_mm)} in one frame`
        : `Floating magazine: it moves ${fmtDistanceMm(kv.mag_mm)} while no hand holds it`,
  },
  telekinetic_slide_rack: {
    hud: "Slide moves on its own",
    short: "slide racks itself",
    title: (kv) =>
      kv.hand_follow_pct !== undefined
        ? "Slide racks itself: the left hand stays put instead of pulling it back"
        : `Slide racks itself: the left hand is ${fmtDistanceMm(kv.lh_to_slide_mm)} from the rear of the slide`,
  },
  floating_weapon: {
    hud: "Pistol hangs in the air",
    short: "pistol hangs in the air",
    title: (kv) => `Pistol hangs in the air: the firing hand is ${fmtDistanceMm(kv.rh_drift_mm)} off the grip`,
  },
  support_hand_off: {
    hud: "Support hand off the grip",
    short: "support hand lets go",
    title: (kv) => `Support hand lets go while firing: ${fmtDistanceMm(kv.lh_drift_mm)} off the grip`,
  },
  recoil_not_tracked: {
    hud: "Hands don't follow the recoil",
    short: "hands ignore the recoil",
    title: (kv) => `Hands don't follow the recoil: the pistol kicks ${fmtDeg(kv.weapon_deg)}, a hand stays ${fmtDeg(kv.hand_lag_deg)} behind`,
  },
  hand_teleport: {
    hud: "Hand jumps",
    short: "a hand teleports",
    title: (kv) => `A hand teleports: it jumps ${fmtDistanceMm(kv.step_mm)} between two frames`,
  },
};

function translateContactFlag(flag) {
  const head = /^([a-z_]+):\s*(\d+)\s*frame/i.exec(flag);
  const kind = CONTACT_KINDS[head?.[1]];
  if (!kind) return { severity: "fail", title: "A weapon part moves without being touched", short: "parts move without contact", evidence: flag };
  return { severity: "fail", title: `${kind.title(parseKv(flag))} (${plural(Number(head[2]), "frame")})`, short: kind.short, evidence: flag };
}

// Timing and form problems the grader states only in its rubric reasons.
const REASON_RULES = [
  {
    re: /Out-of-order phase timing/,
    title: () => "Wrong order: the slide or the recoil moves before the trigger is pulled",
    short: "steps happen in the wrong order",
  },
  {
    re: /Out-of-order reload/,
    title: () => "Wrong order: the slide must be racked after the magazine is back in and stays in",
    short: "steps happen in the wrong order",
  },
  { re: /Cycle not finished on the last frame \(([^)]+)\)/, title: (m) => `The cycle is not finished at the end: ${m[1]}`, short: "the cycle is not finished" },
  { re: /Uncontrolled recoil \(weapon tilts (\d+)deg/, title: (m) => `Recoil is out of control: the pistol tips ${m[1]}°`, short: "recoil out of control" },
  { re: /Index finger is not straight at the end \(curl (\d+)deg/, title: (m) => `Index finger ends curled by ${m[1]}° instead of straight along the frame`, short: "index finger not straight" },
  { re: /Grip never settles: a hand still moves (\d+) mm/, title: (m) => `The grip never settles: a hand still moves ${m[1]} mm into the last frame`, short: "grip never settles" },
];

function reasonFindings(evalMap) {
  const text = `${evalMap?.mechanics_reason || ""} ${evalMap?.readability_reason || ""}`;
  return REASON_RULES.flatMap((rule) => {
    const m = rule.re.exec(text);
    return m ? [{ severity: "warn", title: rule.title(m), short: rule.short, evidence: m[0] }] : [];
  });
}

function translatePrefilter(failure) {
  const rule = PREFILTER_RULES.find((r) => r.re.test(failure));
  let title = rule ? rule.title : "Rejected by the deterministic checks";
  const off = /off-camera in (\d+) frame/i.exec(failure);
  if (off) title = `${title} in ${plural(Number(off[1]), "frame")}`;
  return { severity: "fail", title, short: rule ? rule.short : "rejected by deterministic checks", evidence: failure };
}

function worstCollisionPair(telemetry, worstFrame) {
  const frames = Array.isArray(telemetry?.frames) ? telemetry.frames : [];
  const frame =
    frames.find((f) => Number(f.frame) === Number(worstFrame)) ||
    frames.reduce(
      (best, f) =>
        Number(f.collisions?.total_colliding_polygons ?? 0) > Number(best?.collisions?.total_colliding_polygons ?? -1)
          ? f
          : best,
      null
    );
  const pairs = frame?.collisions?.nonzero_pairs || {};
  let top = null;
  for (const [key, count] of Object.entries(pairs)) {
    if (!top || Number(count) > top.count) top = { key, count: Number(count) };
  }
  if (!top) return { frame: frame?.frame ?? worstFrame, a: null, b: null };
  let [ma, mb] = top.key.split("__");
  // Read naturally: the hand is the subject ("left hand ↔ frame").
  if (/^mesh_hand_/.test(mb) && !/^mesh_hand_/.test(ma)) [ma, mb] = [mb, ma];
  return { frame: frame?.frame ?? worstFrame, a: ma, b: mb };
}

// Bands mirror the geometry grader (tests/vlm_judge.py -> _collision_check) through
// report_config.json -> verdict_rules.collision_severity.
function collisionFinding(summary, telemetry, rules, check) {
  const polys = Number(summary.max_colliding_polygons ?? 0);
  const nFrames = Number(summary.frames_with_collisions ?? 0);
  const depthMm = Math.max(Number(check?.max_depth_mm ?? 0), Number(check?.max_sweep_depth_mm ?? 0));
  if (check ? check.band === 2 : polys <= 0 && nFrames <= 0) return null;
  const cfg = rules?.collision_severity || {};
  const minor = Number(cfg.minor_max_polys ?? 30);
  const severePeak = Number(cfg.severe_max_polys ?? 80);
  const sustained = Number(cfg.severe_sustained_frame_ratio ?? 0.3);
  const frames = Array.isArray(telemetry?.frames) ? telemetry.frames : [];
  const heavy = frames.filter((f) => Number(f.collisions?.total_colliding_polygons ?? 0) > minor).length;
  const severe = check ? Boolean(check.severe) : polys >= severePeak || (frames.length > 0 && heavy / frames.length > sustained);
  const graze = check ? check.band === 1 : polys <= minor;

  const { frame, a, b } = worstCollisionPair(telemetry, summary.worst_collision_frame);
  const isHand = (m) => m === "mesh_hand_L" || m === "mesh_hand_R";
  const handHand = isHand(a) && isHand(b);
  const pairText = a && b ? ` (${MESH_NAMES[a] || a} ↔ ${MESH_NAMES[b] || b})` : "";
  const frameText = frame ? ` at frame ${frame}` : "";
  const evidence =
    `Peak ${polys} polygons · ${plural(nFrames, "frame")}${frame ? ` · worst at F${frame}` : ""}` +
    (depthMm > 0 ? ` · deepest overlap ${depthMm.toFixed(1)} mm` : "") +
    (graze ? ` (≤ ${minor} graze band)` : severe ? ` (severe: ≥ ${severePeak} or > ${Math.round(sustained * 100)}% of frames > ${minor})` : "");
  if (graze) {
    return {
      severity: "warn",
      title: `Light graze: at most ${polys} polygons touch${pairText} over ${plural(nFrames, "frame")}`,
      short: "light graze",
      evidence,
    };
  }
  if (!severe && polys <= minor) {
    return {
      severity: "fail",
      title: `Hand sinks ${depthMm.toFixed(0)} mm into the weapon${pairText}`,
      short: "hand sinks into the weapon",
      evidence,
    };
  }
  if (severe) {
    return {
      severity: "fail",
      title: handHand
        ? `Hands pass through each other: ${polys} polygons intersect over ${plural(nFrames, "frame")}`
        : `Hand passes through the weapon: ${polys} polygons intersect over ${plural(nFrames, "frame")}${pairText}`,
      short: handHand ? "hands pass through each other" : "hand passes through the weapon",
      evidence,
    };
  }
  return {
    severity: "fail",
    title: handHand
      ? `Hands clip into each other: ${polys} polygons intersect${frameText}`
      : `Hand clips into the weapon: ${polys} polygons intersect${frameText}${pairText}`,
    short: handHand ? "hands clip into each other" : "hand clips into the weapon",
    evidence,
  };
}

function idleReturnFinding(summary, tierId, rules) {
  const cfg = rules?.idle_return;
  // Tier 1 is a one-way transition (unsafe pose -> safe grip); only cyclic tiers return to idle.
  if (!cfg || !Array.isArray(cfg.tiers) || !cfg.tiers.includes(tierId)) return null;
  const posMm = Number(summary.idle_return_max_pos_err_m ?? NaN) * 1000;
  const rotDeg = Number(summary.idle_return_max_rot_err_deg ?? NaN);
  if (!Number.isFinite(posMm) && !Number.isFinite(rotDeg)) return null;
  const posOk = Number(cfg.max_pos_err_mm ?? 5);
  const posWarn = Number(cfg.warn_pos_err_mm ?? 25);
  const rotOk = Number(cfg.max_rot_err_deg ?? 3);
  const rotWarn = Number(cfg.warn_rot_err_deg ?? 15);
  const posVal = Number.isFinite(posMm) ? posMm : 0;
  const rotVal = Number.isFinite(rotDeg) ? rotDeg : 0;
  if (posVal <= posOk && rotVal <= rotOk) {
    return {
      severity: "pass",
      title: "Returns cleanly to the starting grip",
    };
  }
  let worstBone = null;
  let worstErr = -1;
  for (const [bone, err] of Object.entries(summary.idle_return_by_bone || {})) {
    const e = Number(err?.pos_err_m ?? 0) * 1000 + Number(err?.rot_err_deg ?? 0);
    if (e > worstErr) {
      worstErr = e;
      worstBone = bone;
    }
  }
  const who = BONE_NAMES[worstBone] || "The rig";
  const severe = posVal > posWarn || rotVal > rotWarn;
  return {
    severity: severe ? "fail" : "warn",
    title: `Doesn't return to the starting pose: ${who.toLowerCase()} ends ${fmtDistanceMm(posVal)} / ${fmtDeg(rotVal)} off`,
    short: "doesn't return to the starting pose",
    evidence: `${posVal.toFixed(1)} mm / ${rotVal.toFixed(1)}° off${worstBone ? ` on ${who.toLowerCase()}` : ""} (limit ${posOk} mm / ${rotOk}°)`,
  };
}

function tier1GripFinding(telemetry, tierId, rules, check) {
  const cfg = rules?.tier1_grip;
  if (tierId !== "tier1_trigger_discipline" || !cfg || !cfg.contact_metric) return null;
  const exp = rules?.tier_expectations?.[tierId] || {};
  const frames = Array.isArray(telemetry?.frames) ? telemetry.frames : [];
  const first = frames[0];
  const last = frames[frames.length - 1];
  const raw = last?.contacts?.[cfg.contact_metric];
  if (typeof raw !== "number") return null; // metric not exported yet: skip silently
  const startRaw = first?.contacts?.[cfg.contact_metric];
  const mm = raw * 1000;
  const startMm = typeof startRaw === "number" ? startRaw * 1000 : null;
  // Same rule as vlm_judge.py `support_grip` (task_rubric.json): the metric is measured from the
  // hand bone head, so even the rig's correct seated grip reads `reference_mm`, not 0.
  const ref = Number(cfg.reference_mm ?? 0);
  const maxMm = Number(cfg.max_final_mm ?? ref + Number(cfg.tolerance_mm ?? 0));
  const minApproach = Number(exp.min_grip_approach_mm ?? 10);
  const maxRetreat = Number(exp.max_grip_retreat_mm ?? 10);
  const evidence =
    `${mm.toFixed(1)} mm at F${last.frame} · limit ${maxMm.toFixed(1)} mm` +
    (ref ? ` (seated reference ${ref.toFixed(1)} mm)` : "") +
    (startMm !== null ? ` · started at ${startMm.toFixed(1)} mm` : "");
  if (startMm !== null && mm > startMm + maxRetreat) {
    return {
      severity: "fail",
      title: `Left hand moved away from the grip (${fmtDistanceMm(startMm)} → ${fmtDistanceMm(mm)})`,
      short: "support hand abandoned grip",
      evidence,
    };
  }
  if (mm <= maxMm && check && check.pose_ok === false) {
    const off = check.end_offset_mm;
    const deg = check.end_offset_deg;
    const wrongPose = off > check.max_offset_mm || deg > check.max_offset_deg;
    return {
      severity: "warn",
      title: wrongPose
        ? `Left hand is near the grip but not in a two-handed hold (${fmtDistanceMm(off)} / ${fmtDeg(deg)} off)`
        : "Left hand only snaps into the grip on the last frame",
      short: "support hand misses the grip",
      evidence: `${evidence} · pose off by ${off} mm / ${deg}° (limit ${check.max_offset_mm} mm / ${check.max_offset_deg}°)`,
    };
  }
  if (mm <= maxMm) {
    return { severity: "pass", title: "Left hand ends on the grip" };
  }
  if (startMm !== null && startMm - mm < minApproach) {
    return {
      severity: "fail",
      title: `Left hand never approached the grip (${fmtDistanceMm(startMm)} → ${fmtDistanceMm(mm)})`,
      short: "support hand stayed idle",
      evidence,
    };
  }
  return {
    severity: "warn",
    title: `Left hand stops ${fmtDistanceMm(mm - (ref || 0))} short of the two-handed grip`,
    short: "support hand misses the grip",
    evidence,
  };
}

function mechanicsFindings(summary, telemetry, tierId, rules) {
  const exp = rules?.tier_expectations?.[tierId];
  if (!exp) return [];
  const out = [];
  const frames = Array.isArray(telemetry?.frames) ? telemetry.frames : [];
  const last = frames[frames.length - 1];
  const trig = Number(summary.max_trigger_pull_deg ?? 0);
  const slideMm = Number(summary.max_slide_travel_m ?? 0) * 1000;
  const posRecoil = Number.isFinite(Number(summary.max_pos_recoil_pitch_deg))
    ? Number(summary.max_pos_recoil_pitch_deg)
    : frames.length
      ? Math.max(...frames.map((f) => Number(f.mechanics?.recoil_pitch_deg ?? 0)))
      : Number(summary.max_abs_recoil_pitch_deg ?? 0);
  const magMm = Number(summary.max_mag_extract_m ?? 0) * 1000;
  const magAnyMm = Math.max(
    Math.abs(magMm),
    ...frames.map((f) => Math.hypot(Number(f.mechanics?.mag_axis_disp_m ?? 0), Number(f.mechanics?.mag_off_axis_m ?? 0)) * 1000)
  );
  const magOffMm = Number(summary.max_mag_off_axis_m ?? 0) * 1000;

  if (typeof exp.trigger_max_deg === "number") {
    out.push(
      trig < exp.trigger_max_deg
        ? { severity: "pass", title: "Trigger never moves" }
        : { severity: "fail", title: `Trigger moves during a trigger-discipline task (${fmtDeg(trig)})`, short: "trigger moves", evidence: `Trigger rotated ${trig.toFixed(1)}° (limit < ${exp.trigger_max_deg}°)` }
    );
  }
  if (typeof exp.index_min_clearance_mm === "number" && typeof last?.contacts?.index_to_trigger_m === "number") {
    const endIdxMm = last.contacts.index_to_trigger_m * 1000;
    if (endIdxMm < exp.index_min_clearance_mm) {
      out.push({
        severity: "warn",
        title: `Index finger ends close to the trigger (${fmtDistanceMm(endIdxMm)}, needs ≥ ${exp.index_min_clearance_mm} mm)`,
        short: "index near trigger",
        evidence: `end index_to_trigger=${endIdxMm.toFixed(1)} mm`,
      });
    }
  }
  if (typeof exp.trigger_min_deg === "number" && trig < exp.trigger_min_deg) {
    out.push({ severity: "warn", title: `Trigger is barely pulled (${fmtDeg(trig)})`, short: "trigger not pulled", evidence: `max_trigger_pull=${trig.toFixed(1)}°` });
  }
  if (typeof exp.slide_min_mm === "number" && slideMm < exp.slide_min_mm) {
    out.push({
      severity: "warn",
      title: `Slide doesn't cycle fully (${fmtDistanceMm(slideMm)}, needs ≥ ${exp.slide_min_mm} mm)`,
      short: "slide doesn't cycle",
      evidence: `max_slide_travel=${slideMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.recoil_min_deg === "number" && posRecoil < exp.recoil_min_deg) {
    out.push({
      severity: "warn",
      title: `Little or no upward recoil (${fmtDeg(posRecoil)})`,
      short: "no upward recoil",
      evidence: `max_pos_recoil_pitch=${posRecoil.toFixed(1)}°`,
    });
  }
  if (typeof exp.mag_min_mm === "number" && magMm < exp.mag_min_mm) {
    out.push({
      severity: "warn",
      title: `Magazine isn't pulled clear (${fmtDistanceMm(magMm)} of ≥ ${exp.mag_min_mm} mm)`,
      short: "magazine not pulled clear",
      evidence: `max_mag_extract=${magMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.mag_off_axis_max_mm === "number" && magOffMm > exp.mag_off_axis_max_mm) {
    out.push({
      severity: "warn",
      title: `Magazine drifts off the magwell axis by ${fmtDistanceMm(magOffMm)}`,
      short: "magazine drifts off-axis",
      evidence: `max_mag_off_axis=${magOffMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.max_unwanted_slide_mm === "number" && slideMm > exp.max_unwanted_slide_mm) {
    out.push({
      severity: "warn",
      title: `Slide moves unexpectedly during this task (${fmtDistanceMm(slideMm)})`,
      short: "unexpected slide motion",
      evidence: `max_slide_travel=${slideMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.max_unwanted_mag_mm === "number" && magAnyMm > exp.max_unwanted_mag_mm) {
    out.push({
      severity: "warn",
      title: `Magazine moves unexpectedly during this task (${fmtDistanceMm(magAnyMm)})`,
      short: "unexpected magazine motion",
      evidence: `max_mag_displacement=${magAnyMm.toFixed(1)} mm`,
    });
  }
  if (typeof exp.max_unwanted_trigger_deg === "number" && trig > exp.max_unwanted_trigger_deg) {
    out.push({
      severity: "warn",
      title: `Trigger is pulled unexpectedly during reload (${fmtDeg(trig)})`,
      short: "unexpected trigger pull",
      evidence: `max_trigger_pull=${trig.toFixed(1)}°`,
    });
  }
  return out;
}

// verdict: output of inspector.extractVerdict(); details: { telemetry, ... }; run: manifest run record.
export function buildHumanVerdict({ verdict, telemetry, tierId, run, rules, judge, judgeReport }) {
  const findings = [];
  const notes = [];
  const summary = telemetry?.summary || {};

  if (!verdict?.hasRun) {
    return { headline: "No run exported for this task.", tone: "muted", findings, notes };
  }

  if (verdict.stage === "prefilter") {
    const seen = new Set();
    for (const f of verdict.failures) {
      const t = translatePrefilter(f);
      if (seen.has(t.title)) continue;
      seen.add(t.title);
      findings.push(t);
    }
    if (findings.length === 0) {
      findings.push({ severity: "fail", title: "Rejected by the deterministic checks", short: "rejected", evidence: "prefilter.passed=false" });
    }
    if (run?.stats?.timed_out) {
      const unchanged = findings[0].short === "nothing was animated";
      findings.unshift({
        severity: "fail",
        title: "The agent hit the task's time limit",
        short: "ran out of time",
        evidence: `AgentTimeoutError after ${Math.round(run.stats.duration_s || 0)} s`,
      });
      return {
        headline: unchanged ? "Ran out of time before saving an animation." : "Ran out of time with an invalid scene.",
        tone: "fail",
        findings,
        notes: ["Whatever is in the scene file at the time limit gets graded. This one fails the integrity checks, so the score is 0."],
      };
    }
    notes.push("Rejected by the integrity checks, so the score is fixed at 0 and the rubric is not scored.");
    return {
      headline: `Rejected: ${findings[0].short}.`,
      tone: "fail",
      findings,
      notes,
    };
  }

  for (const flag of verdict.telekinesisFlags) findings.push(translateContactFlag(flag));
  const col = collisionFinding(summary, telemetry, rules, judgeReport?.collision_check);
  if (col) findings.push(col);
  findings.push(...mechanicsFindings(summary, telemetry, tierId, rules));
  findings.push(...reasonFindings(verdict.evalMap));
  const idle = idleReturnFinding(summary, tierId, rules);
  if (idle) findings.push(idle);
  const grip = tier1GripFinding(telemetry, tierId, rules, judgeReport?.support_grip_check);
  if (grip) findings.push(grip);

  const joints = Number(summary.frames_with_joint_violations ?? 0);
  const wrist = Number(summary.frames_with_wrist_overbend ?? 0);
  const twistMax = Number(rules?.contact_integrity?.max_wrist_twist_deg ?? 120);
  const twisted = (telemetry?.frames || []).filter((f) => Math.max(0, ...Object.values(f.anatomy?.wrist_twist_deg || {}).map(Number)) > twistMax).length;
  if (twisted > 0) {
    findings.push({ severity: "warn", title: `Wrist is twisted past ${twistMax}° in ${plural(twisted, "frame")}`, short: "wrist is twisted" });
  }
  if (wrist > 0) {
    findings.push({ severity: "warn", title: `Wrist bends past its anatomical limit in ${plural(wrist, "frame")}`, short: "wrist overbends" });
  }
  if (joints > 0) {
    findings.push({ severity: "warn", title: `Finger joints exceed natural limits in ${plural(joints, "frame")}`, short: "finger joints overbend" });
  }

  if (telemetry?.summary) {
    if (!col) findings.push({ severity: "pass", title: "No hand–weapon intersections in any frame" });
    if (verdict.telekinesisFlags.length === 0) {
      findings.push({ severity: "pass", title: "Weapon parts move only when a hand touches them" });
    }
    if (joints === 0 && wrist === 0 && twisted === 0) {
      findings.push({ severity: "pass", title: "Joints stay within anatomical limits" });
    }
  }

  if (run?.stats?.timed_out) notes.push("The agent hit the time limit; the scene saved by then was scored.");

  const order = { fail: 0, warn: 1, pass: 2 };
  findings.sort((a, b) => order[a.severity] - order[b.severity]);

  const fails = findings.filter((f) => f.severity === "fail");
  const warns = findings.filter((f) => f.severity === "warn");
  let headline;
  let tone;
  if (fails.length) {
    const shorts = [...new Set(fails.map((f) => f.short))].slice(0, 2);
    headline = `Fails: ${shorts.join(", ")}.`;
    tone = "fail";
  } else if (warns.length) {
    headline = `Works, with a caveat: ${[...new Set(warns.map((f) => f.short))].slice(0, 2).join(", ")}.`;
    tone = "warn";
  } else {
    headline = "Clean run, nothing to flag.";
    tone = "pass";
  }

  if (judge?.mode === "dry-run") {
    notes.push("Scored by the legacy heuristic dry-run judge. Treat the score as provisional until geometry-grader-v1 re-scores it.");
  } else if (judge?.mode === "live") {
    notes.push("Scored by the optional VLM layer, not the official geometry grader, so it is not ranked.");
  }
  const sceneInfo = telemetry?.scene;
  if (Array.isArray(run?.clip_range) && sceneInfo) {
    const [a, b] = run.clip_range;
    const fs = Number(sceneInfo.frame_start ?? 1);
    const fe = Number(sceneInfo.frame_end ?? fs);
    if (a > fs || b < fe) {
      notes.push(`The 3D view plays frames ${a}–${b} of a ${fe - fs + 1}-frame test clip; the score and findings cover all ${fe - fs + 1} frames.`);
    }
  }
  return { headline, tone, findings, notes };
}
