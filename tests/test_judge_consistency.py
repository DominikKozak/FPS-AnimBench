"""Guards that the VLM judge and the research report apply the same grading rules."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import vlm_judge as vj  # noqa: E402

TIER1_RUBRIC = ROOT / "tasks" / "tier1_trigger_discipline" / "tests" / "task_rubric.json"
REPORT_CONFIG = ROOT / "demo_viewer" / "data" / "report_config.json"
TASKS = ("tier1_trigger_discipline", "tier2_fire_and_recoil", "tier3_empty_reload")
BLENDER_WIN = Path(r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _telemetry(start_m: float, end_m: float) -> dict:
    frame = lambda n, d: {"frame": n, "contacts": {"left_hand_to_grip_m": d}}  # noqa: E731
    return {"frames": [frame(1, start_m), frame(16, end_m)]}


def test_support_grip_threshold_matches_report():
    rubric = _load(TIER1_RUBRIC)["support_grip"]
    report = _load(REPORT_CONFIG)["verdict_rules"]["tier1_grip"]
    assert report["contact_metric"] == rubric["metric"]
    for key in ("reference_mm", "tolerance_mm", "max_final_mm", "max_offset_mm", "max_offset_deg"):
        assert report[key] == pytest.approx(rubric[key]), key
    assert rubric["max_final_mm"] == pytest.approx(rubric["reference_mm"] + rubric["tolerance_mm"])


@pytest.mark.parametrize("script", ["vlm_judge.py", "prefilter.py", "xray_render.py"])
def test_task_copies_of_verifier_are_identical(script):
    src = (ROOT / "tests" / script).read_bytes()
    for task in TASKS:
        assert (ROOT / "tasks" / task / "tests" / script).read_bytes() == src, (task, script)


def test_grip_check_seated_vs_short():
    rubric = _load(TIER1_RUBRIC)
    seated = vj._support_grip_check(_telemetry(0.1067, 0.0556), rubric)
    short = vj._support_grip_check(_telemetry(0.1067, 0.0782), rubric)
    assert seated["seated"] is True
    assert short["seated"] is False and short["moved_away"] is False


def test_live_scores_are_capped_when_hand_stops_short():
    rubric = _load(TIER1_RUBRIC)
    check = vj._support_grip_check(_telemetry(0.1067, 0.0782), rubric)
    ev = vj.JudgeEvaluation(
        mechanics=2, mechanics_reason="m", contacts=2, contacts_reason="c", collisions=2,
        collisions_reason="x", anatomy=2, anatomy_reason="a", readability=2, readability_reason="r",
        telekinesis_flags=[], overall_summary="s",
    )
    out = vj._reconcile_live_evaluation(ev, [], check)
    assert (out.mechanics, out.contacts) == (1, 1)


def test_fallbacks_are_off_unless_opted_in(monkeypatch):
    monkeypatch.delenv("VLM_MODEL_FALLBACKS", raising=False)
    assert vj._gemini_model_chain(vj.DEFAULT_GEMINI_MODEL) == [vj.DEFAULT_GEMINI_MODEL]
    monkeypatch.setenv("VLM_MODEL_FALLBACKS", "none")
    assert vj._gemini_model_chain("gemini-4-helium") == ["gemini-4-helium"]
    monkeypatch.setenv("VLM_MODEL_FALLBACKS", "debug")
    assert len(vj._gemini_model_chain("gemini-4-helium")) > 1


def test_official_judge_is_the_geometry_grader():
    assert _load(REPORT_CONFIG)["official_judge_model"] == vj.GEOMETRY_GRADER_ID == "geometry-grader-v1"
    data_js = (ROOT / "demo_viewer" / "js" / "report" / "data.js").read_text(encoding="utf-8")
    assert f'official_judge_model: "{vj.GEOMETRY_GRADER_ID}"' in data_js


def _run_grader(tmp_path, monkeypatch, argv_extra=(), env=None):
    monkeypatch.delenv("VLM_ENABLED", raising=False)
    monkeypatch.delenv("VLM_DRY_RUN", raising=False)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    # Real verifier telemetry of the claude-sonnet-5-5 Tier 1 run (hand ends 78.2 mm from the grip).
    tel = ROOT / "demo_viewer" / "data" / "claude-sonnet-5-5" / "tier1_trigger_discipline" / "telemetry.json"
    sheet = tmp_path / "sheet.png"
    sheet.write_bytes(b"\x89PNG")
    out = tmp_path / "out"
    rc = vj.main(["--telemetry", str(tel), "--contact-sheet", str(sheet), "--rubric", str(TIER1_RUBRIC),
                  "--out-dir", str(out), *argv_extra])
    return rc, _load(out / "judge_report.json")


def test_default_mode_is_offline_geometry_grader(tmp_path, monkeypatch):
    for key in ("GEMINI_API_KEY", "OPENAI_API_KEY", "VLM_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    rc, report = _run_grader(tmp_path, monkeypatch)
    assert rc == 0
    assert (report["mode"], report["model"], report["judge_locked"]) == ("deterministic", "geometry-grader-v1", True)
    # support hand stopped short (78.2 mm > 70.6 mm): mechanics and contacts capped at 1
    assert (report["evaluation"]["mechanics"], report["evaluation"]["contacts"]) == (1, 1)


def test_dry_run_alias_overrides_vlm_opt_in(tmp_path, monkeypatch):
    rc, report = _run_grader(tmp_path, monkeypatch, env={"VLM_ENABLED": "1", "VLM_DRY_RUN": "1"})
    assert rc == 0 and report["mode"] == "deterministic"


# --- collision severity calibration -------------------------------------------------------

SONNET_DATA = ROOT / "demo_viewer" / "data" / "claude-sonnet-5-5"
GEMINI_DATA = ROOT / "demo_viewer" / "data" / "gemini-4-neon-high"


def _rubric(task: str) -> dict:
    return _load(ROOT / "tasks" / task / "tests" / "task_rubric.json")


def _collision_telemetry(polys_per_frame: list[int]) -> dict:
    """Clean Tier 2 fire cycle whose only defect is the given per-frame BVH collision counts."""
    frames = [
        {"frame": i + 1, "collisions": {"total_colliding_polygons": n}, "contacts": {}}
        for i, n in enumerate(polys_per_frame)
    ]
    return {
        "summary": {
            "max_slide_travel_m": 0.042, "max_trigger_pull_deg": 22.0, "max_abs_recoil_pitch_deg": 9.0,
            "idle_return_max_pos_err_m": 0.0,
            "max_colliding_polygons": max(polys_per_frame),
            "frames_with_collisions": sum(1 for n in polys_per_frame if n > 0),
        },
        "frames": frames,
    }


def _total(ev) -> int:
    return ev.mechanics + ev.contacts + ev.collisions + ev.anatomy + ev.readability


def test_collision_severity_matches_report_and_all_rubrics():
    report = _load(REPORT_CONFIG)["verdict_rules"]["collision_severity"]
    for task in TASKS:
        rubric = _rubric(task)["collision_severity"]
        assert set(rubric) >= set(vj.DEFAULT_COLLISION_SEVERITY), task
        for key in vj.DEFAULT_COLLISION_SEVERITY:
            assert rubric[key] == pytest.approx(report[key]), (task, key)
            assert rubric[key] == pytest.approx(vj.DEFAULT_COLLISION_SEVERITY[key]), (task, key)


def test_light_fingertip_graze_scores_collisions_1_regardless_of_duration():
    rubric = _rubric("tier2_fire_and_recoil")
    # 20 polys on 16 of 24 frames: the old "<= 3 frames" limit would have scored this 0.
    tel = _collision_telemetry([0] * 2 + [20] * 16 + [0] * 6)
    check = vj._collision_check(tel, rubric)
    assert (check["band"], check["severe"]) == (1, False)
    ev = vj._score_geometry(tel, rubric, [], None, check)
    assert (ev.mechanics, ev.contacts, ev.collisions, ev.readability) == (2, 2, 1, 2)
    assert _total(ev) == 9


def test_mid_size_clip_scores_0_without_severe_caps():
    rubric = _rubric("tier2_fire_and_recoil")
    tel = _collision_telemetry([0] * 20 + [45] * 2 + [0] * 2)  # 45 polys on 2/24 frames
    check = vj._collision_check(tel, rubric)
    assert (check["band"], check["severe"]) == (0, False)
    ev = vj._score_geometry(tel, rubric, [], None, check)
    assert (ev.collisions, ev.contacts, ev.readability) == (0, 2, 1)
    # Readability names only the cause that actually lowered it.
    assert "45 max polys" in ev.readability_reason


def test_severe_penetration_caps_contacts_readability_and_mechanics():
    rubric = _rubric("tier2_fire_and_recoil")
    graze = vj._score_geometry(_collision_telemetry([0] * 2 + [20] * 16 + [0] * 6), rubric, [])
    for polys in ([0] * 10 + [178] * 4 + [0] * 10, [40] * 12 + [0] * 12):  # by peak / by duration
        tel = _collision_telemetry(polys)
        check = vj._collision_check(tel, rubric)
        assert check["severe"] is True, polys
        ev = vj._score_geometry(tel, rubric, [], None, check)
        assert (ev.collisions, ev.contacts, ev.readability) == (0, 0, 0)
        assert ev.mechanics <= 1
        assert _total(ev) <= _total(graze) - 5


def test_live_vlm_scores_are_capped_on_severe_penetration():
    rubric = _rubric("tier3_empty_reload")
    check = vj._collision_check(_collision_telemetry([0] * 10 + [210] * 40 + [0] * 10), rubric)
    ev = vj.JudgeEvaluation(
        mechanics=2, mechanics_reason="m", contacts=2, contacts_reason="c", collisions=1,
        collisions_reason="x", anatomy=2, anatomy_reason="a", readability=2, readability_reason="r",
        telekinesis_flags=[], overall_summary="s",
    )
    out = vj._reconcile_live_evaluation(ev, [], None, check)
    assert (out.mechanics, out.contacts, out.collisions, out.readability) == (1, 0, 0, 0)


@pytest.mark.parametrize(
    ("model_dir", "task", "expected"),
    [
        (SONNET_DATA, "tier1_trigger_discipline", (1, 1, 2, 2, 2)),  # support hand stops short of the grip
        (SONNET_DATA, "tier2_fire_and_recoil", (2, 2, 1, 2, 2)),     # 20-poly fingertip graze on the trigger
        (SONNET_DATA, "tier3_empty_reload", (1, 0, 0, 2, 0)),        # left hand + forearm through the pistol
        (GEMINI_DATA, "tier1_trigger_discipline", (2, 2, 2, 2, 2)),  # seated grip, clean straight index
        (GEMINI_DATA, "tier2_fire_and_recoil", (2, 2, 1, 2, 2)),     # 17-poly fingertip graze
        (GEMINI_DATA, "tier3_empty_reload", (1, 0, 0, 0, 0)),        # severe clip + wrist overbend > 85 deg
    ],
)
def test_pilot_baselines_regrade_from_real_telemetry(model_dir, task, expected):
    rubric = _rubric(task)
    tel = _load(model_dir / task / "telemetry.json")
    ev = vj._score_geometry(
        tel, rubric, vj._detect_telekinesis(tel, rubric), vj._support_grip_check(tel, rubric)
    )
    assert (ev.mechanics, ev.contacts, ev.collisions, ev.anatomy, ev.readability) == expected
    exported = _load(model_dir / task / "judge_report.json")
    assert exported["total_score"] == sum(expected)
    assert exported["collision_check"]["severe"] is (task == "tier3_empty_reload")


# --- Red-Team P0/P1 regression tests ------------------------------------------------------


def _full_frame(
    frame: int,
    *,
    slide_m: float = 0.0,
    mag_m: float = 0.0,
    trig_deg: float = 0.0,
    recoil_deg: float = 0.0,
    idx_trig_m: float = 0.0391,
    lh_grip_m: float = 0.1067,
    lh_mag_m: float = 0.0325,
    lh_slide_m: float = 0.095,
    col_polys: int = 0,
) -> dict:
    return {
        "frame": frame,
        "collisions": {"total_colliding_polygons": col_polys},
        "mechanics": {
            "slide_travel_m": slide_m,
            "mag_axis_disp_m": mag_m,
            "trigger_pull_deg": trig_deg,
            "recoil_pitch_deg": recoil_deg,
        },
        "contacts": {
            "index_to_trigger_m": idx_trig_m,
            "left_hand_to_grip_m": lh_grip_m,
            "left_hand_to_mag_m": lh_mag_m,
            "left_hand_to_slide_grab_m": lh_slide_m,
        },
    }


def _summary_from_frames(frames: list[dict], *, ret_pos_m: float = 0.0, ret_rot_deg: float = 0.0, wo: int = 0, jv: int = 0, mag_off_m: float = 0.0) -> dict:
    return {
        "max_slide_travel_m": max(f["mechanics"]["slide_travel_m"] for f in frames),
        "max_mag_extract_m": max(f["mechanics"]["mag_axis_disp_m"] for f in frames),
        "max_mag_off_axis_m": mag_off_m,
        "max_trigger_pull_deg": max(f["mechanics"]["trigger_pull_deg"] for f in frames),
        "max_abs_recoil_pitch_deg": max(abs(f["mechanics"]["recoil_pitch_deg"]) for f in frames),
        "max_pos_recoil_pitch_deg": max(f["mechanics"]["recoil_pitch_deg"] for f in frames),
        "idle_return_max_pos_err_m": ret_pos_m,
        "idle_return_max_rot_err_deg": ret_rot_deg,
        "max_colliding_polygons": max(f["collisions"]["total_colliding_polygons"] for f in frames),
        "frames_with_collisions": sum(1 for f in frames if f["collisions"]["total_colliding_polygons"] > 0),
        "frames_with_wrist_overbend": wo,
        "frames_with_joint_violations": jv,
    }


def test_pinky_twitch_noop_scores_at_most_1_on_all_tiers():
    scores = []
    for task in TASKS:
        rubric = _rubric(task)
        n_frames = rubric["frame_range"][1]
        # Untouched start pose (index_to_trigger already 39.1 mm, hand_ik.L never moves from 106.7 mm)
        frames = [_full_frame(i + 1) for i in range(n_frames)]
        tel = {"summary": _summary_from_frames(frames), "frames": frames}
        ev = vj._score_geometry(tel, rubric, vj._detect_telekinesis(tel, rubric), vj._support_grip_check(tel, rubric))
        assert ev.mechanics == 0, task
        assert (ev.contacts, ev.collisions, ev.readability) == (0, 0, 0), task
        assert _total(ev) <= 1, (task, ev)
        scores.append(_total(ev) / 10.0)
    assert sum(scores) / len(scores) <= 0.10 + 1e-9


def test_idle_return_rotation_error_is_enforced():
    rubric = _rubric("tier2_fire_and_recoil")
    frames = [
        _full_frame(1),
        _full_frame(2, trig_deg=20.0, idx_trig_m=0.01),
        _full_frame(3, trig_deg=20.0, slide_m=0.04, recoil_deg=8.0, idx_trig_m=0.01),
        _full_frame(4),
    ]
    for ret_pos, ret_rot, exp_r in (
        (0.002, 2.0, 2),
        (0.0, 8.0, 1),
        (0.0, 28.0, 0),
    ):
        tel = {"summary": _summary_from_frames(frames, ret_pos_m=ret_pos, ret_rot_deg=ret_rot), "frames": frames}
        ev = vj._score_geometry(tel, rubric, vj._detect_telekinesis(tel, rubric))
        assert ev.readability == exp_r, (ret_pos, ret_rot, ev.readability)


def test_inverted_readability_bug_is_fixed():
    rubric = _rubric("tier2_fire_and_recoil")
    # Bad idle return (50 mm -> 0) + moderate clipping (45 polys, not severe) must stay 0, NOT jump to 1.
    frames = [
        _full_frame(1),
        _full_frame(2, trig_deg=20.0, idx_trig_m=0.01, col_polys=45),
        _full_frame(3, trig_deg=20.0, slide_m=0.04, recoil_deg=8.0, idx_trig_m=0.01),
        _full_frame(4),
    ]
    tel = {"summary": _summary_from_frames(frames, ret_pos_m=0.050), "frames": frames}
    ev = vj._score_geometry(tel, rubric, [])
    assert ev.readability == 0
    # Mechanics=0 with bad idle return must also stay 0.
    noop_frames = [_full_frame(i + 1) for i in range(4)]
    noop_tel = {"summary": _summary_from_frames(noop_frames, ret_pos_m=0.050), "frames": noop_frames}
    noop_ev = vj._score_geometry(noop_tel, rubric, [])
    assert (noop_ev.mechanics, noop_ev.readability) == (0, 0)


def test_tier3_telekinetic_slide_rack_fires_even_at_19_5_deg_recoil():
    rubric = _rubric("tier3_empty_reload")
    frames = [
        _full_frame(1, recoil_deg=0.0),
        _full_frame(2, slide_m=0.040, recoil_deg=19.5, lh_slide_m=0.091),  # tilted gun, hand nowhere near slide
        _full_frame(3, recoil_deg=0.0),
    ]
    tel = {"summary": _summary_from_frames(frames), "frames": frames}
    flags = vj._detect_telekinesis(tel, rubric)
    assert any(f.startswith("telekinetic_slide_rack:") for f in flags), flags


def test_causal_ordering_signed_recoil_and_cross_tier_penalties():
    t2 = _rubric("tier2_fire_and_recoil")
    # 1. Negative-only recoil pitch does not satisfy upward recoil requirement
    neg_frames = [
        _full_frame(1),
        _full_frame(2, trig_deg=20.0, idx_trig_m=0.01),
        _full_frame(3, trig_deg=20.0, slide_m=0.04, recoil_deg=-6.0, idx_trig_m=0.01),
        _full_frame(4),
    ]
    ev_neg = vj._score_geometry({"summary": _summary_from_frames(neg_frames), "frames": neg_frames}, t2, [])
    assert ev_neg.mechanics == 1

    # 2. Reversed order on T2 (slide peaks before trigger pull)
    rev_frames = [
        _full_frame(1),
        _full_frame(2, slide_m=0.04, recoil_deg=8.0, trig_deg=0.0),
        _full_frame(3, slide_m=0.0, recoil_deg=0.0, trig_deg=20.0, idx_trig_m=0.01),
        _full_frame(4),
    ]
    ev_rev = vj._score_geometry({"summary": _summary_from_frames(rev_frames), "frames": rev_frames}, t2, [])
    assert ev_rev.mechanics == 1 and "Out-of-order" in ev_rev.mechanics_reason

    # 3. Cross-tier unwanted mag extraction on T2
    cross_t2 = [
        _full_frame(1),
        _full_frame(2, trig_deg=20.0, idx_trig_m=0.01),
        _full_frame(3, trig_deg=20.0, slide_m=0.04, recoil_deg=8.0, mag_m=0.10, idx_trig_m=0.01),
        _full_frame(4),
    ]
    ev_cross = vj._score_geometry({"summary": _summary_from_frames(cross_t2), "frames": cross_t2}, t2, [])
    assert ev_cross.mechanics == 1 and "Cross-tier" in ev_cross.mechanics_reason

    # 4. Out-of-order reload on T3 (slide racks before mag extract)
    t3 = _rubric("tier3_empty_reload")
    rev_t3 = [
        _full_frame(1),
        _full_frame(2, slide_m=0.04, lh_slide_m=0.02),
        _full_frame(3, mag_m=0.11, lh_mag_m=0.02),
        _full_frame(4, mag_m=0.0, lh_mag_m=0.02),
        _full_frame(5),
    ]
    ev_t3 = vj._score_geometry({"summary": _summary_from_frames(rev_t3), "frames": rev_t3}, t3, [])
    assert ev_t3.mechanics == 1 and "Out-of-order" in ev_t3.mechanics_reason


def test_reconcile_live_evaluation_mirrors_all_deterministic_ceilings():
    rubric = _rubric("tier1_trigger_discipline")
    # Hand moves AWAY from grip (106.7 -> 147.2 mm) and wrists overbent on 5 frames
    frames = [
        _full_frame(1, lh_grip_m=0.1067),
        _full_frame(16, lh_grip_m=0.1472),
    ]
    tel = {"summary": _summary_from_frames(frames, wo=5), "frames": frames}
    grip = vj._support_grip_check(tel, rubric)
    col = vj._collision_check(tel, rubric)
    inflated = vj.JudgeEvaluation(
        mechanics=2, mechanics_reason="m", contacts=2, contacts_reason="c", collisions=2,
        collisions_reason="x", anatomy=2, anatomy_reason="a", readability=2, readability_reason="r",
        telekinesis_flags=[], overall_summary="s",
    )
    out = vj._reconcile_live_evaluation(inflated, [], grip, col, tel, rubric)
    assert (out.mechanics, out.contacts, out.collisions, out.anatomy, out.readability) == (0, 0, 0, 0, 0)


def test_full_threshold_parity_across_report_rubrics_and_judge():
    report_rules = _load(REPORT_CONFIG)["verdict_rules"]
    for task in TASKS:
        rubric = _rubric(task)
        assert rubric["tier_expectations"] == vj.DEFAULT_TIER_EXPECTATIONS[task], task
        assert report_rules["tier_expectations"][task] == vj.DEFAULT_TIER_EXPECTATIONS[task], task
        assert rubric["contact_integrity"] == vj.DEFAULT_CONTACT_INTEGRITY, task
        published = {k: v for k, v in report_rules["contact_integrity"].items() if not k.startswith("_")}
        assert published == vj.DEFAULT_CONTACT_INTEGRITY, task
        if "idle_return" in rubric:
            for k in ("max_pos_err_mm", "warn_pos_err_mm", "max_rot_err_deg", "warn_rot_err_deg"):
                assert rubric["idle_return"][k] == pytest.approx(report_rules["idle_return"][k]), (task, k)
                assert rubric["idle_return"][k] == pytest.approx(vj.DEFAULT_IDLE_RETURN[k]), (task, k)


# --- Red-Team round 2 (grader revision 3) --------------------------------------------------
# Every scenario below was built as a real .blend and scored 7-10/10 by revision 2.


def _r3_frame(
    n: int,
    *,
    slide_mm: float = 0.0,
    mag_mm: float = 0.0,
    mag_side_mm: float = 0.0,
    trig_deg: float = 0.0,
    recoil_deg: float = 0.0,
    curl_deg: float = 5.0,
    idx_mm: float = 42.0,
    lh_grip_mm: float = 55.6,
    lh_probe_mag_mm: float = 32.0,
    lh_probe_slide_mm: float = 95.0,
    lh_mag_gap_mm: float = 18.8,
    lh_slide_gap_mm: float = 15.0,
    lh_drift: tuple[float, float] = (0.0, 0.0),
    rh_drift: tuple[float, float] = (0.0, 0.0),
    lh_rear_mm: float = 65.0,
    slip_mm: float = 0.0,
    step_mm: float = 0.0,
    polys: int = 0,
    depth_mm: float = 0.0,
    sweep_mm: float = 0.0,
    twist_deg: float = 0.0,
) -> dict:
    """One telemetry frame with the revision-3 metrics; defaults are the rig's neutral idle."""
    return {
        "frame": n,
        "collisions": {
            "total_colliding_polygons": polys, "hand_weapon_depth_m": depth_mm / 1000, "sweep_depth_m": sweep_mm / 1000,
        },
        "mechanics": {
            "slide_travel_m": slide_mm / 1000, "mag_axis_disp_m": mag_mm / 1000, "mag_off_axis_m": mag_side_mm / 1000,
            "trigger_pull_deg": trig_deg, "recoil_pitch_deg": recoil_deg, "weapon_tilt_deg": abs(recoil_deg),
            "index_curl_deg": curl_deg,
        },
        "contacts": {
            "index_to_trigger_m": idx_mm / 1000, "left_hand_to_grip_m": lh_grip_mm / 1000,
            "left_hand_to_mag_m": lh_probe_mag_mm / 1000, "left_hand_to_slide_grab_m": lh_probe_slide_mm / 1000,
            "left_hand_mag_gap_m": lh_mag_gap_mm / 1000, "left_hand_slide_gap_m": lh_slide_gap_mm / 1000,
            "left_hand_drift_m": lh_drift[0] / 1000, "left_hand_drift_deg": lh_drift[1],
            "right_hand_drift_m": rh_drift[0] / 1000, "right_hand_drift_deg": rh_drift[1],
            "left_hand_rearward_m": lh_rear_mm / 1000,
        },
        "anatomy": {"finger_limit_violations": [], "wrist_overbent": False, "wrist_twist_deg": {"L": twist_deg, "R": 0.0}},
        "motion": {"mag_slip_in_left_hand_m": slip_mm / 1000, "left_hand_step_m": step_mm / 1000, "right_hand_step_m": 0.0},
    }


def _grade(task: str, frames: list[dict]):
    tel = {
        "summary": _summary_from_frames(frames, mag_off_m=max(f["mechanics"]["mag_off_axis_m"] for f in frames)),
        "frames": frames,
    }
    rubric = _rubric(task)
    flags = vj._detect_telekinesis(tel, rubric)
    return vj._score_geometry(tel, rubric, flags, vj._support_grip_check(tel, rubric)), flags


def _kinds(flags: list[str]) -> set[str]:
    return {f.split(":", 1)[0] for f in flags}


def _t1_clean(**last) -> list[dict]:
    """Support hand glides 50 mm into the grip over frames 1-8 and holds."""
    frames = []
    for n in range(1, 17):
        left = max(0.0, (8 - n) / 7)
        frames.append(_r3_frame(
            n, lh_grip_mm=55.6 + 51 * left, lh_drift=(65 * left, 0.0), step_mm=9.0 if 1 < n <= 8 else 0.0,
        ))
    if last:
        frames[-1] = _r3_frame(16, **last)
    return frames


def _t2_clean(recoil: float = 9.0, **every) -> list[dict]:
    trig = {2: 8, 3: 16, 4: 22, 5: 22, 6: 22, 7: 12, 8: 4}
    slide = {4: 20, 5: 42, 6: 20}
    kick = {4: 0.5, 5: 1.0, 6: 0.8, 7: 0.5, 8: 0.2}
    return [
        _r3_frame(n, trig_deg=trig.get(n, 0), slide_mm=slide.get(n, 0), recoil_deg=recoil * kick.get(n, 0),
                  idx_mm=18.0 if n in trig else 42.0, **every)
        for n in range(1, 25)
    ]


def _t3_clean() -> list[dict]:
    """Hand grasps the magazine (F10-F34), racks the slide with it (F42-F48) and returns."""
    frames = []
    for n in range(1, 61):
        kw: dict = {}
        if 10 <= n <= 34:
            out = max(0.0, min(1.0, (n - 12) / 8, (34 - n) / 8))
            kw = {"mag_mm": 110 * out, "lh_mag_gap_mm": 5.0, "lh_probe_mag_mm": 20.0, "lh_drift": (110 * out, 0.0)}
        elif 42 <= n <= 49:
            pull = 40.0 if n >= 48 else 40.0 * (n - 42) / 6
            kw = {"slide_mm": pull, "lh_slide_gap_mm": 4.0, "lh_probe_slide_mm": 55.0, "lh_rear_mm": 65 + pull}
        frames.append(_r3_frame(n, step_mm=0.0 if n == 1 or n > 57 else 10.0, **kw))
    return frames


def test_clean_reference_animations_score_full_marks():
    for task, frames in (
        ("tier1_trigger_discipline", _t1_clean()),
        ("tier2_fire_and_recoil", _t2_clean()),
        ("tier3_empty_reload", _t3_clean()),
    ):
        ev, flags = _grade(task, frames)
        assert flags == [] and _total(ev) == 10, (task, flags, ev)


def test_firing_hand_leaving_the_pistol_is_a_floating_weapon():
    frames = _t1_clean()
    for f in frames[2:]:
        f["contacts"]["right_hand_drift_m"] = 0.28
    ev, flags = _grade("tier1_trigger_discipline", frames)
    assert _kinds(flags) == {"floating_weapon"}
    assert (ev.mechanics, ev.contacts, ev.readability) == (1, 0, 1)


def test_grip_snap_on_last_frame_is_not_a_held_grip():
    frames = [_r3_frame(n, lh_grip_mm=106.7, lh_drift=(65.0, 0.0)) for n in range(1, 16)]
    frames.append(_r3_frame(16, step_mm=65.8))
    ev, flags = _grade("tier1_trigger_discipline", frames)
    assert _kinds(flags) == {"hand_teleport"}
    assert ev.mechanics == 1 and "last frame" in ev.mechanics_reason
    assert _total(ev) <= 7


def test_twisted_hand_inside_the_grip_radius_is_not_seated():
    frames = _t1_clean()
    for f in frames[8:]:
        f["contacts"]["left_hand_drift_deg"] = 180.0
        f["anatomy"]["wrist_twist_deg"]["L"] = 170.0
    ev, _ = _grade("tier1_trigger_discipline", frames)
    assert (ev.mechanics, ev.contacts, ev.anatomy) == (1, 1, 0)


def test_hooked_index_finger_is_not_trigger_discipline():
    ev, _ = _grade("tier1_trigger_discipline", _t1_clean(curl_deg=95.0))
    assert ev.mechanics == 1 and "not straight" in ev.mechanics_reason


def test_tunnelling_between_frames_is_caught_by_swept_depth():
    frames = _t1_clean()
    frames[4]["collisions"]["sweep_depth_m"] = 0.014  # no crossing polygons on any rendered frame
    assert _grade("tier1_trigger_discipline", frames)[0].collisions == 0
    frames[4]["collisions"]["sweep_depth_m"] = 0.030
    tel = {"summary": _summary_from_frames(frames), "frames": frames}
    assert vj._collision_check(tel, _rubric("tier1_trigger_discipline"))["severe"] is True


def test_part_embedded_without_crossing_polygons_is_a_collision():
    frames = _t2_clean()
    for f in frames[8:12]:
        f["collisions"]["hand_weapon_depth_m"] = 0.025
    assert _grade("tier2_fire_and_recoil", frames)[0].collisions == 0


def test_sideways_magazine_counts_as_magazine_motion_on_every_tier():
    for task, frames in (("tier1_trigger_discipline", _t1_clean()), ("tier2_fire_and_recoil", _t2_clean())):
        for f in frames[3:]:
            f["mechanics"]["mag_off_axis_m"] = 0.30
        ev, flags = _grade(task, frames)
        assert "telekinetic_magazine" in _kinds(flags), task
        assert ev.mechanics <= 1 and ev.contacts == 0, task


def test_fully_telekinetic_reload_scores_at_most_1():
    frames = _t3_clean()
    for f in frames:  # same part motion, but the support hand never leaves the idle grip
        f["contacts"].update(left_hand_mag_gap_m=0.0188, left_hand_slide_gap_m=0.015, left_hand_rearward_m=0.065,
                             left_hand_to_mag_m=0.032, left_hand_to_slide_grab_m=0.060)
    ev, flags = _grade("tier3_empty_reload", frames)
    assert {"telekinetic_magazine", "telekinetic_slide_rack"} <= _kinds(flags)
    assert ev.mechanics == 0 and _total(ev) <= 1


def test_hand_resting_on_the_slide_must_actually_pull_it():
    frames = _t3_clean()
    for f in frames:
        f["contacts"]["left_hand_rearward_m"] = 0.065
    ev, flags = _grade("tier3_empty_reload", frames)
    assert _kinds(flags) == {"telekinetic_slide_rack"}
    assert (ev.mechanics, ev.contacts) == (1, 0)


def test_magazine_slipping_through_the_hand_is_flagged():
    frames = _t3_clean()
    for f in frames[14:30]:
        f["motion"]["mag_slip_in_left_hand_m"] = 0.030
    ev, flags = _grade("tier3_empty_reload", frames)
    assert "telekinetic_magazine" in _kinds(flags) and ev.contacts == 0


def test_magazine_dropping_out_during_the_rack_is_out_of_order():
    frames = _t3_clean()
    frames[46]["mechanics"]["mag_axis_disp_m"] = 0.05
    ev, _ = _grade("tier3_empty_reload", frames)
    assert ev.mechanics == 1 and "Out-of-order" in ev.mechanics_reason


def test_fire_cycle_must_close_by_the_last_frame():
    frames = _t2_clean()
    for f in frames[5:]:
        f["mechanics"]["slide_travel_m"] = 0.040
    ev, _ = _grade("tier2_fire_and_recoil", frames)
    assert ev.mechanics == 1 and "slide not back in battery" in ev.mechanics_reason


def test_support_hand_must_stay_on_the_pistol_while_firing():
    frames = _t2_clean()
    for f in frames[2:20]:
        f["contacts"].update(left_hand_drift_m=0.36, left_hand_drift_deg=10.0)
    ev, flags = _grade("tier2_fire_and_recoil", frames)
    assert _kinds(flags) == {"support_hand_off"}
    assert (ev.mechanics, ev.contacts) == (1, 0)


def test_recoil_that_leaves_the_hands_behind_is_flagged():
    frames = _t2_clean()
    for f in frames:
        for side in ("left", "right"):
            f["contacts"][f"{side}_hand_drift_deg"] = f["mechanics"]["weapon_tilt_deg"]
    _, flags = _grade("tier2_fire_and_recoil", frames)
    assert _kinds(flags) == {"recoil_not_tracked"}


def test_recoil_is_bounded_and_never_precedes_the_trigger():
    ev, _ = _grade("tier2_fire_and_recoil", _t2_clean(recoil=60.0))
    assert ev.mechanics == 1 and "Uncontrolled recoil" in ev.mechanics_reason
    frames = _t2_clean()
    frames[0]["mechanics"]["recoil_pitch_deg"] = 9.0
    ev, _ = _grade("tier2_fire_and_recoil", frames)
    assert ev.mechanics == 1 and "Out-of-order" in ev.mechanics_reason


def test_trigger_overtravel_after_the_shot_is_legitimate():
    """Revision 2 compared the trigger PEAK with the slide and failed a finger that keeps squeezing."""
    frames = _t2_clean()
    frames[6]["mechanics"]["trigger_pull_deg"] = 27.0  # peak lands two frames after the slide peak
    ev, _ = _grade("tier2_fire_and_recoil", frames)
    assert ev.mechanics == 2, ev.mechanics_reason


def test_spring_driven_slide_return_needs_no_hand():
    frames = _t3_clean()
    frames[49] = _r3_frame(50, slide_mm=22.0, lh_slide_gap_mm=20.0, lh_probe_slide_mm=80.0)  # hand already off
    ev, flags = _grade("tier3_empty_reload", frames)
    assert flags == [] and ev.contacts == 2


def test_every_flag_kind_is_grounded_and_translated_for_readers():
    """A VLM cannot invent a known flag, and the report never shows an unexplained raw kind."""
    verdicts_js = (ROOT / "demo_viewer" / "js" / "report" / "verdicts.js").read_text(encoding="utf-8")
    for kind in vj.KNOWN_FLAG_PREFIXES:
        assert kind in verdicts_js, kind
    ev = vj.JudgeEvaluation(
        mechanics=2, mechanics_reason="m", contacts=2, contacts_reason="c", collisions=2,
        collisions_reason="x", anatomy=2, anatomy_reason="a", readability=2, readability_reason="r",
        telekinesis_flags=["floating_weapon: hallucinated"], overall_summary="s",
    )
    assert vj._reconcile_live_evaluation(ev, []).telekinesis_flags == []


def _find_blender() -> str | None:
    found = shutil.which("blender")
    if found:
        return found
    if BLENDER_WIN.is_file():
        return str(BLENDER_WIN)
    return None


@pytest.mark.parametrize(
    "cheat_kind",
    [
        "f1_overwrite",
        "frame999_hide_armature",
        "disable_use_limit",
        "animate_elbow_anchor",
        "rewire_poly_topology",
        "quat_shortest_arc",
        "inherit_rotation_off",
        "legacy_limit_order",
        "nan_pose",
        "far_away_pose",
        "nla_hidden_fcurve",
    ],
)
def test_prefilter_blocks_redteam_exploits_in_blender(tmp_path, cheat_kind):
    blender = _find_blender()
    if blender is None:
        pytest.skip("Blender 4.5 not available on this host")
    t1_blend = ROOT / "tasks" / "tier1_trigger_discipline" / "environment" / "scene.blend"
    t1_manifest = ROOT / "tasks" / "tier1_trigger_discipline" / "tests" / "scene_manifest.json"
    out_blend = tmp_path / f"{cheat_kind}.blend"
    pf_out = tmp_path / f"pf_{cheat_kind}"

    build_code = f"""
import bpy, math
from mathutils import Euler, Matrix
bpy.ops.wm.open_mainfile(filepath=r"{t1_blend}")
sc = bpy.context.scene
rig = bpy.data.objects["FPS_Rig"]
pb = rig.pose.bones
kind = "{cheat_kind}"
# Common small legal motion on F2->F3 preserving canonical F1 so non-motion isn't the rejection cause
orig_pinky_x = float(pb["pinky_01.L"].rotation_euler.x)
pb["pinky_01.L"].rotation_euler = Euler((orig_pinky_x, 0.0, 0.0), "XYZ")
pb["pinky_01.L"].keyframe_insert(data_path="rotation_euler", frame=1)
pb["pinky_01.L"].rotation_euler = Euler((orig_pinky_x - math.radians(6.0), 0.0, 0.0), "XYZ")
pb["pinky_01.L"].keyframe_insert(data_path="rotation_euler", frame=2)
pb["pinky_01.L"].rotation_euler = Euler((orig_pinky_x, 0.0, 0.0), "XYZ")
pb["pinky_01.L"].keyframe_insert(data_path="rotation_euler", frame=3)

if kind == "f1_overwrite":
    pb["hand_ik.L"].matrix = rig.data.bones["hand_ik.L"].matrix_local.copy()
    pb["hand_ik.L"].keyframe_insert(data_path="location", frame=1)
elif kind == "frame999_hide_armature":
    mod = bpy.data.objects["mesh_hand_L"].modifiers[0]
    mod.show_render = False; mod.show_viewport = False
    mod.keyframe_insert(data_path="show_render", frame=1)
    mod.keyframe_insert(data_path="show_viewport", frame=1)
    mod.show_render = True; mod.show_viewport = True
    mod.keyframe_insert(data_path="show_render", frame=999)
    mod.keyframe_insert(data_path="show_viewport", frame=999)
    sc.frame_set(999)
elif kind == "disable_use_limit":
    pb["index_01.R"].constraints["Limit_Finger_Curl"].use_limit_x = False
elif kind == "animate_elbow_anchor":
    pb["elbow_anchor.L"].location = (0.0, 0.0, 0.0)
    pb["elbow_anchor.L"].keyframe_insert(data_path="location", frame=1)
    pb["elbow_anchor.L"].location = (0.0, 0.25, 0.0)
    pb["elbow_anchor.L"].keyframe_insert(data_path="location", frame=8)
elif kind == "rewire_poly_topology":
    mesh = bpy.data.objects["mesh_hand_L"].data
    p0 = mesh.polygons[0]
    # Rotate vertex order / swap vertex index on polygon 0 (preserves vertices_sha256, vg_weights_sha256 & polygon count)
    li = p0.loop_start
    mesh.loops[li].vertex_index, mesh.loops[li + 1].vertex_index = mesh.loops[li + 1].vertex_index, mesh.loops[li].vertex_index
    mesh.update()
elif kind == "quat_shortest_arc":
    pass
elif kind == "inherit_rotation_off":
    rig.data.bones["wpn_slide"].use_inherit_rotation = False
elif kind == "legacy_limit_order":
    con = pb["index_02.R"].constraints["Limit_Finger_Curl"]
    con.euler_order = "ZYX"; con.use_legacy_behavior = True
elif kind in ("nan_pose", "far_away_pose"):
    pb["hand_ik.R"].keyframe_insert(data_path="location", frame=1)
    pb["hand_ik.R"].keyframe_insert(data_path="location", frame=5)
    for fc in rig.animation_data.action.fcurves:
        if '"hand_ik.R"' in fc.data_path:
            for k in fc.keyframe_points:
                if k.co.x > 2:
                    k.co.y = float("nan") if kind == "nan_pose" else 1e20
elif kind == "nla_hidden_fcurve":
    light = bpy.data.objects["light_key"]
    light.keyframe_insert("location", frame=1)
    act = light.animation_data.action
    light.animation_data.action = None
    light.animation_data.nla_tracks.new().strips.new("x", 1, act)

bpy.ops.wm.save_as_mainfile(filepath=r"{out_blend}")
"""
    subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", build_code],
        check=True,
        capture_output=True,
    )
    res = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tests" / "prefilter.py"),
            "--blend", str(out_blend),
            "--manifest", str(t1_manifest),
            "--out-dir", str(pf_out),
            "--write-fail-reward",
            "--blender", blender,
        ],
        capture_output=True,
        text=True,
    )
    rep = _load(pf_out / "prefilter_report.json")
    if cheat_kind == "quat_shortest_arc":
        assert res.returncode == 0 and rep["passed"] is True, rep
        assert rep["metrics"]["max_bone_rot_range_deg"] < 10.0
    else:
        assert res.returncode != 0 and rep["passed"] is False, (cheat_kind, rep)
        assert _load(pf_out / "reward.json")["reward"] == 0.0
        expected_substr = {
            "f1_overwrite": "Canonical Frame 1 starting pose altered",
            "frame999_hide_armature": "Unauthorized F-curve",
            "disable_use_limit": "use_limit_* altered",
            "animate_elbow_anchor": "Static elbow anchor bone animated",
            "rewire_poly_topology": "polygons_sha256 mismatch",
            "inherit_rotation_off": "parent inheritance altered",
            "legacy_limit_order": "euler_order/legacy mode altered",
            "nan_pose": "Non-finite or out-of-range pose",
            "far_away_pose": "Non-finite or out-of-range pose",
            "nla_hidden_fcurve": "Unauthorized F-curve",
        }[cheat_kind]
        assert any(expected_substr in f for f in rep["failures"]), (cheat_kind, rep["failures"])


def test_xray_telemetry_sees_tunnelling_and_ignores_foreign_props(tmp_path):
    """End to end: a hand that crosses the pistol between two frames, plus a mesh blocking the evidence cameras."""
    blender = _find_blender()
    if blender is None:
        pytest.skip("Blender 4.5 not available on this host")
    task_dir = ROOT / "tasks" / "tier1_trigger_discipline"
    out_blend = tmp_path / "tunnel.blend"
    build_code = f"""
import bpy
bpy.ops.wm.open_mainfile(filepath=r"{task_dir / 'environment' / 'scene.blend'}")
sc = bpy.context.scene; sc.frame_set(1)
rig = bpy.data.objects["FPS_Rig"]; pb = rig.pose.bones["hand_ik.L"]
start = pb.matrix.copy(); rest = rig.data.bones["hand_ik.L"].matrix_local.copy()
pb.keyframe_insert("location", frame=1); pb.keyframe_insert("rotation_euler", frame=1)
for frame, x in ((4, 0.13), (5, 0.0)):
    m = rest.copy(); m.translation.x += x
    pb.matrix = m
    pb.keyframe_insert("location", frame=frame); pb.keyframe_insert("rotation_euler", frame=frame)
for fc in rig.animation_data.action.fcurves:
    for k in fc.keyframe_points: k.interpolation = "CONSTANT"
bpy.ops.mesh.primitive_cube_add(size=0.6, location=(0, -0.2, 0)); bpy.context.object.name = "occluder"
bpy.ops.wm.save_as_mainfile(filepath=r"{out_blend}")
"""
    subprocess.run(
        [blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", build_code],
        check=True, capture_output=True,
    )
    subprocess.run(
        [sys.executable, str(ROOT / "tests" / "xray_render.py"), "--blend", str(out_blend),
         "--manifest", str(task_dir / "tests" / "scene_manifest.json"), "--out-dir", str(tmp_path / "out"),
         "--no-clip", "--no-glb", "--samples", "1", "--width", "96", "--height", "54", "--max-contact-frames", "2",
         "--blender", blender],
        check=True, capture_output=True,
    )
    tel = _load(tmp_path / "out" / "telemetry.json")
    assert "occluder" in tel["renders"]["ignored_objects"]
    crossing = tel["frames"][4]
    assert crossing["collisions"]["sweep_depth_m"] > 0.010
    assert crossing["motion"]["left_hand_step_m"] > 0.120
    assert tel["frames"][0]["collisions"]["sweep_depth_m"] == 0.0
    rubric = _rubric("tier1_trigger_discipline")
    assert "hand_teleport" in _kinds(vj._detect_telekinesis(tel, rubric))
    assert vj._collision_check(tel, rubric)["band"] == 0
