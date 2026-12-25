"""Runs inside Blender: turn the base scene into one task scene.

    blender -b --factory-startup --python scripts/pose_task_scene.py -- <task.json> <out.blend> <out_manifest.json>

Applies the `start` pose of the task, sets the frame range, checks that frame 1 is clean and writes the
manifest the verifier compares submissions with.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

import bpy  # type: ignore
from mathutils import Euler, Matrix, Vector  # type: ignore

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_base_scene as base  # noqa: E402

FINGERS = ("thumb", "index", "middle", "ring", "pinky")


def moved(matrix: Matrix, spec: dict[str, Any], about: Vector | None = None) -> Matrix:
    """Turn (degrees, world axes) about a point, then move (millimetres, world axes)."""
    pivot = Matrix.Translation(about if about is not None else matrix.translation)
    turn = Euler([math.radians(v) for v in spec.get("turn_deg", (0, 0, 0))], "XYZ").to_matrix().to_4x4()
    shift = Matrix.Translation(Vector(spec.get("move_mm", (0, 0, 0))) * 0.001)
    return shift @ pivot @ turn @ pivot.inverted() @ matrix


def set_finger(rig: Any, finger: str, side: str, values: list[float]) -> None:
    """values = curl of the three bones and spread of the first, in degrees."""
    for i in range(3):
        spread = values[3] if i == 0 else 0.0
        rig.pose.bones[f"{finger}_{i + 1:02d}.{side}"].rotation_euler = Euler((math.radians(values[i]), 0.0, math.radians(spread)), "XYZ")


def apply_start(rig: Any, start: dict[str, Any]) -> None:
    pb = rig.pose.bones
    grip = {b: pb[b].matrix.copy() for b in ("wpn_root", "hand_ik.R", "hand_ik.L")}
    pivot = grip["wpn_root"].translation.copy()
    if "weapon" in start:
        for bone in ("wpn_root", "hand_ik.R"):
            pb[bone].matrix = moved(grip[bone], start["weapon"], pivot)
    if "left_hand" in start:
        pb["hand_ik.L"].matrix = moved(grip["hand_ik.L"], start["left_hand"])
        for finger, values in start["left_hand"]["fingers_deg"].items():
            set_finger(rig, finger, "L", values)
    elif "weapon" in start:
        pb["hand_ik.L"].matrix = moved(grip["hand_ik.L"], start["weapon"], pivot)
    if "right_index_deg" in start:
        set_finger(rig, "index", "R", start["right_index_deg"])
    pb["wpn_mag"].location.y = start.get("magazine_out_mm", 0) * 0.001  # local +Y runs down the grip
    pb["wpn_slide"].location.y = -start.get("slide_back_mm", 0) * 0.001
    bpy.context.view_layer.update()


def refresh_manifest(manifest: dict[str, Any], scene: Any, rig: Any) -> None:
    manifest["animation"].update(frame_start=scene.frame_start, frame_end=scene.frame_end, frame_current=scene.frame_current)
    for name, info in manifest["meshes"].items():
        polygons = "\n".join(f"{p.index}:{tuple(int(v) for v in p.vertices)}:{int(p.material_index)}" for p in bpy.data.objects[name].data.polygons)
        info["polygons_sha256"] = hashlib.sha256(polygons.encode()).hexdigest()
    for name, info in manifest["bones"].items():
        bone = rig.pose.bones[name]
        info["idle_rot_xyz_deg"] = [round(math.degrees(a), 3) for a in bone.rotation_euler]
        info["idle_loc"] = [round(v, 6) for v in bone.location]
        info["idle_pose_matrix"] = [[round(c, 6) for c in row] for row in bone.matrix]
        for con_info in info["constraints"]:
            con = bone.constraints[con_info["name"]]
            if con.type == "LIMIT_ROTATION":
                con_info["use_limit"] = [con.use_limit_x, con.use_limit_y, con.use_limit_z]
            elif con.type == "LIMIT_LOCATION":
                con_info["use_min"] = [con.use_min_x, con.use_min_y, con.use_min_z]
                con_info["use_max"] = [con.use_max_x, con.use_max_y, con.use_max_z]
            elif con.type == "CHILD_OF":
                con_info["use_location"] = [con.use_location_x, con.use_location_y, con.use_location_z]
                con_info["use_rotation"] = [con.use_rotation_x, con.use_rotation_y, con.use_rotation_z]


def main() -> None:
    spec_path, out_blend, out_manifest = (Path(a) for a in sys.argv[sys.argv.index("--") + 1:][:3])
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    bpy.ops.wm.open_mainfile(filepath=str(base.DEFAULT_OUT_BLEND))
    scene, rig = bpy.context.scene, bpy.data.objects[base.ARMATURE_NAME]
    scene.frame_start, scene.frame_end = 1, spec["frame_end"]
    scene.frame_set(1)
    apply_start(rig, spec["start"])

    clipping = {pair: n for pair, n in base.check_all_collisions(scene, 1).items() if n}
    print(f"[pose_task_scene] {spec_path.parent.name}: frame 1 clipping {clipping or 'none'}")
    if clipping and "--allow-clipping" not in sys.argv:
        raise RuntimeError("The start pose clips")

    manifest = json.loads(base.DEFAULT_OUT_MANIFEST.read_text(encoding="utf-8"))
    refresh_manifest(manifest, scene, rig)
    base.save_blend(out_blend)
    out_manifest.parent.mkdir(parents=True, exist_ok=True)
    out_manifest.write_text(json.dumps(manifest, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")


main()
