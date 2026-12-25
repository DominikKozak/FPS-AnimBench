#!/usr/bin/env python3
"""Build the FPS-AnimBench v0.2 base scene (`environment/scene.blend`) and its manifest.

- Pistol: procedural, about 0.20 m long, real units. `wpn_root` carries `wpn_slide` and `wpn_trigger`.
  `wpn_mag` has no parent; `ChildOf_wpn_root` (on) and `ChildOf_hand_ik_L` (off) decide who carries it.
- Hands: `environment/hands/hand.blend`, a bare right hand; the left one is its mirror image. They hold the
  pistol as written in `environment/hands/grip.json`. Fingers curl on local +X, the first bone also spreads on Z.
- Forearms always point at the off-screen `elbow_anchor.L/R`.
- Hidden sockets mark the places that matter (trigger, grip, magazine, slide, sights).
- Cameras: `cam_fps` (player view) and `cam_side`.
- Nothing clips in the idle grip: the skin is pressed flat where it touches.

Usage:
    uv run python scripts/build_base_scene.py
    blender -b --factory-startup --python scripts/build_base_scene.py -- --out environment/scene.blend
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
    import bmesh  # type: ignore
    import bpy  # type: ignore
    from bpy_extras.object_utils import world_to_camera_view  # type: ignore
    from mathutils import Euler, Matrix, Vector  # type: ignore
    from mathutils.bvhtree import BVHTree  # type: ignore

    INSIDE_BLENDER = True
except ImportError:
    bmesh = None  # type: ignore
    bpy = None  # type: ignore
    world_to_camera_view = None  # type: ignore
    Euler = Matrix = Vector = BVHTree = None  # type: ignore
    INSIDE_BLENDER = False


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_BLEND = ROOT / "environment" / "scene.blend"
DEFAULT_OUT_MANIFEST = ROOT / "environment" / "scene_manifest.json"
# Editable in Blender / a text editor; the scene is rebuilt from them.
HAND_BLEND = ROOT / "environment" / "hands" / "hand.blend"
HAND_GRIP = ROOT / "environment" / "hands" / "grip.json"

ARMATURE_NAME = "FPS_Rig"
FPS_CAM_NAME = "cam_fps"
SIDE_CAM_NAME = "cam_side"

RAKE_DEG = 16.0
RAKE_RAD = math.radians(RAKE_DEG)
SIN_R = math.sin(RAKE_RAD)
COS_R = math.cos(RAKE_RAD)

# Weapon metric constants (meters)
GRIP_ORIGIN_XYZ = (0.0, -0.015, 0.002)
MAG_S_TOP = 0.014
MAG_S_BODY_END = 0.108
MAG_S_BASE_START = 0.1085
MAG_S_BOTTOM = 0.120
L_MAG = MAG_S_BOTTOM - MAG_S_TOP  # 0.106 m

# Right elbow, off screen; the left one is mirrored. The forearms always point at them.
ELBOW_ANCHOR_XYZ = (0.30, -0.58, -0.34)
# The arm mesh is stretched past the elbow so that its cut end stays out of the player's view.
ARM_STRETCH_FROM_M = 0.20
ARM_STRETCH_FACTOR = 2.8

# (curl min, curl max, sideways spread) of the three bones of a finger
FINGER_LIMITS_DEG = {
    "thumb": ((-15.0, 65.0, 25.0), (-5.0, 75.0, 0.0), (-5.0, 80.0, 0.0)),
    "finger": ((-10.0, 95.0, 12.0), (0.0, 105.0, 0.0), (0.0, 80.0, 0.0)),
}

SIGHT_TOP_Z = 0.0587

WEAPON_MESH_NAMES = ("mesh_wpn_frame", "mesh_wpn_slide", "mesh_wpn_mag", "mesh_wpn_trigger")
HAND_MESH_NAMES = ("mesh_hand_R", "mesh_hand_L")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    if argv is None:
        argv = sys.argv[1:]
    if INSIDE_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    parser = argparse.ArgumentParser(description="Build FPS-AnimBench base scene.blend.")
    parser.add_argument("--out", type=str, default=str(DEFAULT_OUT_BLEND), help="Output .blend path.")
    parser.add_argument(
        "--manifest",
        type=str,
        default=str(DEFAULT_OUT_MANIFEST),
        help="Output JSON baseline manifest path.",
    )
    parser.add_argument("--blender", type=str, default=None, help="Explicit Blender executable path.")
    parser.add_argument(
        "--allow-collisions",
        action="store_true",
        help="Do not fail build if idle BVH check reports overlaps (debugging only).",
    )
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


# ---------------------------------------------------------------------------
# Blender math & geometry helpers
# ---------------------------------------------------------------------------


def _grip_basis() -> tuple[Vector, Vector, Vector, Vector]:
    origin = Vector(GRIP_ORIGIN_XYZ)
    mag_axis = Vector((0.0, -SIN_R, -COS_R)).normalized()
    grip_fwd = Vector((0.0, COS_R, -SIN_R)).normalized()
    right = Vector((1.0, 0.0, 0.0))
    return origin, right, grip_fwd, mag_axis


def grip_pt(x: float, f: float, s: float) -> Vector:
    origin, right, grip_fwd, mag_axis = _grip_basis()
    return origin + right * x + grip_fwd * f + mag_axis * s


def _grip_rot_matrix() -> Matrix:
    """Return 3x3 right-handed matrix with columns (right, grip_fwd, -mag_axis)."""
    _, right, grip_fwd, mag_axis = _grip_basis()
    up_along_grip = -mag_axis
    return Matrix(
        (
            (right.x, grip_fwd.x, up_along_grip.x),
            (right.y, grip_fwd.y, up_along_grip.y),
            (right.z, grip_fwd.z, up_along_grip.z),
        )
    )


def _srgb_hex_to_linear(hex_color: str) -> tuple[float, float, float, float]:
    r = int(hex_color[1:3], 16) / 255.0
    g = int(hex_color[3:5], 16) / 255.0
    b = int(hex_color[5:7], 16) / 255.0

    def to_lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (to_lin(r), to_lin(g), to_lin(b), 1.0)


def make_matte_material(
    name: str,
    hex_color: str,
    roughness: float = 0.72,
    metallic: float = 0.0,
    specular_ior: float = 0.18,
    material_registry: dict[str, dict[str, Any]] | None = None,
) -> Any:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF node missing in material '{name}'.")
    bsdf.inputs["Base Color"].default_value = _srgb_hex_to_linear(hex_color)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular_ior
    if material_registry is not None:
        material_registry[name] = {
            "base_color_hex": hex_color,
            "roughness": roughness,
            "metallic": metallic,
            "specular_ior_level": specular_ior,
        }
    return mat


def _bm_add_box(
    bm: Any,
    size: tuple[float, float, float],
    matrix: Matrix,
    mat_idx: int = 0,
    bevel_width: float = 0.0,
) -> list[Any]:
    """Add a transformed (optionally beveled) box to BMesh and return its new BMVert objects."""
    prev_verts = set(bm.verts)
    prev_faces = set(bm.faces)
    res = bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((size[0], size[1], size[2], 1.0)))
    new_verts = res["verts"]
    new_vert_set = set(new_verts)
    if bevel_width > 0.0:
        new_edges = [e for e in bm.edges if e.verts[0] in new_vert_set and e.verts[1] in new_vert_set]
        bmesh.ops.bevel(
            bm,
            geom=new_edges,
            offset=bevel_width,
            segments=1,
            affect="EDGES",
            clamp_overlap=True,
        )
        new_verts = [v for v in bm.verts if v not in prev_verts]
    bmesh.ops.transform(bm, matrix=matrix, verts=new_verts)
    for f in bm.faces:
        if f not in prev_faces:
            f.material_index = mat_idx
            f.smooth = False
    return new_verts


def _bm_add_hexahedron(
    bm: Any,
    bottom_quad: list[Vector],
    top_quad: list[Vector],
    mat_idx: int = 0,
) -> list[Any]:
    """Add a clean 8-vertex hexahedron given counter-clockwise bottom & top quads."""
    vb = [bm.verts.new(p) for p in bottom_quad]
    vt = [bm.verts.new(p) for p in top_quad]
    faces = [
        (vb[0], vb[3], vb[2], vb[1]),
        (vt[0], vt[1], vt[2], vt[3]),
        (vb[0], vb[1], vt[1], vt[0]),
        (vb[1], vb[2], vt[2], vt[1]),
        (vb[2], vb[3], vt[3], vt[2]),
        (vb[3], vb[0], vt[0], vt[3]),
    ]
    for verts in faces:
        f = bm.faces.new(verts)
        f.material_index = mat_idx
        f.smooth = False
    return vb + vt


def _bm_add_cylinder_y(
    bm: Any,
    radius: float,
    y0: float,
    y1: float,
    center_xz: tuple[float, float],
    segments: int = 12,
    mat_idx: int = 0,
) -> list[Any]:
    length = y1 - y0
    cy = 0.5 * (y0 + y1)
    rot_x90 = Matrix.Rotation(math.pi * 0.5, 4, "X")
    trans = Matrix.Translation((center_xz[0], cy, center_xz[1]))
    prev_verts = set(bm.verts)
    prev_faces = set(bm.faces)
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segments,
        radius1=radius,
        radius2=radius,
        depth=length,
        matrix=trans @ rot_x90,
    )
    new_verts = [v for v in bm.verts if v not in prev_verts]
    for f in bm.faces:
        if f not in prev_faces:
            f.material_index = mat_idx
            f.smooth = False
    return new_verts


def _finalize_mesh_obj(
    name: str,
    bm: Any,
    materials: list[Any],
    rig_obj: Any,
    vert_group_map: dict[str, list[Any]] | None = None,
    single_bone: str | None = None,
    collection: Any = None,
) -> Any:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    resolved_vg: dict[str, list[int]] = {}
    if vert_group_map:
        for bone_name, verts_or_indices in vert_group_map.items():
            idxs = [
                v.index if hasattr(v, "index") else int(v)
                for v in verts_or_indices
                if (not hasattr(v, "is_valid") or v.is_valid)
            ]
            if idxs:
                resolved_vg[bone_name] = idxs

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for mat in materials:
        mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    obj.matrix_world = Matrix.Identity(4)
    obj.lock_scale = (True, True, True)

    obj.parent = rig_obj
    mod = obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = rig_obj
    mod.use_vertex_groups = True

    if single_bone is not None:
        vg = obj.vertex_groups.new(name=single_bone)
        vg.add(list(range(len(mesh.vertices))), 1.0, "REPLACE")
    elif resolved_vg:
        for bone_name, indices in resolved_vg.items():
            vg = obj.vertex_groups.new(name=bone_name)
            vg.add(indices, 1.0, "REPLACE")
    return obj


def _lock_obj_scale(obj: Any) -> None:
    obj.scale = (1.0, 1.0, 1.0)
    obj.lock_scale = (True, True, True)


def _look_at(obj: Any, target: Vector) -> None:
    direction = target - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


# ---------------------------------------------------------------------------
# Armature construction (unified API-friendly rig)
# ---------------------------------------------------------------------------


FINGERS = ("thumb", "index", "middle", "ring", "pinky")
FINGER_BONES = tuple(f"{f}_{i:02d}" for f in FINGERS for i in (1, 2, 3))


def load_hand_asset() -> dict[str, Any]:
    """Read the right hand (mesh, own bones, weights) from HAND_BLEND without keeping its objects."""
    with bpy.data.libraries.load(str(HAND_BLEND)) as (_, dst):
        dst.objects = ["hand_mesh", "hand_rig"]
    mesh_obj, rig = dst.objects
    group_names = {g.index: g.name for g in mesh_obj.vertex_groups}
    hand = {
        "verts": [v.co.copy() for v in mesh_obj.data.vertices],
        "faces": [tuple(p.vertices) for p in mesh_obj.data.polygons],
        "weights": [{group_names[g.group]: float(g.weight) for g in v.groups if g.weight > 0.0} for v in mesh_obj.data.vertices],
        "bones": {b.name: (b.matrix_local.copy(), float(b.length)) for b in rig.data.bones},
    }
    arm = hand["bones"]["forearm"][0]
    for i, v in enumerate(hand["verts"]):
        local = arm.inverted() @ v
        if local.y > ARM_STRETCH_FROM_M:
            local.y = ARM_STRETCH_FROM_M + (local.y - ARM_STRETCH_FROM_M) * ARM_STRETCH_FACTOR
            hand["verts"][i] = arm @ local
    for obj in (mesh_obj, rig):
        data = obj.data
        bpy.data.objects.remove(obj)
        (bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.armatures).remove(data)
    bpy.ops.outliner.orphans_purge(do_recursive=True)
    return hand


def place_hand(hand: dict[str, Any], grip: dict[str, Any], side: str) -> dict[str, Any]:
    """Put the hand on the pistol. The pistol is symmetric, so the left hand is the right one mirrored in x.

    A mirrored bone keeps its Y (length) and Z (palm) axes, which makes +X curl the finger on both hands
    and flips the sign of the sideways spread.
    """
    place = Matrix.Translation(Vector(grip["wrist_mm"]) * 0.001) @ Euler([math.radians(v) for v in grip["wrist_deg"]], "XYZ").to_matrix().to_4x4()
    mirror = Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0))
    left = side == "L"

    def bone_frame(m: Matrix) -> Matrix:
        m = place @ m
        return mirror @ m @ mirror if left else m

    return {
        "verts": [(mirror @ place if left else place) @ v for v in hand["verts"]],
        "faces": [tuple(reversed(f)) if left else f for f in hand["faces"]],
        "weights": hand["weights"],
        "bones": {name: (bone_frame(m), length) for name, (m, length) in hand["bones"].items()},
        "idle_deg": {
            f"{f}_{i + 1:02d}": (pose["curl"][i], (-pose["spread"] if left else pose["spread"]) if i == 0 else 0.0)
            for f, pose in grip["fingers_deg"].items() for i in range(3)
        },
    }


def build_armature(
    collection: Any,
    hands: dict[str, dict[str, Any]],
) -> tuple[Any, dict[str, float]]:
    arm_data = bpy.data.armatures.new(ARMATURE_NAME)
    arm_data.display_type = "OCTAHEDRAL"
    rig_obj = bpy.data.objects.new(ARMATURE_NAME, arm_data)
    collection.objects.link(rig_obj)
    _lock_obj_scale(rig_obj)

    bpy.context.view_layer.objects.active = rig_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    # --- Weapon bones ---
    b_wpn_root = eb.new("wpn_root")
    b_wpn_root.head = Vector((0.0, 0.0, 0.0))
    b_wpn_root.tail = Vector((0.0, 0.12, 0.0))
    b_wpn_root.roll = 0.0

    b_wpn_slide = eb.new("wpn_slide")
    b_wpn_slide.parent = b_wpn_root
    b_wpn_slide.head = Vector((0.0, 0.04, 0.038))
    b_wpn_slide.tail = Vector((0.0, 0.12, 0.038))
    b_wpn_slide.roll = 0.0

    # wpn_mag: head at top of mag, tail pointing down along MAG_AXIS so local +Y = extraction direction
    mag_head = grip_pt(0.0, 0.0, MAG_S_TOP)
    mag_tail = grip_pt(0.0, 0.0, MAG_S_BOTTOM)
    b_wpn_mag = eb.new("wpn_mag")  # no parent: two Child Of constraints decide who carries it
    b_wpn_mag.head = mag_head
    b_wpn_mag.tail = mag_tail
    b_wpn_mag.align_roll(_grip_basis()[2])

    # wpn_trigger: head at trigger pivot, tail straight down, +Z rearward-axis so +X pulls trigger rearward
    b_wpn_trig = eb.new("wpn_trigger")
    b_wpn_trig.parent = b_wpn_root
    b_wpn_trig.head = Vector((0.0, 0.045, -0.002))
    b_wpn_trig.tail = Vector((0.0, 0.045, -0.022))
    b_wpn_trig.align_roll(Vector((0.0, -1.0, 0.0)))

    # --- Hands ---
    for side, hand in hands.items():
        anchor = eb.new(f"elbow_anchor.{side}")
        anchor.head = Vector(ELBOW_ANCHOR_XYZ) * Vector((1.0 if side == "R" else -1.0, 1.0, 1.0))
        anchor.tail = anchor.head + Vector((0.0, -0.05, 0.0))
        anchor.use_deform = False
        for name in ("hand_ik", "forearm", *FINGER_BONES):
            matrix, length = hand["bones"][name]
            bone = eb.new(f"{name}.{side}")
            bone.head, bone.tail = Vector((0.0, 0.0, 0.0)), Vector((0.0, length, 0.0))
            bone.matrix = matrix
            bone.length = length
            if name != "hand_ik":
                chained = name in FINGER_BONES and not name.endswith("_01")
                bone.parent = eb[f"{name[:-1]}{int(name[-1]) - 1}.{side}" if chained else f"hand_ik.{side}"]
                bone.use_connect = chained

    true_rolls: dict[str, float] = {b.name: round(float(b.roll), 6) for b in eb}
    bpy.ops.object.mode_set(mode="OBJECT")

    # --- Pose constraints, locks & Frame 1 neutral FPS idle pose ---
    bpy.ops.object.mode_set(mode="POSE")
    pb = rig_obj.pose.bones

    for bone in pb:
        bone.rotation_mode = "XYZ"
        bone.lock_scale = (True, True, True)
        bone.scale = (1.0, 1.0, 1.0)

    # Slide: strictly linear rearward travel along local Y
    pb_slide = pb["wpn_slide"]
    pb_slide.lock_location = (True, False, True)
    pb_slide.lock_rotation = (True, True, True)
    con_slide = pb_slide.constraints.new("LIMIT_LOCATION")
    con_slide.name = "Limit_Slide_Travel"
    con_slide.owner_space = "LOCAL"
    con_slide.use_transform_limit = True
    con_slide.use_min_x = con_slide.use_max_x = True
    con_slide.use_min_y = con_slide.use_max_y = True
    con_slide.use_min_z = con_slide.use_max_z = True
    con_slide.min_y = -0.045
    con_slide.max_y = 0.0

    # Trigger: pure local X rotation [0, 28] deg
    pb_trig = pb["wpn_trigger"]
    pb_trig.lock_location = (True, True, True)
    pb_trig.lock_rotation = (False, True, True)
    con_trig = pb_trig.constraints.new("LIMIT_ROTATION")
    con_trig.name = "Limit_Trigger_Pull"
    con_trig.owner_space = "LOCAL"
    con_trig.use_transform_limit = True
    con_trig.use_limit_x = con_trig.use_limit_y = con_trig.use_limit_z = True
    con_trig.min_x = 0.0
    con_trig.max_x = math.radians(28.0)

    # Magazine: carried by the pistol by default, by the left hand while that influence is 1
    for target, influence in (("wpn_root", 1.0), ("hand_ik.L", 0.0)):
        con = pb["wpn_mag"].constraints.new("CHILD_OF")
        con.name = "ChildOf_" + target.replace(".", "_")
        con.target = rig_obj
        con.subtarget = target
        con.owner_space = con.target_space = "POSE"
        con.use_scale_x = con.use_scale_y = con.use_scale_z = False
        con.influence = influence

    # Forearm tracking toward off-screen elbow anchors
    for side in ("R", "L"):
        pb_fa = pb[f"forearm.{side}"]
        pb_fa.lock_location = (True, True, True)
        dt = pb_fa.constraints.new("DAMPED_TRACK")
        dt.name = f"Track_Elbow_{side}"
        dt.target = rig_obj
        dt.subtarget = f"elbow_anchor.{side}"
        dt.track_axis = "TRACK_Y"

    # Finger limits (curl on X, spread on Z of the first bone only) and the idle grip
    for side, hand in hands.items():
        for name in FINGER_BONES:
            pbone = pb[f"{name}.{side}"]
            first = name.endswith("_01")
            pbone.lock_location = (True, True, True)
            pbone.lock_rotation = (False, True, not first)
            curl_min, curl_max, spread = FINGER_LIMITS_DEG["thumb" if name.startswith("thumb") else "finger"][int(name[-1]) - 1]
            lim = pbone.constraints.new("LIMIT_ROTATION")
            lim.name = "Limit_Finger_Curl"
            lim.owner_space = "LOCAL"
            lim.use_transform_limit = True
            lim.use_limit_x = lim.use_limit_y = lim.use_limit_z = True
            lim.min_x, lim.max_x = math.radians(curl_min), math.radians(curl_max)
            lim.min_z, lim.max_z = math.radians(-spread), math.radians(spread)
            curl, sideways = hand["idle_deg"][name]
            pbone.rotation_euler = Euler((math.radians(curl), 0.0, math.radians(sideways)), "XYZ")

    bpy.context.view_layer.update()

    # Both carriers start with zero offset in the idle grip
    for con in pb["wpn_mag"].constraints:
        con.inverse_matrix = pb[con.subtarget].matrix.inverted()

    bpy.ops.object.mode_set(mode="OBJECT")
    return rig_obj, true_rolls


# ---------------------------------------------------------------------------
# Pistol and hand meshes
# ---------------------------------------------------------------------------


def build_weapon_meshes(rig_obj: Any, collection: Any, mat_reg: dict[str, dict[str, Any]]) -> None:
    mat_frame = make_matte_material("Mat_Wpn_Frame", "#23272F", roughness=0.76, metallic=0.10, specular_ior=0.18, material_registry=mat_reg)
    mat_barrel = make_matte_material("Mat_Wpn_Barrel", "#5B6370", roughness=0.52, metallic=0.55, specular_ior=0.25, material_registry=mat_reg)
    mat_slide = make_matte_material("Mat_Wpn_Slide", "#E86418", roughness=0.74, metallic=0.05, specular_ior=0.16, material_registry=mat_reg)
    mat_sight = make_matte_material("Mat_Wpn_Sight", "#D8DCE3", roughness=0.84, metallic=0.0, specular_ior=0.12, material_registry=mat_reg)
    mat_mag = make_matte_material("Mat_Wpn_Mag", "#1E6EEB", roughness=0.64, metallic=0.05, specular_ior=0.20, material_registry=mat_reg)
    mat_trigger = make_matte_material("Mat_Wpn_Trigger", "#DC2626", roughness=0.58, metallic=0.05, specular_ior=0.20, material_registry=mat_reg)

    # 1. Frame + hollow magwell + trigger guard + barrel (`wpn_root`)
    bm_f = bmesh.new()
    # Receiver lower rail (total pistol length incl. slanted mag baseplate ~= 0.203 m)
    _bm_add_box(bm_f, (0.027, 0.167, 0.023), Matrix.Translation((0.0, 0.0415, 0.0115)), mat_idx=0, bevel_width=0.0012)
    # Barrel (non-overlapping above receiver, inside slide hollow)
    _bm_add_cylinder_y(bm_f, 0.006, 0.020, 0.133, (0.0, 0.036), segments=12, mat_idx=1)

    def wall_top_pt(x: float, f: float) -> Vector:
        p0 = grip_pt(x, f, 0.0)
        s = (p0.z - (-0.0005)) / COS_R
        return grip_pt(x, f, s)

    def add_grip_wall(x0: float, x1: float, f0: float, f1: float, s_bot: float = 0.100) -> None:
        tq = [wall_top_pt(x0, f0), wall_top_pt(x1, f0), wall_top_pt(x1, f1), wall_top_pt(x0, f1)]
        bq = [grip_pt(x0, f0, s_bot), grip_pt(x1, f0, s_bot), grip_pt(x1, f1, s_bot), grip_pt(x0, f1, s_bot)]
        _bm_add_hexahedron(bm_f, bq, tq, mat_idx=0)

    # Hollow 4-wall magwell around cavity x in [-0.0115, 0.0115], f in [-0.0185, 0.0185]
    add_grip_wall(-0.0145, -0.0115, -0.0235, 0.0235)
    add_grip_wall(0.0115, 0.0145, -0.0235, 0.0235)
    add_grip_wall(-0.0114, 0.0114, 0.0185, 0.0235)
    add_grip_wall(-0.0114, 0.0114, -0.0235, -0.0185)

    # Trigger guard (0.5 mm clear of receiver/grip/front strut -> 0 self-overlap)
    _bm_add_box(bm_f, (0.013, 0.068, 0.006), Matrix.Translation((0.0, 0.039, -0.030)), mat_idx=0, bevel_width=0.0008)
    _bm_add_box(bm_f, (0.013, 0.006, 0.0255), Matrix.Translation((0.0, 0.070, -0.0135)), mat_idx=0, bevel_width=0.0008)

    _finalize_mesh_obj("mesh_wpn_frame", bm_f, [mat_frame, mat_barrel], rig_obj, single_bone="wpn_root", collection=collection)

    # 2. Hollow U-shaped orange slide (`wpn_slide`) + matte ivory sights
    bm_s = bmesh.new()
    _bm_add_box(bm_s, (0.026, 0.165, 0.008), Matrix.Translation((0.0, 0.0445, 0.0485)), mat_idx=0, bevel_width=0.0014)
    _bm_add_box(bm_s, (0.005, 0.165, 0.0195), Matrix.Translation((-0.011, 0.0445, 0.0344)), mat_idx=0, bevel_width=0.0007)
    _bm_add_box(bm_s, (0.005, 0.165, 0.0195), Matrix.Translation((0.011, 0.0445, 0.0344)), mat_idx=0, bevel_width=0.0007)
    for sy in (-0.028, -0.021, -0.014, -0.007):
        _bm_add_box(bm_s, (0.0014, 0.003, 0.014), Matrix.Translation((-0.0144, sy, 0.0355)), mat_idx=0)
        _bm_add_box(bm_s, (0.0014, 0.003, 0.014), Matrix.Translation((0.0144, sy, 0.0355)), mat_idx=0)
    _bm_add_box(bm_s, (0.0055, 0.009, 0.006), Matrix.Translation((-0.0075, -0.031, 0.0556)), mat_idx=1, bevel_width=0.0005)
    _bm_add_box(bm_s, (0.0055, 0.009, 0.006), Matrix.Translation((0.0075, -0.031, 0.0556)), mat_idx=1, bevel_width=0.0005)
    _bm_add_box(bm_s, (0.0042, 0.0085, 0.0062), Matrix.Translation((0.0, 0.119, 0.0557)), mat_idx=1, bevel_width=0.0005)

    _finalize_mesh_obj("mesh_wpn_slide", bm_s, [mat_slide, mat_sight], rig_obj, single_bone="wpn_slide", collection=collection)

    # 3. Blue magazine inside hollow magwell (`wpn_mag`)
    bm_m = bmesh.new()
    grip_r = _grip_rot_matrix().to_4x4()
    body_center = grip_pt(0.0, 0.0, 0.5 * (MAG_S_TOP + MAG_S_BODY_END))
    body_len = MAG_S_BODY_END - MAG_S_TOP
    _bm_add_box(bm_m, (0.019, 0.032, body_len), Matrix.Translation(body_center) @ grip_r, mat_idx=0, bevel_width=0.001)
    base_center = grip_pt(0.0, 0.0, 0.5 * (MAG_S_BASE_START + MAG_S_BOTTOM))
    base_len = MAG_S_BOTTOM - MAG_S_BASE_START
    _bm_add_box(bm_m, (0.028, 0.046, base_len), Matrix.Translation(base_center) @ grip_r, mat_idx=0, bevel_width=0.0015)
    _finalize_mesh_obj("mesh_wpn_mag", bm_m, [mat_mag], rig_obj, single_bone="wpn_mag", collection=collection)

    # 4. Red trigger (`wpn_trigger`)
    bm_t = bmesh.new()
    _bm_add_box(
        bm_t,
        (0.0074, 0.0095, 0.0195),
        Matrix.Translation((0.0, 0.043, -0.0125)) @ Matrix.Rotation(math.radians(16.0), 4, "X"),
        mat_idx=0,
        bevel_width=0.0012,
    )
    _finalize_mesh_obj("mesh_wpn_trigger", bm_t, [mat_trigger], rig_obj, single_bone="wpn_trigger", collection=collection)


def build_hand_meshes(rig_obj: Any, hands: dict[str, dict[str, Any]], collection: Any, mat_reg: dict[str, dict[str, Any]]) -> None:
    skin = make_matte_material("Mat_Skin", "#BC8B71", roughness=0.62, specular_ior=0.25, material_registry=mat_reg)
    for side, hand in hands.items():
        name = f"mesh_hand_{side}"
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([tuple(v) for v in hand["verts"]], [], hand["faces"])
        mesh.materials.append(skin)
        mesh.shade_smooth()
        obj = bpy.data.objects.new(name, mesh)
        collection.objects.link(obj)
        obj.parent = rig_obj
        obj.lock_scale = (True, True, True)
        mod = obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = rig_obj
        for bone in hand["bones"]:
            group = obj.vertex_groups.new(name=f"{bone}.{side}")
            for i, weights in enumerate(hand["weights"]):
                if bone in weights:
                    group.add([i], weights[bone], "REPLACE")
    press_skin("mesh_hand_R", WEAPON_MESH_NAMES)
    press_skin("mesh_hand_L", (*WEAPON_MESH_NAMES, "mesh_hand_R"))


def press_skin(hand_name: str, obstacles: tuple[str, ...], step: float = 0.0004, max_rounds: int = 60) -> None:
    """Flatten the skin where the idle grip presses into the pistol or the other hand.

    Real skin gives way by a few millimetres. The idle pose must start with zero clipping, so the touching
    vertices are moved inwards along their own normals until nothing crosses, with a soft edge around them.
    """
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    obj = bpy.data.objects[hand_name]
    mesh = obj.data
    posed = obj.evaluated_get(depsgraph).to_mesh()
    base = [v.co.copy() for v in posed.vertices]
    normals = [v.normal.copy() for v in posed.vertices]
    faces = [tuple(p.vertices) for p in mesh.polygons]
    neighbours: list[set[int]] = [set() for _ in base]
    for e in mesh.edges:
        a, b = e.vertices
        neighbours[a].add(b)
        neighbours[b].add(a)
    walls = [_eval_world_bvh(bpy.data.objects[n], depsgraph) for n in obstacles]
    inward = [0.0] * len(base)
    for _ in range(max_rounds):
        coords = [p - n * d for p, n, d in zip(base, normals, inward)]
        tree = BVHTree.FromPolygons(coords, faces)
        touching = {v for wall in walls for f, _ in tree.overlap(wall) for v in faces[f]}
        for wall in walls:
            for i, p in enumerate(coords):
                loc, normal, _, dist = wall.find_nearest(p, 0.006)
                if loc is not None and (p - loc).dot(normal) < 0.0 and _is_inside(wall, p):
                    touching.add(i)
        if not touching:
            break
        for i in touching:
            inward[i] += step
        for _ in range(2):
            inward = [max(d, 0.75 * sum(inward[k] for k in near) / len(near)) for d, near in zip(inward, neighbours)]
    else:
        raise RuntimeError(f"{hand_name} still clips in the idle grip")

    bones = obj.parent.pose.bones
    skin = {g.index: bones[g.name].matrix @ bones[g.name].bone.matrix_local.inverted() for g in obj.vertex_groups}
    for v, n, d in zip(mesh.vertices, normals, inward):
        if d > 0.0:
            total = sum(g.weight for g in v.groups)
            blend = sum((skin[g.group] * (g.weight / total) for g in v.groups), Matrix.Diagonal((0.0, 0.0, 0.0, 0.0)))
            v.co = v.co - blend.to_3x3().inverted() @ (n * d)
    mesh.update()
    print(f"[build_base_scene] {hand_name}: skin pressed by up to {max(inward) * 1000:.1f} mm at {sum(d > 0.0005 for d in inward)} vertices")


def _is_inside(tree: Any, point: Vector) -> bool:
    """Odd number of surface crossings along a ray, majority of three directions."""
    votes = 0
    for direction in (Vector((0.31, 0.17, 0.93)), Vector((-0.87, 0.41, 0.27)), Vector((0.23, -0.95, -0.19))):
        origin, crossings = point.copy(), 0
        while crossings < 32:
            loc, _, _, _ = tree.ray_cast(origin, direction, 1.0)
            if loc is None:
                break
            crossings += 1
            origin = loc + direction.normalized() * 1e-6
        votes += crossings % 2
    return votes >= 2


# ---------------------------------------------------------------------------
# Reference sockets, studio backdrop, lighting, and reload-safe cameras
# ---------------------------------------------------------------------------


def build_sockets(rig_obj: Any, collection: Any) -> dict[str, dict[str, Any]]:
    straight = Matrix.Identity(3)
    socket_defs = [
        ("socket_trigger", "wpn_trigger", Vector((0.0, 0.0478, -0.0135)), straight),  # front face, where the finger presses
        ("socket_grip", "wpn_root", grip_pt(0.0, 0.0, 0.052), _grip_rot_matrix()),
        ("socket_mag_well", "wpn_root", grip_pt(0.0, 0.0, 0.100), _grip_rot_matrix()),
        ("socket_mag_base", "wpn_mag", grip_pt(0.0, 0.0, MAG_S_BOTTOM), _grip_rot_matrix()),
        ("socket_slide_grab", "wpn_slide", Vector((0.0, -0.0175, 0.0355)), straight),
        ("socket_sight_rear", "wpn_slide", Vector((0.0, -0.031, SIGHT_TOP_Z)), straight),
        ("socket_sight_front", "wpn_slide", Vector((0.0, 0.119, SIGHT_TOP_Z)), straight),
    ]
    bpy.context.view_layer.update()
    manifest_sockets: dict[str, dict[str, Any]] = {}
    for sname, bone_name, world_pos, world_rot3 in socket_defs:
        empty = bpy.data.objects.new(sname, None)
        empty.empty_display_type = "ARROWS"
        empty.empty_display_size = 0.025
        # Keep visible until AFTER view_layer.update() so matrix_world evaluates cleanly!
        empty.hide_viewport = False
        empty.hide_render = False
        collection.objects.link(empty)

        pbone = rig_obj.pose.bones[bone_name]
        bone_world = rig_obj.matrix_world @ pbone.matrix
        bone_tail_world = bone_world @ Matrix.Translation((0.0, pbone.length, 0.0))

        desired_world = Matrix.Translation(world_pos) @ world_rot3.to_4x4()
        empty.parent = rig_obj
        empty.parent_type = "BONE"
        empty.parent_bone = bone_name
        empty.matrix_parent_inverse = bone_tail_world.inverted()
        empty.matrix_basis = desired_world
        _lock_obj_scale(empty)

        bpy.context.view_layer.update()
        eval_pos = empty.matrix_world.translation.copy()
        eval_quat = empty.matrix_world.to_quaternion()
        bone_local_offset = bone_world.inverted() @ empty.matrix_world

        # Now hide socket in viewport & render per spec
        empty.hide_viewport = True
        empty.hide_render = True

        manifest_sockets[sname] = {
            "parent_bone": bone_name,
            "world_pos": [round(float(v), 5) for v in eval_pos],
            "world_rot_quat_wxyz": [round(float(v), 6) for v in (eval_quat.w, eval_quat.x, eval_quat.y, eval_quat.z)],
            "bone_local_matrix": [[round(float(c), 6) for c in row] for row in bone_local_offset],
            "hide_viewport": True,
            "hide_render": True,
        }
    return manifest_sockets


def build_studio_environment(scene: Any, collection: Any, mat_reg: dict[str, dict[str, Any]]) -> None:
    world = bpy.data.worlds.new("FPSBenchWorld")
    scene.world = world
    world.use_nodes = True
    bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
    if bg is None:
        raise RuntimeError("Background node missing in world.")
    bg.inputs["Color"].default_value = _srgb_hex_to_linear("#647080")
    bg.inputs["Strength"].default_value = 0.90

    # Matte reference floor far below reload drop zone (z = -0.46 m)
    mat_floor = make_matte_material("Mat_Studio_Floor", "#4B5563", roughness=0.92, specular_ior=0.10, material_registry=mat_reg)
    mat_grid = make_matte_material("Mat_Studio_Grid", "#3B4452", roughness=0.92, specular_ior=0.10, material_registry=mat_reg)

    bm = bmesh.new()
    _bm_add_box(bm, (3.2, 3.2, 0.01), Matrix.Translation((0.0, 0.25, -0.465)), mat_idx=0)
    for i in range(-6, 7):
        off = i * 0.20
        _bm_add_box(bm, (2.6, 0.003, 0.0015), Matrix.Translation((0.0, 0.25 + off, -0.459)), mat_idx=1)
        _bm_add_box(bm, (0.003, 2.6, 0.0015), Matrix.Translation((off, 0.25, -0.459)), mat_idx=1)
    mesh = bpy.data.meshes.new("env_studio_floor")
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat_floor)
    mesh.materials.append(mat_grid)
    floor_obj = bpy.data.objects.new("env_studio_floor", mesh)
    collection.objects.link(floor_obj)
    _lock_obj_scale(floor_obj)

    def add_area_light(
        name: str,
        loc: tuple[float, float, float],
        target: tuple[float, float, float],
        energy: float,
        size: float,
        color: tuple[float, float, float],
    ) -> None:
        ldata = bpy.data.lights.new(name=name, type="AREA")
        ldata.energy = energy
        ldata.size = size
        ldata.color = color
        lobj = bpy.data.objects.new(name, ldata)
        collection.objects.link(lobj)
        lobj.location = Vector(loc)
        _look_at(lobj, Vector(target))
        _lock_obj_scale(lobj)

    add_area_light("light_key", (0.95, -0.55, 0.22), (0.0, 0.02, -0.05), energy=14.0, size=1.4, color=(1.0, 0.98, 0.95))
    add_area_light("light_fill", (-1.05, -0.45, 0.08), (0.0, 0.02, -0.05), energy=12.0, size=1.6, color=(0.90, 0.94, 1.0))
    add_area_light("light_rim", (0.15, 0.95, 0.35), (0.0, 0.02, -0.04), energy=10.0, size=1.2, color=(1.0, 1.0, 1.0))


def _create_camera(
    name: str,
    location: tuple[float, float, float],
    target: tuple[float, float, float],
    collection: Any,
    fov_deg: float | None = None,
    lens_mm: float | None = None,
) -> Any:
    cdata = bpy.data.cameras.new(name)
    cdata.clip_start = 0.01
    cdata.clip_end = 50.0
    cdata.sensor_fit = "HORIZONTAL"
    cdata.sensor_width = 36.0
    if fov_deg is not None:
        cdata.lens_unit = "FOV"
        cdata.angle = math.radians(fov_deg)
    elif lens_mm is not None:
        cdata.lens_unit = "MILLIMETERS"
        cdata.lens = lens_mm
    cobj = bpy.data.objects.new(name, cdata)
    collection.objects.link(cobj)
    cobj.location = Vector(location)
    _look_at(cobj, Vector(target))
    _lock_obj_scale(cobj)
    return cobj


# Natural hip-fire viewmodel composition for cam_fps. The camera sits ~10 cm left of
# and ~8 cm above the bore line and pitches down only ~10.7 deg, so the pistol lands
# slightly right of centre in the lower half of the frame, the screen centre (crosshair)
# stays on open background, and the forearms enter from the bottom edge.
FPS_CAM_LOCATION = (-0.100, -0.410, 0.080)
FPS_CAM_TARGET = (-0.095, 0.600, -0.110)
FPS_CAM_FOV_DEG = 74.0
SIDE_CAM_LOCATION = (0.98, -0.01, -0.115)
SIDE_CAM_TARGET = (0.0, -0.01, -0.115)
SIDE_CAM_LENS_MM = 36.0

# cam_fps composition limits (NDC, 0..1 from bottom-left).
FPS_MIN_SLIDE_HEADROOM_NDC = 0.25  # free space above the slide top for Tier 2 recoil
FPS_WEAPON_CENTER_X_RANGE = (0.52, 0.75)  # "very slightly right of centre"
FPS_MAX_PITCH_DOWN_DEG = 12.0


def _ndc_box(scene: Any, cam: Any, pts: list[Any]) -> dict[str, float]:
    nds = [world_to_camera_view(scene, cam, p) for p in pts]
    return {
        "x_min": round(float(min(p.x for p in nds)), 4),
        "x_max": round(float(max(p.x for p in nds)), 4),
        "y_min": round(float(min(p.y for p in nds)), 4),
        "y_max": round(float(max(p.y for p in nds)), 4),
        "z_min": round(float(min(p.z for p in nds)), 4),
    }


def _mesh_world_corners(name: str) -> list[Any]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = bpy.data.objects[name].evaluated_get(depsgraph)
    return [eval_obj.matrix_world @ Vector(c) for c in eval_obj.bound_box]


def _fps_composition_report(scene: Any, cam: Any) -> dict[str, Any]:
    """Viewmodel readability checks for cam_fps (replaces the 1.5x mag-drop rule there)."""
    boxes = {
        "slide": _ndc_box(scene, cam, _mesh_world_corners("mesh_wpn_slide")),
        "frame": _ndc_box(scene, cam, _mesh_world_corners("mesh_wpn_frame")),
        "mag": _ndc_box(scene, cam, _mesh_world_corners("mesh_wpn_mag")),
    }

    def inside(b: dict[str, float], m: float = 0.02) -> bool:
        return m <= b["x_min"] and b["x_max"] <= 1.0 - m and m <= b["y_min"] and b["y_max"] <= 1.0 - m and b["z_min"] > 0.0

    weapon_x = 0.5 * (min(b["x_min"] for b in boxes.values()) + max(b["x_max"] for b in boxes.values()))
    headroom = 1.0 - boxes["slide"]["y_max"]
    mag = boxes["mag"]
    center_on_mag = mag["x_min"] <= 0.5 <= mag["x_max"] and mag["y_min"] <= 0.5 <= mag["y_max"]
    fwd = cam.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))
    pitch_deg = math.degrees(math.asin(max(-1.0, min(1.0, fwd.z))))
    checks = {
        "weapon_fully_visible": all(inside(b) for b in boxes.values()),
        "slide_headroom_ok": headroom >= FPS_MIN_SLIDE_HEADROOM_NDC,
        "weapon_right_of_center": FPS_WEAPON_CENTER_X_RANGE[0] <= weapon_x <= FPS_WEAPON_CENTER_X_RANGE[1],
        "crosshair_clear_of_mag": not center_on_mag,
        "near_horizontal": -FPS_MAX_PITCH_DOWN_DEG <= pitch_deg <= 0.5,
    }
    return {
        "mesh_ndc": boxes,
        "weapon_center_x_ndc": round(weapon_x, 4),
        "slide_headroom_ndc": round(headroom, 4),
        "pitch_deg": round(pitch_deg, 3),
        "checks": checks,
        "ok": all(checks.values()),
    }


def build_cameras_and_check_framing(scene: Any, collection: Any) -> dict[str, Any]:
    cam_fps = _create_camera(
        FPS_CAM_NAME,
        location=FPS_CAM_LOCATION,
        target=FPS_CAM_TARGET,
        collection=collection,
        fov_deg=FPS_CAM_FOV_DEG,
    )
    cam_side = _create_camera(
        SIDE_CAM_NAME,
        location=SIDE_CAM_LOCATION,
        target=SIDE_CAM_TARGET,
        collection=collection,
        lens_mm=SIDE_CAM_LENS_MM,
    )
    scene.camera = cam_fps
    bpy.context.view_layer.update()

    mag_bottom_corner = grip_pt(0.0, -0.023, MAG_S_BOTTOM)
    idle_probes = {
        "sights_top_rear": Vector((0.0, -0.031, 0.059)),
        "sights_top_front": Vector((0.0, 0.119, 0.059)),
        "muzzle_tip": Vector((0.0, 0.133, 0.036)),
        "mag_bottom_seated": grip_pt(0.0, 0.0, MAG_S_BOTTOM),
    }
    reload_probes = {
        "mag_drop_1_0x": grip_pt(0.0, 0.0, MAG_S_BOTTOM + 1.0 * L_MAG),
        "mag_drop_1_5x": grip_pt(0.0, 0.0, MAG_S_BOTTOM + 1.5 * L_MAG),
        "mag_drop_1_5x_rear_corner": mag_bottom_corner + _grip_basis()[3] * (1.5 * L_MAG),
    }
    # cam_side must show the full 1.5x magazine drop; cam_fps is a viewmodel camera
    # where the dropped mag naturally leaves the bottom edge, so it is judged on
    # weapon readability + recoil headroom instead.
    required = {
        FPS_CAM_NAME: set(idle_probes),
        SIDE_CAM_NAME: set(idle_probes) | set(reload_probes),
    }
    probe_points = {**idle_probes, **reload_probes}

    report: dict[str, Any] = {}
    for cam in (cam_fps, cam_side):
        pts_ndc: dict[str, dict[str, Any]] = {}
        for pname, pt in probe_points.items():
            ndc = world_to_camera_view(scene, cam, pt)
            in_bounds = 0.03 <= ndc.x <= 0.97 and 0.03 <= ndc.y <= 0.97 and ndc.z > 0.0
            pts_ndc[pname] = {
                "x": round(float(ndc.x), 4),
                "y": round(float(ndc.y), 4),
                "z_depth": round(float(ndc.z), 4),
                "in_frame": in_bounds,
                "required": pname in required[cam.name],
            }
        y_mag = pts_ndc["mag_bottom_seated"]["y"]
        y_drop = pts_ndc["mag_drop_1_5x_rear_corner"]["y"]
        all_in = all(p["in_frame"] for p in pts_ndc.values() if p["required"])
        entry: dict[str, Any] = {
            "location": [round(float(v), 4) for v in cam.location],
            "rotation_euler_rad": [round(float(v), 5) for v in cam.rotation_euler],
            "lens_unit": cam.data.lens_unit,
            "lens_mm": round(float(cam.data.lens), 3),
            "fov_x_deg": round(math.degrees(float(cam.data.angle_x)), 3),
            "sensor_fit": cam.data.sensor_fit,
            "sensor_width": round(float(cam.data.sensor_width), 3),
            "clip_start": round(float(cam.data.clip_start), 4),
            "clip_end": round(float(cam.data.clip_end), 4),
            "points_ndc": pts_ndc,
            "all_probes_in_frame": all_in,
            "clearance_1_5x_visible": bool(y_drop >= 0.03),
            "vertical_span_mag_to_1_5x": round(float(y_mag - y_drop), 4),
        }
        if cam.name == FPS_CAM_NAME:
            comp = _fps_composition_report(scene, cam)
            entry["fps_composition"] = comp
            entry["all_probes_in_frame"] = all_in and comp["ok"]
        report[cam.name] = entry
    return report


# ---------------------------------------------------------------------------
# Deterministic BVHTree collision audit & complete anti-cheat manifest
# ---------------------------------------------------------------------------


def _eval_world_bvh(obj: Any, depsgraph: Any) -> Any:
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.transform(bm, matrix=eval_obj.matrix_world, verts=bm.verts)
    bvh = BVHTree.FromBMesh(bm)
    bm.free()
    eval_obj.to_mesh_clear()
    return bvh


def check_all_collisions(scene: Any, frame: int = 1) -> dict[str, int]:
    scene.frame_set(frame)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    all_names = list(WEAPON_MESH_NAMES) + list(HAND_MESH_NAMES)
    bvhs = {name: _eval_world_bvh(bpy.data.objects[name], depsgraph) for name in all_names}
    overlaps: dict[str, int] = {}
    for i in range(len(all_names)):
        for j in range(i + 1, len(all_names)):
            a, b = all_names[i], all_names[j]
            hits = bvhs[a].overlap(bvhs[b])
            overlaps[f"{a}__{b}"] = len(hits)
    return overlaps


def compute_weapon_length(scene: Any) -> float:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    ys: list[float] = []
    for name in WEAPON_MESH_NAMES:
        obj = bpy.data.objects[name].evaluated_get(depsgraph)
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            ys.append(wc.y)
    return round(float(max(ys) - min(ys)), 5)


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


def _serialize_constraint(con: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": con.name,
        "type": con.type,
        "owner_space": con.owner_space,
        "influence": round(float(con.influence), 5),
    }
    if con.type == "LIMIT_ROTATION":
        data.update(
            {
                "use_transform_limit": bool(con.use_transform_limit),
                "limits_rad": {
                    "x": [round(float(con.min_x), 6), round(float(con.max_x), 6)],
                    "y": [round(float(con.min_y), 6), round(float(con.max_y), 6)],
                    "z": [round(float(con.min_z), 6), round(float(con.max_z), 6)],
                },
            }
        )
    elif con.type == "LIMIT_LOCATION":
        data.update(
            {
                "use_transform_limit": bool(con.use_transform_limit),
                "limits_m": {
                    "x": [round(float(con.min_x), 6), round(float(con.max_x), 6)],
                    "y": [round(float(con.min_y), 6), round(float(con.max_y), 6)],
                    "z": [round(float(con.min_z), 6), round(float(con.max_z), 6)],
                },
            }
        )
    elif con.type == "CHILD_OF":
        data.update(
            {
                "target": con.target.name if con.target else None,
                "subtarget": con.subtarget,
                "target_space": con.target_space,
                "use_scale": [bool(con.use_scale_x), bool(con.use_scale_y), bool(con.use_scale_z)],
            }
        )
    elif con.type == "DAMPED_TRACK":
        data.update(
            {
                "target": con.target.name if con.target else None,
                "subtarget": con.subtarget,
                "track_axis": con.track_axis,
            }
        )
    return data


def collect_solids(rig_obj: Any) -> list[dict[str, Any]]:
    """The pistol as closed convex solids, each as planes (normal, offset) in the rest space of its bone.

    The grader measures how deep a hand sinks into them. The hollow grip and the hollow slide count as
    filled, because no hand may be inside them either. The magazine is tested against the real walls.
    """
    def name_of(mesh_name: str, lo: Any, hi: Any) -> str | None:
        if mesh_name == "mesh_wpn_trigger":
            return "trigger"
        if mesh_name == "mesh_wpn_mag":
            return "mag_body" if hi.z > -0.05 else "mag_base"
        if mesh_name == "mesh_wpn_slide":
            if hi.z > 0.054:
                return "sight_front" if lo.y > 0.0 else ("sight_rear_left" if hi.x < 0.0 else "sight_rear_right")
            return "slide" if hi.y - lo.y > 0.1 else None  # the serrations are only decoration
        if lo.z > 0.025:
            return "barrel"
        if hi.y - lo.y > 0.15:
            return "receiver"
        if lo.y > 0.06:
            return "guard_front"
        return "guard_bottom" if hi.z < -0.02 else "grip"

    solids: list[dict[str, Any]] = []
    for mesh_name in WEAPON_MESH_NAMES:
        obj = bpy.data.objects[mesh_name]
        bone = obj.vertex_groups[0].name
        parts: dict[str, list[Any]] = {}
        for island in _mesh_islands(obj.data):
            lo, hi = (Vector([pick(co[i] for co in island) for i in range(3)]) for pick in (min, max))
            part = name_of(mesh_name, lo, hi)
            if part:
                parts.setdefault(part, []).extend(island)
            if part == "grip":
                parts[f"magwell_wall_{len(parts)}"] = island
        to_bone = rig_obj.data.bones[bone].matrix_local.inverted()
        for part, points in parts.items():
            bm = bmesh.new()
            for co in points:
                bm.verts.new(to_bone @ co)
            bmesh.ops.convex_hull(bm, input=bm.verts[:])
            planes = sorted({(*(round(float(c), 5) for c in f.normal), round(float(f.normal.dot(f.verts[0].co)), 6)) for f in bm.faces if f.calc_area() > 1e-10})
            corners = sorted({tuple(round(float(c), 6) for c in v.co) for v in bm.verts if v.link_faces})
            bm.free()
            solids.append({"name": part, "mesh": mesh_name, "bone": bone, "planes": planes, "corners": corners})
    return solids


def collect_hand_regions(rig_obj: Any, hand: dict[str, Any]) -> dict[str, list[int]]:
    """Vertices of the palm and of the finger pads, the same for both hands."""
    normals = bpy.data.objects["mesh_hand_R"].data.vertices
    regions: dict[str, list[int]] = {}
    for i, weights in enumerate(hand["weights"]):
        bone = max(weights, key=weights.get)
        if bone == "forearm":
            continue
        towards_palm = rig_obj.data.bones[f"{bone}.R"].z_axis.dot(normals[i].normal)
        if towards_palm > 0.5:
            regions.setdefault("palm" if bone == "hand_ik" else bone.split("_")[0], []).append(i)
    return regions


def _mesh_islands(mesh: Any) -> list[list[Any]]:
    """Vertex positions of the separate parts of a mesh, in the order they were added."""
    owner = list(range(len(mesh.vertices)))

    def find(i: int) -> int:
        while owner[i] != i:
            i = owner[i]
        return i

    for e in mesh.edges:
        a, b = sorted((find(e.vertices[0]), find(e.vertices[1])))
        owner[b] = a
    groups: dict[int, list[Any]] = {}
    for i, v in enumerate(mesh.vertices):
        groups.setdefault(find(i), []).append(v.co.copy())
    return [groups[k] for k in sorted(groups)]


def save_blend(path: Path) -> None:
    """Save without the machine's own folders, which Blender stores with the interface."""
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=False)
    data = path.read_bytes()
    for home in {str(Path.home()), Path.home().as_posix()}:
        for text in {home, home.replace("\\", "\\\\")}:
            data = data.replace(text.encode(), b"." * len(text.encode()))
    path.write_bytes(data)


def collect_manifest(
    scene: Any,
    rig_obj: Any,
    sockets: dict[str, dict[str, Any]],
    framing: dict[str, Any],
    collisions: dict[str, int],
    true_rolls: dict[str, float],
    mat_reg: dict[str, dict[str, Any]],
    hand_regions: dict[str, list[int]],
) -> dict[str, Any]:
    meshes_info: dict[str, Any] = {}
    for name in list(WEAPON_MESH_NAMES) + list(HAND_MESH_NAMES):
        obj = bpy.data.objects[name]
        v_hash, vg_hash = _mesh_hashes(obj)
        meshes_info[name] = {
            "vertex_count": len(obj.data.vertices),
            "polygon_count": len(obj.data.polygons),
            "vertices_sha256": v_hash,
            "vg_weights_sha256": vg_hash,
            "materials": [m.name if m else None for m in obj.data.materials],
            "scale": [round(float(v), 5) for v in obj.scale],
            "lock_scale": [bool(v) for v in obj.lock_scale],
        }

    bones_info: dict[str, Any] = {}
    for b in rig_obj.data.bones:
        pb = rig_obj.pose.bones[b.name]
        bones_info[b.name] = {
            "parent": b.parent.name if b.parent else None,
            "use_deform": bool(b.use_deform),
            "use_connect": bool(b.use_connect),
            "length": round(float(b.length), 6),
            "true_roll_rad": true_rolls.get(b.name, 0.0),
            "head_rest": [round(float(v), 5) for v in b.head_local],
            "tail_rest": [round(float(v), 5) for v in b.tail_local],
            "matrix_local": [[round(float(c), 6) for c in row] for row in b.matrix_local],
            "rotation_mode": pb.rotation_mode,
            "lock_location": [bool(v) for v in pb.lock_location],
            "lock_rotation": [bool(v) for v in pb.lock_rotation],
            "lock_scale": [bool(v) for v in pb.lock_scale],
            "idle_rot_xyz_deg": [round(math.degrees(float(a)), 3) for a in pb.rotation_euler],
            "constraints": [_serialize_constraint(c) for c in pb.constraints],
        }

    _, _, _, mag_axis = _grip_basis()
    return {
        "schema": "fps_animbench_scene_manifest_v3",
        "blender_version": bpy.app.version_string,
        "animation": {
            "frame_start": int(scene.frame_start),
            "frame_end": int(scene.frame_end),
            "frame_current": int(scene.frame_current),
            "fps": int(scene.render.fps),
            "resolution_x": int(scene.render.resolution_x),
            "resolution_y": int(scene.render.resolution_y),
        },
        "units": {
            "system": scene.unit_settings.system,
            "scale_length": scene.unit_settings.scale_length,
            "pistol_length_m": compute_weapon_length(scene),
            "mag_length_m": round(L_MAG, 5),
            "mag_axis_world": [round(float(v), 6) for v in mag_axis],
            "mag_rake_deg": RAKE_DEG,
        },
        "armature": ARMATURE_NAME,
        "armature_matrix_world": [[round(float(c), 6) for c in row] for row in rig_obj.matrix_world],
        "grip_pose": {b.name: [[round(float(c), 6) for c in row] for row in rig_obj.pose.bones[b.name].matrix] for b in rig_obj.data.bones},
        "solids": collect_solids(rig_obj),
        "hand_regions": hand_regions,
        "materials": mat_reg,
        "meshes": meshes_info,
        "bone_count": len(bones_info),
        "bones": bones_info,
        "sockets": sockets,
        "camera_framing_idle": framing,
        "idle_bvh_collisions": collisions,
        "idle_total_collisions": sum(collisions.values()),
    }


def blender_main(args: argparse.Namespace) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    scene.render.fps = 30
    scene.frame_start = 1
    scene.frame_end = 60

    import addon_utils

    loaded, _ = addon_utils.check("cycles")
    if not loaded:
        bpy.ops.preferences.addon_enable(module="cycles")
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.threads_mode = "AUTO"
    scene.cycles.samples = 24
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.04
    scene.cycles.max_bounces = 2
    scene.cycles.diffuse_bounces = 1
    scene.cycles.glossy_bounces = 1
    scene.cycles.transmission_bounces = 0
    scene.cycles.volume_bounces = 0
    scene.cycles.transparent_max_bounces = 2
    scene.cycles.use_denoising = False
    scene.render.resolution_x = 640
    scene.render.resolution_y = 360
    scene.render.resolution_percentage = 100
    scene.display_settings.display_device = "sRGB"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0

    col_rig = bpy.data.collections.new("Rig_And_Meshes")
    col_env = bpy.data.collections.new("Studio_Env")
    col_sock = bpy.data.collections.new("Sockets")
    scene.collection.children.link(col_rig)
    scene.collection.children.link(col_env)
    scene.collection.children.link(col_sock)

    mat_reg: dict[str, dict[str, Any]] = {}
    grip = json.loads(HAND_GRIP.read_text(encoding="utf-8"))
    hand = load_hand_asset()
    hands = {"R": place_hand(hand, grip["right"], "R"), "L": place_hand(hand, grip["left"], "L")}
    rig_obj, true_rolls = build_armature(col_rig, hands)
    build_weapon_meshes(rig_obj, col_rig, mat_reg)
    build_hand_meshes(rig_obj, hands, col_rig, mat_reg)
    sockets = build_sockets(rig_obj, col_sock)
    build_studio_environment(scene, col_env, mat_reg)
    framing = build_cameras_and_check_framing(scene, col_env)

    collisions = check_all_collisions(scene, frame=1)
    total_hits = sum(collisions.values())
    manifest = collect_manifest(scene, rig_obj, sockets, framing, collisions, true_rolls, mat_reg, collect_hand_regions(rig_obj, hand))

    out_blend = Path(args.out).resolve()
    save_blend(out_blend)

    out_manifest = Path(args.manifest).resolve()
    out_manifest.parent.mkdir(parents=True, exist_ok=True)
    with open(out_manifest, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(manifest, separators=(",", ":")) + "\n")

    print(
        f"[build_base_scene] Saved {out_blend} | pistol={manifest['units']['pistol_length_m']:.4f}m | "
        f"mag={manifest['units']['mag_length_m']:.4f}m | bones={manifest['bone_count']} | "
        f"idle_collisions={total_hits}"
    )
    if total_hits > 0:
        for pair, count in collisions.items():
            if count > 0:
                print(f"  [COLLISION] {pair}: {count} overlapping polygon pairs")
        if not args.allow_collisions:
            raise RuntimeError(f"Idle pose has {total_hits} BVH collision pair(s)!")

    for cam_name, cinfo in framing.items():
        if not cinfo["all_probes_in_frame"]:
            raise RuntimeError(f"Camera '{cam_name}' failed reload framing check: {cinfo}")


def wrapper_main(args: argparse.Namespace) -> None:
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
        "--out",
        str(Path(args.out).resolve()),
        "--manifest",
        str(Path(args.manifest).resolve()),
    ]
    if args.allow_collisions:
        cmd.append("--allow-collisions")
    subprocess.run(cmd, check=True)


def main() -> None:
    args = parse_args()
    if INSIDE_BLENDER:
        blender_main(args)
    else:
        wrapper_main(args)


if __name__ == "__main__":
    main()
