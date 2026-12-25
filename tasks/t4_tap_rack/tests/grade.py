#!/usr/bin/env python3
"""FPS-AnimBench grader `geometry-grader-v2`: offline, deterministic, no API keys.

Reads the measurements of `xray_render.py` (telemetry.json) and the limits of the task (task_rubric.json).

    quality = contacts (0-2.5) + clipping (0-2) + anatomy (0-1) + motion (0-2.5)
    score   = done x (2 + quality)                        0-10

`done` (0-1) is the share of the task that really happened, by hand: a part that moves on its own is not work done.
Quality only counts for finished work, so standing still earns nothing. Everywhere else one fault costs one criterion: how bad it is and how long it lasts both matter.

Outputs: reward.json (Harbor), judge_report.json, reward_details.json. The report also lists `notes`, plain
sentences with frame numbers that say what to fix.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any, Callable, Iterable

GRADER_ID = "geometry-grader-v2"
GRADER_REVISION = 2  # 2: an open hand laid on a part is no longer nearly a full grip; three harder tasks
MAX_POINTS = {"mechanics": 2.0, "contacts": 2.5, "collisions": 2.0, "anatomy": 1.0, "readability": 2.5}
CRITERIA = tuple(MAX_POINTS)

Frame = dict[str, Any]


def ramp(value: float, good: float, bad: float) -> float:
    """1 at `good` or better, 0 at `bad` or worse, linear between. Works in both directions."""
    return max(0.0, min(1.0, (bad - value) / (bad - good)))


class Notes:
    """What to fix, worst first."""

    def __init__(self) -> None:
        self.items: list[tuple[float, str, str, list[int]]] = []

    def add(self, loss: float, kind: str, text: str, frames: Iterable[int] = ()) -> None:
        if loss > 0.02:
            self.items.append((loss, kind, text, sorted(set(frames))))

    def as_list(self) -> list[dict[str, Any]]:
        return [
            {"kind": kind, "text": text, "frames": frames, "loss": round(loss, 2)}
            for loss, kind, text, frames in sorted(self.items, key=lambda i: -i[0])
        ]


def span(frames: Iterable[int]) -> str:
    nums = sorted(set(frames))
    if not nums:
        return ""
    return f"frame {nums[0]}" if nums[0] == nums[-1] else f"frames {nums[0]}-{nums[-1]}"


def mm(row: Frame, group: str, key: str) -> float:
    return float(row[group][key]) * 1000.0


def blend(values: list[float]) -> float:
    """Average that a few very bad frames can still pull down."""
    return 0.7 * sum(values) / len(values) + 0.3 * min(values) if values else 1.0


def lasting(values: list[float]) -> float:
    """For things that must hold through the whole clip: a quarter of the clip gone wrong is as bad as all of it."""
    return 1.0 - severity([1.0 - v for v in values])


def held(row: Frame, side: str) -> float:
    """1 = the hand sits on the pistol exactly as in the idle grip."""
    return ramp(mm(row, "contacts", f"{side}_hand_drift_m"), 3.0, 15.0) * ramp(float(row["contacts"][f"{side}_hand_drift_deg"]), 3.0, 15.0)


def carried(rows: list[Frame], cfg: dict[str, Any]) -> float:
    """Share of the clip in which the pistol is in a hand at all (generous limits)."""
    sides = ("right", "left") if cfg.get("support_hand_stays") else ("right",)
    near = [min(ramp(mm(r, "contacts", f"{s}_hand_drift_m"), 15.0, 50.0) for s in sides) for r in rows]
    return lasting(near)


def pushed_by_hand(rows: list[Frame], moving: list[int], part: str, travel: list[float]) -> float:
    """Share of the movement of a part (`mag` or `slide`) that happens with the left hand on it and moving with it."""
    shares = []
    for i in moving:
        step = abs(travel[i] - travel[i - 1])
        if part == "slide":
            forward = -1.0 if travel[i] < travel[i - 1] else 1.0
            slip = step - forward * (mm(rows[i], "contacts", "left_hand_rearward_m") - mm(rows[i - 1], "contacts", "left_hand_rearward_m"))
        else:
            slip = mm(rows[i], "motion", "mag_slip_in_left_hand_m")
        near = ramp(rows[i]["contacts"][f"left_{part}_grasp"]["nearest_gap_m"] * 1000.0, 8.0, 25.0)
        shares.append((step, near * ramp(slip, max(1.5, 0.4 * step), max(3.0, 0.9 * step))))
    total = sum(w for w, _ in shares)
    return sum(w * v for w, v in shares) / total if total else 1.0


def severity(faults: list[float], share: float = 0.25) -> float:
    """0-1 penalty: half for the worst frame, half for how long it lasts (full after `share` of the clip)."""
    if not faults:
        return 0.0
    return 0.5 * max(faults) + 0.5 * min(1.0, sum(faults) / max(1.0, share * len(faults)))


# ---------------------------------------------------------------------------
# Task steps -> done
# ---------------------------------------------------------------------------


def weapon_off_idle(row: Frame) -> tuple[float, float]:
    return mm(row, "weapon", "off_idle_m"), float(row["weapon"]["off_idle_deg"])


def support_grip(row: Frame) -> float:
    """1 = left hand and its fingers are in the two-handed grip."""
    c = row["contacts"]
    return (
        ramp(mm(row, "contacts", "left_hand_drift_m"), 5.0, 30.0)
        * ramp(float(c["left_hand_drift_deg"]), 6.0, 35.0)
        * (0.5 + 0.5 * ramp(float(c["left_hand_finger_off_deg"]), 12.0, 50.0))
    )


def steps_ready_up(rows: list[Frame], cfg: dict[str, Any], notes: Notes) -> dict[str, float]:
    straight = [ramp(float(r["contacts"]["right_index_off_deg"]), 10.0, 30.0) for r in rows]
    start_mm, start_deg = weapon_off_idle(rows[0])
    risen = [1.0 - min(1.0, 0.5 * mm_off / start_mm + 0.5 * deg / start_deg) for mm_off, deg in map(weapon_off_idle, rows)]
    k = next((i for i, v in enumerate(risen) if v >= cfg["finger_out_before_raised"]), len(rows) - 1)
    pulled = max(float(r["mechanics"]["trigger_pull_deg"]) for r in rows)
    hold = rows[-int(cfg["hold_frames"]):]
    arrived = min(ramp(o[0], 4.0, 40.0) * ramp(o[1], 2.0, 15.0) for o in map(weapon_off_idle, hold))
    seated = min(map(support_grip, hold))
    steps = {
        "Trigger finger straight before the pistol comes up": straight[k] * straight[-1],
        "Trigger never pulled": ramp(pulled, 1.0, 6.0),
        "Pistol up in the idle pose": arrived,
        "Support hand closed in the two-handed grip": seated,
    }
    if arrived < 0.05 and seated < 0.05:  # nothing happened, a still finger is not an achievement
        return dict.fromkeys(steps, 0.0)
    notes.add(1 - straight[k], "order", f"The trigger finger is still in the guard when the pistol rises ({span([rows[k]['frame']])}).", [rows[k]["frame"]])
    return steps


def find_shots(rows: list[Frame], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Trigger presses past the break, each with what the slide and the muzzle did after it."""
    trig = [float(r["mechanics"]["trigger_pull_deg"]) for r in rows]
    breaks: list[int] = []
    armed = True
    for i, t in enumerate(trig):
        if armed and t >= cfg["trigger_break_deg"]:
            breaks.append(i)
            armed = False
        elif t <= cfg["trigger_reset_deg"]:
            armed = True
    shots = []
    for n, b in enumerate(breaks):
        end = breaks[n + 1] if n + 1 < len(breaks) else len(rows)
        end = min(end, b + int(cfg.get("shot_frames", len(rows))))
        window = rows[b:end]
        slide = [mm(r, "mechanics", "slide_travel_m") for r in window]
        opened = next((i for i, s in enumerate(slide) if s > 5.0), None)
        base = float(rows[max(0, b - 1)]["mechanics"]["muzzle_rise_deg"])
        rise = [float(r["mechanics"]["muzzle_rise_deg"]) - base for r in window]
        shots.append({
            "index": b,
            "frame": rows[b]["frame"],
            "stroke_mm": max(slide),
            "delay": opened,
            "closed": min(slide[slide.index(max(slide)):]) <= 2.0,
            "rise_deg": max(rise),
        })
    return shots


def score_shot(shot: dict[str, Any], cfg: dict[str, Any], notes: Notes, name: str) -> float:
    stroke = ramp(shot["stroke_mm"], cfg["slide_stroke_mm"], 10.0)
    timing = 0.0 if shot["delay"] is None else ramp(float(shot["delay"]), 2.0, 6.0)
    closed = 1.0 if shot["closed"] else 0.0
    low, high = cfg["muzzle_rise_deg"]
    rise = shot["rise_deg"]
    recoil = ramp(rise, low, 0.5) if rise < low else ramp(rise, high, high * 2.0)
    at = [shot["frame"]]
    notes.add(1 - stroke, "slide", f"{name}: the slide moves only {shot['stroke_mm']:.0f} mm.", at)
    notes.add(1 - recoil, "recoil", f"{name}: the muzzle rises {rise:.0f} degrees, expected {low:.0f} to {high:.0f}.", at)
    if not shot["closed"]:
        notes.add(0.6, "slide", f"{name}: the slide does not close again.", at)
    return 0.4 * stroke * timing + 0.2 * closed * stroke + 0.4 * recoil


def steps_controlled_pair(rows: list[Frame], cfg: dict[str, Any], notes: Notes) -> dict[str, float]:
    shots = find_shots(rows, cfg)
    if len(shots) != 2:
        notes.add(1.0, "shots", f"{len(shots)} shot(s) found, expected 2 separate trigger presses.", [s["frame"] for s in shots])
    first, second = (score_shot(s, cfg, notes, n) for s, n in zip(shots, ("First shot", "Second shot"))) if len(shots) >= 2 else (
        score_shot(shots[0], cfg, notes, "First shot") if shots else 0.0, 0.0)
    recovered = 0.0
    if len(shots) >= 2:
        before = rows[shots[1]["index"] - 1]
        off_mm, off_deg = weapon_off_idle(before)
        recovered = ramp(off_deg, 2.0, 8.0) * ramp(off_mm, 6.0, 30.0)
        notes.add(1 - recovered, "recovery", f"The pistol is {off_deg:.0f} degrees off when the second shot breaks.", [before["frame"]])
    extra = 0.5 ** max(0, len(shots) - 2)
    return {"First shot": first * extra, "Second shot": second * extra, "Back on target between the shots": recovered * extra}


def steps_aimed_shot(rows: list[Frame], cfg: dict[str, Any], notes: Notes) -> dict[str, float]:
    def on_target(r: Frame) -> float:
        a = r["aim"]
        near, far = cfg["eye_distance_m"]
        distance = float(a["eye_distance_m"])
        return (
            ramp(max(float(a["rear_sight_off_deg"]), float(a["front_sight_off_deg"])), cfg["sight_error_deg"], cfg["sight_error_deg"] * 4)
            * ramp(float(a["cant_deg"]), 2.0, 10.0)
            * (1.0 if near <= distance <= far else 0.5)
        )

    aim = [on_target(r) for r in rows]
    shots = find_shots(rows, cfg)
    hold = int(cfg["hold_frames"])
    if not shots:
        settled = max((min(aim[i:i + hold]) for i in range(len(rows) - hold + 1)), default=0.0)
        notes.add(1.0, "shots", "The shot is missing: the trigger is never pulled past the break.")
        return {"Sights on target before the shot": settled, "One shot": 0.0, "Sights back on target": 0.0}
    b = shots[0]["index"]
    before = min(aim[max(0, b - hold):b], default=0.0)
    after_at = b + int(cfg["recover_frames"])
    after = sum(aim[after_at:]) / len(aim[after_at:]) if after_at < len(rows) else 0.0
    extra = 0.5 ** (len(shots) - 1)
    notes.add(1 - before, "aim", f"The sights are not held on target for {hold} frames before the shot.", range(max(1, rows[b]["frame"] - hold), rows[b]["frame"]))
    notes.add(1 - after, "aim", f"The sights are not back on target {cfg['recover_frames']} frames after the shot.", [r["frame"] for r, v in zip(rows[after_at:], aim[after_at:]) if v < 0.9])
    return {
        "Sights on target before the shot": before,
        "One shot": score_shot(shots[0], cfg, notes, "Shot") * extra,
        "Sights back on target": after,
    }


def slide_pull(rows: list[Frame], cfg: dict[str, Any], start: int) -> tuple[float, int]:
    """Best rearward slide position from row `start` on, scored, with its row."""
    travel = [mm(r, "mechanics", "slide_travel_m") if i >= start else 0.0 for i, r in enumerate(rows)]
    peak = max(range(len(rows)), key=lambda i: travel[i])
    moving = [i for i in range(start + 1, peak + 1) if travel[i] > travel[i - 1] + 0.5]
    return ramp(travel[peak], cfg["slide_pull_mm"], cfg.get("slide_start_mm", 0.0) + 2.0) * pushed_by_hand(rows, moving, "slide", travel), peak


def magazine_out(row: Frame) -> float:
    return math.hypot(mm(row, "mechanics", "mag_axis_disp_m"), mm(row, "mechanics", "mag_off_axis_m"))


def steps_tap_rack(rows: list[Frame], cfg: dict[str, Any], notes: Notes) -> dict[str, float]:
    out = [magazine_out(r) for r in rows]
    seated_at = next((i for i, d in enumerate(out) if d <= 1.0), None)
    seated = 0.0 if seated_at is None else ramp(max(out[seated_at:]), 1.5, 8.0)
    tapped = 0.0
    if seated_at is not None:
        moving = [i for i in range(1, seated_at + 1) if out[i] < out[i - 1] - 0.3]
        gaps = [mm(rows[i], "contacts", "left_palm_mag_base_gap_m") for i in moving]
        tapped = ramp(min(gaps, default=99.0), 4.0, 12.0)
        notes.add(1 - tapped, "tap", "The magazine goes in without the palm hitting its base.", [rows[i]["frame"] for i in moving])
    else:
        notes.add(1.0, "tap", "The magazine is never pushed fully in.")
    pull, peak = slide_pull(rows, cfg, seated_at or 0)
    closed = ramp(mm(rows[-1], "mechanics", "slide_travel_m"), 1.0, 8.0)
    notes.add(1 - pull, "slide", f"The hand does not pull the slide fully back after the tap (it reaches {mm(rows[peak], 'mechanics', 'slide_travel_m'):.0f} mm).", [rows[peak]["frame"]])
    return {"Tap: palm drives the magazine in": seated * tapped, "Rack: slide pulled fully back": pull if seated else 0.4 * pull, "Slide closed again": closed * pull}


def steps_empty_reload(rows: list[Frame], cfg: dict[str, Any], notes: Notes) -> dict[str, float]:
    out = [magazine_out(r) for r in rows]
    far = max(range(len(rows)), key=lambda i: out[i])
    moving = [i for i in range(1, len(rows)) if abs(out[i] - out[i - 1]) > 0.5]
    removed = ramp(out[far], cfg["magazine_away_mm"], 40.0) * pushed_by_hand(rows, moving, "mag", out)
    back_at = next((i for i in range(far + 1, len(rows)) if out[i] <= 1.5), None)
    inserted = 0.0 if back_at is None else ramp(max(out[back_at:]), 2.0, 10.0)
    notes.add(1 - removed, "magazine", f"The hand does not take the magazine out and away (it gets {out[far]:.0f} mm from the pistol).", [rows[far]["frame"]])
    if back_at is None:
        notes.add(1.0, "magazine", f"The magazine never seats again, it ends {out[-1]:.0f} mm away.", [rows[-1]["frame"]])
    pull, peak = slide_pull(rows, cfg, back_at or far)
    closed_at = next((i for i, r in enumerate(rows) if mm(r, "mechanics", "slide_travel_m") < cfg["slide_start_mm"] - 10.0), None)
    ordered = 1.0 if closed_at is None or (back_at is not None and closed_at >= back_at) else 0.0
    closed = ramp(mm(rows[-1], "mechanics", "slide_travel_m"), 1.0, 8.0)
    notes.add(1 - pull, "slide", "The hand does not pull the slide back past the slide lock.", [rows[peak]["frame"]])
    if not ordered:
        notes.add(1.0, "order", "The slide closes before the new magazine is in.", [rows[closed_at]["frame"]])
    return {
        "Magazine out and away": removed,
        "Fresh magazine seated": inserted * removed,
        "Slide pulled back and released": pull * closed * ordered * (1.0 if inserted else 0.4),
    }


STEPS: dict[str, Callable[[list[Frame], dict[str, Any], Notes], dict[str, float]]] = {
    "ready_up": steps_ready_up,
    "controlled_pair": steps_controlled_pair,
    "aimed_shot": steps_aimed_shot,
    "tap_rack": steps_tap_rack,
    "empty_reload": steps_empty_reload,
}


# Steps that carry more or less of the work than the others (default 1), in the order they are returned.
STEP_WEIGHTS = {"ready_up": (1.0, 0.5, 1.5, 2.0)}


# ---------------------------------------------------------------------------
# Quality
# ---------------------------------------------------------------------------


def grasp_quality(grasp: dict[str, Any], palm_mm: float) -> float:
    """1 = the part lies in the palm and the fingers close around it; an open hand laid on it gets 0.3, fingertips alone 0.15."""
    if grasp["nearest_gap_m"] > 0.012:
        return 0.0
    palm = ramp(grasp["palm_gap_m"] * 1000.0, palm_mm, palm_mm + 15.0)
    closed = 0.5 * min(1.0, grasp["touching_fingers"] / 3.0) + 0.5 * ramp(grasp["wrap_deg"], 85.0, 20.0)
    return palm * (0.3 + 0.7 * closed) + (1.0 - palm) * 0.15 * closed


def score_contacts(rows: list[Frame], task: str, cfg: dict[str, Any], notes: Notes) -> tuple[float, dict[str, float]]:
    """Every moving part needs a hand that really moves it."""
    parts: dict[str, float] = {}

    def judge(name: str, checks: list[tuple[int, float]], text: str, combine: Callable[[list[float]], float] = blend) -> None:
        if checks:
            parts[name] = combine([v for _, v in checks])
            bad = [f for f, v in checks if v < 0.8]
            notes.add(1 - parts[name], "contact", f"{text} ({span(bad)})." if bad else f"{text}.", bad)

    judge("Firing hand stays on the grip", [
        (r["frame"], held(r, "right") * (0.6 + 0.4 * ramp(float(r["contacts"]["right_hand_finger_off_deg"]), 12.0, 50.0))) for r in rows
    ], "The firing hand slides on the grip or opens", lasting)
    if cfg.get("support_hand_stays"):
        judge("Support hand stays on the grip", [
            (r["frame"], held(r, "left") * (0.6 + 0.4 * ramp(float(r["contacts"]["left_hand_finger_off_deg"]), 12.0, 50.0))) for r in rows
        ], "The support hand does not move with the pistol", lasting)
    judge("Finger presses the trigger", [
        (r["frame"], ramp(mm(r, "contacts", "index_trigger_gap_m"), 3.0, 15.0)) for r in rows if float(r["mechanics"]["trigger_pull_deg"]) > 4.0
    ], "The trigger moves without the finger on it")

    out = [magazine_out(r) for r in rows]
    if task == "empty_reload":
        checks = []
        for i in range(1, len(rows)):
            step = abs(out[i] - out[i - 1])
            if out[i] > 8.0 or out[i - 1] > 8.0:
                slip = ramp(mm(rows[i], "motion", "mag_slip_in_left_hand_m"), 2.0, 12.0) if out[i - 1] > 8.0 else 1.0
                checks.append((rows[i]["frame"], grasp_quality(rows[i]["contacts"]["left_mag_grasp"], cfg["palm_gap_mm"]) * (slip if step or slip < 1 else 1.0)))
        judge("Magazine held in the palm", checks, "The magazine is not held in the palm with the fingers around it")
    elif task == "tap_rack":
        judge("Magazine stays in the pistol", [(r["frame"], ramp(d, cfg["magazine_start_mm"] + 1.0, cfg["magazine_start_mm"] + 20.0)) for r, d in zip(rows, out)], "The magazine leaves the pistol", lasting)
    else:
        judge("Magazine stays in the pistol", [(r["frame"], ramp(d, 1.0, 15.0)) for r, d in zip(rows, out)], "The magazine moves on its own", lasting)

    slide = [mm(r, "mechanics", "slide_travel_m") for r in rows]
    if task in ("tap_rack", "empty_reload"):
        rest = cfg.get("slide_start_mm", 0.0)
        checks = []
        for i in range(1, len(rows)):
            back = slide[i] - slide[i - 1]
            letting_go = i + 1 < len(rows) and slide[i + 1] < slide[i] - 2.0
            pulling = back > 0.5 or (slide[i] > rest + 2.0 and back > -0.5 and not letting_go)
            if pulling:
                quality = grasp_quality(rows[i]["contacts"]["left_slide_grasp"], cfg["palm_gap_mm"])
                if back > 2.0:
                    follow = mm(rows[i], "contacts", "left_hand_rearward_m") - mm(rows[i - 1], "contacts", "left_hand_rearward_m")
                    quality *= ramp(follow / back, 0.8, 0.2)
                checks.append((rows[i]["frame"], quality))
        judge("Slide pulled with a full grip", checks, "The slide moves back without the whole hand pulling it")
        if rest:
            began = next((i for i in range(len(rows)) if slide[i] > rest - 2.0), len(rows))
            freed = next((i for i in range(began + 1, len(rows)) if slide[i] < rest - 2.0), None)
            if freed is not None:
                near = min(mm({"c": r["contacts"]["left_slide_grasp"]}, "c", "nearest_gap_m") for r in rows[max(0, freed - 3):freed + 1])
                judge("Slide released by the hand", [(rows[freed]["frame"], ramp(near, 5.0, 25.0))], "The slide closes with no hand on it")
    if task not in ("tap_rack", "empty_reload"):
        fired = [s["index"] for s in find_shots(rows, cfg)] if "trigger_break_deg" in cfg else []
        judge("Slide moves only when fired", [
            (r["frame"], 0.0 if s > 2.0 and not any(f - 1 <= i <= f + 12 for f in fired) else 1.0) for i, (r, s) in enumerate(zip(rows, slide))
        ], "The slide moves without a shot", lasting)
    if cfg.get("finger_off_trigger"):
        judge("Trigger finger stays off the trigger", [
            (r["frame"], ramp(float(r["contacts"]["right_index_off_deg"]), 12.0, 40.0) * ramp(float(r["mechanics"]["trigger_pull_deg"]), 1.0, 6.0)) for r in rows
        ], "The trigger finger does not stay straight along the frame", lasting)
    values = list(parts.values())
    return 0.75 * min(values) + 0.25 * sum(values) / len(values), parts


def clip_depth_mm(row: Frame) -> tuple[float, str]:
    c = row["collisions"]
    pair = str(c.get("hand_weapon_depth_pair") or "").replace("__R", ", right hand").replace("__L", ", left hand").replace("_", " ")
    return max(
        (mm(row, "collisions", "hand_weapon_depth_m"), pair or "hand in the pistol"),
        (mm(row, "collisions", "sweep_depth_m"), "a hand passes through the pistol between frames"),
        (mm(row, "collisions", "hands_depth_m") - 2.0, "one hand in the other"),  # soft skin gives way a little
        (mm(row, "collisions", "mag_depth_m"), "magazine in the grip walls"),
    )


def score_clipping(rows: list[Frame], cfg: dict[str, Any], notes: Notes) -> tuple[float, dict[str, Any]]:
    free, full = cfg["clip_free_mm"], cfg["clip_full_mm"]
    found = [clip_depth_mm(r) for r in rows]
    faults = [1.0 - ramp(d, free, full) for d, _ in found]
    worst = max(range(len(rows)), key=lambda i: found[i][0])
    bad = [r["frame"] for r, f in zip(rows, faults) if f > 0.0]
    penalty = severity(faults)
    notes.add(penalty, "clipping", f"Clipping up to {found[worst][0]:.0f} mm at frame {rows[worst]['frame']} ({found[worst][1]}), {len(bad)} frame(s) in total.", bad)
    return 1.0 - penalty, {"deepest_mm": round(max(0.0, found[worst][0]), 1), "deepest_frame": rows[worst]["frame"], "where": found[worst][1], "frames": bad}


def score_anatomy(rows: list[Frame], cfg: dict[str, Any], notes: Notes) -> tuple[float, dict[str, Any]]:
    bend_ok, bend_bad = cfg["wrist_bend_deg"]
    twist_ok, twist_bad = cfg["wrist_twist_deg"]
    faults, worst_bend, worst_twist = [], 0.0, 0.0
    for r in rows:
        a = r["anatomy"]
        bend = max(map(float, a["wrist_bend_deg"].values()))
        twist = max(map(float, a["wrist_twist_deg"].values()))
        worst_bend, worst_twist = max(worst_bend, bend), max(worst_twist, twist)
        faults.append(max(1.0 - ramp(bend, bend_ok, bend_bad), 1.0 - ramp(twist, twist_ok, twist_bad), 1.0 if a["finger_limit_violations"] else 0.0))
    bad = [r["frame"] for r, f in zip(rows, faults) if f > 0.0]
    penalty = severity(faults)
    notes.add(penalty, "anatomy", f"A wrist bends {worst_bend:.0f} or twists {worst_twist:.0f} degrees; the limits are {bend_ok:.0f} and {twist_ok:.0f} ({span(bad)}).", bad)
    return 1.0 - penalty, {"max_wrist_bend_deg": round(worst_bend, 1), "max_wrist_twist_deg": round(worst_twist, 1), "frames": bad}


def back_in_idle(summary: dict[str, Any]) -> float:
    return ramp(summary["idle_return_max_pos_err_m"] * 1000.0, 5.0, 40.0) * ramp(summary["idle_return_max_rot_err_deg"], 4.0, 30.0)


def score_motion(rows: list[Frame], summary: dict[str, Any], task: str, cfg: dict[str, Any], notes: Notes) -> tuple[float, dict[str, Any]]:
    """Ends where it should and moves like a person: no pops, no jerks."""
    end = back_in_idle(summary)
    if cfg.get("ends_in_idle"):
        pos, rot = summary["idle_return_max_pos_err_m"] * 1000.0, summary["idle_return_max_rot_err_deg"]
        notes.add(1 - end, "end", f"The last frame is {pos:.0f} mm and {rot:.0f} degrees off the idle pose.", [rows[-1]["frame"]])
    else:
        end = 1.0
    still = max(mm(rows[-1], "motion", f"{s}_hand_step_m") for s in ("left", "right"))
    settle = ramp(still, 1.5, 12.0)
    notes.add(1 - settle, "end", f"A hand still moves {still:.0f} mm into the last frame.", [rows[-1]["frame"]])

    shots = [rows[s["index"]]["frame"] for s in find_shots(rows, cfg)] if "trigger_break_deg" in cfg else []
    accel_ok, accel_bad = cfg["hand_accel_mm"]
    faults = []
    for r in rows:
        kick = any(f - 1 <= r["frame"] <= f + 3 for f in shots)  # recoil starts within one frame
        jerk = max(mm(r, "motion", f"{s}_hand_accel_m") for s in ("left", "right"))
        faults.append(0.0 if kick else 1.0 - ramp(jerk, accel_ok, accel_bad))
    bad = [r["frame"] for r, f in zip(rows, faults) if f > 0.0]
    jumpy = severity(faults, share=0.15)
    notes.add(jumpy, "jerk", f"A hand jumps or stops dead instead of easing ({span(bad)}).", bad)
    return (1.0 - jumpy) * (0.6 + 0.25 * end + 0.15 * settle), {"end": round(end, 3), "settle": round(settle, 3), "smooth": round(1 - jumpy, 3), "frames": bad}


def grade(telemetry: dict[str, Any], rubric: dict[str, Any]) -> dict[str, Any]:
    rows, cfg, task = telemetry["frames"], rubric["limits"], rubric["task_type"]
    notes = Notes()
    steps = STEPS[task](rows, cfg, notes)
    weights = STEP_WEIGHTS.get(task, (1.0,) * len(steps))
    done = sum(v * w for v, w in zip(steps.values(), weights)) / sum(weights)
    if cfg.get("ends_in_idle") and task != "ready_up":
        steps["Back in the idle grip"] = back_in_idle(telemetry["summary"]) * done
        done = (done * len(weights) + steps["Back in the idle grip"]) / (len(weights) + 1)
    in_hand = carried(rows, cfg)
    notes.add(1 - in_hand, "carried", "The pistol moves without the hands holding it.", [r["frame"] for r in rows if held(r, "right") < 0.5])
    done *= in_hand
    contacts, contact_parts = score_contacts(rows, task, cfg, notes)
    clipping, clip_info = score_clipping(rows, cfg, notes)
    anatomy, anatomy_info = score_anatomy(rows, cfg, notes)
    motion, motion_info = score_motion(rows, telemetry["summary"], task, cfg, notes)
    quality = {"contacts": contacts, "collisions": clipping, "anatomy": anatomy, "readability": motion}
    points = {"mechanics": round(MAX_POINTS["mechanics"] * done, 2), **{k: round(MAX_POINTS[k] * done * v, 2) for k, v in quality.items()}}
    listed = notes.as_list()

    def reason(*kinds: str, fine: str) -> str:
        texts = [n["text"] for n in listed if n["kind"] in kinds]
        return " ".join(texts) if texts else fine

    total = round(done * (MAX_POINTS["mechanics"] + sum(MAX_POINTS[k] * v for k, v in quality.items())), 1)
    return {
        "total_score": total,
        "reward": round(total / 10.0, 4),
        "done": round(done, 3),
        "carried": round(in_hand, 3),
        "steps": {k: round(v, 3) for k, v in steps.items()},
        "quality": {k: round(v, 3) for k, v in quality.items()},
        "contact_parts": {k: round(v, 3) for k, v in contact_parts.items()},
        "clipping": clip_info,
        "anatomy": anatomy_info,
        "motion": motion_info,
        "notes": listed,
        "evaluation": {
            **points,
            "mechanics_reason": f"{done:.0%} of the task done. " + reason("carried", "order", "shots", "slide", "recoil", "recovery", "aim", "tap", "magazine", fine="Every step is there."),
            "contacts_reason": reason("contact", fine="Every part is moved by a hand that holds it."),
            "collisions_reason": reason("clipping", fine="Nothing clips."),
            "anatomy_reason": reason("anatomy", fine="Wrists and fingers stay in human range."),
            "readability_reason": reason("end", "jerk", fine="Smooth and settled."),
            "telekinesis_flags": [n["text"] for n in listed if n["kind"] == "contact" and n["loss"] > 0.3],
            "overall_summary": f"[{GRADER_ID}] {total:.1f}/10, {done:.0%} of the task done.",
        },
    }


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=GRADER_ID)
    parser.add_argument("--telemetry", required=True)
    parser.add_argument("--rubric", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    out = Path(args.out_dir)
    telemetry = json.loads(Path(args.telemetry).read_text(encoding="utf-8"))
    result = grade(telemetry, json.loads(Path(args.rubric).read_text(encoding="utf-8")))
    ev = result["evaluation"]
    write_json(out / "reward.json", {"reward": result["reward"], "prefilter_passed": 1.0, **{k: float(ev[k]) for k in CRITERIA}})
    write_json(out / "judge_report.json", {
        "schema": "fps_animbench_judge_report_v2", "grader_revision": GRADER_REVISION, "mode": "deterministic",
        "provider": "geometry", "model": GRADER_ID, "max_score": 10, "max_points": MAX_POINTS, "judge_locked": True, **result,
    })
    write_json(out / "reward_details.json", {
        "reward": result["reward"], "total_score": result["total_score"], "stage": "grade", "mode": "deterministic",
        "provider": "geometry", "model": GRADER_ID, "telekinesis_flags": ev["telekinesis_flags"],
        "overall_summary": ev["overall_summary"], "telemetry_summary": telemetry["summary"],
    })
    print(f"[grade] {result['total_score']}/10, done {result['done']:.0%}, " + ", ".join(f"{k} {ev[k]}" for k in CRITERIA))
    for note in result["notes"][:8]:
        print(f"  - {note['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
