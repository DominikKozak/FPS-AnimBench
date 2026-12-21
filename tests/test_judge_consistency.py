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
    for key in ("reference_mm", "tolerance_mm", "max_final_mm"):
        assert report[key] == pytest.approx(rubric[key]), key
    assert rubric["max_final_mm"] == pytest.approx(rubric["reference_mm"] + rubric["tolerance_mm"])


def test_task_copies_of_judge_are_identical():
    src = (ROOT / "tests" / "vlm_judge.py").read_bytes()
    for task in TASKS:
        assert (ROOT / "tasks" / task / "tests" / "vlm_judge.py").read_bytes() == src, task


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
        for key in ("minor_max_polys", "severe_max_polys", "severe_sustained_frame_ratio"):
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
        if "idle_return" in rubric:
            for k in ("max_pos_err_mm", "warn_pos_err_mm", "max_rot_err_deg", "warn_rot_err_deg"):
                assert rubric["idle_return"][k] == pytest.approx(report_rules["idle_return"][k]), (task, k)
                assert rubric["idle_return"][k] == pytest.approx(vj.DEFAULT_IDLE_RETURN[k]), (task, k)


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
        }[cheat_kind]
        assert any(expected_substr in f for f in rep["failures"]), (cheat_kind, rep["failures"])
