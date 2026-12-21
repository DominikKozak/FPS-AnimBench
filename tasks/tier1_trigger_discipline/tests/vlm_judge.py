#!/usr/bin/env python3
"""FPS-AnimBench grader: official deterministic `geometry-grader-v1` + optional VLM judge.

Default (official, offline, $0): `geometry-grader-v1` scores the 5-point rubric purely
from verifier telemetry (BVH collisions, joint limits, mechanics travel, anti-telekinesis
contact checks across ALL frames, Tier 1 `support_grip` arrival). No API key or network.

Optional (`--vlm` or `VLM_ENABLED=1`, off by default): a VLM additionally inspects the
multi-angle X-Ray contact sheet (`xray_contact_sheet.png`) with the same telemetry; its
scores are then grounded/capped by the same deterministic checks.

Rubric (0-10):
  1. Mechanics (0-2)
  2. Contacts (0-2)      -- grounded anti-telekinesis cross-check across ALL frames
  3. Collisions (0-2)    -- red X-Ray highlights + BVH polygon overlap counts
  4. Anatomy (0-2)       -- resting idle wrist bend is ~50-51 deg; penalize > 85 deg
  5. Readability (0-2)   -- action clarity in cam_fps & smooth idle return

Security:
- API keys (`VLM_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`) are read ONLY from
  the verifier runtime environment and are never logged, persisted, or passed to
  the agent container.
- Optional live VLM mode uses `temperature=0`, a strict JSON schema and bounded
  retry/backoff. `--dry-run` / `VLM_DRY_RUN=1` are kept as aliases that force the
  deterministic grader even when the VLM is enabled.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field


RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

GEOMETRY_GRADER_ID = "geometry-grader-v1"
_TRUTHY = ("1", "true", "yes", "on")

# Gemini defaults (verified against the Generative Language API model list, 2026-12).
# `gemini-2.5-*` and `gemini-4-argon` now return HTTP 404 ("no longer available to new
# users"). Gemini 4 Neon / Carbon / Pro have zero free-tier quota on AI Studio keys, so the
# official judge is Gemini 4 Helium (free tier: 20 req/day/model; 503 retries count against it).
# Leaderboard runs MUST be scored by one fixed model, so fallbacks are OFF by default.
# Debug opt-in: VLM_MODEL_FALLBACKS="debug" (DEFAULT_GEMINI_FALLBACKS) or a comma-separated list.
DEFAULT_GEMINI_MODEL = "gemini-4-helium"
DEFAULT_GEMINI_FALLBACKS = (
    "gemini-helium", "gemini-4-hydrogen", "gemini-3.8-flash", "gemini-flash-latest", "gemini-3.5-flash",
)


class VLMAPIError(RuntimeError):
    """Sanitized API failure (never contains the API key)."""

    def __init__(self, message: str, status: int | None = None, fallback_ok: bool = True) -> None:
        super().__init__(message)
        self.status = status
        self.fallback_ok = fallback_ok


class JudgeEvaluation(BaseModel):
    mechanics: int = Field(ge=0, le=2, description="0-2: required weapon parts moved in logical sequence")
    mechanics_reason: str
    contacts: int = Field(ge=0, le=2, description="0-2: hands hold parts they move; penalize telekinesis")
    contacts_reason: str
    collisions: int = Field(ge=0, le=2, description="0-2: severity of red X-Ray mesh overlaps + BVH counts")
    collisions_reason: str
    anatomy: int = Field(ge=0, le=2, description="0-2: natural joint/wrist angles (idle wrist is ~50-51 deg; overbent >85 deg)")
    anatomy_reason: str
    readability: int = Field(ge=0, le=2, description="0-2: action clearly readable in cam_fps & clean return/settle")
    readability_reason: str
    telekinesis_flags: list[str] = Field(default_factory=list, description="Detected contact-less/telekinetic motions")
    overall_summary: str


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, indent=2, allow_nan=False) + "\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    env_provider = os.environ.get("VLM_PROVIDER", "auto").strip().lower() or "auto"
    if env_provider not in ("auto", "gemini", "openai"):
        env_provider = "auto"
    parser = argparse.ArgumentParser(description="FPS-AnimBench structured VLM judge.")
    parser.add_argument("--telemetry", type=str, required=True, help="Path to telemetry.json.")
    parser.add_argument("--contact-sheet", type=str, required=True, help="Path to xray_contact_sheet.png.")
    parser.add_argument("--rubric", type=str, default=None, help="Optional task_rubric.json.")
    parser.add_argument("--out-dir", type=str, required=True, help="Verifier output directory.")
    parser.add_argument("--provider", type=str, default=env_provider, choices=["auto", "gemini", "openai"])
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument("--api-base", type=str, default=None)
    parser.add_argument("--reference-dir", type=str, default=None, help="Optional Video-Ref folder (/workspace/reference/).")
    parser.add_argument("--vlm", action="store_true",
                        help="Opt-in: also run the live VLM judge (needs API key + verifier network). Env: VLM_ENABLED=1.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Force the deterministic geometry-grader-v1 (default anyway; overrides --vlm).")
    parser.add_argument("--timeout", type=float, default=float(os.environ.get("VLM_TIMEOUT_SEC", "") or 120.0),
                        help="Per-request HTTP timeout in seconds (env VLM_TIMEOUT_SEC).")
    parser.add_argument("--budget", type=float, default=float(os.environ.get("VLM_TOTAL_BUDGET_SEC", "") or 360.0),
                        help="Total wall-clock budget for all retries/fallbacks (env VLM_TOTAL_BUDGET_SEC).")
    parser.add_argument("--max-image-side", type=int, default=int(os.environ.get("VLM_MAX_IMAGE_SIDE", "") or 2048),
                        help="Gemini: downscale contact sheet to this longest side as JPEG (0 = send original PNG).")
    return parser.parse_args(argv)


def _detect_telekinesis(telemetry: dict[str, Any], rubric: dict[str, Any] | None = None) -> list[str]:
    """Deterministic anti-telekinesis scan across ALL evaluated frames."""
    flags: list[str] = []
    frames = telemetry.get("frames", [])
    task_type = str((rubric or {}).get("task_type", "general"))
    clip_max_trig = max(
        (float(f.get("mechanics", {}).get("trigger_pull_deg", 0.0)) for f in frames),
        default=float(telemetry.get("summary", {}).get("max_trigger_pull_deg", 0.0)),
    )

    trig_pulled = [
        f for f in frames
        if "mechanics" in f and "contacts" in f
        and float(f["mechanics"]["trigger_pull_deg"]) > 5.0
        and float(f["contacts"]["index_to_trigger_m"]) > 0.025
    ]
    if trig_pulled:
        sample = trig_pulled[0]
        flags.append(
            f"telekinetic_trigger: {len(trig_pulled)} frame(s) trig_deg > 5 while idx_to_trig_mm > 25 "
            f"(e.g. F{sample['frame']}: trig_deg={sample['mechanics']['trigger_pull_deg']:.1f}, "
            f"idx_to_trig_mm={sample['contacts']['index_to_trigger_m']*1000:.1f})"
        )

    mag_moved = [
        f for f in frames
        if "mechanics" in f and "contacts" in f
        and abs(float(f["mechanics"]["mag_axis_disp_m"])) > 0.020
        and float(f["contacts"]["left_hand_to_mag_m"]) > 0.045
    ]
    if mag_moved:
        sample = mag_moved[0]
        flags.append(
            f"telekinetic_magazine: {len(mag_moved)} frame(s) |mag_mm| > 20 while lh_to_mag_mm > 45 "
            f"(e.g. F{sample['frame']}: mag_mm={sample['mechanics']['mag_axis_disp_m']*1000:.1f}, "
            f"lh_to_mag_mm={sample['contacts']['left_hand_to_mag_m']*1000:.1f})"
        )

    if task_type == "empty_reload":
        # Never disable telekinetic_slide_rack on reload via weapon tilt/recoil pitch.
        rack_only = [
            f for f in frames
            if "mechanics" in f and "contacts" in f
            and float(f["mechanics"]["slide_travel_m"]) > 0.020
            and float(f["contacts"]["left_hand_to_slide_grab_m"]) > 0.065
        ]
    elif task_type == "fire_and_recoil":
        rack_only = [
            f for f in frames
            if "mechanics" in f and "contacts" in f
            and float(f["mechanics"]["slide_travel_m"]) > 0.020
            and clip_max_trig < 5.0
            and float(f["contacts"]["left_hand_to_slide_grab_m"]) > 0.065
        ]
    else:
        rack_only = [
            f for f in frames
            if "mechanics" in f and "contacts" in f
            and float(f["mechanics"]["slide_travel_m"]) > 0.020
            and float(f["mechanics"]["trigger_pull_deg"]) < 5.0
            and float(f["contacts"]["left_hand_to_slide_grab_m"]) > 0.065
        ]
    if rack_only:
        sample = rack_only[0]
        flags.append(
            f"telekinetic_slide_rack: {len(rack_only)} frame(s) slide_mm > 20 without firing trigger "
            f"while lh_to_slide_mm > 65 "
            f"(e.g. F{sample['frame']}: slide_mm={sample['mechanics']['slide_travel_m']*1000:.1f}, "
            f"lh_to_slide_mm={sample['contacts']['left_hand_to_slide_grab_m']*1000:.1f})"
        )
    return flags


def _support_grip_check(telemetry: dict[str, Any], rubric: dict[str, Any]) -> dict[str, Any] | None:
    """Deterministic 'did the support hand actually reach the grip' check (Tier 1).

    Thresholds come from the task rubric (`support_grip`), the same numbers the research
    report uses for its `tier1_grip` verdict, so judge and report cannot disagree.
    """
    cfg = rubric.get("support_grip")
    frames = telemetry.get("frames") or []
    if not isinstance(cfg, dict) or not frames:
        return None
    metric = str(cfg.get("metric", "left_hand_to_grip_m"))
    first_c = frames[0].get("contacts", {})
    last_c = frames[-1].get("contacts", {})
    if metric not in first_c or metric not in last_c:
        return None
    ref_mm = float(cfg["reference_mm"])
    max_mm = float(cfg.get("max_final_mm", ref_mm + float(cfg.get("tolerance_mm", 15.0))))
    start_mm = float(first_c[metric]) * 1000.0
    end_mm = float(last_c[metric]) * 1000.0
    return {
        "metric": metric,
        "reference_seated_mm": round(ref_mm, 1),
        "max_final_mm": round(max_mm, 1),
        "start_mm": round(start_mm, 1),
        "end_mm": round(end_mm, 1),
        "end_minus_reference_mm": round(end_mm - ref_mm, 1),
        "seated": end_mm <= max_mm,
        "moved_away": end_mm > start_mm + 10.0,
    }


# Defaults mirror scripts/build_tasks.py and demo_viewer/data/report_config.json -> verdict_rules.
DEFAULT_COLLISION_SEVERITY: dict[str, float] = {
    "minor_max_polys": 30,
    "severe_max_polys": 80,
    "severe_sustained_frame_ratio": 0.30,
}

DEFAULT_IDLE_RETURN: dict[str, float] = {
    "max_pos_err_mm": 5.0,
    "warn_pos_err_mm": 25.0,
    "max_rot_err_deg": 3.0,
    "warn_rot_err_deg": 15.0,
}

DEFAULT_TIER_EXPECTATIONS: dict[str, dict[str, float]] = {
    "tier1_trigger_discipline": {
        "trigger_max_deg": 2.0,
        "index_min_clearance_mm": 30.0,
        "min_grip_approach_mm": 10.0,
        "max_grip_retreat_mm": 10.0,
        "max_unwanted_slide_mm": 10.0,
        "max_unwanted_mag_mm": 10.0,
    },
    "tier2_fire_and_recoil": {
        "trigger_min_deg": 12.0,
        "slide_min_mm": 30.0,
        "recoil_min_deg": 4.0,
        "max_unwanted_mag_mm": 20.0,
    },
    "tier3_empty_reload": {
        "mag_min_mm": 90.0,
        "mag_off_axis_max_mm": 20.0,
        "slide_min_mm": 30.0,
        "max_unwanted_trigger_deg": 5.0,
    },
}


def _collision_check(telemetry: dict[str, Any], rubric: dict[str, Any] | None = None) -> dict[str, Any]:
    """Grade BVH clipping by size and duration.

    band 2 = no colliding polygons, band 1 = local graze (max <= minor_max_polys, any duration),
    band 0 = bigger overlap. ``severe`` marks a hand passing through the weapon body: a peak of
    severe_max_polys or more, or frames above minor_max_polys covering more than
    severe_sustained_frame_ratio of the evaluated frames.
    """
    cfg = dict(DEFAULT_COLLISION_SEVERITY)
    cfg.update((rubric or {}).get("collision_severity") or {})
    minor = int(cfg["minor_max_polys"])
    severe_peak = int(cfg["severe_max_polys"])
    sustained_ratio = float(cfg["severe_sustained_frame_ratio"])

    summary = telemetry.get("summary", {})
    per_frame = [
        int(row.get("collisions", {}).get("total_colliding_polygons", 0))
        for row in telemetry.get("frames", [])
    ]
    max_polys = int(summary.get("max_colliding_polygons", max(per_frame, default=0)))
    collision_frames = int(summary.get("frames_with_collisions", sum(1 for n in per_frame if n > 0)))
    evaluated = len(per_frame)
    heavy_frames = sum(1 for n in per_frame if n > minor)
    heavy_ratio = heavy_frames / evaluated if evaluated else 0.0

    severe_reasons: list[str] = []
    if max_polys >= severe_peak:
        severe_reasons.append(f"peak {max_polys} polys >= {severe_peak}")
    if heavy_ratio > sustained_ratio:
        severe_reasons.append(
            f"{heavy_frames}/{evaluated} frames ({heavy_ratio:.0%}) above {minor} polys > {sustained_ratio:.0%}"
        )

    if max_polys == 0:
        band = 2
    elif max_polys <= minor:
        band = 1
    else:
        band = 0
    return {
        "max_col_polys": max_polys,
        "collision_frames": collision_frames,
        "evaluated_frames": evaluated,
        "frames_above_minor": heavy_frames,
        "frames_above_minor_ratio": round(heavy_ratio, 3),
        "minor_max_polys": minor,
        "severe_max_polys": severe_peak,
        "severe_sustained_frame_ratio": sustained_ratio,
        "band": band,
        "severe": bool(severe_reasons),
        "severe_reasons": severe_reasons,
    }


def _compact_telemetry(
    telemetry: dict[str, Any],
    det_flags: list[str],
    grip_check: dict[str, Any] | None = None,
    collision_check: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cs_frames = set(int(f) for f in telemetry.get("renders", {}).get("contact_sheet_frames", []))
    key_rows = []
    for row in telemetry.get("frames", []):
        if int(row["frame"]) in cs_frames:
            entry: dict[str, Any] = {
                "frame": row["frame"],
                "col_polys": row["collisions"]["total_colliding_polygons"],
                "hw_pairs": row["collisions"]["hand_weapon_overlap_pairs"],
                "slide_mm": round(float(row["mechanics"]["slide_travel_m"]) * 1000.0, 1),
                "slide_off_mm": round(float(row["mechanics"].get("slide_off_axis_m", 0.0)) * 1000.0, 1),
                "mag_mm": round(float(row["mechanics"]["mag_axis_disp_m"]) * 1000.0, 1),
                "mag_off_mm": round(float(row["mechanics"]["mag_off_axis_m"]) * 1000.0, 1),
                "trig_deg": round(float(row["mechanics"]["trigger_pull_deg"]), 1),
                "recoil_deg": round(float(row["mechanics"]["recoil_pitch_deg"]), 1),
                "child_of": row["mechanics"]["child_of_influence"],
                "idx_to_trig_mm": round(float(row["contacts"]["index_to_trigger_m"]) * 1000.0, 1),
                "lh_to_mag_mm": round(float(row["contacts"]["left_hand_to_mag_m"]) * 1000.0, 1),
                "lh_to_slide_mm": round(float(row["contacts"]["left_hand_to_slide_grab_m"]) * 1000.0, 1),
                "wrist_L_deg": row["anatomy"]["wrist_bend_deg"]["L"],
                "wrist_R_deg": row["anatomy"]["wrist_bend_deg"]["R"],
                "wrist_overbent": row["anatomy"]["wrist_overbent"],
                "joint_violations": len(row["anatomy"]["finger_limit_violations"]),
            }
            if "left_hand_to_grip_m" in row["contacts"]:
                entry["lh_to_grip_mm"] = round(float(row["contacts"]["left_hand_to_grip_m"]) * 1000.0, 1)
            key_rows.append(entry)
    return {
        "scene": telemetry.get("scene", {}),
        "summary": telemetry.get("summary", {}),
        "deterministic_telekinesis_flags_all_frames": det_flags,
        "support_grip_check": grip_check,
        "collision_check": collision_check,
        "keyframes": key_rows,
    }


def _build_prompts(
    telemetry: dict[str, Any],
    rubric: dict[str, Any],
    ref_files: list[str],
    det_flags: list[str],
    grip_check: dict[str, Any] | None = None,
    collision_check: dict[str, Any] | None = None,
) -> tuple[str, str]:
    if collision_check is None:
        collision_check = _collision_check(telemetry, rubric)
    compact = _compact_telemetry(telemetry, det_flags, grip_check, collision_check)
    minor = collision_check["minor_max_polys"]
    ref_note = (
        f"Optional reference media present ({len(ref_files)} file(s)): {ref_files}."
        if ref_files
        else "Zero-Ref pilot task (no reference video provided)."
    )
    system_prompt = (
        "You are an expert FPS 3D weapon animation evaluator for FPS-AnimBench.\n"
        "You receive a multi-angle X-Ray contact sheet (left: cam_fps, right: cam_side; "
        "colliding polygons are highlighted bright emissive red) and compact quantitative JSON telemetry.\n"
        "Score strictly on the 5-criterion rubric (each integer 0, 1, or 2; total 0-10):\n"
        "1. mechanics (0-2): Did weapon parts execute the task's required sequence in logical order?\n"
        "2. contacts (0-2): Do hands/fingers physically hold the parts they move, or do parts move telekinetically?\n"
        "   CRITICAL ANTI-TELEKINESIS RULES (use EXACT JSON keys below & deterministic_telekinesis_flags_all_frames!):\n"
        "   - telekinetic_trigger: ONLY when `trig_deg > 5` AND `idx_to_trig_mm > 25`. "
        "DO NOT flag telekinetic_trigger if `trig_deg <= 5` (stationary idle trigger is NOT telekinetic!).\n"
        "   - telekinetic_magazine: ONLY when `|mag_mm| > 20` AND `lh_to_mag_mm > 45`. "
        "DO NOT flag telekinetic_magazine if `|mag_mm| <= 20`.\n"
        "   - telekinetic_slide_rack: On `empty_reload`, ANY frame with `slide_mm > 20` AND `lh_to_slide_mm > 65` "
        "(regardless of weapon pitch/tilt). On `fire_and_recoil`, when `slide_mm > 20`, clip `max_trigger_pull_deg < 5`, "
        "and `lh_to_slide_mm > 65`.\n"
        "   - Support-grip grounding (trigger_discipline): ALWAYS compare the visual X-Ray frames AND `lh_to_grip_mm` "
        "with `support_grip_check`. The left support hand (`hand_ik.L`) must not merely move closer: it must ARRIVE "
        "on the pistol grip. `reference_seated_mm` is the measured distance of the rig's own correct two-handed grip "
        "(it is not 0 because the metric is measured from the hand bone head); the grip counts as reached only when "
        "the final distance `end_mm` <= `max_final_mm` (`seated=true`). If `seated=false` (the hand stops short, "
        "e.g. still below/in front of the grip), score `mechanics` <= 1 and `contacts` <= 1 even with 0 collisions. "
        "If `moved_away=true` (the hand drops away from the grip), penalize `mechanics` and `contacts` strictly (0-1).\n"
        "   - If 1 deterministic flag fires, cap `contacts <= 1`; if >= 2 flags fire, cap `contacts = 0`.\n"
        "3. collisions (0-2): Combine red X-Ray highlights and `collision_check` telemetry:\n"
        "   - 2: 0 colliding polygons in every frame.\n"
        f"   - 1: local graze only (max_col_polys <= {minor}, e.g. a fingertip touching the trigger), however long it lasts.\n"
        f"   - 0: larger overlap (max_col_polys > {minor}).\n"
        "   SEVERE PENETRATION (`collision_check.severe=true`, a hand passing through the weapon body): score "
        "`collisions=0`, `contacts=0` (a hand inside the gun is not a valid physical contact even though the contact "
        "distances read ~0), `readability=0` and `mechanics<=1`.\n"
        "4. anatomy (0-2): Natural finger curls and wrist angles.\n"
        "   CALIBRATION NOTE: In this procedural FPS rig, the resting neutral idle wrist bend is naturally ~50-51 deg "
        "(`wrist_L_deg`/`wrist_R_deg` ~50-51). DO NOT penalize ~50-55 deg resting angles! Only penalize wrist overbending when "
        "bend exceeds ~85 deg (`wrist_overbent=true`) or finger bones violate joint limits (`joint_violations > 0`).\n"
        "5. readability (0-2): Action is clearly legible from cam_fps, hands/weapon stay framed, and ends smoothly in target/idle pose. "
        "If no meaningful task action occurs or severe clipping hides the silhouette, penalize readability.\n"
        "Return ONLY valid JSON matching the required schema."
    )
    user_text = (
        f"TASK RUBRIC:\n{json.dumps(rubric, indent=2)}\n\n"
        f"REFERENCE TRACK:\n{ref_note}\n\n"
        f"QUANTITATIVE TELEMETRY:\n{json.dumps(compact, indent=2)}\n\n"
        "Inspect the attached X-Ray contact sheet carefully and cross-check every metric above. "
        "Copy or summarize ONLY real contact-less motions from telemetry/visuals into telekinesis_flags."
    )
    return system_prompt, user_text


def _reconcile_live_evaluation(
    ev: JudgeEvaluation,
    det_flags: list[str],
    grip_check: dict[str, Any] | None = None,
    collision_check: dict[str, Any] | None = None,
    telemetry: dict[str, Any] | None = None,
    rubric: dict[str, Any] | None = None,
) -> JudgeEvaluation:
    """Deterministically ground live VLM scores against full-frame telemetry ceilings."""
    det_prefixes = {f.split(":", 1)[0] for f in det_flags}
    known_prefixes = ("telekinetic_trigger", "telekinetic_magazine", "telekinetic_slide_rack")

    kept_flags: list[str] = list(det_flags)
    for flag in ev.telekinesis_flags:
        prefix = flag.split(":", 1)[0].strip()
        if prefix in known_prefixes:
            # Drop hallucinated known flags that never fired across any frame
            if prefix not in det_prefixes:
                continue
        else:
            # Preserve any novel visual contact observation
            kept_flags.append(flag)

    mechanics, m_reason = ev.mechanics, ev.mechanics_reason
    contacts, c_reason = ev.contacts, ev.contacts_reason
    collisions, col_reason = ev.collisions, ev.collisions_reason
    anatomy, a_reason = ev.anatomy, ev.anatomy_reason
    readability, r_reason = ev.readability, ev.readability_reason

    if len(det_flags) >= 2 and contacts > 0:
        contacts = 0
        c_reason = f"{c_reason} [Grounded cap -> 0 due to {len(det_flags)} deterministic telekinesis flags across all frames.]"
    elif len(det_flags) == 1 and contacts > 1:
        contacts = 1
        c_reason = f"{c_reason} [Grounded cap -> 1 due to deterministic telekinesis flag.]"
    elif not det_flags and any(f.split(":", 1)[0].strip() in known_prefixes for f in ev.telekinesis_flags):
        c_reason = f"{c_reason} [Note: ungrounded telekinesis flag stripped against full-frame telemetry.]"

    if grip_check and not grip_check["seated"]:
        note = (
            f"[Grounded cap -> 1: support hand ends {grip_check['end_mm']:.1f}mm from socket_grip, "
            f"limit {grip_check['max_final_mm']:.1f}mm (seated reference {grip_check['reference_seated_mm']:.1f}mm).]"
        )
        if mechanics > 1:
            mechanics, m_reason = 1, f"{m_reason} {note}"
        if contacts > 1:
            contacts, c_reason = 1, f"{c_reason} {note}"

    if collision_check:
        if collisions > collision_check["band"]:
            collisions = collision_check["band"]
            col_reason = (
                f"{col_reason} [Grounded cap -> {collisions}: max_col_polys={collision_check['max_col_polys']}.]"
            )
        if collision_check["severe"]:
            note = f"[Severe-penetration cap: {'; '.join(collision_check['severe_reasons'])}.]"
            if collisions > 0:
                collisions, col_reason = 0, f"{col_reason} {note}"
            if contacts > 0:
                contacts, c_reason = 0, f"{c_reason} {note}"
            if readability > 0:
                readability, r_reason = 0, f"{r_reason} {note}"
            if mechanics > 1:
                mechanics, m_reason = 1, f"{m_reason} {note}"

    # Full deterministic ceiling parity when telemetry & rubric are supplied so --vlm
    # can never outscore geometry-grader-v1 on mechanics, contacts, collisions, anatomy, or readability.
    if telemetry is not None and rubric is not None:
        det_ev = _score_geometry(telemetry, rubric, det_flags, grip_check, collision_check)
        if mechanics > det_ev.mechanics:
            mechanics = det_ev.mechanics
            m_reason = f"{m_reason} [Grounded cap -> {mechanics}: {det_ev.mechanics_reason}]"
        if contacts > det_ev.contacts:
            contacts = det_ev.contacts
            c_reason = f"{c_reason} [Grounded cap -> {contacts}: {det_ev.contacts_reason}]"
        if collisions > det_ev.collisions:
            collisions = det_ev.collisions
            col_reason = f"{col_reason} [Grounded cap -> {collisions}: {det_ev.collisions_reason}]"
        if anatomy > det_ev.anatomy:
            anatomy = det_ev.anatomy
            a_reason = f"{a_reason} [Grounded cap -> {anatomy}: {det_ev.anatomy_reason}]"
        if readability > det_ev.readability:
            readability = det_ev.readability
            r_reason = f"{r_reason} [Grounded cap -> {readability}: {det_ev.readability_reason}]"

    return ev.model_copy(
        update={
            "mechanics": mechanics,
            "mechanics_reason": m_reason,
            "contacts": contacts,
            "contacts_reason": c_reason,
            "collisions": collisions,
            "collisions_reason": col_reason,
            "anatomy": anatomy,
            "anatomy_reason": a_reason,
            "readability": readability,
            "readability_reason": r_reason,
            "telekinesis_flags": kept_flags,
        }
    )


def _score_geometry(
    telemetry: dict[str, Any],
    rubric: dict[str, Any],
    det_flags: list[str],
    grip_check: dict[str, Any] | None = None,
    collision_check: dict[str, Any] | None = None,
) -> JudgeEvaluation:
    if collision_check is None:
        collision_check = _collision_check(telemetry, rubric)
    summary = telemetry.get("summary", {})
    frames = telemetry.get("frames", [])
    task_type = rubric.get("task_type", "general")
    task_id = rubric.get("task_id") or {
        "trigger_discipline": "tier1_trigger_discipline",
        "fire_and_recoil": "tier2_fire_and_recoil",
        "empty_reload": "tier3_empty_reload",
    }.get(task_type, "")

    exp = dict(DEFAULT_TIER_EXPECTATIONS.get(task_id, {}))
    exp.update(rubric.get("tier_expectations") or {})
    idle_cfg = dict(DEFAULT_IDLE_RETURN)
    idle_cfg.update(rubric.get("idle_return") or {})

    slide_mm = float(summary.get("max_slide_travel_m", 0.0)) * 1000.0
    mag_mm = float(summary.get("max_mag_extract_m", 0.0)) * 1000.0
    trig_deg = float(summary.get("max_trigger_pull_deg", 0.0))
    mag_off_mm = float(summary.get("max_mag_off_axis_m", 0.0)) * 1000.0
    ret_pos = float(summary.get("idle_return_max_pos_err_m", 0.0))
    ret_rot = float(summary.get("idle_return_max_rot_err_deg", 0.0))
    last_f = frames[-1] if frames else {}
    mech_frames = [f for f in frames if isinstance(f.get("mechanics"), dict)]

    if task_type == "trigger_discipline":
        trig_max = float(exp.get("trigger_max_deg", 2.0))
        idx_min_mm = float(exp.get("index_min_clearance_mm", 30.0))
        min_approach_mm = float(exp.get("min_grip_approach_mm", 10.0))
        max_retreat_mm = float(exp.get("max_grip_retreat_mm", 10.0))
        unwanted_slide_mm = float(exp.get("max_unwanted_slide_mm", 10.0))
        unwanted_mag_mm = float(exp.get("max_unwanted_mag_mm", 10.0))

        end_idx_mm = float(last_f.get("contacts", {}).get("index_to_trigger_m", 0.0)) * 1000.0
        first_f = frames[0] if frames else {}
        has_grip = (
            "left_hand_to_grip_m" in first_f.get("contacts", {})
            and "left_hand_to_grip_m" in last_f.get("contacts", {})
        )
        start_grip_mm = float(first_f.get("contacts", {}).get("left_hand_to_grip_m", 0.0)) * 1000.0
        end_grip_mm = float(last_f.get("contacts", {}).get("left_hand_to_grip_m", 0.0)) * 1000.0
        approach_mm = start_grip_mm - end_grip_mm
        lh_moved_away = has_grip and (end_grip_mm > start_grip_mm + max_retreat_mm)
        is_seated = bool(grip_check["seated"]) if grip_check is not None else False
        lh_no_approach = has_grip and (not is_seated) and (approach_mm < min_approach_mm)

        if trig_deg < trig_max and end_idx_mm >= idx_min_mm and not lh_moved_away and not lh_no_approach:
            mechanics, m_reason = 2, (
                f"Safe trigger discipline held (trig={trig_deg:.1f}deg, end Idx->Trig={end_idx_mm:.1f}mm"
                + (f", LH->Grip {start_grip_mm:.1f}->{end_grip_mm:.1f}mm" if has_grip else "")
                + ")."
            )
        elif lh_moved_away:
            mechanics, m_reason = 0, (
                f"Left support hand moved AWAY from socket_grip "
                f"(LH->Grip {start_grip_mm:.1f}->{end_grip_mm:.1f}mm, trig={trig_deg:.1f}deg)."
            )
        elif lh_no_approach:
            mechanics, m_reason = 0, (
                f"Support hand never approached socket_grip "
                f"(LH->Grip {start_grip_mm:.1f}->{end_grip_mm:.1f}mm, delta={approach_mm:+.1f}mm < {min_approach_mm:.1f}mm)."
            )
        elif trig_deg < 8.0 and end_idx_mm >= 20.0:
            mechanics, m_reason = 1, f"Partial trigger clearance (trig={trig_deg:.1f}deg, end Idx->Trig={end_idx_mm:.1f}mm)."
        else:
            mechanics, m_reason = 0, f"Trigger discipline failed (trig={trig_deg:.1f}deg, end Idx->Trig={end_idx_mm:.1f}mm)."
        if mechanics == 2 and grip_check and not grip_check["seated"]:
            mechanics, m_reason = 1, (
                f"Trigger discipline held, but support hand stops short of the grip "
                f"(LH->Grip end {grip_check['end_mm']:.1f}mm > {grip_check['max_final_mm']:.1f}mm)."
            )
        unwanted: list[str] = []
        if slide_mm > unwanted_slide_mm:
            unwanted.append(f"slide={slide_mm:.1f}mm>{unwanted_slide_mm:.0f}mm")
        if abs(mag_mm) > unwanted_mag_mm:
            unwanted.append(f"mag={mag_mm:.1f}mm>{unwanted_mag_mm:.0f}mm")
        if unwanted:
            cap = 0 if len(unwanted) >= 2 else 1
            if mechanics > cap:
                mechanics = cap
            m_reason = f"{m_reason} Cross-tier unwanted motion ({', '.join(unwanted)})."
    elif task_type == "fire_and_recoil":
        trig_min = float(exp.get("trigger_min_deg", 12.0))
        slide_min = float(exp.get("slide_min_mm", 30.0))
        recoil_min = float(exp.get("recoil_min_deg", 4.0))
        unwanted_mag_mm = float(exp.get("max_unwanted_mag_mm", 20.0))

        # Require signed upward (+X) recoil pitch; downward-only pitch does not count.
        if mech_frames:
            pos_recoil_deg = max(float(f["mechanics"].get("recoil_pitch_deg", 0.0)) for f in mech_frames)
        elif "max_pos_recoil_pitch_deg" in summary:
            pos_recoil_deg = float(summary["max_pos_recoil_pitch_deg"])
        else:
            pos_recoil_deg = float(summary.get("max_abs_recoil_pitch_deg", 0.0))

        ok_slide = slide_mm >= slide_min
        ok_trig = trig_deg >= trig_min
        ok_recoil = pos_recoil_deg >= recoil_min
        hits = sum((ok_slide, ok_trig, ok_recoil))
        mechanics = 2 if hits == 3 else (1 if hits >= 1 else 0)
        m_reason = f"Fire check: slide={slide_mm:.1f}mm, trig={trig_deg:.1f}deg, recoil={pos_recoil_deg:+.1f}deg."

        if mech_frames and ok_trig and ok_slide:
            t_trig_start = next((int(f["frame"]) for f in mech_frames if float(f["mechanics"].get("trigger_pull_deg", 0.0)) >= 5.0), None)
            t_slide_start = next((int(f["frame"]) for f in mech_frames if float(f["mechanics"].get("slide_travel_m", 0.0)) >= 0.015), None)
            t_trig_peak = int(max(mech_frames, key=lambda f: float(f["mechanics"].get("trigger_pull_deg", 0.0)))["frame"])
            t_slide_peak = int(max(mech_frames, key=lambda f: float(f["mechanics"].get("slide_travel_m", 0.0)))["frame"])
            order_ok = (
                t_trig_start is not None
                and t_slide_start is not None
                and t_trig_start <= t_slide_start
                and t_trig_peak <= t_slide_peak
            )
            if not order_ok:
                mechanics = min(mechanics, 1)
                m_reason = (
                    f"{m_reason} Out-of-order phase timing "
                    f"(trig F{t_trig_start}->F{t_trig_peak} vs slide F{t_slide_start}->F{t_slide_peak})."
                )
        if abs(mag_mm) > unwanted_mag_mm:
            mechanics = min(mechanics, 1)
            m_reason = f"{m_reason} Cross-tier unwanted mag motion ({mag_mm:.1f}mm>{unwanted_mag_mm:.0f}mm)."
    elif task_type == "empty_reload":
        mag_min = float(exp.get("mag_min_mm", 90.0))
        mag_off_max = float(exp.get("mag_off_axis_max_mm", 20.0))
        slide_min = float(exp.get("slide_min_mm", 30.0))
        unwanted_trig_deg = float(exp.get("max_unwanted_trigger_deg", 5.0))

        ok_mag = mag_mm >= mag_min and mag_off_mm <= mag_off_max
        ok_slide = slide_mm >= slide_min
        mechanics = 2 if (ok_mag and ok_slide) else (1 if (ok_mag or ok_slide) else 0)
        m_reason = f"Reload check: mag={mag_mm:.1f}mm (off={mag_off_mm:.1f}mm), slide={slide_mm:.1f}mm."

        if mech_frames and ok_mag and ok_slide:
            t_mag_out = int(max(mech_frames, key=lambda f: float(f["mechanics"].get("mag_axis_disp_m", 0.0)))["frame"])
            t_mag_in = next(
                (
                    int(f["frame"]) for f in mech_frames
                    if int(f["frame"]) > t_mag_out and abs(float(f["mechanics"].get("mag_axis_disp_m", 0.0))) <= 0.015
                ),
                None,
            )
            t_slide_first = next(
                (int(f["frame"]) for f in mech_frames if float(f["mechanics"].get("slide_travel_m", 0.0)) >= 0.020),
                None,
            )
            order_ok = t_mag_in is not None and t_slide_first is not None and t_mag_out < t_mag_in < t_slide_first
            if not order_ok:
                mechanics = min(mechanics, 1)
                m_reason = (
                    f"{m_reason} Out-of-order reload phases "
                    f"(mag_out=F{t_mag_out}, mag_in=F{t_mag_in}, slide_rack=F{t_slide_first})."
                )
        if trig_deg > unwanted_trig_deg:
            mechanics = min(mechanics, 1)
            m_reason = f"{m_reason} Cross-tier unwanted trigger pull ({trig_deg:.1f}deg>{unwanted_trig_deg:.0f}deg)."
    else:
        has_action = slide_mm >= 20.0 or mag_mm >= 50.0 or trig_deg >= 10.0
        mechanics = 2 if has_action else 0
        m_reason = f"General check: slide={slide_mm:.1f}mm, mag={mag_mm:.1f}mm, trig={trig_deg:.1f}deg."

    if not det_flags:
        contacts, c_reason = 2, "No telekinetic motion flags detected against telemetry thresholds."
    elif len(det_flags) == 1:
        contacts, c_reason = 1, f"Penalized for telekinetic contact mismatch: {det_flags[0]}"
    else:
        contacts, c_reason = 0, f"Multiple telekinetic contact mismatches: {'; '.join(det_flags)}"
    if task_type == "trigger_discipline" and frames:
        first_c = frames[0].get("contacts", {})
        last_c = frames[-1].get("contacts", {})
        if "left_hand_to_grip_m" in first_c and "left_hand_to_grip_m" in last_c:
            sg_mm = float(first_c["left_hand_to_grip_m"]) * 1000.0
            eg_mm = float(last_c["left_hand_to_grip_m"]) * 1000.0
            if eg_mm > sg_mm + 10.0:
                penalized = 0 if eg_mm > sg_mm + 25.0 else 1
                if penalized < contacts:
                    contacts = penalized
                c_reason = (
                    f"{c_reason} Left support hand abandoned grip "
                    f"(LH->Grip {sg_mm:.1f}->{eg_mm:.1f}mm)."
                )
    if grip_check and not grip_check["seated"] and contacts > 1:
        contacts, c_reason = 1, (
            f"{c_reason} Support hand never reaches the grip "
            f"(end {grip_check['end_mm']:.1f}mm > {grip_check['max_final_mm']:.1f}mm)."
        )

    max_polys = collision_check["max_col_polys"]
    col_frames = collision_check["collision_frames"]
    minor = collision_check["minor_max_polys"]
    severe = collision_check["severe"]
    collisions = collision_check["band"]
    if collisions == 2:
        col_reason = "Zero BVH collisions across all evaluated frames."
    elif collisions == 1:
        col_reason = (
            f"Local graze only: at most {max_polys} polys (<= {minor}) over {col_frames} frame(s)."
        )
    elif severe:
        col_reason = (
            f"Severe penetration: {max_polys} max polys over {col_frames} frame(s) "
            f"({'; '.join(collision_check['severe_reasons'])})."
        )
    else:
        col_reason = f"Clipping beyond a local graze: {max_polys} max polys (> {minor}) over {col_frames} frame(s)."

    jv = int(summary.get("frames_with_joint_violations", 0))
    wo = int(summary.get("frames_with_wrist_overbend", 0))
    if jv == 0 and wo == 0:
        anatomy, a_reason = 2, "All finger limits respected and wrists stayed below 85 deg overbend threshold."
    elif jv <= 2 and wo <= 2:
        anatomy, a_reason = 1, f"Minor anatomical warnings (joint_violation_frames={jv}, wrist_overbend_frames={wo})."
    else:
        anatomy, a_reason = 0, f"Severe anatomical breaks (joint_violation_frames={jv}, wrist_overbend_frames={wo})."

    # Evaluate base readability (idle return position AND rotation on cyclic tasks) FIRST,
    # then ONLY cap downward so additional defects can never increase readability.
    pos_ok_mm = float(idle_cfg["max_pos_err_mm"])
    pos_warn_mm = float(idle_cfg["warn_pos_err_mm"])
    rot_ok_deg = float(idle_cfg["max_rot_err_deg"])
    rot_warn_deg = float(idle_cfg["warn_rot_err_deg"])
    ret_pos_mm = ret_pos * 1000.0
    if task_type == "trigger_discipline":
        r_tail = "with no collisions." if max_polys == 0 else f"(only a local {max_polys}-poly graze)."
        readability, r_reason = 2, f"Safe pose settles cleanly inside both camera views {r_tail}"
    elif ret_pos_mm <= pos_ok_mm and ret_rot <= rot_ok_deg:
        readability, r_reason = 2, f"Returns cleanly to canonical idle (pos_err={ret_pos_mm:.1f}mm, rot_err={ret_rot:.2f}deg)."
    elif ret_pos_mm <= pos_warn_mm and ret_rot <= rot_warn_deg:
        readability, r_reason = 1, f"Slight idle return drift (pos_err={ret_pos_mm:.1f}mm, rot_err={ret_rot:.2f}deg)."
    else:
        readability, r_reason = 0, f"Poor idle return (pos_err={ret_pos_mm:.1f}mm, rot_err={ret_rot:.2f}deg)."

    if max_polys > minor and not severe and readability > 1:
        readability = 1
        r_reason = f"Reduced readability: visible clipping hides part of the silhouette ({max_polys} max polys > {minor})."

    if severe:
        # A hand passing through the weapon reads as distance ~0 to the contact checks, so the
        # telemetry alone would award contacts. Cap the dependent criteria explicitly.
        cause = f"severe hand-through-weapon penetration ({max_polys} max polys over {col_frames} frame(s))"
        if contacts > 0:
            contacts, c_reason = 0, f"Capped to 0: {cause} is not a valid physical contact. (Telemetry: {c_reason})"
        readability, r_reason = 0, f"Unreadable: {cause} breaks the weapon silhouette."
        if mechanics > 1:
            mechanics, m_reason = 1, f"{m_reason} Capped to 1: {cause}."

    if mechanics == 0:
        # Prevent no-op or failed-task animations from scoring free points on dependent criteria.
        cause = "required task action failed (mechanics=0)"
        contacts, c_reason = 0, f"Capped to 0: {cause}."
        readability, r_reason = 0, f"Capped to 0: {cause}."
        collisions, col_reason = 0, f"Capped to 0: {cause}. ({col_reason})"
        target_anat = 1 if (anatomy == 2 and not severe and collision_check["band"] == 2) else 0
        if anatomy > target_anat:
            anatomy, a_reason = target_anat, f"Capped to {target_anat} (no-op total <= 1/10): {cause}."

    return JudgeEvaluation(
        mechanics=mechanics,
        mechanics_reason=m_reason,
        contacts=contacts,
        contacts_reason=c_reason,
        collisions=collisions,
        collisions_reason=col_reason,
        anatomy=anatomy,
        anatomy_reason=a_reason,
        readability=readability,
        readability_reason=r_reason,
        telekinesis_flags=det_flags,
        overall_summary=(
            f"[{GEOMETRY_GRADER_ID}] Total {mechanics + contacts + collisions + anatomy + readability}/10 "
            f"(telekinesis_flags={len(det_flags)}, max_col_polys={max_polys})."
        ),
    )


def _gemini_model_chain(primary: str) -> list[str]:
    raw = os.environ.get("VLM_MODEL_FALLBACKS", "").strip()
    if not raw or raw.lower() == "none":
        fallbacks: tuple[str, ...] = ()  # official mode: one fixed judge model
    elif raw.lower() == "debug":
        fallbacks = DEFAULT_GEMINI_FALLBACKS
    else:
        fallbacks = tuple(m.strip() for m in raw.split(",") if m.strip())
    chain: list[str] = []
    for m in (primary, *fallbacks):
        m = m.removeprefix("models/")
        if m and m not in chain:
            chain.append(m)
    return chain


def _resolve_provider(args: argparse.Namespace) -> tuple[str, str, str, str]:
    vlm_key = os.environ.get("VLM_API_KEY", "").strip()
    gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
    oai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    env_base = os.environ.get("VLM_API_BASE", "").strip()
    env_model = os.environ.get("VLM_MODEL", "").strip()

    prov = args.provider
    if prov == "auto":
        if vlm_key:
            prov = "openai"
        elif gem_key:
            prov = "gemini"
        elif oai_key:
            prov = "openai"
        else:
            raise RuntimeError(
                "No VLM API key found in verifier environment (expected VLM_API_KEY, GEMINI_API_KEY, or OPENAI_API_KEY). "
                "Leave the VLM disabled (default) to use the deterministic geometry-grader-v1."
            )

    if prov == "gemini":
        key = gem_key or vlm_key
        if not key:
            raise RuntimeError("GEMINI_API_KEY not set in verifier environment.")
        base = args.api_base or env_base or "https://generativelanguage.googleapis.com/v1beta"
        model = args.model or env_model or DEFAULT_GEMINI_MODEL
        return "gemini", key, base.rstrip("/"), model

    key = vlm_key or oai_key
    if not key:
        raise RuntimeError("OPENAI_API_KEY / VLM_API_KEY not set in verifier environment.")
    base = args.api_base or env_base or "https://api.openai.com/v1"
    model = args.model or env_model or "gpt-4o"
    return "openai", key, base.rstrip("/"), model


def _gemini_schema() -> dict[str, Any]:
    score_prop = {"type": "INTEGER", "minimum": 0, "maximum": 2}
    return {
        "type": "OBJECT",
        "properties": {
            "mechanics": dict(score_prop),
            "mechanics_reason": {"type": "STRING"},
            "contacts": dict(score_prop),
            "contacts_reason": {"type": "STRING"},
            "collisions": dict(score_prop),
            "collisions_reason": {"type": "STRING"},
            "anatomy": dict(score_prop),
            "anatomy_reason": {"type": "STRING"},
            "readability": dict(score_prop),
            "readability_reason": {"type": "STRING"},
            "telekinesis_flags": {"type": "ARRAY", "items": {"type": "STRING"}},
            "overall_summary": {"type": "STRING"},
        },
        "required": [
            "mechanics", "mechanics_reason",
            "contacts", "contacts_reason",
            "collisions", "collisions_reason",
            "anatomy", "anatomy_reason",
            "readability", "readability_reason",
            "telekinesis_flags", "overall_summary",
        ],
    }


def _strip_defaults_recursive(node: Any) -> None:
    if isinstance(node, dict):
        node.pop("default", None)
        for val in node.values():
            _strip_defaults_recursive(val)
    elif isinstance(node, list):
        for item in node:
            _strip_defaults_recursive(item)


def _api_error_detail(resp: httpx.Response, secret: str) -> tuple[str, float | None, bool]:
    """Return (sanitized message, server retry delay in s, quota-exhausted-for-the-day flag)."""
    try:
        err = resp.json().get("error") or {}
    except Exception:
        return "", None, False
    msg = str(err.get("message") or "").split("\n")[0][:240]
    if secret:
        msg = msg.replace(secret, "***")
    retry_delay: float | None = None
    daily = False
    for detail in err.get("details") or []:
        delay = detail.get("retryDelay")
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                retry_delay = float(delay[:-1])
            except ValueError:
                pass
        for v in detail.get("violations") or []:
            if "PerDay" in str(v.get("quotaId", "")):
                daily = True
    return msg, retry_delay, daily


def _post_with_retry(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: float,
    *,
    secret: str = "",
    deadline: float | None = None,
    max_attempts: int | None = None,
    overload_handoff: bool = False,
) -> dict[str, Any]:
    if max_attempts is None:
        # Every attempt counts against free-tier daily quotas (e.g. Helium: 20/day/model).
        max_attempts = max(1, int(os.environ.get("VLM_MAX_ATTEMPTS", "") or 4))
    last_err = "unknown error"
    last_status: int | None = None
    for attempt in range(max_attempts):
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining < 5:
            break
        req_timeout = timeout if remaining is None else max(5.0, min(timeout, remaining))
        try:
            with httpx.Client(timeout=req_timeout) as client:
                resp = client.post(url, headers=headers, json=payload)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_err, last_status = f"transport failure: {type(exc).__name__}", None
        else:
            if resp.status_code < 400:
                return resp.json()
            msg, retry_delay, daily = _api_error_detail(resp, secret)
            last_status = resp.status_code
            last_err = f"HTTP {resp.status_code}: {msg or 'no error message'}"
            if resp.status_code not in RETRYABLE_STATUS_CODES:
                raise VLMAPIError(last_err, resp.status_code, fallback_ok=resp.status_code in (400, 403, 404))
            if resp.status_code == 429 and (daily or (retry_delay or 0) > 60):
                raise VLMAPIError(last_err + " (quota exhausted; not retrying)", 429)
            if resp.status_code == 503 and overload_handoff and attempt >= 1:
                # Model overloaded twice in a row: hand over to the next model in the chain.
                raise VLMAPIError(last_err + " (overloaded; trying next model)", 503)
        if attempt < max_attempts - 1:
            delay = min(30.0, 3.0 * (2 ** attempt))
            if deadline is not None and time.monotonic() + delay > deadline - 5:
                break
            time.sleep(delay)
    raise VLMAPIError(f"VLM API call failed after retries ({last_err})", last_status)


def _call_gemini(
    api_key: str,
    api_base: str,
    model: str,
    system_prompt: str,
    user_text: str,
    img_b64: str,
    timeout: float,
    deadline: float | None = None,
    mime: str = "image/png",
    overload_handoff: bool = False,
) -> JudgeEvaluation:
    url = f"{api_base}/models/{model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": user_text},
                    {"inline_data": {"mime_type": mime, "data": img_b64}},
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
            "responseSchema": _gemini_schema(),
        },
    }
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    data = _post_with_retry(
        url, headers, payload, timeout, secret=api_key, deadline=deadline, overload_handoff=overload_handoff
    )
    candidates = data.get("candidates") or []
    if not candidates:
        raise VLMAPIError(f"Gemini returned no candidates (promptFeedback={data.get('promptFeedback')})")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    # Thinking models may emit thought parts / signatures before the answer: keep answer text only.
    text = "".join(p["text"] for p in parts if isinstance(p.get("text"), str) and not p.get("thought"))
    if not text.strip():
        raise VLMAPIError(f"Gemini returned empty content (finishReason={candidates[0].get('finishReason')})")
    return JudgeEvaluation.model_validate_json(text)


def _encode_contact_sheet(path: Path, max_side: int) -> tuple[str, str]:
    """Return (base64, mime). Downscale to a JPEG when Pillow is available (smaller upload,
    fewer 503/timeouts on free-tier keys); otherwise send the original PNG."""
    raw = path.read_bytes()
    if max_side > 0:
        try:
            import io

            from PIL import Image

            with Image.open(io.BytesIO(raw)) as im:
                im = im.convert("RGB")
                im.thumbnail((max_side, max_side))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=90)
            return base64.b64encode(buf.getvalue()).decode("ascii"), "image/jpeg"
        except Exception:
            pass
    return base64.b64encode(raw).decode("ascii"), "image/png"


def _call_gemini_chain(
    api_key: str,
    api_base: str,
    models: list[str],
    system_prompt: str,
    user_text: str,
    img_b64: str,
    timeout: float,
    budget: float,
    mime: str = "image/png",
) -> tuple[JudgeEvaluation, str, list[dict[str, Any]]]:
    """Try each Gemini model in order; return (evaluation, model actually used, attempt log)."""
    deadline = time.monotonic() + budget
    attempts: list[dict[str, Any]] = []
    for i, model in enumerate(models):
        if deadline - time.monotonic() < 10:
            break
        t0 = time.perf_counter()
        try:
            ev = _call_gemini(
                api_key, api_base, model, system_prompt, user_text, img_b64, timeout, deadline, mime,
                overload_handoff=i < len(models) - 1,
            )
        except VLMAPIError as exc:
            attempts.append({"model": model, "ok": False, "error": str(exc), "sec": round(time.perf_counter() - t0, 2)})
            print(f"[vlm_judge] {model} failed: {exc}", file=sys.stderr)
            if not exc.fallback_ok:
                break
            continue
        except ValueError as exc:  # schema/JSON validation of the model's answer
            attempts.append({"model": model, "ok": False, "error": f"invalid JSON answer: {str(exc)[:200]}",
                             "sec": round(time.perf_counter() - t0, 2)})
            continue
        attempts.append({"model": model, "ok": True, "sec": round(time.perf_counter() - t0, 2)})
        return ev, model, attempts
    summary = "; ".join(f"{a['model']}: {a.get('error', 'skipped')}" for a in attempts) or "budget exhausted"
    raise RuntimeError(f"All Gemini judge models failed ({summary})")


def _call_openai_compat(
    api_key: str,
    api_base: str,
    model: str,
    system_prompt: str,
    user_text: str,
    img_b64: str,
    timeout: float,
) -> JudgeEvaluation:
    url = f"{api_base}/chat/completions"
    schema = JudgeEvaluation.model_json_schema()
    schema["additionalProperties"] = False
    schema["required"] = list(schema["properties"].keys())
    _strip_defaults_recursive(schema)
    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "fps_animbench_judge",
                "strict": True,
                "schema": schema,
            },
        },
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}", "detail": "high"}},
                ],
            },
        ],
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    data = _post_with_retry(url, headers, payload, timeout, secret=api_key)
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("OpenAI-compatible VLM returned no choices.")
    msg = choices[0].get("message") or {}
    if msg.get("refusal"):
        raise RuntimeError(f"VLM refused evaluation: {msg['refusal']}")
    content = msg.get("content")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("OpenAI-compatible VLM returned empty content.")
    return JudgeEvaluation.model_validate_json(content)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    telemetry = json.loads(Path(args.telemetry).resolve().read_text(encoding="utf-8"))
    rubric = json.loads(Path(args.rubric).resolve().read_text(encoding="utf-8")) if args.rubric else {"task_type": "general"}
    cs_path = Path(args.contact_sheet).resolve()
    if not cs_path.is_file():
        raise FileNotFoundError(f"Contact sheet not found: {cs_path}")

    ref_files: list[str] = []
    if args.reference_dir:
        rdir = Path(args.reference_dir)
        if rdir.is_dir():
            ref_files = sorted(p.name for p in rdir.iterdir() if p.is_file() and not p.name.startswith("."))

    det_flags = _detect_telekinesis(telemetry, rubric)
    grip_check = _support_grip_check(telemetry, rubric)
    collision_check = _collision_check(telemetry, rubric)
    vlm_enabled = args.vlm or os.environ.get("VLM_ENABLED", "").strip().lower() in _TRUTHY
    force_geometry = args.dry_run or os.environ.get("VLM_DRY_RUN", "").strip().lower() in _TRUTHY
    t0 = time.perf_counter()
    model_attempts: list[dict[str, Any]] = []
    judge_chain: list[str] = []
    if force_geometry or not vlm_enabled:
        mode = "deterministic"
        provider = "geometry"
        model = GEOMETRY_GRADER_ID
        judge_chain = [model]
        evaluation = _score_geometry(telemetry, rubric, det_flags, grip_check, collision_check)
    else:
        mode = "live"
        provider, api_key, api_base, model = _resolve_provider(args)
        system_prompt, user_text = _build_prompts(
            telemetry, rubric, ref_files, det_flags, grip_check, collision_check
        )
        if provider == "gemini":
            img_b64, mime = _encode_contact_sheet(cs_path, args.max_image_side)
            judge_chain = _gemini_model_chain(model)
            raw_eval, model, model_attempts = _call_gemini_chain(
                api_key, api_base, judge_chain, system_prompt, user_text, img_b64, args.timeout,
                args.budget, mime,
            )
        else:
            judge_chain = [model]
            img_b64 = base64.b64encode(cs_path.read_bytes()).decode("ascii")
            raw_eval = _call_openai_compat(api_key, api_base, model, system_prompt, user_text, img_b64, args.timeout)
        evaluation = _reconcile_live_evaluation(raw_eval, det_flags, grip_check, collision_check, telemetry, rubric)
    latency_sec = round(time.perf_counter() - t0, 4)

    total_score = (
        evaluation.mechanics
        + evaluation.contacts
        + evaluation.collisions
        + evaluation.anatomy
        + evaluation.readability
    )
    reward = round(total_score / 10.0, 4)

    _write_json(
        out_dir / "reward.json",
        {
            "reward": float(reward),
            "prefilter_passed": 1.0,
            "mechanics": float(evaluation.mechanics),
            "contacts": float(evaluation.contacts),
            "collisions": float(evaluation.collisions),
            "anatomy": float(evaluation.anatomy),
            "readability": float(evaluation.readability),
        },
    )
    judge_report = {
        "schema": "fps_animbench_judge_report_v1",
        "mode": mode,
        "provider": provider,
        "model": model,
        "latency_sec": latency_sec,
        "total_score": total_score,
        "max_score": 10,
        "reward": reward,
        "reference_files": ref_files,
        "deterministic_telekinesis_flags": det_flags,
        "support_grip_check": grip_check,
        "collision_check": collision_check,
        "model_attempts": model_attempts,
        "judge_chain": judge_chain,
        # True = scored by one pre-declared grader/model with no fallback (leaderboard-eligible).
        "judge_locked": len(judge_chain) == 1,
        "evaluation": evaluation.model_dump(),
    }
    _write_json(out_dir / "judge_report.json", judge_report)
    _write_json(
        out_dir / "reward_details.json",
        {
            "reward": reward,
            "total_score": total_score,
            "stage": "vlm_judge",
            "mode": mode,
            "provider": provider,
            "model": model,
            "telekinesis_flags": evaluation.telekinesis_flags,
            "overall_summary": evaluation.overall_summary,
            "telemetry_summary": telemetry.get("summary", {}),
        },
    )
    print(
        f"[vlm_judge] {mode} ({provider}/{model}) | score={total_score}/10 (reward={reward:.2f}) | "
        f"M={evaluation.mechanics} C={evaluation.contacts} Col={evaluation.collisions} "
        f"A={evaluation.anatomy} R={evaluation.readability} | tele_flags={len(evaluation.telekinesis_flags)} | "
        f"{latency_sec:.2f}s"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[vlm_judge] ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
