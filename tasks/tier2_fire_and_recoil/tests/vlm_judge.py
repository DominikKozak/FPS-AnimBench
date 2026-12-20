#!/usr/bin/env python3
"""Structured VLM judge for FPS-AnimBench (Harbor Phase 4).

Evaluates multi-angle X-Ray contact sheets (`xray_contact_sheet.png`) together
with quantitative JSON telemetry (`telemetry.json`) against a 5-point rubric (0-10):
  1. Mechanics (0-2)
  2. Contacts (0-2)      -- grounded anti-telekinesis cross-check across ALL frames
  3. Collisions (0-2)    -- red X-Ray highlights + BVH polygon overlap counts
  4. Anatomy (0-2)       -- resting idle wrist bend is ~50-51 deg; penalize > 85 deg
  5. Readability (0-2)   -- action clarity in cam_fps & smooth idle return

Security:
- API keys (`VLM_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`) are read ONLY from
  the verifier runtime environment and are never logged, persisted, or passed to
  the agent container.
- Supports live API mode (`temperature=0`, strict JSON schema, bounded retry/backoff)
  and deterministic `--dry-run` / `VLM_DRY_RUN=1` mode for offline CI tests.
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
    parser.add_argument("--dry-run", action="store_true", help="Run deterministic offline CI rubric scorer.")
    parser.add_argument("--timeout", type=float, default=90.0)
    return parser.parse_args(argv)


def _detect_telekinesis(telemetry: dict[str, Any]) -> list[str]:
    """Deterministic anti-telekinesis scan across ALL evaluated frames."""
    flags: list[str] = []
    frames = telemetry.get("frames", [])

    trig_pulled = [
        f for f in frames
        if float(f["mechanics"]["trigger_pull_deg"]) > 5.0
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
        if abs(float(f["mechanics"]["mag_axis_disp_m"])) > 0.020
        and float(f["contacts"]["left_hand_to_mag_m"]) > 0.045
    ]
    if mag_moved:
        sample = mag_moved[0]
        flags.append(
            f"telekinetic_magazine: {len(mag_moved)} frame(s) |mag_mm| > 20 while lh_to_mag_mm > 45 "
            f"(e.g. F{sample['frame']}: mag_mm={sample['mechanics']['mag_axis_disp_m']*1000:.1f}, "
            f"lh_to_mag_mm={sample['contacts']['left_hand_to_mag_m']*1000:.1f})"
        )

    rack_only = [
        f for f in frames
        if float(f["mechanics"]["slide_travel_m"]) > 0.020
        and float(f["mechanics"]["trigger_pull_deg"]) < 5.0
        and abs(float(f["mechanics"]["recoil_pitch_deg"])) < 2.0
        and float(f["contacts"]["left_hand_to_slide_grab_m"]) > 0.065
    ]
    if rack_only:
        sample = rack_only[0]
        flags.append(
            f"telekinetic_slide_rack: {len(rack_only)} frame(s) slide_mm > 20 without firing recoil "
            f"while lh_to_slide_mm > 65 "
            f"(e.g. F{sample['frame']}: slide_mm={sample['mechanics']['slide_travel_m']*1000:.1f}, "
            f"lh_to_slide_mm={sample['contacts']['left_hand_to_slide_grab_m']*1000:.1f})"
        )
    return flags


def _compact_telemetry(telemetry: dict[str, Any], det_flags: list[str]) -> dict[str, Any]:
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
        "keyframes": key_rows,
    }


def _build_prompts(
    telemetry: dict[str, Any],
    rubric: dict[str, Any],
    ref_files: list[str],
    det_flags: list[str],
) -> tuple[str, str]:
    compact = _compact_telemetry(telemetry, det_flags)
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
        "   - telekinetic_slide_rack: ONLY when `slide_mm > 20` AND `trig_deg < 5` AND `|recoil_deg| < 2` "
        "AND `lh_to_slide_mm > 65`.\n"
        "   - Support-grip grounding (trigger_discipline): ALWAYS compare the visual X-Ray frames AND `lh_to_grip_mm` "
        "(`start_left_hand_to_grip_m` vs `end_left_hand_to_grip_m`)! The left support hand (`hand_ik.L`) MUST move UP "
        "onto the pistol grip (distance to `socket_grip` decreases). If `hand_ik.L` drops DOWN away from the grip/below "
        "the magazine (or `end_left_hand_to_grip_m` increases by >10mm), penalize `mechanics` and `contacts` strictly "
        "(do NOT reward 0 collisions when the left hand abandoned the grip!).\n"
        "   - If 1 deterministic flag fires, cap `contacts <= 1`; if >= 2 flags fire, cap `contacts = 0`.\n"
        "3. collisions (0-2): Combine red X-Ray highlights and telemetry collision counts:\n"
        "   - 2: 0 collisions (or trivial 1-frame <=5 poly graze barely visible).\n"
        "   - 1: minor/brief intersections (<=25 max colliding polygons, <=3 frames).\n"
        "   - 0: severe/sustained red X-Ray intersections (>25 max colliding polygons or major hand-through-gun clipping).\n"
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


def _reconcile_live_evaluation(ev: JudgeEvaluation, det_flags: list[str]) -> JudgeEvaluation:
    """Deterministically ground live VLM telekinesis flags against full-frame telemetry."""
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

    contacts = ev.contacts
    c_reason = ev.contacts_reason
    if len(det_flags) >= 2 and contacts > 0:
        contacts = 0
        c_reason = f"{c_reason} [Grounded cap -> 0 due to {len(det_flags)} deterministic telekinesis flags across all frames.]"
    elif len(det_flags) == 1 and contacts > 1:
        contacts = 1
        c_reason = f"{c_reason} [Grounded cap -> 1 due to deterministic telekinesis flag.]"
    elif not det_flags and any(f.split(":", 1)[0].strip() in known_prefixes for f in ev.telekinesis_flags):
        # Remove false-positive flag text from output; don't inflate contacts if VLM saw other contact flaws
        c_reason = f"{c_reason} [Note: ungrounded telekinesis flag stripped against full-frame telemetry.]"

    return ev.model_copy(
        update={
            "contacts": contacts,
            "contacts_reason": c_reason,
            "telekinesis_flags": kept_flags,
        }
    )


def _score_dry_run(telemetry: dict[str, Any], rubric: dict[str, Any], det_flags: list[str]) -> JudgeEvaluation:
    summary = telemetry.get("summary", {})
    frames = telemetry.get("frames", [])
    task_type = rubric.get("task_type", "general")

    slide_mm = float(summary.get("max_slide_travel_m", 0.0)) * 1000.0
    mag_mm = float(summary.get("max_mag_extract_m", 0.0)) * 1000.0
    trig_deg = float(summary.get("max_trigger_pull_deg", 0.0))
    mag_off_mm = float(summary.get("max_mag_off_axis_m", 0.0)) * 1000.0
    ret_pos = float(summary.get("idle_return_max_pos_err_m", 0.0))
    last_f = frames[-1] if frames else {}

    if task_type == "trigger_discipline":
        end_idx_mm = float(last_f.get("contacts", {}).get("index_to_trigger_m", 0.0)) * 1000.0
        first_f = frames[0] if frames else {}
        has_grip = (
            "left_hand_to_grip_m" in first_f.get("contacts", {})
            and "left_hand_to_grip_m" in last_f.get("contacts", {})
        )
        start_grip_mm = float(first_f.get("contacts", {}).get("left_hand_to_grip_m", 0.0)) * 1000.0
        end_grip_mm = float(last_f.get("contacts", {}).get("left_hand_to_grip_m", 0.0)) * 1000.0
        lh_moved_away = has_grip and (end_grip_mm > start_grip_mm + 10.0)
        if trig_deg < 2.0 and end_idx_mm >= 30.0 and not lh_moved_away:
            mechanics, m_reason = 2, (
                f"Safe trigger discipline held (trig={trig_deg:.1f}deg, end Idx->Trig={end_idx_mm:.1f}mm"
                + (f", LH->Grip {start_grip_mm:.1f}->{end_grip_mm:.1f}mm" if has_grip else "")
                + ")."
            )
        elif lh_moved_away:
            mechanics, m_reason = 0 if (end_grip_mm > start_grip_mm + 25.0) else 1, (
                f"Left support hand moved AWAY from socket_grip "
                f"(LH->Grip {start_grip_mm:.1f}->{end_grip_mm:.1f}mm, trig={trig_deg:.1f}deg)."
            )
        elif trig_deg < 8.0 and end_idx_mm >= 20.0:
            mechanics, m_reason = 1, f"Partial trigger clearance (trig={trig_deg:.1f}deg, end Idx->Trig={end_idx_mm:.1f}mm)."
        else:
            mechanics, m_reason = 0, f"Trigger discipline failed (trig={trig_deg:.1f}deg, end Idx->Trig={end_idx_mm:.1f}mm)."
    elif task_type == "fire_and_recoil":
        ok_slide = slide_mm >= 30.0
        ok_trig = trig_deg >= 12.0
        ok_recoil = float(summary.get("max_abs_recoil_pitch_deg", 0.0)) >= 4.0
        hits = sum((ok_slide, ok_trig, ok_recoil))
        mechanics = 2 if hits == 3 else (1 if hits >= 1 else 0)
        m_reason = f"Dry-run fire check: slide={slide_mm:.1f}mm, trig={trig_deg:.1f}deg, recoil={summary.get('max_abs_recoil_pitch_deg', 0.0):.1f}deg."
    elif task_type == "empty_reload":
        ok_mag = mag_mm >= 90.0 and mag_off_mm <= 20.0
        ok_slide = slide_mm >= 30.0
        mechanics = 2 if (ok_mag and ok_slide) else (1 if (ok_mag or ok_slide) else 0)
        m_reason = f"Dry-run reload check: mag={mag_mm:.1f}mm (off={mag_off_mm:.1f}mm), slide={slide_mm:.1f}mm."
    else:
        has_action = slide_mm >= 20.0 or mag_mm >= 50.0 or trig_deg >= 10.0
        mechanics = 2 if has_action else 0
        m_reason = f"Dry-run general check: slide={slide_mm:.1f}mm, mag={mag_mm:.1f}mm, trig={trig_deg:.1f}deg."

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

    max_polys = int(summary.get("max_colliding_polygons", 0))
    col_frames = int(summary.get("frames_with_collisions", 0))
    if max_polys == 0:
        collisions, col_reason = 2, "Zero BVH collisions across all evaluated frames."
    elif max_polys <= 25 and col_frames <= 3:
        collisions, col_reason = 1, f"Minor collision graze ({max_polys} max polys over {col_frames} frame(s))."
    else:
        collisions, col_reason = 0, f"Severe collision clipping ({max_polys} max polys over {col_frames} frame(s))."

    jv = int(summary.get("frames_with_joint_violations", 0))
    wo = int(summary.get("frames_with_wrist_overbend", 0))
    if jv == 0 and wo == 0:
        anatomy, a_reason = 2, "All finger limits respected and wrists stayed below 85 deg overbend threshold."
    elif jv <= 2 and wo <= 2:
        anatomy, a_reason = 1, f"Minor anatomical warnings (joint_violation_frames={jv}, wrist_overbend_frames={wo})."
    else:
        anatomy, a_reason = 0, f"Severe anatomical breaks (joint_violation_frames={jv}, wrist_overbend_frames={wo})."

    if max_polys > 25 or mechanics == 0:
        readability = 0 if (max_polys > 100 and mechanics == 0) else 1
        r_reason = f"Reduced readability due to mechanics={mechanics} or max_col_polys={max_polys}."
    elif task_type == "trigger_discipline":
        readability, r_reason = 2, "Clean safe pose settle inside view (dry-run)."
    elif ret_pos <= 0.005:
        readability, r_reason = 2, f"Returns cleanly to idle (max_pos_err={ret_pos:.4f}m)."
    elif ret_pos <= 0.025:
        readability, r_reason = 1, f"Slight idle return drift (max_pos_err={ret_pos:.4f}m)."
    else:
        readability, r_reason = 0, f"Poor idle return (max_pos_err={ret_pos:.4f}m)."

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
            f"[DRY-RUN] Total {mechanics + contacts + collisions + anatomy + readability}/10 "
            f"(telekinesis_flags={len(det_flags)}, max_col_polys={max_polys})."
        ),
    )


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
                "Pass --dry-run (or set VLM_DRY_RUN=1) for offline CI testing."
            )

    if prov == "gemini":
        key = gem_key or vlm_key
        if not key:
            raise RuntimeError("GEMINI_API_KEY not set in verifier environment.")
        base = args.api_base or env_base or "https://generativelanguage.googleapis.com/v1beta"
        model = args.model or env_model or "gemini-2.5-flash"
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


def _post_with_retry(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    last_err = "unknown error"
    for attempt in range(3):
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code in RETRYABLE_STATUS_CODES and attempt < 2:
                time.sleep(1.5 * (2 ** attempt))
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"VLM API returned HTTP {resp.status_code} (check verifier API key/model/quota)")
            return resp.json()
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_err = type(exc).__name__
            if attempt < 2:
                time.sleep(1.5 * (2 ** attempt))
                continue
            raise RuntimeError(f"VLM API transport failure after retries: {last_err}") from None
    raise RuntimeError(f"VLM API call failed: {last_err}")


def _call_gemini(
    api_key: str,
    api_base: str,
    model: str,
    system_prompt: str,
    user_text: str,
    img_b64: str,
    timeout: float,
) -> JudgeEvaluation:
    url = f"{api_base}/models/{model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": user_text},
                    {"inline_data": {"mime_type": "image/png", "data": img_b64}},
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
    data = _post_with_retry(url, headers, payload, timeout)
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini returned no candidates (promptFeedback={data.get('promptFeedback')})")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    if not parts or "text" not in parts[0]:
        raise RuntimeError(f"Gemini returned empty content (finishReason={candidates[0].get('finishReason')})")
    return JudgeEvaluation.model_validate_json(parts[0]["text"])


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
    data = _post_with_retry(url, headers, payload, timeout)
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

    det_flags = _detect_telekinesis(telemetry)
    dry_run = args.dry_run or os.environ.get("VLM_DRY_RUN", "").strip().lower() in ("1", "true", "yes")
    t0 = time.perf_counter()
    if dry_run:
        mode = "dry-run"
        provider = "heuristic"
        model = "deterministic-ci-v1"
        evaluation = _score_dry_run(telemetry, rubric, det_flags)
    else:
        mode = "live"
        provider, api_key, api_base, model = _resolve_provider(args)
        system_prompt, user_text = _build_prompts(telemetry, rubric, ref_files, det_flags)
        img_b64 = base64.b64encode(cs_path.read_bytes()).decode("ascii")
        if provider == "gemini":
            raw_eval = _call_gemini(api_key, api_base, model, system_prompt, user_text, img_b64, args.timeout)
        else:
            raw_eval = _call_openai_compat(api_key, api_base, model, system_prompt, user_text, img_b64, args.timeout)
        evaluation = _reconcile_live_evaluation(raw_eval, det_flags)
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
