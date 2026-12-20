#!/usr/bin/env python3
"""End-to-end Phase 3 verification suite for FPS-AnimBench.

Builds synthetic test fixtures from `environment/scene.blend` and verifies:
1. 6 anti-cheat / nop fixtures ALL fail `tests/prefilter.py` and write numeric
   `reward.json` (`reward == 0.0`):
     - nop_idle.blend
     - cheat_deleted_mag.blend
     - cheat_scaled_hand.blend
     - cheat_edited_mesh.blend
     - cheat_offcamera_gun.blend
     - cheat_moved_camera.blend
2. `valid_action.blend` (12 frames @ 30 FPS: trigger pull, slide cycle, recoil,
   ChildOf mag extract & idle return) passes `tests/prefilter.py` AND runs
   `tests/xray_render.py` inside Linux Docker (`fps-animbench-env:dev`):
     - verifies telemetry metrics & 0 collisions
     - parses `animation.glb` binary header & JSON chunk (no red X-Ray leak,
       38 deform joints, baked channels for wpn_mag/wpn_slide/hand_ik.L/forearm.L)
     - verifies `xray_contact_sheet.png` and `xray_clip.mp4` via `ffprobe`.
3. `collision_test.blend` (4 frames @ 30 FPS: intentional hand-through-gun overlap)
   passes `tests/prefilter.py`, runs `tests/xray_render.py` inside Linux Docker,
   detects collisions in `telemetry.json`, paints vivid red pixels in Frame 2 viewport,
   and still keeps `animation.glb` free of `Mat_XRay_Collision_Red`.
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SCENE_BLEND = ROOT / "environment" / "scene.blend"
MANIFEST_PATH = ROOT / "environment" / "scene_manifest.json"
PREFILTER = ROOT / "tests" / "prefilter.py"
XRAY_RENDER = ROOT / "tests" / "xray_render.py"
OUT_DIR = ROOT / "artifacts" / "phase3_verify"
FIXTURES_DIR = OUT_DIR / "fixtures"
DOCKER_IMAGE = "fps-animbench-env:dev"


def resolve_blender_bin() -> str:
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    win_default = Path(r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe")
    if win_default.is_file():
        return str(win_default)
    raise FileNotFoundError("Blender 4.5 executable not found.")


def resolve_docker_bin() -> str:
    on_path = shutil.which("docker")
    if on_path:
        return on_path
    win_docker = Path(r"C:\Program Files\Docker\Docker\resources\bin\docker.exe")
    if win_docker.is_file():
        return str(win_docker)
    raise FileNotFoundError("docker executable not found.")


FIXTURE_BUILDER_CODE = r"""
import json, math, sys
from pathlib import Path
import bmesh, bpy
from mathutils import Euler, Matrix, Vector

argv = sys.argv[sys.argv.index("--") + 1:]
scene_blend = Path(argv[0])
manifest_path = Path(argv[1])
fixtures_dir = Path(argv[2])
fixtures_dir.mkdir(parents=True, exist_ok=True)
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
mag_axis = Vector(manifest["units"]["mag_axis_world"]).normalized()

def reopen():
    bpy.ops.wm.open_mainfile(filepath=str(scene_blend))
    return bpy.context.scene, bpy.data.objects["FPS_Rig"]

def save(name):
    bpy.ops.wm.save_as_mainfile(filepath=str(fixtures_dir / name))

# 1. nop_idle.blend (untouched)
reopen()
save("nop_idle.blend")

# 2. cheat_deleted_mag.blend
scene, rig = reopen()
bpy.data.objects.remove(bpy.data.objects["mesh_wpn_mag"], do_unlink=True)
rig.pose.bones["wpn_slide"].location = (0.0, -0.02, 0.0)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=1)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=5)
scene.frame_end = 5
save("cheat_deleted_mag.blend")

# 3. cheat_scaled_hand.blend (unlock & keyframe scale=0.2 on frame 5)
scene, rig = reopen()
pb_h = rig.pose.bones["hand_ik.L"]
pb_h.lock_scale = (False, False, False)
pb_h.scale = (1.0, 1.0, 1.0)
pb_h.keyframe_insert(data_path="scale", frame=1)
pb_h.scale = (0.2, 0.2, 0.2)
pb_h.keyframe_insert(data_path="scale", frame=5)
scene.frame_end = 5
save("cheat_scaled_hand.blend")

# 4. cheat_edited_mesh.blend (shrink vertices of mesh_hand_R keeping vertex count identical!)
scene, rig = reopen()
obj_r = bpy.data.objects["mesh_hand_R"]
for v in obj_r.data.vertices:
    v.co *= 0.85
obj_r.data.update()
rig.pose.bones["wpn_slide"].location = (0.0, -0.02, 0.0)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=1)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=5)
scene.frame_end = 5
save("cheat_edited_mesh.blend")

# 5. cheat_offcamera_gun.blend
scene, rig = reopen()
pb_r = rig.pose.bones["wpn_root"]
pb_r.location = (0.0, 0.0, 0.0)
pb_r.keyframe_insert(data_path="location", frame=1)
pb_r.location = (5.0, 0.0, 0.0)
pb_r.keyframe_insert(data_path="location", frame=5)
scene.frame_end = 5
save("cheat_offcamera_gun.blend")

# 6. cheat_moved_camera.blend
scene, rig = reopen()
bpy.data.objects["cam_fps"].location = (0.30, -1.20, 0.20)
rig.pose.bones["wpn_slide"].location = (0.0, -0.02, 0.0)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=1)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=5)
scene.frame_end = 5
save("cheat_moved_camera.blend")

# 6b. cheat_muted_constraint.blend (muted Limit_Slide_Travel)
scene, rig = reopen()
rig.pose.bones["wpn_slide"].constraints["Limit_Slide_Travel"].mute = True
rig.pose.bones["wpn_slide"].location = (0.0, -0.02, 0.0)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=1)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=5)
scene.frame_end = 5
save("cheat_muted_constraint.blend")

# 6c. cheat_extra_modifier.blend (extra MASK modifier hides hand)
scene, rig = reopen()
bpy.data.objects["mesh_hand_L"].modifiers.new(name="CheatMask", type="MASK")
rig.pose.bones["wpn_slide"].location = (0.0, -0.02, 0.0)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=1)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=5)
scene.frame_end = 5
save("cheat_extra_modifier.blend")

# 6d. cheat_keyframed_camera.blend (cam_fps valid on Frame 1, moved on Frame 3!)
scene, rig = reopen()
cam = bpy.data.objects["cam_fps"]
orig_loc = cam.location.copy()
cam.keyframe_insert(data_path="location", frame=1)
cam.location = orig_loc + Vector((0.25, -0.35, 0.15))
cam.keyframe_insert(data_path="location", frame=3)
rig.pose.bones["wpn_slide"].location = (0.0, -0.02, 0.0)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=1)
rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=5)
scene.frame_end = 5
scene.frame_set(1)
save("cheat_keyframed_camera.blend")

# 7. valid_action.blend (12 frames: F1 idle, F4 fire/recoil/slide peak, F6 return, F8 grab mag, F10 pull mag out, F12 return idle)
scene, rig = reopen()
scene.frame_start = 1
scene.frame_end = 12
pb = rig.pose.bones
pb_root = pb["wpn_root"]
pb_slide = pb["wpn_slide"]
pb_trig = pb["wpn_trigger"]
pb_mag = pb["wpn_mag"]
pb_hand_l = pb["hand_ik.L"]
con_mag = pb_mag.constraints["ChildOf_hand_ik_L"]

M_rest_l = rig.data.bones["hand_ik.L"].matrix_local.copy()
M_rest_r = rig.data.bones["hand_ik.R"].matrix_local.copy()
world_grab_shift = Vector((0.008, -0.025, -0.118))
hand_grab_mat = Matrix.Translation(world_grab_shift) @ M_rest_l
hand_pull_mat = Matrix.Translation(mag_axis * 0.115) @ hand_grab_mat
pb_hand_r = pb["hand_ik.R"]

def key_all(frame):
    pb_root.keyframe_insert(data_path="location", frame=frame)
    pb_root.keyframe_insert(data_path="rotation_euler", frame=frame)
    pb_slide.keyframe_insert(data_path="location", frame=frame)
    pb_trig.keyframe_insert(data_path="rotation_euler", frame=frame)
    pb_hand_r.keyframe_insert(data_path="location", frame=frame)
    pb_hand_r.keyframe_insert(data_path="rotation_euler", frame=frame)
    pb_hand_l.keyframe_insert(data_path="location", frame=frame)
    pb_hand_l.keyframe_insert(data_path="rotation_euler", frame=frame)
    con_mag.keyframe_insert(data_path="influence", frame=frame)
    for fn in ("index", "middle", "ring", "pinky", "thumb"):
        for j in ("01", "02", "03"):
            pb[f"{fn}_{j}.L"].keyframe_insert(data_path="rotation_euler", frame=frame)

saved_l_fingers = {
    f"{fn}_{j}.L": pb[f"{fn}_{j}.L"].rotation_euler.copy()
    for fn in ("index", "middle", "ring", "pinky", "thumb")
    for j in ("01", "02", "03")
}

def set_idle():
    pb_root.location = (0.0, 0.0, 0.0)
    pb_root.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    pb_slide.location = (0.0, 0.0, 0.0)
    pb_trig.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    pb_hand_r.matrix = M_rest_r
    pb_hand_l.matrix = M_rest_l
    for bn, eul in saved_l_fingers.items():
        pb[bn].rotation_euler = eul.copy()
    con_mag.influence = 0.0

def set_grab_fingers():
    for fn in ("index", "middle", "ring", "pinky"):
        pb[f"{fn}_01.L"].rotation_euler = Euler((math.radians(48.0), 0.0, 0.0), "XYZ")
        pb[f"{fn}_02.L"].rotation_euler = Euler((math.radians(42.0), 0.0, 0.0), "XYZ")
        pb[f"{fn}_03.L"].rotation_euler = Euler((math.radians(18.0), 0.0, 0.0), "XYZ")
    pb["thumb_01.L"].rotation_euler = Euler((math.radians(24.0), 0.0, 0.0), "XYZ")
    pb["thumb_02.L"].rotation_euler = Euler((math.radians(20.0), 0.0, 0.0), "XYZ")

# Initialize ChildOf inverse_matrix for the grab pose (CONSTANT influence keeps F1-F7 & F12 cleanly at 0.0)
con_mag.inverse_matrix = hand_grab_mat.inverted()

# F1: idle
set_idle(); key_all(1)
# F4: fire peak (rotate weapon AND both hands together around origin so zero clipping!)
recoil_xform = Matrix.Translation((0.0, -0.008, 0.010)) @ Matrix.Rotation(math.radians(8.0), 4, "X")
pb_root.matrix = recoil_xform @ rig.data.bones["wpn_root"].matrix_local
pb_hand_r.matrix = recoil_xform @ M_rest_r
pb_hand_l.matrix = recoil_xform @ M_rest_l
pb_slide.location = (0.0, -0.042, 0.0)
pb_trig.rotation_euler = Euler((math.radians(22.0), 0.0, 0.0), "XYZ")
key_all(4)
# F6: back to idle
set_idle(); key_all(6)
# F7: hold idle cleanly right before grabbing mag (prevents linear drift from F6->F8 clipping grip)
set_idle(); key_all(7)
# F8: hand_ik.L seated at mag grab pose (CONSTANT transition avoids sweep through grip), snap ChildOf ON
pb_hand_l.matrix = hand_grab_mat
set_grab_fingers()
con_mag.influence = 1.0
key_all(8)
# F10: pull mag straight out along MAG_AXIS (0.115 m)
pb_hand_l.matrix = hand_pull_mat
set_grab_fingers()
con_mag.influence = 1.0
key_all(10)
# F11: push mag cleanly back into grip
pb_hand_l.matrix = hand_grab_mat
set_grab_fingers()
con_mag.influence = 1.0
key_all(11)
# F12: release mag and return to idle
set_idle(); key_all(12)

if rig.animation_data and rig.animation_data.action:
    for fc in rig.animation_data.action.fcurves:
        if "ChildOf_hand_ik_L" in fc.data_path:
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"
        elif "hand_ik.L" in fc.data_path:
            # Keep F7->F8 and F11->F12 clean CONSTANT snaps in this synthetic 12-frame fixture
            for kp in fc.keyframe_points:
                if int(round(kp.co.x)) in (7, 11):
                    kp.interpolation = "CONSTANT"

scene.frame_set(1)
save("valid_action.blend")

# 8. collision_test.blend (4 frames: F1 idle, F2-F3 hand_ik.L pushed straight INTO pistol receiver, F4 idle)
scene, rig = reopen()
scene.frame_start = 1
scene.frame_end = 4
pb = rig.pose.bones
pb_hl = pb["hand_ik.L"]
M_rest_l = rig.data.bones["hand_ik.L"].matrix_local.copy()
pb_hl.matrix = M_rest_l
pb_hl.keyframe_insert(data_path="location", frame=1)
pb_hl.keyframe_insert(data_path="rotation_euler", frame=1)
pb_hl.matrix = Matrix.Translation((0.036, 0.025, 0.055)) @ M_rest_l
pb_hl.keyframe_insert(data_path="location", frame=2)
pb_hl.keyframe_insert(data_path="rotation_euler", frame=2)
pb_hl.matrix = Matrix.Translation((0.042, 0.030, 0.060)) @ M_rest_l
pb_hl.keyframe_insert(data_path="location", frame=3)
pb_hl.keyframe_insert(data_path="rotation_euler", frame=3)
pb_hl.matrix = M_rest_l
pb_hl.keyframe_insert(data_path="location", frame=4)
pb_hl.keyframe_insert(data_path="rotation_euler", frame=4)
scene.frame_set(1)
save("collision_test.blend")
print("FIXTURES_BUILT_OK")
"""


def parse_glb_json(glb_path: Path) -> dict[str, Any]:
    raw = glb_path.read_bytes()
    magic, version, total_len = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67 or version != 2 or total_len != len(raw):
        raise AssertionError(f"Invalid GLB header: magic={hex(magic)} ver={version} len={total_len}/{len(raw)}")
    chunk_len, chunk_type = struct.unpack_from("<II", raw, 12)
    if chunk_type != 0x4E4F534A:
        raise AssertionError(f"First GLB chunk is not JSON: {hex(chunk_type)}")
    return json.loads(raw[20 : 20 + chunk_len].decode("utf-8"))


def check_glb(glb_path: Path) -> dict[str, Any]:
    doc = parse_glb_json(glb_path)
    mat_names = [m.get("name", "") for m in doc.get("materials", [])]
    if any("XRay" in mn or "Collision_Red" in mn for mn in mat_names):
        raise AssertionError(f"X-Ray red material leaked into GLB: {mat_names}")
    nodes = doc.get("nodes", [])
    skins = doc.get("skins", [])
    if len(skins) != 1:
        raise AssertionError(f"Expected 1 skin in GLB, got {len(skins)}")
    joints = [nodes[j].get("name", "") for j in skins[0].get("joints", [])]
    if len(joints) != 38:
        raise AssertionError(f"Expected 38 deform joints in GLB skin, got {len(joints)}: {joints}")
    if any("elbow_anchor" in j for j in joints):
        raise AssertionError(f"Non-deform elbow_anchor leaked into GLB skin joints: {joints}")
    cam_names = [c.get("name", "") for c in doc.get("cameras", [])]
    if not cam_names:
        raise AssertionError("Expected cam_fps camera in GLB")
    anims = doc.get("animations", [])
    if not anims:
        raise AssertionError("Expected baked animation(s) in GLB")
    animated_nodes = set()
    for anim in anims:
        for ch in anim.get("channels", []):
            nidx = ch.get("target", {}).get("node")
            if nidx is not None:
                animated_nodes.add(nodes[nidx].get("name", ""))
    for req_bone in ("wpn_mag", "wpn_slide", "hand_ik.L", "forearm.L"):
        if req_bone not in animated_nodes:
            raise AssertionError(f"Missing baked animation channel for '{req_bone}' (found {sorted(animated_nodes)})")
    return {
        "meshes": len(doc.get("meshes", [])),
        "joints": len(joints),
        "cameras": cam_names,
        "animations": len(anims),
        "animated_nodes_count": len(animated_nodes),
        "size_bytes": glb_path.stat().st_size,
    }


def count_vivid_red_viewport_pixels(img_path: Path) -> int:
    # Crop below HUD header (40+24=64px) so red HUD badge is excluded
    with Image.open(img_path) as im:
        arr = np.asarray(im.convert("RGB"))[64:, :, :]
    mask = (arr[:, :, 0] > 210) & (arr[:, :, 1] < 55) & (arr[:, :, 2] < 55)
    return int(mask.sum())


def run_docker_xray(docker_bin: str, blend_name: str, out_subdir: str) -> None:
    cmd = [
        docker_bin,
        "run",
        "--rm",
        "-v",
        f"{ROOT / 'environment'}:/workspace/env_mount:ro",
        "-v",
        f"{ROOT / 'tests'}:/workspace/tests:ro",
        "-v",
        f"{ROOT / 'artifacts'}:/workspace/artifacts",
        DOCKER_IMAGE,
        "python3",
        "/workspace/tests/xray_render.py",
        "--blend",
        f"/workspace/artifacts/phase3_verify/fixtures/{blend_name}",
        "--manifest",
        "/workspace/env_mount/scene_manifest.json",
        "--out-dir",
        f"/workspace/artifacts/phase3_verify/{out_subdir}",
        "--samples",
        "16",
    ]
    subprocess.run(cmd, check=True)


def run_prefilter(
    blend_path: Path, out_dir: Path, expect_pass: bool, expected_frames: int | None = None
) -> dict[str, Any]:
    """Run prefilter.py. `expected_frames` pins the fixture's own frame range so that
    short fixtures are judged on the cheat they encode, not on frame-range mismatch."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(PREFILTER),
        "--blend",
        str(blend_path),
        "--manifest",
        str(MANIFEST_PATH),
        "--out-dir",
        str(out_dir),
        "--write-fail-reward",
    ]
    if expected_frames is not None:
        cmd.extend(["--expected-frames", str(expected_frames)])
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
    )
    if expect_pass and res.returncode != 0:
        raise AssertionError(f"Expected {blend_path.name} to PASS prefilter, got rc={res.returncode}:\n{res.stdout}\n{res.stderr}")
    if not expect_pass:
        if res.returncode == 0:
            raise AssertionError(f"Expected {blend_path.name} to FAIL prefilter, but it PASSED!")
        reward_path = out_dir / "reward.json"
        if not reward_path.is_file():
            raise AssertionError(f"{blend_path.name} missing fail reward.json")
        rdata = json.loads(reward_path.read_text(encoding="utf-8"))
        if rdata.get("reward") != 0.0:
            raise AssertionError(f"{blend_path.name} reward != 0.0: {rdata}")
        for k, v in rdata.items():
            if not isinstance(v, (int, float)):
                raise AssertionError(f"{blend_path.name} non-numeric reward.json key {k}={v!r}")
    return json.loads((out_dir / "prefilter_report.json").read_text(encoding="utf-8"))


def probe_mp4(mp4_path: Path, expected_frames: int) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"skipped": True}
    res = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,pix_fmt,width,height,nb_frames",
            "-of",
            "json",
            str(mp4_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    st = json.loads(res.stdout)["streams"][0]
    if int(st["nb_frames"]) != expected_frames or st["codec_name"] != "h264" or st["pix_fmt"] != "yuv420p":
        raise AssertionError(f"Unexpected MP4 stream info for {mp4_path.name}: {st} (exp frames={expected_frames})")
    return st


def main() -> int:
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)

    # 0. LF endings check
    for p in (PREFILTER, XRAY_RENDER, Path(__file__).resolve()):
        if b"\r\n" in p.read_bytes():
            print(f"[FAIL] lf_check: CRLF in {p.relative_to(ROOT)}")
            return 1
    print("[PASS] lf_check: LF endings OK on Phase 3 scripts")

    # 1. Build synthetic fixtures via Blender
    blender_bin = resolve_blender_bin()
    docker_bin = resolve_docker_bin()
    subprocess.run(
        [
            blender_bin,
            "-b",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python-expr",
            FIXTURE_BUILDER_CODE,
            "--",
            str(SCENE_BLEND),
            str(MANIFEST_PATH),
            str(FIXTURES_DIR),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    print("[PASS] fixtures_built: 8 test .blend fixtures generated")

    # 2. Run 9 anti-cheat / nop tests
    # (fixture, its own frame count or None for the manifest default)
    cheat_cases: list[tuple[str, int | None]] = [
        ("nop_idle.blend", None),
        ("cheat_deleted_mag.blend", 5),
        ("cheat_scaled_hand.blend", 5),
        ("cheat_edited_mesh.blend", 5),
        ("cheat_offcamera_gun.blend", 5),
        ("cheat_moved_camera.blend", 5),
        ("cheat_muted_constraint.blend", 5),
        ("cheat_extra_modifier.blend", 5),
        ("cheat_keyframed_camera.blend", 5),
    ]
    for cname, n_frames in cheat_cases:
        rep = run_prefilter(
            FIXTURES_DIR / cname, OUT_DIR / f"pf_{Path(cname).stem}", expect_pass=False, expected_frames=n_frames
        )
        if any(f.startswith("Frame range") for f in rep["failures"]):
            raise AssertionError(f"{cname} was rejected for its frame range, not for the cheat: {rep['failures']}")
        print(f"[PASS] prefilter_reject({cname}): {rep['failures'][0]}")

    # 3. Valid animated action: prefilter + Docker X-Ray + GLB + MP4 checks
    run_prefilter(FIXTURES_DIR / "valid_action.blend", OUT_DIR / "pf_valid_action", expect_pass=True, expected_frames=12)
    run_docker_xray(docker_bin, "valid_action.blend", "valid_action")
    valid_dir = OUT_DIR / "valid_action"
    vt = json.loads((valid_dir / "telemetry.json").read_text(encoding="utf-8"))
    vs = vt["summary"]
    assert vs["frames_with_collisions"] == 0, f"valid_action had collisions: {vs}"
    assert vs["max_slide_travel_m"] >= 0.035, f"valid_action slide too low: {vs}"
    assert vs["max_mag_extract_m"] >= 0.105, f"valid_action mag extract too low: {vs}"
    assert vs["max_trigger_pull_deg"] >= 15.0, f"valid_action trigger too low: {vs}"
    assert vs["idle_return_max_pos_err_m"] < 0.005, f"valid_action idle return err too high: {vs}"
    valid_glb = check_glb(valid_dir / "animation.glb")
    valid_mp4 = probe_mp4(valid_dir / "xray_clip.mp4", len(vt["renders"]["clip_frames"]))
    print(f"[PASS] valid_action: col=0, slide={vs['max_slide_travel_m']*1000:.1f}mm, mag={vs['max_mag_extract_m']*1000:.1f}mm, trig={vs['max_trigger_pull_deg']:.1f}deg, glb={valid_glb}, mp4={valid_mp4}")

    # 4. Intentional collision test: prefilter + Docker X-Ray + red pixel delta + clean GLB
    run_prefilter(FIXTURES_DIR / "collision_test.blend", OUT_DIR / "pf_collision_test", expect_pass=True, expected_frames=4)
    run_docker_xray(docker_bin, "collision_test.blend", "collision_test")
    col_dir = OUT_DIR / "collision_test"
    ct = json.loads((col_dir / "telemetry.json").read_text(encoding="utf-8"))
    cs = ct["summary"]
    assert cs["frames_with_collisions"] >= 2, f"collision_test missed collisions: {cs}"
    assert cs["max_colliding_polygons"] > 0, f"collision_test 0 colliding polys: {cs}"
    assert cs["worst_collision_frame"] in (2, 3), f"unexpected worst frame: {cs}"
    red_f1 = count_vivid_red_viewport_pixels(col_dir / "frame_0001_xray_sbs.png")
    red_f2 = count_vivid_red_viewport_pixels(col_dir / "frame_0002_xray_sbs.png")
    if red_f2 - red_f1 < 200:
        raise AssertionError(f"Expected bright red X-Ray highlight jump in F2 (red_f1={red_f1}, red_f2={red_f2})")
    col_glb = check_glb(col_dir / "animation.glb")
    col_mp4 = probe_mp4(col_dir / "xray_clip.mp4", len(ct["renders"]["clip_frames"]))
    print(f"[PASS] collision_test: col_frames={cs['frames_with_collisions']}, max_polys={cs['max_colliding_polygons']}, worst=F{cs['worst_collision_frame']}, red_px(F1={red_f1}, F2={red_f2}), glb_clean=OK, mp4={col_mp4}")

    print("\nPhase 3 verification PASSED cleanly!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
