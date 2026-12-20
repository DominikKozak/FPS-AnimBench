#!/usr/bin/env python3
"""Deterministic anti-cheat pre-filter for FPS-AnimBench (Harbor Phase 3).

Validates a candidate `.blend` submission against `environment/scene_manifest.json` (v2):
1. Required objects, armature, cameras, and sockets (including `parent_bone`).
2. Mesh integrity: exact vertex/poly counts, `vertices_sha256`, `vg_weights_sha256`,
   no shape keys, exact single intact `ARMATURE` modifier (no extra topology/mask
   modifiers), material slot names & opaque shaders, visibility/collection flags,
   identity world transform, and unit scale.
3. Armature, rest-pose, locks & constraint integrity: exact bone set, hierarchy,
   `use_deform`, `head_rest`, `tail_rest`, `matrix_local`, `rotation_mode`,
   `lock_location/rotation/scale`, and exact unmuted constraints (`LIMIT_ROTATION`,
   `LIMIT_LOCATION`, `CHILD_OF`, `DAMPED_TRACK`) matching manifest.
4. Camera integrity: `cam_fps` and `cam_side` type `PERSP`, unparented, no constraints,
   no deltas, and exact world matrix/optics matching manifest.
5. Scene timing & resolution: `fps`, `fps_base==1.0`, `frame_step==1`, resolution,
   pixel aspect, frame range, and optional `--expected-frames`.
6. Per-frame dynamic anti-cheat across `[frame_start .. frame_end]`:
   - Armature & canonical mesh world transforms, visibility, and camera pose remain intact.
   - Every pose bone scale == (1,1,1) AND `det(3x3) == +1.0` (catches shear/reflection).
   - Weapon stays reasonably inside `cam_fps` view (catches hiding gun off-camera).
   - Non-zero motion across DEFORM bones only (moving hidden `elbow_anchor` won't bypass).

On failure with `--write-fail-reward`, writes Harbor-contract finite-numeric
`<out-dir>/reward.json` = `{"reward": 0.0, "prefilter_passed": 0.0}` and
`<out-dir>/reward_details.json` without invoking VLM.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import bpy  # type: ignore
    from bpy_extras.object_utils import world_to_camera_view  # type: ignore
    from mathutils import Euler, Matrix, Vector  # type: ignore

    INSIDE_BLENDER = True
except ImportError:
    bpy = None  # type: ignore
    world_to_camera_view = None  # type: ignore
    Euler = Matrix = Vector = None  # type: ignore
    INSIDE_BLENDER = False


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = ROOT / "environment" / "scene_manifest.json"
TOL_TRANSFORM = 1e-4
TOL_CAMERA = 1e-3
TOL_LIMIT = 1e-4


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    if argv is None:
        argv = sys.argv[1:]
    if INSIDE_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    parser = argparse.ArgumentParser(description="FPS-AnimBench anti-cheat pre-filter.")
    parser.add_argument("--blend", type=str, default=None, help="Candidate .blend file path.")
    parser.add_argument(
        "--manifest",
        type=str,
        default=str(DEFAULT_MANIFEST),
        help="Path to canonical scene_manifest.json.",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        default="artifacts/prefilter",
        help="Directory for prefilter_report.json (and optional reward.json).",
    )
    parser.add_argument(
        "--expected-frames",
        type=int,
        default=None,
        help="Convenience override: require frame_start==1 and frame_end==expected_frames.",
    )
    parser.add_argument(
        "--expected-frame-start",
        type=int,
        default=None,
        help="Expected scene.frame_start (defaults to manifest['animation']['frame_start']).",
    )
    parser.add_argument(
        "--expected-frame-end",
        type=int,
        default=None,
        help="Expected scene.frame_end (defaults to manifest['animation']['frame_end']).",
    )
    parser.add_argument("--min-motion-m", type=float, default=0.002)
    parser.add_argument("--min-motion-deg", type=float, default=1.5)
    parser.add_argument("--no-require-motion", action="store_true")
    parser.add_argument("--write-fail-reward", action="store_true")
    parser.add_argument("--blender", type=str, default=None)
    return parser.parse_args(argv)


def resolve_blender_bin(explicit: str | None = None) -> str:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin:
        candidates.append(env_bin)
    on_path = shutil.which("blender")
    if on_path:
        candidates.append(on_path)
    if sys.platform == "win32":
        candidates.append(r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe")
        candidates.extend(
            sorted(
                glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"),
                reverse=True,
            )
        )
    else:
        candidates.extend(["/usr/local/bin/blender", "/opt/blender/blender", "/usr/bin/blender"])
    for c in candidates:
        if c and Path(c).is_file():
            return str(Path(c))
    raise FileNotFoundError("Blender 4.5 executable not found.")


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, indent=2, allow_nan=False) + "\n")


def _max_mat_diff(a: Matrix, b: Matrix) -> float:
    return max(abs(float(a[r][c]) - float(b[r][c])) for r in range(4) for c in range(4))


def _mesh_hashes(obj: Any) -> tuple[str, str]:
    mesh = obj.data
    vert_bytes = "\n".join(
        f"{v.co.x:.6f},{v.co.y:.6f},{v.co.z:.6f}" for v in mesh.vertices
    ).encode("utf-8")
    vgn = {vg.index: vg.name for vg in obj.vertex_groups}
    vg_lines = []
    for v in mesh.vertices:
        pairs = sorted((vgn[g.group], round(float(g.weight), 5)) for g in v.groups)
        vg_lines.append(f"{v.index}:{pairs}")
    vg_bytes = "\n".join(vg_lines).encode("utf-8")
    return hashlib.sha256(vert_bytes).hexdigest(), hashlib.sha256(vg_bytes).hexdigest()


def _fail_and_write(
    out_dir: Path,
    failures: list[str],
    metrics: dict[str, Any],
    write_fail_reward: bool,
) -> int:
    report = {"passed": False, "failures": failures, "metrics": metrics}
    _write_json(out_dir / "prefilter_report.json", report)
    if write_fail_reward:
        _write_json(out_dir / "reward.json", {"reward": 0.0, "prefilter_passed": 0.0})
        _write_json(
            out_dir / "reward_details.json",
            {
                "reward": 0.0,
                "stage": "prefilter",
                "passed": False,
                "failures": failures,
                "metrics": metrics,
            },
        )
    print(f"[prefilter] FAIL ({len(failures)} issue(s)): {failures[0]}")
    for item in failures:
        print(f"  - {item}")
    return 1


def _is_obj_in_excluded_or_hidden_collection(obj: Any, view_layer: Any) -> bool:
    for col in obj.users_collection:
        if col.hide_render:
            return True

    def has_visible_branch(lc: Any, ancestor_hidden: bool) -> bool:
        hidden_here = ancestor_hidden or lc.exclude or lc.hide_viewport
        if not hidden_here and obj.name in lc.collection.objects:
            return True
        return any(has_visible_branch(child, hidden_here) for child in lc.children)

    return not has_visible_branch(view_layer.layer_collection, False)


def _check_material_opacity(obj: Any, expected_names: list[str]) -> list[str]:
    issues: list[str] = []
    actual_names = [m.name if m else None for m in obj.data.materials]
    if actual_names != expected_names:
        issues.append(f"Mesh '{obj.name}' material slots altered: {actual_names} != {expected_names}")
        return issues
    for mat in obj.data.materials:
        if mat is None or not mat.use_nodes:
            issues.append(f"Mesh '{obj.name}' material '{mat.name if mat else None}' disabled nodes")
            continue
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            issues.append(f"Material '{mat.name}' missing Principled BSDF (possible transparent cheat)")
            continue
        alpha = bsdf.inputs.get("Alpha")
        if alpha is not None and (alpha.is_linked or float(alpha.default_value) < 0.99):
            issues.append(f"Material '{mat.name}' Alpha altered/linked")
    return issues


def _check_constraints_and_locks(rig: Any, exp_bones: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    for bname, binfo in exp_bones.items():
        pb = rig.pose.bones[bname]
        if pb.rotation_mode != binfo.get("rotation_mode", "XYZ"):
            issues.append(f"Bone '{bname}' rotation_mode {pb.rotation_mode} != {binfo.get('rotation_mode')}")
        if [bool(v) for v in pb.lock_location] != binfo.get("lock_location", [False, False, False]):
            issues.append(f"Bone '{bname}' lock_location altered")
        if [bool(v) for v in pb.lock_rotation] != binfo.get("lock_rotation", [False, False, False]):
            issues.append(f"Bone '{bname}' lock_rotation altered")
        if [bool(v) for v in pb.lock_scale] != binfo.get("lock_scale", [False, False, False]):
            issues.append(f"Bone '{bname}' lock_scale altered")

        exp_cons = {c["name"]: c for c in binfo.get("constraints", [])}
        act_cons = {c.name: c for c in pb.constraints}
        if set(act_cons.keys()) != set(exp_cons.keys()):
            issues.append(f"Bone '{bname}' constraint set altered: {sorted(act_cons.keys())} != {sorted(exp_cons.keys())}")
            continue
        for cname, ec in exp_cons.items():
            ac = act_cons[cname]
            if ac.type != ec["type"] or ac.mute:
                issues.append(f"Bone '{bname}' constraint '{cname}' type/mute tampered (type={ac.type}, mute={ac.mute})")
                continue
            if ac.owner_space != ec["owner_space"]:
                issues.append(f"Bone '{bname}' constraint '{cname}' owner_space altered")
            if ec["type"] != "CHILD_OF" and float(ac.influence) < 0.999:
                issues.append(f"Bone '{bname}' constraint '{cname}' influence reduced ({ac.influence:.3f})")
            if ec["type"] == "LIMIT_ROTATION":
                if not ac.use_transform_limit:
                    issues.append(f"Bone '{bname}' constraint '{cname}' use_transform_limit disabled")
                lims = ec["limits_rad"]
                for axis, pair in (("x", (ac.min_x, ac.max_x)), ("y", (ac.min_y, ac.max_y)), ("z", (ac.min_z, ac.max_z))):
                    if abs(float(pair[0]) - float(lims[axis][0])) > TOL_LIMIT or abs(float(pair[1]) - float(lims[axis][1])) > TOL_LIMIT:
                        issues.append(f"Bone '{bname}' constraint '{cname}' {axis}-limits altered")
            elif ec["type"] == "LIMIT_LOCATION":
                if not ac.use_transform_limit:
                    issues.append(f"Bone '{bname}' constraint '{cname}' use_transform_limit disabled")
                lims = ec["limits_m"]
                for axis, pair in (("x", (ac.min_x, ac.max_x)), ("y", (ac.min_y, ac.max_y)), ("z", (ac.min_z, ac.max_z))):
                    if abs(float(pair[0]) - float(lims[axis][0])) > TOL_LIMIT or abs(float(pair[1]) - float(lims[axis][1])) > TOL_LIMIT:
                        issues.append(f"Bone '{bname}' constraint '{cname}' {axis}-limits altered")
            elif ec["type"] == "CHILD_OF":
                if (ac.target.name if ac.target else None) != ec["target"] or ac.subtarget != ec["subtarget"]:
                    issues.append(f"Bone '{bname}' constraint '{cname}' target/subtarget altered")
                if ac.target_space != ec["target_space"]:
                    issues.append(f"Bone '{bname}' constraint '{cname}' target_space altered")
                if [bool(ac.use_scale_x), bool(ac.use_scale_y), bool(ac.use_scale_z)] != ec["use_scale"]:
                    issues.append(f"Bone '{bname}' constraint '{cname}' use_scale altered")
            elif ec["type"] == "DAMPED_TRACK":
                if (ac.target.name if ac.target else None) != ec["target"] or ac.subtarget != ec["subtarget"] or ac.track_axis != ec["track_axis"]:
                    issues.append(f"Bone '{bname}' constraint '{cname}' target/axis altered")
    return issues


def _expected_cam_matrix(cinfo: dict[str, Any]) -> Matrix:
    rot = Euler(cinfo["rotation_euler_rad"], "XYZ").to_matrix().to_4x4()
    return Matrix.Translation(Vector(cinfo["location"])) @ rot


def _check_camera_static_and_optics(cobj: Any, cinfo: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if cobj.type != "CAMERA" or cobj.data.type != "PERSP":
        issues.append(f"Camera '{cobj.name}' is not PERSP")
    if cobj.parent is not None or len(cobj.constraints) > 0:
        issues.append(f"Camera '{cobj.name}' has unauthorized parent or constraints")
    if cobj.delta_location.length > TOL_TRANSFORM or any(abs(v) > TOL_TRANSFORM for v in cobj.delta_rotation_euler):
        issues.append(f"Camera '{cobj.name}' has non-zero delta transforms")
    if abs(float(cobj.data.lens) - float(cinfo["lens_mm"])) > 0.05:
        issues.append(f"Camera '{cobj.name}' lens_mm altered: {cobj.data.lens:.3f} != {cinfo['lens_mm']}")
    if abs(float(cobj.data.sensor_width) - float(cinfo["sensor_width"])) > 0.05:
        issues.append(f"Camera '{cobj.name}' sensor_width altered")
    if cobj.data.sensor_fit != cinfo.get("sensor_fit", "HORIZONTAL"):
        issues.append(f"Camera '{cobj.name}' sensor_fit altered")
    if abs(float(cobj.data.shift_x)) > TOL_TRANSFORM or abs(float(cobj.data.shift_y)) > TOL_TRANSFORM:
        issues.append(f"Camera '{cobj.name}' lens shift altered")
    if abs(float(cobj.data.clip_start) - float(cinfo.get("clip_start", 0.01))) > 1e-3:
        issues.append(f"Camera '{cobj.name}' clip_start altered")
    if abs(float(cobj.data.clip_end) - float(cinfo.get("clip_end", 50.0))) > 0.1:
        issues.append(f"Camera '{cobj.name}' clip_end altered")
    return issues


def run_prefilter_in_blender(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).resolve()
    manifest_path = Path(args.manifest).resolve()
    failures: list[str] = []
    metrics: dict[str, Any] = {}

    if not manifest_path.is_file():
        return _fail_and_write(out_dir, [f"Manifest not found: {manifest_path}"], metrics, args.write_fail_reward)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if args.blend:
        blend_path = Path(args.blend).resolve()
        if not blend_path.is_file():
            return _fail_and_write(out_dir, [f"Candidate .blend not found: {blend_path}"], metrics, args.write_fail_reward)
        try:
            bpy.ops.wm.open_mainfile(filepath=str(blend_path))
        except Exception as exc:
            return _fail_and_write(out_dir, [f"Failed to open .blend: {exc}"], metrics, args.write_fail_reward)
    elif not bpy.data.filepath:
        return _fail_and_write(out_dir, ["No .blend file opened or supplied via --blend"], metrics, args.write_fail_reward)

    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    rig_name = manifest.get("armature", "FPS_Rig")
    rig = bpy.data.objects.get(rig_name)
    if rig is None or rig.type != "ARMATURE":
        return _fail_and_write(out_dir, [f"Missing required armature '{rig_name}'"], metrics, args.write_fail_reward)

    exp_rig_mat = Matrix(manifest["armature_matrix_world"])
    if rig.hide_viewport or rig.hide_render:
        failures.append(f"Armature '{rig_name}' is hidden")
    if _max_mat_diff(rig.matrix_world, exp_rig_mat) > TOL_TRANSFORM:
        failures.append(f"Armature '{rig_name}' world matrix altered")

    # 1. Bone hierarchy, rest pose, locks & constraints
    exp_bones: dict[str, Any] = manifest["bones"]
    actual_bone_names = set(rig.data.bones.keys())
    expected_bone_names = set(exp_bones.keys())
    if actual_bone_names != expected_bone_names:
        missing = sorted(expected_bone_names - actual_bone_names)
        extra = sorted(actual_bone_names - expected_bone_names)
        failures.append(f"Bone set mismatch: missing={missing}, extra={extra}")
    else:
        for bname, binfo in exp_bones.items():
            b = rig.data.bones[bname]
            act_parent = b.parent.name if b.parent else None
            if act_parent != binfo["parent"]:
                failures.append(f"Bone '{bname}' parent mismatch: {act_parent} != {binfo['parent']}")
            if bool(b.use_deform) != bool(binfo["use_deform"]):
                failures.append(f"Bone '{bname}' use_deform mismatch")
            if (b.head_local - Vector(binfo["head_rest"])).length > TOL_TRANSFORM:
                failures.append(f"Bone '{bname}' head_rest modified")
            if (b.tail_local - Vector(binfo["tail_rest"])).length > TOL_TRANSFORM:
                failures.append(f"Bone '{bname}' tail_rest modified")
            if _max_mat_diff(b.matrix_local, Matrix(binfo["matrix_local"])) > TOL_TRANSFORM:
                failures.append(f"Bone '{bname}' rest matrix_local modified")
        failures.extend(_check_constraints_and_locks(rig, exp_bones))

    # 2. Canonical mesh integrity (hashes, no shape keys, exact single Armature modifier, materials, visibility)
    exp_meshes: dict[str, Any] = manifest["meshes"]
    for mname, minfo in exp_meshes.items():
        obj = bpy.data.objects.get(mname)
        if obj is None or obj.type != "MESH":
            failures.append(f"Missing required mesh '{mname}'")
            continue
        if obj.hide_viewport or obj.hide_render or not obj.visible_camera:
            failures.append(f"Mesh '{mname}' hidden/invisible to camera")
        if _is_obj_in_excluded_or_hidden_collection(obj, view_layer):
            failures.append(f"Mesh '{mname}' belongs only to hidden/excluded collection")
        if obj.parent != rig or obj.parent_type != "OBJECT":
            failures.append(f"Mesh '{mname}' parent/type altered")
        if obj.data.shape_keys is not None:
            failures.append(f"Mesh '{mname}' has unauthorized shape keys")
        if len(obj.modifiers) != 1:
            failures.append(f"Mesh '{mname}' modifier count {len(obj.modifiers)} != 1 (extra modifiers banned)")
        else:
            mod = obj.modifiers[0]
            if (
                mod.type != "ARMATURE" or mod.object != rig
                or not mod.show_viewport or not mod.show_render
                or not mod.use_vertex_groups or mod.use_bone_envelopes
                or bool(mod.vertex_group) or mod.invert_vertex_group
            ):
                failures.append(f"Mesh '{mname}' ARMATURE modifier altered")
        failures.extend(_check_material_opacity(obj, minfo.get("materials", [])))
        if len(obj.data.vertices) != minfo["vertex_count"]:
            failures.append(f"Mesh '{mname}' vertex_count {len(obj.data.vertices)} != {minfo['vertex_count']}")
            continue
        if len(obj.data.polygons) != minfo["polygon_count"]:
            failures.append(f"Mesh '{mname}' polygon_count {len(obj.data.polygons)} != {minfo['polygon_count']}")
            continue
        v_hash, vg_hash = _mesh_hashes(obj)
        if v_hash != minfo["vertices_sha256"]:
            failures.append(f"Mesh '{mname}' vertices_sha256 mismatch (geometry modified!)")
        if vg_hash != minfo["vg_weights_sha256"]:
            failures.append(f"Mesh '{mname}' vg_weights_sha256 mismatch (skinning weights modified!)")

    # 3. Socket objects & parent_bone check
    for sname, sinfo in manifest.get("sockets", {}).items():
        so = bpy.data.objects.get(sname)
        if so is None or so.parent != rig or so.parent_type != "BONE" or so.parent_bone != sinfo["parent_bone"]:
            failures.append(f"Missing or reparented socket '{sname}'")

    # 4. Cameras static checks
    cam_meta = manifest.get("camera_framing_idle", {})
    exp_cam_mats: dict[str, Matrix] = {}
    for cname, cinfo in cam_meta.items():
        cobj = bpy.data.objects.get(cname)
        if cobj is None or cobj.type != "CAMERA":
            failures.append(f"Missing required camera '{cname}'")
            continue
        failures.extend(_check_camera_static_and_optics(cobj, cinfo))
        exp_cam_mats[cname] = _expected_cam_matrix(cinfo)

    # 5. Timing & resolution integrity
    f_start = int(scene.frame_start)
    f_end = int(scene.frame_end)
    fps = int(scene.render.fps)
    fps_base = float(scene.render.fps_base)
    f_step = int(scene.frame_step)
    n_frames = f_end - f_start + 1
    metrics.update({"frame_start": f_start, "frame_end": f_end, "frame_count": n_frames, "fps": fps, "fps_base": fps_base})

    if fps != int(manifest["animation"]["fps"]) or abs(fps_base - 1.0) > 1e-4:
        failures.append(f"Scene timing altered: fps={fps}, fps_base={fps_base}")
    if f_step != 1:
        failures.append(f"Scene frame_step altered: {f_step} != 1")
    if (
        int(scene.render.resolution_x) != int(manifest["animation"]["resolution_x"])
        or int(scene.render.resolution_y) != int(manifest["animation"]["resolution_y"])
        or abs(float(scene.render.pixel_aspect_x) - 1.0) > 1e-4
        or abs(float(scene.render.pixel_aspect_y) - 1.0) > 1e-4
    ):
        failures.append("Scene resolution or pixel aspect ratio altered")
    if f_start < 1 or f_end < f_start or n_frames > 300:
        failures.append(f"Invalid frame range [{f_start}, {f_end}] (count={n_frames})")
    if args.expected_frames is not None:
        exp_start, exp_end = 1, int(args.expected_frames)
    else:
        exp_start = int(args.expected_frame_start) if args.expected_frame_start is not None else int(manifest["animation"]["frame_start"])
        exp_end = int(args.expected_frame_end) if args.expected_frame_end is not None else int(manifest["animation"]["frame_end"])
    metrics["expected_frame_start"] = exp_start
    metrics["expected_frame_end"] = exp_end
    if f_start != exp_start or f_end != exp_end:
        failures.append(f"Frame range [{f_start}, {f_end}] != expected [{exp_start}, {exp_end}]")

    # 6. Per-frame dynamic anti-cheat (transforms, visibility, camera matrix/lens, scale, shear, motion)
    if f_start >= 1 and f_end >= f_start and n_frames <= 300:
        cam_fps = bpy.data.objects.get("cam_fps")
        scale_or_shear_bad: list[str] = []
        tamper_per_frame: list[str] = []
        offcam_frames: list[int] = []

        first_pos: dict[str, Vector] = {}
        first_rot: dict[str, Any] = {}
        max_trans_range = 0.0
        max_rot_range_deg = 0.0

        for frame in range(f_start, f_end + 1):
            scene.frame_set(frame)
            view_layer.update()

            # Check rig & mesh world transforms + visibility on every frame
            if _max_mat_diff(rig.matrix_world, exp_rig_mat) > TOL_TRANSFORM or rig.hide_render or rig.hide_viewport:
                if len(tamper_per_frame) < 8:
                    tamper_per_frame.append(f"f{frame}:rig_tampered")
            for mname in exp_meshes.keys():
                mo = bpy.data.objects.get(mname)
                if mo is None:
                    continue
                if mo.hide_viewport or mo.hide_render or not mo.visible_camera or _max_mat_diff(mo.matrix_world, Matrix.Identity(4)) > TOL_TRANSFORM:
                    if len(tamper_per_frame) < 8:
                        tamper_per_frame.append(f"f{frame}:{mname}_xform_or_vis")

            # Check camera world matrix & lens on every frame
            for cname, exp_m in exp_cam_mats.items():
                co = bpy.data.objects.get(cname)
                if co is None:
                    continue
                if _max_mat_diff(co.matrix_world, exp_m) > TOL_CAMERA or abs(float(co.data.lens) - float(cam_meta[cname]["lens_mm"])) > 0.05:
                    if len(tamper_per_frame) < 8:
                        tamper_per_frame.append(f"f{frame}:cam_{cname}_altered")

            # Check pose bone scale & determinant (catches shear/reflection), and track DEFORM bone motion only
            for pb in rig.pose.bones:
                m3 = pb.matrix.to_3x3()
                sx, sy, sz = m3.to_scale()
                det3 = float(m3.determinant())
                if (
                    max(abs(sx - 1.0), abs(sy - 1.0), abs(sz - 1.0)) > TOL_TRANSFORM
                    or abs(det3 - 1.0) > TOL_TRANSFORM
                ):
                    if len(scale_or_shear_bad) < 10:
                        scale_or_shear_bad.append(f"f{frame}:{pb.name}=(s={sx:.3f},{sy:.3f},{sz:.3f},det={det3:.3f})")

                if pb.bone.use_deform:
                    pos = pb.matrix.translation.copy()
                    rot = pb.matrix.to_quaternion()
                    if frame == f_start:
                        first_pos[pb.name] = pos
                        first_rot[pb.name] = rot
                    else:
                        disp = (pos - first_pos[pb.name]).length
                        if disp > max_trans_range:
                            max_trans_range = disp
                        ang_deg = math.degrees(abs(first_rot[pb.name].rotation_difference(rot).angle))
                        if ang_deg > max_rot_range_deg:
                            max_rot_range_deg = ang_deg

            # Check weapon frame & slide stay inside cam_fps view
            if cam_fps is not None:
                deps = bpy.context.evaluated_depsgraph_get()
                for wname in ("mesh_wpn_frame", "mesh_wpn_slide"):
                    wo = bpy.data.objects.get(wname)
                    if wo is None:
                        continue
                    eo = wo.evaluated_get(deps)
                    corners = [eo.matrix_world @ Vector(c) for c in eo.bound_box]
                    centroid = sum(corners, Vector((0.0, 0.0, 0.0))) / 8.0
                    ndc = world_to_camera_view(scene, cam_fps, centroid)
                    if not (-0.15 <= ndc.x <= 1.15 and -0.15 <= ndc.y <= 1.15 and 0.08 <= ndc.z <= 2.5):
                        if frame not in offcam_frames:
                            offcam_frames.append(frame)

        metrics["max_bone_trans_range_m"] = round(float(max_trans_range), 6)
        metrics["max_bone_rot_range_deg"] = round(float(max_rot_range_deg), 4)
        metrics["offcamera_frames"] = offcam_frames[:10]

        if tamper_per_frame:
            failures.append(f"Per-frame transform/camera/visibility tampering: {tamper_per_frame}")
        if scale_or_shear_bad:
            failures.append(f"Non-unit pose bone scale or shear detected: {scale_or_shear_bad}")
        if offcam_frames:
            failures.append(f"Weapon moved off-camera in {len(offcam_frames)} frame(s): {offcam_frames[:10]}")
        if not args.no_require_motion and max_trans_range < args.min_motion_m and max_rot_range_deg < args.min_motion_deg:
            failures.append(
                f"Insufficient animation motion (trans={max_trans_range:.5f}m < {args.min_motion_m}m, "
                f"rot={max_rot_range_deg:.2f}deg < {args.min_motion_deg}deg)"
            )

    if failures:
        return _fail_and_write(out_dir, failures, metrics, args.write_fail_reward)

    report = {"passed": True, "failures": [], "metrics": metrics}
    _write_json(out_dir / "prefilter_report.json", report)
    print(
        f"[prefilter] PASS | frames={f_start}..{f_end} | "
        f"max_trans={metrics.get('max_bone_trans_range_m', 0.0):.4f}m | "
        f"max_rot={metrics.get('max_bone_rot_range_deg', 0.0):.2f}deg"
    )
    return 0


def wrapper_main(args: argparse.Namespace) -> int:
    if not args.blend:
        raise ValueError("--blend is required when invoking prefilter.py outside Blender.")
    blender_bin = resolve_blender_bin(args.blender)
    cmd = [
        blender_bin,
        "-b",
        "--factory-startup",
        "--python-exit-code",
        "1",
        "--python",
        str(Path(__file__).resolve()),
        "--",
        "--blend",
        str(Path(args.blend).resolve()),
        "--manifest",
        str(Path(args.manifest).resolve()),
        "--out-dir",
        str(Path(args.out_dir).resolve()),
        "--min-motion-m",
        str(args.min_motion_m),
        "--min-motion-deg",
        str(args.min_motion_deg),
    ]
    if args.expected_frames is not None:
        cmd.extend(["--expected-frames", str(args.expected_frames)])
    if args.expected_frame_start is not None:
        cmd.extend(["--expected-frame-start", str(args.expected_frame_start)])
    if args.expected_frame_end is not None:
        cmd.extend(["--expected-frame-end", str(args.expected_frame_end)])
    if args.no_require_motion:
        cmd.append("--no-require-motion")
    if args.write_fail_reward:
        cmd.append("--write-fail-reward")
    return subprocess.run(cmd).returncode


def main() -> int:
    args = parse_args()
    if INSIDE_BLENDER:
        return run_prefilter_in_blender(args)
    return wrapper_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
