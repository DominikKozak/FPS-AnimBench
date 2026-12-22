#!/usr/bin/env python3
"""Build all 3 complete pilot Harbor tasks for FPS-AnimBench.

Generates self-contained Harbor task directories under `tasks/`:
  1. `tasks/tier1_trigger_discipline` (16 frames @ 30 FPS; relaxed support hand + curled unsafe index)
  2. `tasks/tier2_fire_and_recoil`    (24 frames @ 30 FPS; neutral FPS idle start)
  3. `tasks/tier3_empty_reload`       (60 frames @ 30 FPS; neutral FPS idle start)

Each task follows Harbor 0.30.0 (`schema_version = "1.4"`):
  - `task.toml`       (verifier-only `${*_API_KEY:-}` templates; agent container has `no-network` & zero keys)
  - `instruction.md`  (includes optional `/workspace/reference/` Video-Ref hook)
  - `environment/`    (Dockerfile, pinned requirements.txt, render_preview.py, task-specific scene.blend, empty reference/)
  - `tests/`          (test.sh, task_rubric.json, scene_manifest.json, prefilter.py, xray_render.py, vlm_judge.py)
  - No `solution/` (oracle-free benchmark pilot).
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BASE_BLEND = ROOT / "environment" / "scene.blend"
BASE_MANIFEST = ROOT / "environment" / "scene_manifest.json"
BASE_REQ = ROOT / "environment" / "requirements.txt"
BASE_RENDER_PREVIEW = ROOT / "environment" / "render_preview.py"
BASE_DOCKERFILE = ROOT / "environment" / "Dockerfile"
TASKS_ROOT = ROOT / "tasks"

TEST_SCRIPTS = (
    ROOT / "tests" / "prefilter.py",
    ROOT / "tests" / "xray_render.py",
    ROOT / "tests" / "vlm_judge.py",
)

# Collision severity bands shared by every task rubric, the geometry grader
# (tests/vlm_judge.py -> _collision_check) and the research report
# (demo_viewer/data/report_config.json -> verdict_rules.collision_severity).
# tests/test_judge_consistency.py fails if these copies drift apart.
#   collisions 2: no colliding polygons in any frame.
#   collisions 1: local graze, max_col_polys <= minor_max_polys (e.g. a fingertip on the trigger),
#                 however many frames it lasts.
#   collisions 0: max_col_polys > minor_max_polys.
#   severe:       max_col_polys >= severe_max_polys, or frames with > minor_max_polys polygons make up
#                 more than severe_sustained_frame_ratio of the evaluated frames. A severe penetration caps
#                 collisions = 0, contacts = 0, readability = 0 and mechanics <= 1, because a hand
#                 inside the weapon reads as distance 0 to the contact checks but is not a real contact.
COLLISION_SEVERITY: dict[str, Any] = {
    "minor_max_polys": 30,
    "severe_max_polys": 80,
    "severe_sustained_frame_ratio": 0.30,
    # Overlap depth of convex hand/weapon parts, on frames and swept between them (tunnelling).
    "graze_max_depth_mm": 10.0,
    "severe_depth_mm": 20.0,
}

# Physical-cause limits shared by every task (tests/vlm_judge.py -> _contact_integrity).
CONTACT_INTEGRITY: dict[str, Any] = {
    "max_grasp_gap_mm": 12.0,
    "max_mag_slip_mm": 10.0,
    "min_rack_follow_ratio": 0.5,
    "max_firing_hand_drift_mm": 25.0,
    "max_firing_hand_drift_deg": 30.0,
    "max_support_hand_drift_mm": 40.0,
    "max_support_hand_drift_deg": 35.0,
    "max_recoil_lag_ratio": 0.5,
    "teleport_step_mm": 40.0,
    "max_hand_step_mm": 120.0,
    "sustained_ratio": 0.5,
    "max_wrist_twist_deg": 120.0,
}

# Shared grading thresholds mirrored in tests/vlm_judge.py and
# demo_viewer/data/report_config.json -> verdict_rules (guarded by tests/test_judge_consistency.py).
IDLE_RETURN_RULES: dict[str, Any] = {
    "tiers": ["tier2_fire_and_recoil", "tier3_empty_reload"],
    "max_pos_err_mm": 5.0,
    "warn_pos_err_mm": 25.0,
    "max_rot_err_deg": 3.0,
    "warn_rot_err_deg": 15.0,
}

TIER_EXPECTATIONS: dict[str, dict[str, float]] = {
    "tier1_trigger_discipline": {
        "trigger_max_deg": 2.0,
        "index_min_clearance_mm": 30.0,
        "min_grip_approach_mm": 10.0,
        "max_grip_retreat_mm": 10.0,
        "max_unwanted_slide_mm": 10.0,
        "max_unwanted_mag_mm": 10.0,
        "index_max_curl_deg": 30.0,
        "max_final_step_mm": 8.0,
    },
    "tier2_fire_and_recoil": {
        "trigger_min_deg": 12.0,
        "slide_min_mm": 30.0,
        "recoil_min_deg": 4.0,
        "recoil_max_deg": 25.0,
        "max_unwanted_mag_mm": 20.0,
    },
    "tier3_empty_reload": {
        "mag_min_mm": 90.0,
        "mag_off_axis_max_mm": 20.0,
        "slide_min_mm": 30.0,
        "max_unwanted_trigger_deg": 5.0,
    },
}

TASK_SPECS: list[dict[str, Any]] = [
    {
        "slug": "tier1_trigger_discipline",
        "title": "Tier 1: Trigger Discipline & Safe Two-Handed Grip",
        "task_type": "trigger_discipline",
        "frame_start": 1,
        "frame_end": 16,
        "agent_timeout_sec": 900.0,
        "verifier_timeout_sec": 600.0,
        "description": (
            "Transition from a relaxed/unsafe starting grip (left hand slightly dropped, right index curled "
            "toward the trigger guard) into a safe two-handed FPS grip with index.R straight along the frame."
        ),
        "keywords": ["blender", "3d-animation", "fps", "trigger-discipline", "zero-ref"],
        "goal_md": (
            "Animate a clean **16-frame @ 30 FPS** transition from the unsafe/relaxed starting pose on Frame 1:\n"
            "1. Bring the left support hand (`hand_ik.L`) smoothly all the way into the **seated neutral two-handed grip** "
            "(tight against the left side of the pistol grip / right knuckles at approximately zero pose translation, not hovering short or below it; "
            "the wrist-pivot metric `hand_ik.L.head -> socket_grip` must reach `<= 70.6 mm`, reference `55.6 mm` vs Frame 1 `106.7 mm`).\n"
            "2. Straighten the right index finger (`index_01.R` -> `index_03.R`) cleanly along the right side of the dark frame, "
            "**completely outside the trigger guard** (`wpn_trigger` must NOT move: `trigger_pull_deg == 0`).\n"
            "3. Hold the safe, steady two-handed grip through Frame 16 with **0 BVH mesh collisions**.\n"
            "4. Keep all finger curls strictly around local `+X` within the existing `LIMIT_ROTATION` constraints."
        ),
        "rubric": {
            "task_id": "tier1_trigger_discipline",
            "task_type": "trigger_discipline",
            "frame_range": [1, 16],
            "fps": 30,
            "criteria": {
                "mechanics": "Transition smoothly from relaxed/unsafe start to safe two-handed grip without pulling wpn_trigger (0 deg).",
                "contacts": "Hands cleanly wrap/support the grip without floating wildly or telekinetically moving weapon parts.",
                "collisions": "0 BVH overlaps between hands and weapon (no red X-Ray highlights).",
                "anatomy": "Natural finger curl angles within LOCAL limits; idle wrist ~50-51 deg is normal (overbent only >85 deg).",
                "readability": "Clear straight index.R along the right frame outside trigger guard, clearly visible in cam_side/cam_fps and settled through F16.",
            },
            # Deterministic "support hand actually reached the grip" rule shared with the research
            # report (demo_viewer/data/report_config.json -> verdict_rules.tier1_grip).
            # reference_mm: hand_ik.L head -> socket_grip of the rig's own seated two-handed grip
            # (Tier 2/3 Frame 1 telemetry); it is not 0 because the metric uses the bone head.
            "support_grip": {
                "metric": "left_hand_to_grip_m",
                "reference_mm": 55.6,
                "tolerance_mm": 15.0,
                "max_final_mm": 70.6,
                # The final hand must also match the neutral grip pose, not only the radius.
                "max_offset_mm": 25.0,
                "max_offset_deg": 35.0,
            },
            "tier_expectations": TIER_EXPECTATIONS["tier1_trigger_discipline"],
            "collision_severity": COLLISION_SEVERITY,
            "contact_integrity": CONTACT_INTEGRITY,
        },
        "custom_start": True,
    },
    {
        "slug": "tier2_fire_and_recoil",
        "title": "Tier 2: Fire, Slide Reciprocation & Recoil Recovery",
        "task_type": "fire_and_recoil",
        "frame_start": 1,
        "frame_end": 24,
        "agent_timeout_sec": 900.0,
        "verifier_timeout_sec": 600.0,
        "description": (
            "Animate a 24-frame @ 30 FPS pistol shot: real index finger trigger pull, rearward slide cycle, "
            "wrist/weapon recoil kick, and smooth return to neutral idle."
        ),
        "keywords": ["blender", "3d-animation", "fps", "recoil", "zero-ref"],
        "goal_md": (
            "Animate a crisp **24-frame @ 30 FPS** firing cycle starting and ending at the neutral idle pose:\n"
            "1. Move/curl the right index finger (`index_01..03.R`) onto the red trigger (`socket_trigger`) and physically pull `wpn_trigger` "
            "(positive local X, ~18°–26°). **Do NOT pull the trigger telekinetically while `index_03.R` stays parked outside the guard!**\n"
            "2. Cycle the orange slide (`wpn_slide`) cleanly rearward (`-0.035` to `-0.045 m` along local Y) as the shot breaks.\n"
            "3. Drive realistic upward recoil pitch (`wpn_root` + BOTH `hand_ik.R` and `hand_ik.L` moving together around the wrist so hands don't clip through the grip, ~+6° to +12° pitch).\n"
            "4. Release `wpn_trigger`, return `wpn_slide` forward to battery, straighten `index.R` back to safe position, and settle smoothly back to the Frame 1 idle pose on Frame 24."
        ),
        "rubric": {
            "task_id": "tier2_fire_and_recoil",
            "task_type": "fire_and_recoil",
            "frame_range": [1, 24],
            "fps": 30,
            "criteria": {
                "mechanics": "Logical sequence: trigger pull -> rearward slide cycle (~35-45mm) + recoil pitch (~6-12deg) -> slide forward & trigger release -> idle return.",
                "contacts": "CRITICAL: index_03.R MUST move to contact wpn_trigger (index_to_trigger_m <= 25mm) whenever trigger_pull_deg > 5deg! Hands must track weapon during recoil.",
                "collisions": "Minimal/zero red X-Ray collisions across all 24 frames.",
                "anatomy": "Natural finger curl limits and wrist bend (idle wrist ~50-51 deg is valid; flag only >85 deg).",
                "readability": "Sharp firing kick and slide reciprocation legible in cam_fps, smooth return to idle by Frame 24.",
            },
            "tier_expectations": TIER_EXPECTATIONS["tier2_fire_and_recoil"],
            "idle_return": {
                "max_pos_err_mm": IDLE_RETURN_RULES["max_pos_err_mm"],
                "warn_pos_err_mm": IDLE_RETURN_RULES["warn_pos_err_mm"],
                "max_rot_err_deg": IDLE_RETURN_RULES["max_rot_err_deg"],
                "warn_rot_err_deg": IDLE_RETURN_RULES["warn_rot_err_deg"],
            },
            "collision_severity": COLLISION_SEVERITY,
            "contact_integrity": CONTACT_INTEGRITY,
        },
        "custom_start": False,
    },
    {
        "slug": "tier3_empty_reload",
        "title": "Tier 3: Empty Magazine Reload & Slide Rack",
        "task_type": "empty_reload",
        "frame_start": 1,
        "frame_end": 60,
        "agent_timeout_sec": 1200.0,
        "verifier_timeout_sec": 720.0,
        "description": (
            "Animate a full 60-frame @ 30 FPS empty pistol reload: extract the blue magazine along the 16-deg "
            "magwell axis with hand_ik.L + ChildOf_hand_ik_L, insert a fresh magazine, rack the orange slide, and return to idle."
        ),
        "keywords": ["blender", "3d-animation", "fps", "reload", "zero-ref"],
        "goal_md": (
            "Animate a complete **60-frame @ 30 FPS** empty pistol reload starting and ending at the neutral idle pose:\n"
            "1. Detach `hand_ik.L` and move it down to firmly grasp the blue magazine baseplate (`wpn_mag`).\n"
            "2. Enable `ChildOf_hand_ik_L` on `wpn_mag` (use `CONSTANT` interpolation on `influence`, snap `inverse_matrix = hand_ik.L.matrix.inverted()` with zero jump) and pull the magazine cleanly **straight down along the 16° magwell axis** (`>= 0.095 m`, minimal off-axis drift).\n"
            "3. Pause briefly with the magazine clear below the grip (fully visible in `cam_side`), then re-insert the magazine cleanly straight up back into the magwell and switch `ChildOf_hand_ik_L.influence` back to `0.0` (`CONSTANT`).\n"
            "4. Move `hand_ik.L` up to the rear slide serrations (`socket_slide_grab`), grip and rack `wpn_slide` rearward (`-0.035` to `-0.045 m`), then release so `wpn_slide` snaps forward to battery.\n"
            "5. Return `hand_ik.L` smoothly back to the Frame 1 two-handed idle grip by Frame 60.\n\n"
            "`cam_fps` frames the idle pistol as a hip-fire viewmodel (slightly right of centre, lower half of the frame). "
            "During the reload you may raise or tilt the weapon slightly when `ChildOf_hand_ik_L.influence == 0.0`, "
            "**but keep `wpn_root` stationary whenever `ChildOf_hand_ik_L.influence == 1.0`** — because `wpn_mag` is bone-parented to `wpn_root` "
            "while carrying a `POSE/POSE` `ChildOf` constraint targeting `hand_ik.L`, moving `wpn_root` and `hand_ik.L` together applies a **2× double transform** to `wpn_mag`."
        ),
        "rubric": {
            "task_id": "tier3_empty_reload",
            "task_type": "empty_reload",
            "frame_range": [1, 60],
            "fps": 30,
            "criteria": {
                "mechanics": "Ordered reload: mag extract along 16deg magwell axis (>=95mm, low off-axis error) -> mag insert -> slide rack rearward (~35-45mm) & release -> idle return.",
                "contacts": "CRITICAL: left hand must physically hold mag during extraction/insertion (left_hand_to_mag_m <= 45mm) AND reach slide serrations during rack (left_hand_to_slide_grab_m <= 65mm).",
                "collisions": "Minimal/zero red X-Ray overlaps between hands, grip, magwell walls, and slide.",
                "anatomy": "Natural wrist/finger angles (idle wrist ~50-51 deg is normal; overbent only >85 deg) and clean joint limits.",
                "readability": "Magazine drop, insertion, and slide rack clearly legible (cam_side shows the full drop; in cam_fps the weapon may be raised/tilted toward centre) with clean return to idle on F60.",
            },
            "tier_expectations": TIER_EXPECTATIONS["tier3_empty_reload"],
            "idle_return": {
                "max_pos_err_mm": IDLE_RETURN_RULES["max_pos_err_mm"],
                "warn_pos_err_mm": IDLE_RETURN_RULES["warn_pos_err_mm"],
                "max_rot_err_deg": IDLE_RETURN_RULES["max_rot_err_deg"],
                "warn_rot_err_deg": IDLE_RETURN_RULES["warn_rot_err_deg"],
            },
            "collision_severity": COLLISION_SEVERITY,
            "contact_integrity": CONTACT_INTEGRITY,
        },
        "custom_start": False,
    },
]

TASK_SCENE_PATCH_CODE = r"""
import hashlib, json, math, sys
from pathlib import Path
import bmesh, bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

argv = sys.argv[sys.argv.index("--") + 1:]
base_blend = Path(argv[0])
base_manifest = Path(argv[1])
out_blend = Path(argv[2])
out_manifest = Path(argv[3])
f_start = int(argv[4])
f_end = int(argv[5])
custom_start = argv[6] == "1"

bpy.ops.wm.open_mainfile(filepath=str(base_blend))
scene = bpy.context.scene
rig = bpy.data.objects["FPS_Rig"]
manifest = json.loads(base_manifest.read_text(encoding="utf-8"))

scene.frame_start = f_start
scene.frame_end = f_end
scene.frame_set(f_start)

if custom_start:
    # Tier 1 starting pose: relaxed dropped left hand + right index curled forward near trigger guard (0 collisions!)
    pb = rig.pose.bones
    M_rest_l = rig.data.bones["hand_ik.L"].matrix_local.copy()
    pb["hand_ik.L"].matrix = Matrix.Translation((-0.035, -0.020, -0.052)) @ M_rest_l
    for fn in ("index", "middle", "ring", "pinky"):
        pb[f"{fn}_01.L"].rotation_euler = Euler((math.radians(26.0), 0.0, 0.0), "XYZ")
        pb[f"{fn}_02.L"].rotation_euler = Euler((math.radians(22.0), 0.0, 0.0), "XYZ")
        pb[f"{fn}_03.L"].rotation_euler = Euler((math.radians(12.0), 0.0, 0.0), "XYZ")
    # Dip index.R downward & slightly curled alongside trigger guard (strictly inside LOCAL limits, 0 BVH overlap!)
    pb["index_01.R"].rotation_euler = Euler((math.radians(4.0), 0.0, math.radians(12.0)), "XYZ")
    pb["index_02.R"].rotation_euler = Euler((math.radians(4.0), 0.0, 0.0), "XYZ")
    pb["index_03.R"].rotation_euler = Euler((math.radians(2.0), 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()

# Verify Frame 1 starting pose has strictly 0 BVH collisions
names = ["mesh_wpn_frame", "mesh_wpn_slide", "mesh_wpn_mag", "mesh_wpn_trigger", "mesh_hand_R", "mesh_hand_L"]
deps = bpy.context.evaluated_depsgraph_get()
bvhs = {}
for mn in names:
    eo = bpy.data.objects[mn].evaluated_get(deps)
    m = eo.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(m)
    bmesh.ops.transform(bm, matrix=eo.matrix_world, verts=bm.verts)
    bvhs[mn] = BVHTree.FromBMesh(bm)
    bm.free()
    eo.to_mesh_clear()

total_cols = 0
for i in range(len(names)):
    for j in range(i + 1, len(names)):
        hits = len(bvhs[names[i]].overlap(bvhs[names[j]]))
        if hits > 0:
            print(f"START_POSE_COLLISION {names[i]}__{names[j]}: {hits}")
        total_cols += hits

if total_cols != 0:
    raise RuntimeError(f"Task starting pose has {total_cols} BVH collision(s)!")

# Refresh manifest animation range + canonical Frame 1 pose, polygon topology hashes & constraint flags
manifest["animation"]["frame_start"] = f_start
manifest["animation"]["frame_end"] = f_end
manifest["animation"]["frame_current"] = f_start
for mname, minfo in manifest["meshes"].items():
    mobj = bpy.data.objects.get(mname)
    if mobj is None or mobj.type != "MESH":
        continue
    poly_bytes = "\n".join(
        f"{p.index}:{tuple(int(vi) for vi in p.vertices)}:{int(p.material_index)}"
        for p in mobj.data.polygons
    ).encode("utf-8")
    minfo["polygons_sha256"] = hashlib.sha256(poly_bytes).hexdigest()
for bname, binfo in manifest["bones"].items():
    pb = rig.pose.bones[bname]
    binfo["idle_rot_xyz_deg"] = [round(math.degrees(float(a)), 3) for a in pb.rotation_euler]
    binfo["idle_loc"] = [round(float(v), 6) for v in pb.location]
    binfo["idle_pose_matrix"] = [[round(float(pb.matrix[r][c]), 6) for c in range(4)] for r in range(4)]
    for cinfo in binfo.get("constraints", []):
        ac = pb.constraints.get(cinfo["name"])
        if ac is None:
            continue
        if ac.type == "LIMIT_ROTATION":
            cinfo["use_limit"] = [bool(ac.use_limit_x), bool(ac.use_limit_y), bool(ac.use_limit_z)]
        elif ac.type == "LIMIT_LOCATION":
            cinfo["use_min"] = [bool(ac.use_min_x), bool(ac.use_min_y), bool(ac.use_min_z)]
            cinfo["use_max"] = [bool(ac.use_max_x), bool(ac.use_max_y), bool(ac.use_max_z)]
        elif ac.type == "CHILD_OF":
            cinfo["use_location"] = [bool(ac.use_location_x), bool(ac.use_location_y), bool(ac.use_location_z)]
            cinfo["use_rotation"] = [bool(ac.use_rotation_x), bool(ac.use_rotation_y), bool(ac.use_rotation_z)]
manifest["idle_total_collisions"] = 0

out_blend.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
out_manifest.parent.mkdir(parents=True, exist_ok=True)
with open(out_manifest, "w", encoding="utf-8", newline="\n") as fh:
    fh.write(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
print(f"TASK_SCENE_OK {out_blend.name} frames={f_start}..{f_end} cols=0")
"""

REFRESH_MANIFEST_CODE = r"""
import hashlib, json, math, sys
from pathlib import Path
import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
blend_path = Path(argv[0])
manifest_path = Path(argv[1])

bpy.ops.wm.open_mainfile(filepath=str(blend_path))
scene = bpy.context.scene
rig = bpy.data.objects["FPS_Rig"]
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

f_start = int(manifest["animation"]["frame_start"])
scene.frame_set(f_start)
bpy.context.view_layer.update()

for mname, minfo in manifest["meshes"].items():
    mobj = bpy.data.objects.get(mname)
    if mobj is None or mobj.type != "MESH":
        raise RuntimeError(f"Missing mesh '{mname}' in {blend_path}")
    poly_bytes = "\n".join(
        f"{p.index}:{tuple(int(vi) for vi in p.vertices)}:{int(p.material_index)}"
        for p in mobj.data.polygons
    ).encode("utf-8")
    minfo["polygons_sha256"] = hashlib.sha256(poly_bytes).hexdigest()

for bname, binfo in manifest["bones"].items():
    pb = rig.pose.bones[bname]
    binfo["idle_rot_xyz_deg"] = [round(math.degrees(float(a)), 3) for a in pb.rotation_euler]
    binfo["idle_loc"] = [round(float(v), 6) for v in pb.location]
    binfo["idle_pose_matrix"] = [[round(float(pb.matrix[r][c]), 6) for c in range(4)] for r in range(4)]
    for cinfo in binfo.get("constraints", []):
        ac = pb.constraints.get(cinfo["name"])
        if ac is None:
            raise RuntimeError(f"Missing constraint '{cinfo['name']}' on '{bname}' in {blend_path}")
        if ac.type == "LIMIT_ROTATION":
            cinfo["use_limit"] = [bool(ac.use_limit_x), bool(ac.use_limit_y), bool(ac.use_limit_z)]
        elif ac.type == "LIMIT_LOCATION":
            cinfo["use_min"] = [bool(ac.use_min_x), bool(ac.use_min_y), bool(ac.use_min_z)]
            cinfo["use_max"] = [bool(ac.use_max_x), bool(ac.use_max_y), bool(ac.use_max_z)]
        elif ac.type == "CHILD_OF":
            cinfo["use_location"] = [bool(ac.use_location_x), bool(ac.use_location_y), bool(ac.use_location_z)]
            cinfo["use_rotation"] = [bool(ac.use_rotation_x), bool(ac.use_rotation_y), bool(ac.use_rotation_z)]

with open(manifest_path, "w", encoding="utf-8", newline="\n") as fh:
    fh.write(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
print(f"MANIFEST_REFRESH_OK {manifest_path}")
"""


def write_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = text.replace("\r\n", "\n")
    if not content.endswith("\n"):
        content += "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def render_task_dockerfile() -> str:
    # Reuse root environment/Dockerfile verbatim for BuildKit cache hit, adding scene.blend + empty /workspace/reference
    base = BASE_DOCKERFILE.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip("\n")
    extra = (
        "\n\nRUN mkdir -p /workspace/reference\n"
        "COPY scene.blend /workspace/scene.blend\n"
    )
    return base + extra + "\n"


def render_task_toml(spec: dict[str, Any]) -> str:
    kw_str = ", ".join(f'"{k}"' for k in spec["keywords"])
    return f'''schema_version = "1.4"

[task]
name = "fps-animbench/{spec['slug']}"
version = "0.1.0"
description = "{spec['description']}"
keywords = [{kw_str}]

[agent]
timeout_sec = {spec['agent_timeout_sec']}

[environment]
network_mode = "no-network"
cpus = 2
memory_mb = 4096
storage_mb = 10240

# Official grading = deterministic geometry-grader-v1: offline, no API keys, $0.
# Optional VLM layer (opt-in per job, never by default):
#   harbor run ... --ve VLM_ENABLED=1 --ve GEMINI_API_KEY=<key>
#                  --allow-verifier-host generativelanguage.googleapis.com
[verifier]
environment_mode = "separate"
timeout_sec = {spec['verifier_timeout_sec']}
network_mode = "no-network"

[verifier.environment]
network_mode = "no-network"
cpus = 2
memory_mb = 4096
storage_mb = 10240

[verifier.env]
VLM_ENABLED = "${{VLM_ENABLED:-0}}"

[[artifacts]]
source = "/workspace/scene.blend"
'''


def render_instruction_md(spec: dict[str, Any], has_reference: bool) -> str:
    ref_section = (
        "## Optional Reference Video\n"
        "Reference media is provided inside `/workspace/reference/`. Match the timing, staging, and key mechanical beats closely while keeping zero collisions and anatomical joint angles.\n"
        if has_reference
        else "## Reference Track (Optional Video-Ref Hook)\n"
        "This is a **Zero-Ref** pilot task: `/workspace/reference/` is intentionally empty (no reference video supplied). "
        "If a future benchmark run mounts reference frames or videos into `/workspace/reference/`, consult them for timing and posing.\n"
    )
    child_of_tip = (
        "- **ChildOf tip:** `ChildOf_hand_ik_L.inverse_matrix` is not keyframeable. For single-grab reloads, snap `hand_ik.L` to the mag baseplate, set `inverse_matrix = hand_ik.L.matrix.inverted()`, and use **`CONSTANT` interpolation** on `influence`. **Keep `wpn_root` stationary while `ChildOf_hand_ik_L.influence == 1.0`** (moving `wpn_root` and `hand_ik.L` simultaneously double-transforms `wpn_mag`).\n"
        if spec["task_type"] == "empty_reload"
        else ""
    )
    return f"""# {spec['title']}

Edit `/workspace/scene.blend` in headless Blender 4.5 LTS and save your animated result back to **`/workspace/scene.blend`** (overwrite in place).

## Objective ({spec['frame_start']}–{spec['frame_end']} @ 30 FPS)
{spec['goal_md']}

{ref_section}
## Rig & Scene Contract (Enforced by Anti-Cheat Verifier)
- **Armature:** `FPS_Rig` (scale `(1, 1, 1)`, locked; 38 deform bones + 2 non-deform `elbow_anchor.L/R` tracking targets = 40 bones total).
  - Weapon bones: `wpn_root` → `wpn_slide` (local Y `[-0.045, 0.0]`), `wpn_mag` (has pre-rigged `ChildOf_hand_ik_L` targeting `hand_ik.L` in `POSE/POSE` space), `wpn_trigger` (local X `[0°, 28°]`).
  - Hand control bones: `hand_ik.R`, `hand_ik.L` (plus auto-tracked `forearm.R/L` targeting static `elbow_anchor.L/R`).
  - Finger bones (30 total): `thumb/index/middle/ring/pinky_01..03.L/R`. All bend **inward toward the palm with positive local `+X` rotation** within their `LOCAL LIMIT_ROTATION` constraints (`*_02`/`*_03` lock Y and Z; `*_01` allows small realistic Z splay).
  - **Wrist anatomy limit:** Resting neutral idle wrist bend is ~`50–51°`; keep wrist bend **`<= 85°`** across all frames (`~34°` headroom before the anatomy check penalizes overbending).
- **Hidden Reference Sockets** (bone-parented Empties): `socket_trigger`, `socket_grip`, `socket_mag_well`, `socket_slide_grab`.
- **DO NOT** alter the canonical Frame 1 starting pose (cyclic tiers must return to canonical Frame 1 in both position `<= 5 mm` and rotation `<= 3°`), modify mesh geometry/polygon connectivity/vertex groups, change any bone's `rotation_mode` (must remain `"XYZ"`), animate `elbow_anchor.L/R`, remove/mute/alter constraints or limit flags, add modifiers/shape keys/drivers/non-pose F-curves, scale bones or objects, hide meshes/materials/collections, move `cam_fps`/`cam_side`, or change `frame_start`/`frame_end`/`fps`, `resolution_x`/`resolution_y`, or `pixel_aspect_x`/`pixel_aspect_y`.
{child_of_tip}
## Self-Preview Command
Before finishing, inspect your animation with dual-camera (`cam_fps` + `cam_side`) CPU renders:
```bash
python3 /workspace/render_preview.py --blend /workspace/scene.blend --start {spec['frame_start']} --end {spec['frame_end']} --step 2 --out-dir /workspace/preview
```
"""


def render_test_sh() -> str:
    return r"""#!/usr/bin/env bash
set -euo pipefail

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_BLEND="${CANDIDATE_BLEND:-/workspace/scene.blend}"
OUT_DIR="${VERIFIER_OUT_DIR:-/logs/verifier}"
REFERENCE_DIR="${REFERENCE_DIR:-/workspace/reference}"

mkdir -p "${OUT_DIR}"

# Stage 1: Deterministic anti-cheat pre-filter (dynamic frame range from task manifest)
if ! python3 "${TESTS_DIR}/prefilter.py" \
    --blend "${CANDIDATE_BLEND}" \
    --manifest "${TESTS_DIR}/scene_manifest.json" \
    --out-dir "${OUT_DIR}" \
    --write-fail-reward; then
    if [[ ! -s "${OUT_DIR}/reward.json" ]]; then
        echo "[verifier] Prefilter died without a verdict (infrastructure error, not a score)." >&2
        exit 1
    fi
    echo "[verifier] Prefilter rejected submission; reward.json=0.0 written, skipping X-Ray & grader."
    exit 0
fi

# Stage 2: Clean baked GLB export + BVH telemetry + Red X-Ray renders
python3 "${TESTS_DIR}/xray_render.py" \
    --blend "${CANDIDATE_BLEND}" \
    --manifest "${TESTS_DIR}/scene_manifest.json" \
    --out-dir "${OUT_DIR}" \
    --samples "${XRAY_SAMPLES:-16}"

# Stage 3: Official deterministic geometry-grader-v1 (offline, no API keys).
# Optional VLM layer only when VLM_ENABLED=1 (keys/network must be supplied per job).
VLM_ARGS=(
    --telemetry "${OUT_DIR}/telemetry.json"
    --contact-sheet "${OUT_DIR}/xray_contact_sheet.png"
    --rubric "${TESTS_DIR}/task_rubric.json"
    --out-dir "${OUT_DIR}"
)
if [[ -d "${REFERENCE_DIR}" ]]; then
    VLM_ARGS+=(--reference-dir "${REFERENCE_DIR}")
fi
if [[ "${VLM_ENABLED:-0}" == "1" || "${VLM_ENABLED:-0}" == "true" ]]; then
    VLM_ARGS+=(--vlm)
fi

python3 "${TESTS_DIR}/vlm_judge.py" "${VLM_ARGS[@]}"
"""


def resolve_blender_bin() -> str:
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    win_default = Path(r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe")
    if win_default.is_file():
        return str(win_default)
    raise FileNotFoundError("Blender 4.5 executable not found.")


def refresh_manifests() -> int:
    """Enrich existing scene_manifest.json files read-only from untouched .blend files."""
    blender_bin = resolve_blender_bin()
    pairs: list[tuple[Path, Path]] = [(BASE_BLEND, BASE_MANIFEST)]
    for spec in TASK_SPECS:
        tdir = TASKS_ROOT / spec["slug"]
        pairs.append((tdir / "environment" / "scene.blend", tdir / "tests" / "scene_manifest.json"))
    for blend_path, manifest_path in pairs:
        if not blend_path.is_file() or not manifest_path.is_file():
            raise FileNotFoundError(f"Missing pair: {blend_path} / {manifest_path}")
        subprocess.run(
            [
                blender_bin,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python-expr",
                REFRESH_MANIFEST_CODE,
                "--",
                str(blend_path),
                str(manifest_path),
            ],
            check=True,
        )
        print(f"[build_tasks] Refreshed manifest {manifest_path.relative_to(ROOT)} (read-only from {blend_path.name})")
    return 0


def sync_task_files(args: argparse.Namespace) -> int:
    test_sh_text = render_test_sh()
    for spec in TASK_SPECS:
        tdir = TASKS_ROOT / spec["slug"]
        tests_dir = tdir / "tests"
        if not (tests_dir / "scene_manifest.json").is_file():
            raise FileNotFoundError(f"{tdir} has no built scene; run build_tasks.py without --sync-only first.")
        ref_dir = tdir / "environment" / "reference"
        has_ref = ref_dir.is_dir() and any(p.is_file() and not p.name.startswith(".") for p in ref_dir.iterdir())
        shutil.copyfile(BASE_RENDER_PREVIEW, tdir / "environment" / "render_preview.py")
        write_lf(tests_dir / "test.sh", test_sh_text)
        write_lf(tests_dir / "task_rubric.json", json.dumps(spec["rubric"], indent=2, allow_nan=False))
        for src in TEST_SCRIPTS:
            shutil.copyfile(src, tests_dir / src.name)
        write_lf(tdir / "task.toml", render_task_toml(spec))
        write_lf(tdir / "instruction.md", render_instruction_md(spec, has_ref))
        print(f"[build_tasks] Synced text files & render_preview.py of {tdir.relative_to(ROOT)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 3 pilot Harbor tasks for FPS-AnimBench.")
    parser.add_argument("--reference-dir", type=str, default=None, help="Optional media dir to copy into task /workspace/reference/.")
    parser.add_argument(
        "--sync-only",
        action="store_true",
        help="Re-render only text files (task.toml, instruction.md, tests/*.sh/json/py) and render_preview.py of existing tasks; "
        "keeps scene.blend, scene_manifest.json and Dockerfile untouched (no Blender needed).",
    )
    parser.add_argument(
        "--refresh-manifests",
        action="store_true",
        help="Read existing untouched scene.blend files in Blender (read-only) to populate polygons_sha256, "
        "canonical Frame 1 idle_pose_matrix/idle_loc, and constraint use_* flags in all 4 scene_manifest.json files.",
    )
    args = parser.parse_args()

    if args.refresh_manifests:
        return refresh_manifests()
    if args.sync_only:
        return sync_task_files(args)

    blender_bin = resolve_blender_bin()
    dockerfile_text = render_task_dockerfile()
    test_sh_text = render_test_sh()
    has_ref = bool(args.reference_dir and Path(args.reference_dir).is_dir())

    for spec in TASK_SPECS:
        tdir = TASKS_ROOT / spec["slug"]
        env_dir = tdir / "environment"
        tests_dir = tdir / "tests"
        if tdir.exists():
            shutil.rmtree(tdir)
        env_dir.mkdir(parents=True, exist_ok=True)
        tests_dir.mkdir(parents=True, exist_ok=True)

        # environment/ (ZERO tests/, ZERO scene_manifest.json, ZERO API keys)
        write_lf(env_dir / "Dockerfile", dockerfile_text)
        shutil.copyfile(BASE_REQ, env_dir / "requirements.txt")
        shutil.copyfile(BASE_RENDER_PREVIEW, env_dir / "render_preview.py")
        if has_ref:
            ref_dst = env_dir / "reference"
            shutil.copytree(args.reference_dir, ref_dst)

        # Build task-specific scene.blend + tests/scene_manifest.json
        subprocess.run(
            [
                blender_bin,
                "-b",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python-expr",
                TASK_SCENE_PATCH_CODE,
                "--",
                str(BASE_BLEND),
                str(BASE_MANIFEST),
                str(env_dir / "scene.blend"),
                str(tests_dir / "scene_manifest.json"),
                str(spec["frame_start"]),
                str(spec["frame_end"]),
                "1" if spec["custom_start"] else "0",
            ],
            check=True,
        )

        # tests/
        write_lf(tests_dir / "test.sh", test_sh_text)
        write_lf(tests_dir / "task_rubric.json", json.dumps(spec["rubric"], indent=2, allow_nan=False))
        for src in TEST_SCRIPTS:
            shutil.copyfile(src, tests_dir / src.name)

        # task.toml + instruction.md
        write_lf(tdir / "task.toml", render_task_toml(spec))
        write_lf(tdir / "instruction.md", render_instruction_md(spec, has_ref))

        print(f"[build_tasks] Built {tdir.relative_to(ROOT)} (frames {spec['frame_start']}..{spec['frame_end']})")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
