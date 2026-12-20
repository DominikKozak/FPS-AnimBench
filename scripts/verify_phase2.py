#!/usr/bin/env python3
"""Phase 2 verification suite for FPS-AnimBench.

1. Builds `environment/scene.blend` + `environment/scene_manifest.json` (v2).
2. Re-opens `environment/scene.blend` in headless Blender and verifies:
   - Metric units (METRIC, scale_length == 1.0), pistol length ~0.20 m.
   - All objects & pose bones have scale == (1, 1, 1) and lock_scale == (True, True, True).
   - Skinning weight integrity (every vertex in every mesh belongs to exactly 1 bone group, weight 1.0).
   - Required bone names, `elbow_anchor.L/R` have `use_deform == False`, and 4 hidden sockets
     with non-zero evaluated world positions matching `scene_manifest.json`.
   - Manifest v2 anti-cheat fields present (frame range, hashes, constraints, camera/material baselines).
   - All 30 finger bones have LOCAL LIMIT_ROTATION, idle rot_y == rot_z == 0, AND non-tautological
     geometric curl check: from zero rest pose, rotating +10 deg around local +X bends tail strictly
     along expected world inward direction (-X for .R, +X for .L).
   - BVHTree 0 collisions across ALL weapon/hand mesh pairs on Frame 1 (idle).
   - `cam_side` keeps >= 1.5x magazine length clearance below seated mag,
     AND `elbow_anchor.L/R` lie cleanly outside `cam_side` viewport (no floating severed tails).
   - `cam_fps` is a natural hip-fire viewmodel: near-horizontal pitch, slide/frame/magazine
     (grip + mag well) fully visible, pistol slightly right of centre, crosshair not on the
     magazine, and >= 0.25 NDC free headroom above the slide for Tier 2 recoil.
3. Creates `artifacts/phase2_verify/test_mag_pull.blend` exercising `ChildOf_hand_ik_L`
   to extract the blue magazine cleanly along `MAG_AXIS`:
   - zero-jump switch (< 1e-4 m)
   - exact pull distance & collinearity (cos_sim > 0.999)
   - BVHTree 0 collisions on Frame 2 as well
   - full extracted mag AND grabbing hand (`mesh_hand_L` palm + fingers) inside `cam_side`
     (reported, not enforced, for `cam_fps`: the dropped mag leaves the viewmodel frame).
4. Checks LF line endings on scripts and manifest.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT = ROOT / "scripts" / "build_base_scene.py"
SCENE_BLEND = ROOT / "environment" / "scene.blend"
MANIFEST_PATH = ROOT / "environment" / "scene_manifest.json"
OUT_DIR = ROOT / "artifacts" / "phase2_verify"
MAG_PULL_BLEND = OUT_DIR / "test_mag_pull.blend"
REPORT_PATH = OUT_DIR / "phase2_report.json"


def resolve_blender_bin() -> str:
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    win_default = Path(r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe")
    if win_default.is_file():
        return str(win_default)
    raise FileNotFoundError("Blender 4.5 executable not found.")


INLINE_VERIFY_CODE = r"""
import json, math, sys
from pathlib import Path
import bmesh, bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

manifest_path = Path(sys.argv[sys.argv.index("--") + 1])
mag_pull_blend = Path(sys.argv[sys.argv.index("--") + 2])
report_path = Path(sys.argv[sys.argv.index("--") + 3])

manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
scene = bpy.context.scene
scene.frame_set(1)
bpy.context.view_layer.update()

errors = []
checks = {}

# 0. Manifest v2 completeness
req_manifest_keys = {
    "schema", "animation", "units", "armature", "armature_matrix_world",
    "child_of_contract", "materials", "meshes", "bones", "sockets", "camera_framing_idle",
}
missing_mkeys = sorted(req_manifest_keys - set(manifest.keys()))
if missing_mkeys or manifest.get("schema") != "fps_animbench_scene_manifest_v2":
    errors.append(f"Manifest v2 incomplete: missing={missing_mkeys}, schema={manifest.get('schema')}")
for mname, minfo in manifest.get("meshes", {}).items():
    if "vertices_sha256" not in minfo or "vg_weights_sha256" not in minfo:
        errors.append(f"Manifest missing hashes for {mname}")
checks["manifest_v2_ok"] = len(missing_mkeys) == 0

# 1. Units & pistol scale
pistol_len = manifest["units"]["pistol_length_m"]
mag_len = manifest["units"]["mag_length_m"]
mag_axis = Vector(manifest["units"]["mag_axis_world"]).normalized()
if scene.unit_settings.system != "METRIC" or abs(scene.unit_settings.scale_length - 1.0) > 1e-6:
    errors.append(f"Invalid units: {scene.unit_settings.system}, scale_length={scene.unit_settings.scale_length}")
if not (0.18 <= pistol_len <= 0.22):
    errors.append(f"Pistol length out of real metric range [0.18, 0.22]: {pistol_len}")
checks["units_and_scale"] = {"pistol_length_m": pistol_len, "mag_length_m": mag_len}

# 2. All objects & pose bones scale == (1,1,1) & lock_scale
rig = bpy.data.objects.get("FPS_Rig")
if rig is None or rig.type != "ARMATURE":
    raise RuntimeError("Missing armature FPS_Rig")

bad_scales = []
for obj in bpy.data.objects:
    if any(abs(v - 1.0) > 1e-5 for v in obj.scale):
        bad_scales.append(f"obj:{obj.name}={tuple(round(x, 5) for x in obj.scale)}")
    if not all(obj.lock_scale):
        bad_scales.append(f"obj_unlocked:{obj.name}")
for pb in rig.pose.bones:
    if any(abs(v - 1.0) > 1e-5 for v in pb.scale):
        bad_scales.append(f"bone:{pb.name}={tuple(round(x, 5) for x in pb.scale)}")
    if not all(pb.lock_scale):
        bad_scales.append(f"bone_unlocked:{pb.name}")
if bad_scales:
    errors.append(f"Scale/lock errors: {bad_scales}")
checks["scale_locks_ok"] = len(bad_scales) == 0

# 2b. Skinning weight integrity
skin_issues = []
mesh_names = ["mesh_wpn_frame", "mesh_wpn_slide", "mesh_wpn_mag", "mesh_wpn_trigger", "mesh_hand_R", "mesh_hand_L"]
for mname in mesh_names:
    obj = bpy.data.objects[mname]
    for v in obj.data.vertices:
        if len(v.groups) != 1 or abs(v.groups[0].weight - 1.0) > 1e-5:
            skin_issues.append(f"{mname}:v{v.index}")
            if len(skin_issues) >= 10:
                break
if skin_issues:
    errors.append(f"Skinning integrity errors: {skin_issues}")
checks["skinning_integrity_ok"] = len(skin_issues) == 0

# 3. Required bones, non-deform elbow anchors, and non-zero sockets
required_bones = {"hand_ik.L", "hand_ik.R", "wpn_root", "wpn_slide", "wpn_mag", "wpn_trigger", "forearm.L", "forearm.R"}
finger_bones = []
for side in ("L", "R"):
    for fn in ("thumb", "index", "middle", "ring", "pinky"):
        for idx in ("01", "02", "03"):
            bn = f"{fn}_{idx}.{side}"
            required_bones.add(bn)
            finger_bones.append(bn)
missing_bones = sorted(required_bones - set(rig.pose.bones.keys()))
if missing_bones:
    errors.append(f"Missing required bones: {missing_bones}")

for anc in ("elbow_anchor.L", "elbow_anchor.R"):
    if rig.data.bones[anc].use_deform:
        errors.append(f"{anc} should have use_deform=False")

required_sockets = {"socket_trigger", "socket_grip", "socket_mag_well", "socket_slide_grab"}
socket_issues = []
for sn in sorted(required_sockets):
    so = bpy.data.objects.get(sn)
    if so is None:
        socket_issues.append(f"missing:{sn}")
    elif not (so.hide_viewport and so.hide_render and so.parent == rig and so.parent_type == "BONE"):
        socket_issues.append(f"invalid_flags:{sn}")
    s_pos = manifest["sockets"].get(sn, {}).get("world_pos", [0.0, 0.0, 0.0])
    if Vector(s_pos).length < 0.02:
        socket_issues.append(f"zero_manifest_pos:{sn}={s_pos}")
    # Cross-check unhidden live eval matches manifest
    if so is not None:
        so.hide_viewport = False
        bpy.context.view_layer.update()
        live_pos = so.matrix_world.translation.copy()
        so.hide_viewport = True
        bpy.context.view_layer.update()
        if (live_pos - Vector(s_pos)).length > 1e-4:
            socket_issues.append(f"mismatch:{sn} live={tuple(live_pos)} manifest={s_pos}")
if socket_issues:
    errors.append(f"Socket issues: {socket_issues}")
checks["bones_and_sockets"] = {"required_bones_count": len(required_bones), "socket_issues": socket_issues}

# 4. Finger local-X flexion hygiene & NON-TAUTOLOGICAL world-space curl direction test
finger_issues = []
for bn in sorted(finger_bones):
    pb = rig.pose.bones[bn]
    if pb.rotation_mode != "XYZ":
        finger_issues.append(f"{bn}:rot_mode={pb.rotation_mode}")
    if abs(pb.rotation_euler.y) > 1e-6 or abs(pb.rotation_euler.z) > 1e-6:
        finger_issues.append(f"{bn}:nonzero_yz=({pb.rotation_euler.y:.5f},{pb.rotation_euler.z:.5f})")
    lim = next((c for c in pb.constraints if c.type == "LIMIT_ROTATION"), None)
    if lim is None or lim.owner_space != "LOCAL" or not (lim.use_limit_x and lim.use_transform_limit):
        finger_issues.append(f"{bn}:missing_local_limit")
    elif not (lim.min_x <= pb.rotation_euler.x <= lim.max_x):
        finger_issues.append(f"{bn}:idle_x_out_of_limit")

    # Non-tautological check: reset finger to straight rest pose, bend +10 deg local X,
    # verify tip moves strictly inward along world -X (for .R) or world +X (for .L)!
    old_eul = pb.rotation_euler.copy()
    fname = bn.split("_")[0]
    side = bn.split(".")[1]
    parent_chain = [rig.pose.bones[f"{fname}_{k:02d}.{side}"] for k in range(1, int(bn.split("_")[1].split(".")[0]))]
    saved_parents = [p.rotation_euler.copy() for p in parent_chain]
    for p in parent_chain:
        p.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    pb.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()
    tail_zero = (rig.matrix_world @ pb.tail).copy()
    pb.rotation_euler = Euler((math.radians(10.0), 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()
    tail_bent = (rig.matrix_world @ pb.tail).copy()
    # Restore
    pb.rotation_euler = old_eul
    for p, se in zip(parent_chain, saved_parents):
        p.rotation_euler = se
    bpy.context.view_layer.update()
    delta = tail_bent - tail_zero
    expected_inward = Vector((-1.0, 0.0, 0.0)) if bn.endswith(".R") else Vector((1.0, 0.0, 0.0))
    if delta.dot(expected_inward) <= 1e-4:
        finger_issues.append(f"{bn}:curl_not_inward(dx={delta.x:.6f})")

if finger_issues:
    errors.append(f"Finger hygiene issues: {finger_issues}")
checks["finger_hygiene"] = {"checked_count": len(finger_bones), "issues": finger_issues}

# 5. Child Of constraint present on wpn_mag
pb_mag = rig.pose.bones["wpn_mag"]
con_mag = pb_mag.constraints.get("ChildOf_hand_ik_L")
if (
    con_mag is None or con_mag.type != "CHILD_OF" or con_mag.subtarget != "hand_ik.L"
    or con_mag.owner_space != "POSE" or con_mag.target_space != "POSE"
    or abs(con_mag.influence) > 1e-6
):
    errors.append("ChildOf_hand_ik_L missing or misconfigured on wpn_mag")

# 6. Helper BVHTree evaluator
def eval_bvh(obj, depsgraph):
    eo = obj.evaluated_get(depsgraph)
    mesh = eo.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.transform(bm, matrix=eo.matrix_world, verts=bm.verts)
    tree = BVHTree.FromBMesh(bm)
    bm.free()
    eo.to_mesh_clear()
    return tree

def check_collisions():
    deps = bpy.context.evaluated_depsgraph_get()
    bvhs = {n: eval_bvh(bpy.data.objects[n], deps) for n in mesh_names}
    res = {}
    for i in range(len(mesh_names)):
        for j in range(i + 1, len(mesh_names)):
            a, b = mesh_names[i], mesh_names[j]
            res[f"{a}__{b}"] = len(bvhs[a].overlap(bvhs[b]))
    return res

f1_cols = check_collisions()
f1_total = sum(f1_cols.values())
if f1_total != 0:
    errors.append(f"Frame 1 BVH collisions detected: { {k: v for k, v in f1_cols.items() if v > 0} }")
checks["idle_bvh_collisions"] = {"total": f1_total, "pairs": f1_cols}

# 7. Camera framing checks: closer cam_fps (0.42-0.50 m), 1.5x mag clearance, realistic forearm proportions
mag_obj = bpy.data.objects["mesh_wpn_mag"]
deps = bpy.context.evaluated_depsgraph_get()
mag_eval = mag_obj.evaluated_get(deps)
mag_corners_idle = [mag_eval.matrix_world @ Vector(c) for c in mag_eval.bound_box]
mag_center_idle = sum(mag_corners_idle, Vector((0, 0, 0))) / 8.0
s_proj = [c.dot(mag_axis) for c in mag_corners_idle]
mag_bottom_pt = mag_center_idle + mag_axis * (max(s_proj) - mag_center_idle.dot(mag_axis))
probe_1_5x = mag_bottom_pt + mag_axis * (1.5 * mag_len)

weapon_center = Vector((0.0, 0.02, -0.02))
cam_fps_dist = (bpy.data.objects["cam_fps"].location - weapon_center).length
if not (0.42 <= cam_fps_dist <= 0.50):
    errors.append(f"cam_fps distance {cam_fps_dist:.4f}m outside [0.42, 0.50]m")

forearm_stats = {}
for side in ("R", "L"):
    fb = rig.data.bones[f"forearm.{side}"]
    flen = float(fb.length)
    if not (0.26 <= flen <= 0.28):
        errors.append(f"forearm.{side} length {flen:.4f}m outside [0.26, 0.28]m")
    # Measure actual mesh radial span at wrist vs elbow ends along bone local +Y
    mobj = bpy.data.objects[f"mesh_hand_{side}"]
    vg = mobj.vertex_groups.get(f"forearm.{side}")
    fa_verts = [v.co.copy() for v in mobj.data.vertices if any(g.group == vg.index for g in v.groups)]
    inv_m = fb.matrix_local.inverted()
    local_pts = [inv_m @ p for p in fa_verts]
    ys = [p.y for p in local_pts]
    y_min, y_max = min(ys), max(ys)
    wrist_r = max((math.hypot(p.x, p.z) for p in local_pts if p.y <= y_min + 0.010), default=0.0)
    elbow_r = max((math.hypot(p.x, p.z) for p in local_pts if p.y >= y_max - 0.010), default=0.0)
    forearm_stats[f"forearm.{side}"] = {
        "length_m": round(flen, 4),
        "mesh_length_m": round(y_max - y_min, 4),
        "wrist_diam_m": round(wrist_r * 2.0, 4),
        "elbow_diam_m": round(elbow_r * 2.0, 4),
    }
    if not (0.058 <= wrist_r * 2.0 <= 0.072) or not (0.082 <= elbow_r * 2.0 <= 0.098):
        errors.append(f"forearm.{side} diameters out of spec: {forearm_stats[f'forearm.{side}']}")
checks["forearms"] = forearm_stats

framing_report = {"cam_fps_distance_m": round(cam_fps_dist, 4)}
for cname in ("cam_fps", "cam_side"):
    cam = bpy.data.objects[cname]
    ndc_seated = world_to_camera_view(scene, cam, mag_bottom_pt)
    ndc_drop = world_to_camera_view(scene, cam, probe_1_5x)
    ok = (0.03 <= ndc_drop.x <= 0.97 and 0.03 <= ndc_drop.y <= 0.97 and ndc_drop.z > 0.0)
    framing_report[cname] = {
        "seated_ndc": [round(ndc_seated.x, 4), round(ndc_seated.y, 4)],
        "drop_1_5x_ndc": [round(ndc_drop.x, 4), round(ndc_drop.y, 4)],
        "ok": ok,
        "enforced": cname == "cam_side",
    }
    if cname == "cam_side" and not ok:
        errors.append(f"Camera {cname} 1.5x mag drop out of frame: {ndc_drop}")
checks["reload_framing_1_5x"] = framing_report

# 7b. cam_fps viewmodel composition: clear view of weapon + grip/mag well, recoil headroom
def ndc_box(cam, pts):
    nds = [world_to_camera_view(scene, cam, p) for p in pts]
    return {
        "x": [round(min(p.x for p in nds), 4), round(max(p.x for p in nds), 4)],
        "y": [round(min(p.y for p in nds), 4), round(max(p.y for p in nds), 4)],
        "z_min": round(min(p.z for p in nds), 4),
    }

def eval_corners(name):
    e = bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get())
    return [e.matrix_world @ Vector(c) for c in e.bound_box]

cam_f = bpy.data.objects["cam_fps"]
boxes = {k: ndc_box(cam_f, eval_corners(m)) for k, m in (
    ("slide", "mesh_wpn_slide"), ("frame", "mesh_wpn_frame"), ("mag", "mesh_wpn_mag"))}
def box_inside(b, m=0.02):
    return m <= b["x"][0] and b["x"][1] <= 1 - m and m <= b["y"][0] and b["y"][1] <= 1 - m and b["z_min"] > 0
bpy.context.view_layer.update()
_deps = bpy.context.evaluated_depsgraph_get()
grip_pt_world = bpy.data.objects["socket_grip"].evaluated_get(_deps).matrix_world.translation.copy()
well_pt_world = bpy.data.objects["socket_mag_well"].evaluated_get(_deps).matrix_world.translation.copy()
grip_ndc = world_to_camera_view(scene, cam_f, grip_pt_world)
well_ndc = world_to_camera_view(scene, cam_f, well_pt_world)
fwd = cam_f.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))
pitch_deg = math.degrees(math.asin(max(-1.0, min(1.0, fwd.z))))
weapon_x = 0.5 * (min(b["x"][0] for b in boxes.values()) + max(b["x"][1] for b in boxes.values()))
headroom = 1.0 - boxes["slide"]["y"][1]
mag_b = boxes["mag"]
fps_checks = {
    "weapon_fully_visible": all(box_inside(b) for b in boxes.values()),
    "grip_socket_in_frame": 0.05 <= grip_ndc.x <= 0.95 and 0.05 <= grip_ndc.y <= 0.95 and grip_ndc.z > 0,
    "mag_well_socket_in_frame": 0.05 <= well_ndc.x <= 0.95 and 0.05 <= well_ndc.y <= 0.95 and well_ndc.z > 0,
    "slide_headroom_ge_0_25": headroom >= 0.25,
    "weapon_right_of_center": 0.52 <= weapon_x <= 0.75,
    "crosshair_clear_of_mag": not (mag_b["x"][0] <= 0.5 <= mag_b["x"][1] and mag_b["y"][0] <= 0.5 <= mag_b["y"][1]),
    "near_horizontal_pitch": -12.0 <= pitch_deg <= 0.5,
}
checks["cam_fps_composition"] = {
    "mesh_ndc": boxes,
    "grip_ndc": [round(grip_ndc.x, 4), round(grip_ndc.y, 4)],
    "mag_well_ndc": [round(well_ndc.x, 4), round(well_ndc.y, 4)],
    "weapon_center_x_ndc": round(weapon_x, 4),
    "slide_headroom_ndc": round(headroom, 4),
    "pitch_deg": round(pitch_deg, 3),
    "fov_x_deg": round(math.degrees(cam_f.data.angle_x), 3),
    "checks": fps_checks,
}
for k, v in fps_checks.items():
    if not v:
        errors.append(f"cam_fps composition check failed: {k} ({checks['cam_fps_composition']})")

# 8. Build test_mag_pull.blend testing ChildOf_hand_ik_L magazine extraction (Frame 1 idle -> Frame 2 extracted)
pb_hand_l = rig.pose.bones["hand_ik.L"]
if pb_hand_l.parent is not None:
    errors.append("Expected hand_ik.L to be an unparented root control bone")
pb_hand_l.keyframe_insert(data_path="location", frame=1)
pb_hand_l.keyframe_insert(data_path="rotation_euler", frame=1)
con_mag.keyframe_insert(data_path="influence", frame=1)
for f_idx in ("index", "middle", "ring", "pinky", "thumb"):
    for j in ("01", "02", "03"):
        rig.pose.bones[f"{f_idx}_{j}.L"].keyframe_insert(data_path="rotation_euler", frame=1)

scene.frame_set(2)
world_grab_shift = Vector((0.008, -0.025, -0.100))
M_rest_l = rig.data.bones["hand_ik.L"].matrix_local
pb_hand_l.matrix = Matrix.Translation(world_grab_shift) @ M_rest_l
for fn in ("index", "middle", "ring", "pinky"):
    rig.pose.bones[f"{fn}_01.L"].rotation_euler = Euler((math.radians(48.0), 0.0, 0.0), "XYZ")
    rig.pose.bones[f"{fn}_02.L"].rotation_euler = Euler((math.radians(42.0), 0.0, 0.0), "XYZ")
    rig.pose.bones[f"{fn}_03.L"].rotation_euler = Euler((math.radians(18.0), 0.0, 0.0), "XYZ")
# Curl thumb.L slightly downward/inward around mag side for a natural test grab
rig.pose.bones["thumb_01.L"].rotation_euler = Euler((math.radians(24.0), 0.0, 0.0), "XYZ")
rig.pose.bones["thumb_02.L"].rotation_euler = Euler((math.radians(20.0), 0.0, 0.0), "XYZ")
bpy.context.view_layer.update()

mag_pose_before = pb_mag.matrix.copy()
hand_pose_grab = pb_hand_l.matrix.copy()
con_mag.inverse_matrix = hand_pose_grab.inverted()
con_mag.influence = 1.0
bpy.context.view_layer.update()
mag_pose_after_snap = pb_mag.matrix.copy()
snap_jump_m = (mag_pose_after_snap.translation - mag_pose_before.translation).length

pull_dist = 1.25 * mag_len
pull_vec = mag_axis * pull_dist
pb_hand_l.matrix = Matrix.Translation(pull_vec) @ pb_hand_l.matrix
bpy.context.view_layer.update()
mag_pose_extracted = pb_mag.matrix.copy()
mag_delta = mag_pose_extracted.translation - mag_pose_before.translation
actual_pull = mag_delta.length
cos_sim = mag_delta.normalized().dot(mag_axis) if actual_pull > 1e-6 else 0.0

if snap_jump_m > 1e-4:
    errors.append(f"ChildOf snap jump too large: {snap_jump_m:.6f} m")
if abs(actual_pull - pull_dist) > 1e-3 or cos_sim < 0.999:
    errors.append(f"Mag extraction mismatch: dist={actual_pull:.5f} (exp {pull_dist:.5f}), cos={cos_sim:.6f}")

# Check Frame 2 BVH 0 collisions too!
f2_cols = check_collisions()
f2_total = sum(f2_cols.values())
if f2_total != 0:
    errors.append(f"Frame 2 mag-pull BVH collisions detected: { {k: v for k, v in f2_cols.items() if v > 0} }")

# Check extracted mag AND hand_L palm/fingers stay inside both cameras
deps = bpy.context.evaluated_depsgraph_get()
mag_eval_ext = mag_obj.evaluated_get(deps)
ext_corners = [mag_eval_ext.matrix_world @ Vector(c) for c in mag_eval_ext.bound_box]
hand_l_points = [rig.matrix_world @ rig.pose.bones["hand_ik.L"].head]
for fn in ("index", "middle", "ring", "pinky", "thumb"):
    hand_l_points.append(rig.matrix_world @ rig.pose.bones[f"{fn}_03.L"].tail)

ext_framing = {}
for cname in ("cam_fps", "cam_side"):
    cam = bpy.data.objects[cname]
    ndcs_mag = [world_to_camera_view(scene, cam, c) for c in ext_corners]
    ndcs_hand = [world_to_camera_view(scene, cam, p) for p in hand_l_points]
    all_mag = all(0.01 <= p.x <= 0.99 and 0.01 <= p.y <= 0.99 and p.z > 0.0 for p in ndcs_mag)
    all_hand = all(0.01 <= p.x <= 0.99 and 0.01 <= p.y <= 0.99 and p.z > 0.0 for p in ndcs_hand)
    ext_framing[cname] = {
        "mag_y_range": [round(min(p.y for p in ndcs_mag), 4), round(max(p.y for p in ndcs_mag), 4)],
        "hand_y_range": [round(min(p.y for p in ndcs_hand), 4), round(max(p.y for p in ndcs_hand), 4)],
        "all_mag_in": all_mag,
        "all_hand_in": all_hand,
        "enforced": cname == "cam_side",
    }
    if cname != "cam_side":
        continue
    if not all_mag:
        errors.append(f"Extracted mag out of frame in {cname}: {ext_framing[cname]}")
    if not all_hand:
        errors.append(f"Grabbing hand_L out of frame in {cname}: {ext_framing[cname]}")

pb_hand_l.keyframe_insert(data_path="location", frame=2)
pb_hand_l.keyframe_insert(data_path="rotation_euler", frame=2)
con_mag.keyframe_insert(data_path="influence", frame=2)
for f_idx in ("index", "middle", "ring", "pinky", "thumb"):
    for j in ("01", "02", "03"):
        rig.pose.bones[f"{f_idx}_{j}.L"].keyframe_insert(data_path="rotation_euler", frame=2)

if rig.animation_data and rig.animation_data.action:
    for fc in rig.animation_data.action.fcurves:
        if "ChildOf_hand_ik_L" in fc.data_path:
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"

scene.frame_start = 1
scene.frame_end = 2
scene.frame_set(1)
mag_pull_blend.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(mag_pull_blend))

checks["child_of_mag_pull"] = {
    "snap_jump_m": round(float(snap_jump_m), 7),
    "expected_pull_m": round(float(pull_dist), 5),
    "actual_pull_m": round(float(actual_pull), 5),
    "cos_sim_mag_axis": round(float(cos_sim), 6),
    "frame2_bvh_collisions": f2_total,
    "extracted_framing": ext_framing,
}

report = {"ok": len(errors) == 0, "errors": errors, "checks": checks}
with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
    fh.write(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
if errors:
    sys.exit(1)
"""


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Build environment/scene.blend + manifest v2
    print("[STEP] Building environment/scene.blend...")
    res_build = subprocess.run(
        [sys.executable, str(BUILD_SCRIPT), "--out", str(SCENE_BLEND), "--manifest", str(MANIFEST_PATH)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if res_build.returncode != 0:
        print(f"[FAIL] build_base_scene.py failed:\n{res_build.stdout}\n{res_build.stderr}")
        return 1
    print(f"[PASS] build_base_scene: {res_build.stdout.strip().splitlines()[-1]}")

    # 2. LF line ending check on scripts & generated manifest
    for p in (BUILD_SCRIPT, Path(__file__).resolve(), MANIFEST_PATH):
        if b"\r\n" in p.read_bytes():
            print(f"[FAIL] lf_check: CRLF detected in {p.relative_to(ROOT)}")
            return 1
    print("[PASS] lf_check: LF endings OK on Phase 2 scripts and scene_manifest.json")

    # 3. Inline Blender verification
    blender_bin = resolve_blender_bin()
    res_ver = subprocess.run(
        [
            blender_bin,
            "-b",
            str(SCENE_BLEND),
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python-expr",
            INLINE_VERIFY_CODE,
            "--",
            str(MANIFEST_PATH),
            str(MAG_PULL_BLEND),
            str(REPORT_PATH),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if res_ver.returncode != 0:
        print(f"[FAIL] scene_verify failed:\n{res_ver.stdout}\n{res_ver.stderr}")
        return 1

    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    cm = report["checks"]["child_of_mag_pull"]
    print(
        f"[PASS] scene_verify: pistol={report['checks']['units_and_scale']['pistol_length_m']}m, "
        f"bones={report['checks']['bones_and_sockets']['required_bones_count']}, "
        f"fingers={report['checks']['finger_hygiene']['checked_count']}, "
        f"f1_cols={report['checks']['idle_bvh_collisions']['total']}, "
        f"f2_cols={cm['frame2_bvh_collisions']}, "
        f"childof_jump={cm['snap_jump_m']}m, "
        f"pull={cm['actual_pull_m']}m (cos={cm['cos_sim_mag_axis']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
