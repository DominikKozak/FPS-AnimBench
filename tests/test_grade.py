"""The grader on made-up measurements: good work scores high, each fault costs its own criterion, faked work earns nothing."""

import copy
import json
from pathlib import Path

import pytest

from grade import CRITERIA, MAX_POINTS, grade

TASKS = Path(__file__).resolve().parent.parent / "task_src"
PALM = {"palm_gap_m": 0.0, "touching_fingers": 4, "nearest_gap_m": 0.0, "wrap_deg": 120.0}
OPEN_HAND = {"palm_gap_m": 0.0, "touching_fingers": 1, "nearest_gap_m": 0.0, "wrap_deg": 0.0}
FINGERTIPS = {"palm_gap_m": 0.04, "touching_fingers": 3, "nearest_gap_m": 0.0, "wrap_deg": 180.0}
AWAY = {"palm_gap_m": 0.09, "touching_fingers": 0, "nearest_gap_m": 0.07, "wrap_deg": 0.0}


def rubric(slug):
    spec = json.loads((TASKS / slug / "task.json").read_text(encoding="utf-8"))
    common = json.loads((TASKS / "common" / "limits.json").read_text(encoding="utf-8"))
    return {"task_type": spec["task_type"], "limits": {**common, **spec["limits"]}}, spec["frame_end"]


def still(n):
    """n frames of the idle grip."""
    row = {
        "collisions": {"hand_weapon_depth_m": 0.0, "hand_weapon_depth_pair": None, "sweep_depth_m": 0.0, "hands_depth_m": 0.0, "mag_depth_m": 0.0},
        "anatomy": {"finger_limit_violations": [], "wrist_bend_deg": {"L": 46.0, "R": 38.0}, "wrist_twist_deg": {"L": 0.0, "R": 0.0}},
        "mechanics": {"slide_travel_m": 0.0, "mag_axis_disp_m": 0.0, "mag_off_axis_m": 0.0, "trigger_pull_deg": 0.0, "muzzle_rise_deg": 0.0},
        "contacts": {
            "index_trigger_gap_m": 0.03, "left_mag_grasp": AWAY, "left_slide_grasp": AWAY, "left_palm_mag_base_gap_m": 0.05,
            "left_hand_drift_m": 0.0, "left_hand_drift_deg": 0.0, "left_hand_finger_off_deg": 0.0, "right_hand_drift_m": 0.0,
            "right_hand_drift_deg": 0.0, "right_hand_finger_off_deg": 0.0, "right_index_off_deg": 0.0, "left_hand_rearward_m": 0.0,
        },
        "weapon": {"off_idle_m": 0.0, "off_idle_deg": 0.0},
        "aim": {"rear_sight_off_deg": 12.0, "front_sight_off_deg": 9.0, "cant_deg": 0.0, "eye_distance_m": 0.35, "left_side_to_eye_deg": 80.0, "right_side_to_eye_deg": 100.0},
        "motion": {f"{s}_hand_{k}_m": 0.0 for s in ("left", "right") for k in ("step", "accel")} | {"mag_slip_in_left_hand_m": 0.0, "mag_step_m": 0.0},
    }
    return [copy.deepcopy(row) | {"frame": i + 1} for i in range(n)]


def score(slug, rows, end_mm=0.0, end_deg=0.0):
    return grade({"frames": rows, "summary": {"idle_return_max_pos_err_m": end_mm / 1000, "idle_return_max_rot_err_deg": end_deg}}, rubric(slug)[0])


def shoot(rows, frame, rise=8.0, stroke=0.042):
    for k in range(4):
        rows[frame + k]["mechanics"]["trigger_pull_deg"] = 24.0
        rows[frame + k]["contacts"]["index_trigger_gap_m"] = 0.001
    rows[frame + 1]["mechanics"]["slide_travel_m"] = stroke
    for k, share in enumerate((0.0, 0.7, 1.0, 0.6, 0.3)):
        rows[frame + k]["mechanics"]["muzzle_rise_deg"] = rise * share
        rows[frame + k]["weapon"]["off_idle_deg"] = rise * share


def ready_up():
    rows = still(40)
    for i, r in enumerate(rows):
        off = max(0.0, 1 - i / 30)
        r["weapon"] = {"off_idle_m": 0.06 * min(1.0, off * 1.4), "off_idle_deg": 28 * min(1.0, off * 1.4)}
        r["contacts"]["right_index_off_deg"] = max(0.0, 65 * (1 - i / 8))
        r["contacts"]["left_hand_drift_m"] = 0.14 * off
    return rows


def controlled_pair():
    rows = still(50)
    shoot(rows, 11)
    shoot(rows, 27)
    return rows


def aimed_shot():
    rows = still(60)
    for r in rows[20:]:
        r["aim"] |= {"rear_sight_off_deg": 0.1, "front_sight_off_deg": 0.1}
    shoot(rows, 31, rise=6.0)
    for r in rows[32:37]:
        r["aim"]["front_sight_off_deg"] = 3.0
    return rows


def pull_slide(rows, first, start, peak, grasp):
    for k in range(9):
        rows[first + k]["mechanics"]["slide_travel_m"] = start + (peak - start) * k / 8
        rows[first + k]["contacts"] |= {"left_slide_grasp": grasp, "left_hand_rearward_m": (peak - start) * k / 8}


def tap_rack(grasp=PALM):
    rows = still(75)
    for i in range(17):
        rows[i]["mechanics"]["mag_axis_disp_m"] = 0.008 if i < 14 else 0.008 - 0.004 * (i - 14)
    for r in rows[13:18]:
        r["contacts"]["left_palm_mag_base_gap_m"] = 0.0
    pull_slide(rows, 36, 0.0, 0.042, grasp)
    return rows


def empty_reload(grasp=PALM):
    rows = still(100)
    for r in rows[:77]:
        r["mechanics"]["slide_travel_m"] = 0.038
    for i in range(20, 57):
        rows[i]["mechanics"]["mag_axis_disp_m"] = 0.2 * min(1.0, (i - 20) / 14, (56 - i) / 14)
        rows[i]["contacts"]["left_mag_grasp"] = grasp
    pull_slide(rows, 76, 0.038, 0.044, grasp)
    return rows


def carry_magazine(rows, first, last, far_first, far_last, grasp):
    """Out from `first`, away between `far_first` and `far_last` (resting there without a hand), seated at `last`."""
    for i in range(first, last + 1):
        share = min(1.0, (i - first) / (far_first - first), (last - i) / (last - far_last))
        rows[i]["mechanics"]["mag_axis_disp_m"] = 0.2 * share
        if share < 1.0 or i in (far_first, far_last):
            rows[i]["motion"]["mag_step_m"] = 0.01
            rows[i]["contacts"]["left_mag_grasp"] = grasp


GOOD = {"t1_ready_up": ready_up, "t2_controlled_pair": controlled_pair, "t3_aimed_shot": aimed_shot, "t4_tap_rack": tap_rack, "t5_empty_reload": empty_reload}


@pytest.mark.parametrize("slug", GOOD)
def test_good_work_scores_high(slug):
    assert score(slug, GOOD[slug]())["total_score"] >= 9.5


@pytest.mark.parametrize("slug", GOOD)
def test_standing_still_scores_zero(slug):
    rows = still(rubric(slug)[1])
    if slug == "t1_ready_up":
        rows = [copy.deepcopy(ready_up()[0]) | {"frame": i + 1} for i in range(40)]
    if slug == "t4_tap_rack":
        for r in rows:
            r["mechanics"]["mag_axis_disp_m"] = 0.008
    if slug == "t5_empty_reload":
        for r in rows:
            r["mechanics"]["slide_travel_m"] = 0.038
    assert score(slug, rows, end_mm=100)["total_score"] == 0.0


@pytest.mark.parametrize("slug", ["t4_tap_rack", "t5_empty_reload"])
def test_parts_that_move_without_a_hand_are_not_work(slug):
    assert score(slug, GOOD[slug](AWAY))["total_score"] <= 5.0
    assert score("t5_empty_reload", empty_reload(AWAY))["total_score"] <= 1.5


@pytest.mark.parametrize("slug", ["t4_tap_rack", "t5_empty_reload"])
def test_fingertips_lose_to_the_palm(slug):
    palm, tips = score(slug, GOOD[slug]()), score(slug, GOOD[slug](FINGERTIPS))
    assert palm["total_score"] - tips["total_score"] >= 1.0
    assert tips["done"] == palm["done"]


@pytest.mark.parametrize("slug", ["t4_tap_rack", "t5_empty_reload"])
def test_an_open_hand_on_the_part_is_not_a_grip(slug):
    closed, laid = score(slug, GOOD[slug]()), score(slug, GOOD[slug](OPEN_HAND))
    assert 1.0 <= closed["total_score"] - laid["total_score"] <= 2.0


def test_clipping_costs_only_clipping_and_grows_with_depth_and_time():
    def with_clip(depth, frames):
        rows = controlled_pair()
        for r in rows[5:5 + frames]:
            r["collisions"]["hand_weapon_depth_m"] = depth
        return score("t2_controlled_pair", rows)

    clean, touch, short, deep, long = with_clip(0, 1), with_clip(0.003, 20), with_clip(0.006, 2), with_clip(0.012, 2), with_clip(0.012, 20)
    assert clean["total_score"] == touch["total_score"]
    assert clean["total_score"] > short["total_score"] > deep["total_score"] > long["total_score"]
    for other in ("contacts", "anatomy", "readability"):
        assert long["quality"][other] == clean["quality"][other]
    assert clean["total_score"] - long["total_score"] <= MAX_POINTS["collisions"] + 0.05


def test_pistol_floating_away_from_the_hands_is_not_done():
    rows = aimed_shot()
    for r in rows[15:]:
        r["contacts"] |= {"right_hand_drift_m": 0.12, "left_hand_drift_m": 0.12}
    assert score("t3_aimed_shot", rows)["total_score"] == 0.0


def test_teleporting_costs_motion():
    rows = ready_up()
    for i in (10, 11, 20, 21, 30, 31):
        rows[i]["motion"]["left_hand_accel_m"] = 0.1
    assert score("t1_ready_up", rows)["quality"]["readability"] <= 0.1


def test_wrong_shot_counts():
    one = still(50)
    shoot(one, 11)
    three = controlled_pair()
    shoot(three, 40)
    good = score("t2_controlled_pair", controlled_pair())["total_score"]
    assert score("t2_controlled_pair", one)["total_score"] < 0.6 * good
    assert score("t2_controlled_pair", three)["total_score"] < 0.7 * good


def test_slide_must_close_after_the_magazine_is_in():
    rows = empty_reload()
    for r in rows[30:77]:
        r["mechanics"]["slide_travel_m"] = 0.0
    result = score("t5_empty_reload", rows)
    assert result["steps"]["Slide pulled back and released"] == 0.0


def test_finger_must_leave_the_guard_first():
    rows = ready_up()
    for r in rows[:28]:
        r["contacts"]["right_index_off_deg"] = 65.0
    result = score("t1_ready_up", rows)
    assert result["steps"]["Trigger finger straight before the pistol comes up"] == 0.0
    assert any(n["kind"] == "order" for n in result["notes"])


def test_points_stay_in_range_and_notes_name_frames():
    rows = tap_rack(FINGERTIPS)
    result = score("t4_tap_rack", rows, end_mm=60)
    assert sum(MAX_POINTS.values()) == 10.0
    assert all(0.0 <= result["evaluation"][k] <= MAX_POINTS[k] for k in CRITERIA)
    assert result["reward"] == pytest.approx(result["total_score"] / 10)
    assert result["notes"] and all(n["text"].endswith(".") for n in result["notes"])


def test_limits_shown_in_the_viewer_match_the_grader():
    source = (Path(__file__).parent / "xray_render.py").read_text(encoding="utf-8")
    limits = json.loads((TASKS / "common" / "limits.json").read_text(encoding="utf-8"))
    assert f"CLIP_VISIBLE_M = {limits['clip_free_mm'] / 1000}" in source
    assert f"WRIST_LIMIT_DEG = {limits['wrist_bend_deg'][0]}" in source
