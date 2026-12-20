"""Guards that the VLM judge and the research report apply the same grading rules."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import vlm_judge as vj  # noqa: E402

TIER1_RUBRIC = ROOT / "tasks" / "tier1_trigger_discipline" / "tests" / "task_rubric.json"
REPORT_CONFIG = ROOT / "demo_viewer" / "data" / "report_config.json"
TASKS = ("tier1_trigger_discipline", "tier2_fire_and_recoil", "tier3_empty_reload")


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
    assert "45 max polys" in ev.readability_reason and "mechanics" not in ev.readability_reason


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
    ("task", "expected"),
    [
        ("tier1_trigger_discipline", (1, 1, 2, 2, 2)),  # support hand stops short of the grip
        ("tier2_fire_and_recoil", (2, 2, 1, 2, 2)),     # 20-poly fingertip graze on the trigger
        ("tier3_empty_reload", (1, 0, 0, 2, 0)),        # left hand + forearm through the pistol
    ],
)
def test_sonnet_baseline_regrades_from_real_telemetry(task, expected):
    rubric = _rubric(task)
    tel = _load(SONNET_DATA / task / "telemetry.json")
    ev = vj._score_geometry(tel, rubric, vj._detect_telekinesis(tel), vj._support_grip_check(tel, rubric))
    assert (ev.mechanics, ev.contacts, ev.collisions, ev.anatomy, ev.readability) == expected
    exported = _load(SONNET_DATA / task / "judge_report.json")
    assert exported["total_score"] == sum(expected)
    assert exported["collision_check"]["severe"] is (task == "tier3_empty_reload")
