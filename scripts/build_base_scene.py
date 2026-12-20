#!/usr/bin/env python3
"""Build the canonical FPS-AnimBench base scene (`environment/scene.blend`).

Generates a 100% procedural, CC0-clean, real-metric (~0.20 m pistol) scene:
- Unified armature `FPS_Rig` with API-friendly bone names:
    wpn_root -> wpn_slide, wpn_mag (with Child Of -> hand_ik.L), wpn_trigger
    hand_ik.L/R -> forearm.L/R + thumb/index/middle/ring/pinky_01..03.L/R
    elbow_anchor.L/R (use_deform=False, off-screen DAMPED_TRACK targets)
- Finger flexion: all 30 finger bones flex around local +X (inward palmar curl)
  with realistic LOCAL LIMIT_ROTATION constraints. `*_02`/`*_03` lock Y and Z;
  `*_01` allows small realistic Z splay (+/-12 deg fingers, +/-25 deg thumb).
  Frame 1 idle pose sets rot_y == 0 and rot_z == 0 on all 30 finger bones.
- Hidden reference sockets (bone-parented Empties, world poses captured prior
  to hiding in viewport/render):
    socket_trigger, socket_grip, socket_mag_well, socket_slide_grab
- Matte anti-blowout materials differentiating pistol mechanics, warm (R) vs
  cool (L) hands/cuffs, and 3-step phalanx shading.
- Fixed cameras: `cam_fps` (74 deg H-FOV hip-fire viewmodel, pistol slightly right of
  centre with recoil headroom above the slide) and `cam_side` (perpendicular, keeps
  >= 1.5x magazine length clearance below the seated magazine bottom).
- Zero BVHTree mesh collisions across all hand/weapon pairs in Frame 1 idle pose.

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


def _bm_add_bridge_between(
    bm: Any,
    p0: Vector,
    p1: Vector,
    size_xz: tuple[float, float],
    mat_idx: int = 0,
    bevel_width: float = 0.0012,
) -> list[Any]:
    """Create a beveled box spanning cleanly from point p0 to point p1 (along local +Y)."""
    vec = p1 - p0
    length = max(vec.length, 0.004)
    mid = 0.5 * (p0 + p1)
    rot = vec.normalized().to_track_quat("Y", "Z").to_matrix().to_4x4()
    return _bm_add_box(bm, (size_xz[0], length, size_xz[1]), Matrix.Translation(mid) @ rot, mat_idx=mat_idx, bevel_width=bevel_width)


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


def _finger_specs() -> dict[str, dict[str, Any]]:
    """Define finger knuckle rest positions, phalanx lengths, curl dir, and idle local-X angles.

    Every finger extends straight along its local rest vector when pose rotations are (0, 0, 0).
    In Pose Mode (Frame 1 idle), every finger bone bends purely around local +X (rot_y == 0, rot_z == 0).
    """
    return {
        # --- RIGHT HAND (firing hand, inner grip wrap, index straight along frame) ---
        "thumb.R": {
            "side": "R",
            "hand_bone": "hand_ik.R",
            "base": grip_pt(0.0305, -0.017, 0.020),
            "dir": Vector((0.0, 0.94, 0.34)).normalized(),
            "curl_dir": Vector((-1.0, 0.0, 0.0)),
            "lengths": (0.022, 0.019, 0.015),
            "radii": ((0.0058, 0.0062), (0.0052, 0.0056), (0.0046, 0.0049)),
            "idle_deg": (3.0, 2.0, 2.0),
        },
        "index.R": {
            "side": "R",
            "hand_bone": "hand_ik.R",
            # Straight along right side of receiver (clear trigger discipline!)
            "base": Vector((0.0235, 0.012, -0.006)),
            "dir": Vector((0.0, 1.0, 0.0)).normalized(),
            "curl_dir": Vector((-1.0, 0.0, 0.0)),
            "lengths": (0.030, 0.022, 0.017),
            "radii": ((0.0053, 0.0059), (0.0048, 0.0054), (0.0042, 0.0046)),
            "idle_deg": (2.0, 2.0, 1.0),
        },
        "middle.R": {
            "side": "R",
            "hand_bone": "hand_ik.R",
            "base": grip_pt(0.024, 0.034, 0.043),
            "dir": _grip_basis()[2],  # +GRIP_FWD
            "curl_dir": Vector((-1.0, 0.0, 0.0)),
            "lengths": (0.029, 0.016, 0.012),
            "radii": ((0.0050, 0.0056), (0.0046, 0.0051), (0.0040, 0.0044)),
            "idle_deg": (66.0, 34.0, 20.0),
        },
        "ring.R": {
            "side": "R",
            "hand_bone": "hand_ik.R",
            "base": grip_pt(0.024, 0.034, 0.060),
            "dir": _grip_basis()[2],
            "curl_dir": Vector((-1.0, 0.0, 0.0)),
            "lengths": (0.028, 0.015, 0.011),
            "radii": ((0.0048, 0.0054), (0.0044, 0.0049), (0.0038, 0.0042)),
            "idle_deg": (66.0, 34.0, 20.0),
        },
        "pinky.R": {
            "side": "R",
            "hand_bone": "hand_ik.R",
            "base": grip_pt(0.0235, 0.034, 0.077),
            "dir": _grip_basis()[2],
            "curl_dir": Vector((-1.0, 0.0, 0.0)),
            "lengths": (0.025, 0.014, 0.010),
            "radii": ((0.0044, 0.0050), (0.0040, 0.0045), (0.0036, 0.0040)),
            "idle_deg": (66.0, 32.0, 20.0),
        },
        # --- LEFT HAND (support hand, thumbs-forward outer layer around right fingers) ---
        "thumb.L": {
            "side": "L",
            "hand_bone": "hand_ik.L",
            # Extended forward cleanly along left side of frame (below slide)
            "base": Vector((-0.0285, 0.006, 0.008)),
            "dir": Vector((0.0, 1.0, 0.0)).normalized(),
            "curl_dir": Vector((1.0, 0.0, 0.0)),
            "lengths": (0.024, 0.021, 0.016),
            "radii": ((0.0056, 0.0062), (0.0050, 0.0055), (0.0044, 0.0048)),
            "idle_deg": (2.0, 2.0, 1.0),
        },
        "index.L": {
            "side": "L",
            "hand_bone": "hand_ik.L",
            "base": grip_pt(-0.0365, 0.055, 0.036),
            "dir": _grip_basis()[2],
            "curl_dir": Vector((1.0, 0.0, 0.0)),
            "lengths": (0.036, 0.020, 0.015),
            "radii": ((0.0048, 0.0054), (0.0044, 0.0049), (0.0038, 0.0043)),
            "idle_deg": (68.0, 36.0, 22.0),
        },
        "middle.L": {
            "side": "L",
            "hand_bone": "hand_ik.L",
            "base": grip_pt(-0.0365, 0.056, 0.0525),
            "dir": _grip_basis()[2],
            "curl_dir": Vector((1.0, 0.0, 0.0)),
            "lengths": (0.038, 0.021, 0.015),
            "radii": ((0.0048, 0.0054), (0.0044, 0.0049), (0.0038, 0.0043)),
            "idle_deg": (68.0, 36.0, 22.0),
        },
        "ring.L": {
            "side": "L",
            "hand_bone": "hand_ik.L",
            "base": grip_pt(-0.0365, 0.056, 0.069),
            "dir": _grip_basis()[2],
            "curl_dir": Vector((1.0, 0.0, 0.0)),
            "lengths": (0.036, 0.019, 0.014),
            "radii": ((0.0046, 0.0052), (0.0042, 0.0047), (0.0036, 0.0041)),
            "idle_deg": (68.0, 36.0, 22.0),
        },
        "pinky.L": {
            "side": "L",
            "hand_bone": "hand_ik.L",
            "base": grip_pt(-0.0355, 0.055, 0.085),
            "dir": _grip_basis()[2],
            "curl_dir": Vector((1.0, 0.0, 0.0)),
            "lengths": (0.031, 0.018, 0.013),
            "radii": ((0.0042, 0.0048), (0.0038, 0.0043), (0.0034, 0.0038)),
            "idle_deg": (68.0, 34.0, 20.0),
        },
    }


def build_armature(
    scene: Any,
    collection: Any,
) -> tuple[Any, dict[str, dict[str, Any]], dict[str, Any], dict[str, float]]:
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
    b_wpn_mag = eb.new("wpn_mag")
    b_wpn_mag.parent = b_wpn_root
    b_wpn_mag.head = mag_head
    b_wpn_mag.tail = mag_tail
    b_wpn_mag.align_roll(_grip_basis()[2])

    # wpn_trigger: head at trigger pivot, tail straight down, +Z rearward-axis so +X pulls trigger rearward
    b_wpn_trig = eb.new("wpn_trigger")
    b_wpn_trig.parent = b_wpn_root
    b_wpn_trig.head = Vector((0.0, 0.045, -0.002))
    b_wpn_trig.tail = Vector((0.0, 0.045, -0.022))
    b_wpn_trig.align_roll(Vector((0.0, -1.0, 0.0)))

    # --- Hand IK & forearm bones ---
    hand_r_head = grip_pt(0.030, -0.040, 0.052)
    hand_r_tail = grip_pt(0.030, 0.004, 0.052)
    b_hand_r = eb.new("hand_ik.R")
    b_hand_r.head = hand_r_head
    b_hand_r.tail = hand_r_tail
    b_hand_r.align_roll(Vector((-1.0, 0.0, 0.0)))

    hand_l_head = grip_pt(-0.042, -0.036, 0.058)
    hand_l_tail = grip_pt(-0.042, 0.008, 0.058)
    b_hand_l = eb.new("hand_ik.L")
    b_hand_l.head = hand_l_head
    b_hand_l.tail = hand_l_tail
    b_hand_l.align_roll(Vector((1.0, 0.0, 0.0)))

    # Push elbow anchors far back & low as off-screen DAMPED_TRACK targets (mesh stays human ~0.27 m!)
    elbow_r_pos = Vector((0.30, -0.58, -0.34))
    elbow_l_pos = Vector((-0.30, -0.58, -0.34))

    b_elbow_r = eb.new("elbow_anchor.R")
    b_elbow_r.head = elbow_r_pos
    b_elbow_r.tail = elbow_r_pos + Vector((0.0, -0.05, 0.0))
    b_elbow_r.use_deform = False

    b_elbow_l = eb.new("elbow_anchor.L")
    b_elbow_l.head = elbow_l_pos
    b_elbow_l.tail = elbow_l_pos + Vector((0.0, -0.05, 0.0))
    b_elbow_l.use_deform = False

    # Forearms: realistic human length (0.27 m) pointing toward off-screen elbow_anchor
    forearm_len = 0.270
    fa_r_dir = (elbow_r_pos - hand_r_head).normalized()
    forearm_r_head = hand_r_head + fa_r_dir * 0.012
    forearm_r_tail = forearm_r_head + fa_r_dir * forearm_len
    b_forearm_r = eb.new("forearm.R")
    b_forearm_r.parent = b_hand_r
    b_forearm_r.head = forearm_r_head
    b_forearm_r.tail = forearm_r_tail
    b_forearm_r.align_roll(Vector((0.0, 0.0, 1.0)))

    fa_l_dir = (elbow_l_pos - hand_l_head).normalized()
    forearm_l_head = hand_l_head + fa_l_dir * 0.012
    forearm_l_tail = forearm_l_head + fa_l_dir * forearm_len
    b_forearm_l = eb.new("forearm.L")
    b_forearm_l.parent = b_hand_l
    b_forearm_l.head = forearm_l_head
    b_forearm_l.tail = forearm_l_tail
    b_forearm_l.align_roll(Vector((0.0, 0.0, 1.0)))

    # --- 30 finger bones (straight rest pose, local +Z = inward palmar curl dir) ---
    finger_specs = _finger_specs()
    bone_rest_info: dict[str, dict[str, Any]] = {}

    for key, spec in finger_specs.items():
        fname, side = key.split(".")
        parent_eb = eb[spec["hand_bone"]]
        cur_head = spec["base"].copy()
        direction = spec["dir"].normalized()
        curl_dir = spec["curl_dir"].normalized()
        for idx in range(3):
            bname = f"{fname}_{idx + 1:02d}.{side}"
            length = spec["lengths"][idx]
            cur_tail = cur_head + direction * length
            fb = eb.new(bname)
            fb.parent = parent_eb
            fb.use_connect = idx > 0
            fb.head = cur_head
            fb.tail = cur_tail
            fb.align_roll(curl_dir)
            bone_rest_info[bname] = {
                "head": cur_head.copy(),
                "tail": cur_tail.copy(),
                "dir": direction.copy(),
                "curl_dir": curl_dir.copy(),
                "radius": spec["radii"][idx],
                "length": length,
                "side": side,
                "finger": fname,
                "index": idx + 1,
                "idle_deg": spec["idle_deg"][idx],
                "z_axis": fb.z_axis.copy(),
                "x_axis": fb.x_axis.copy(),
                "matrix": fb.matrix.copy(),
            }
            parent_eb = fb
            cur_head = cur_tail

    true_rolls: dict[str, float] = {b.name: round(float(b.roll), 6) for b in eb}
    rig_frames = {
        "hand_ik.R": {"head": hand_r_head.copy(), "matrix": b_hand_r.matrix.copy()},
        "hand_ik.L": {"head": hand_l_head.copy(), "matrix": b_hand_l.matrix.copy()},
        "forearm.R": {"head": b_forearm_r.head.copy(), "tail": b_forearm_r.tail.copy(), "matrix": b_forearm_r.matrix.copy()},
        "forearm.L": {"head": b_forearm_l.head.copy(), "tail": b_forearm_l.tail.copy(), "matrix": b_forearm_l.matrix.copy()},
        "wpn_mag": {"head": mag_head.copy(), "tail": mag_tail.copy()},
    }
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

    # Magazine: pre-equipped Child Of constraint targeting hand_ik.L (POSE/POSE for rig-transform safety)
    pb_mag = pb["wpn_mag"]
    con_mag = pb_mag.constraints.new("CHILD_OF")
    con_mag.name = "ChildOf_hand_ik_L"
    con_mag.target = rig_obj
    con_mag.subtarget = "hand_ik.L"
    con_mag.owner_space = "POSE"
    con_mag.target_space = "POSE"
    con_mag.use_location_x = con_mag.use_location_y = con_mag.use_location_z = True
    con_mag.use_rotation_x = con_mag.use_rotation_y = con_mag.use_rotation_z = True
    con_mag.use_scale_x = con_mag.use_scale_y = con_mag.use_scale_z = False
    con_mag.influence = 0.0

    # Forearm tracking toward off-screen elbow anchors
    for side in ("R", "L"):
        pb_fa = pb[f"forearm.{side}"]
        pb_fa.lock_location = (True, True, True)
        dt = pb_fa.constraints.new("DAMPED_TRACK")
        dt.name = f"Track_Elbow_{side}"
        dt.target = rig_obj
        dt.subtarget = f"elbow_anchor.{side}"
        dt.track_axis = "TRACK_Y"

    # Finger local-X limits & Frame 1 neutral FPS idle curl (strictly Y=0, Z=0)
    for bname, info in bone_rest_info.items():
        pbone = pb[bname]
        pbone.lock_location = (True, True, True)
        is_thumb = info["finger"] == "thumb"
        idx = info["index"]
        if idx == 1:
            pbone.lock_rotation = (False, True, False)
            min_x, max_x = (-15.0, 65.0) if is_thumb else (-10.0, 95.0)
            z_lim = 25.0 if is_thumb else 12.0
        elif idx == 2:
            pbone.lock_rotation = (False, True, True)
            min_x, max_x = (-5.0, 75.0) if is_thumb else (0.0, 105.0)
            z_lim = 0.0
        else:
            pbone.lock_rotation = (False, True, True)
            min_x, max_x = (-5.0, 80.0) if is_thumb else (0.0, 80.0)
            z_lim = 0.0

        lim = pbone.constraints.new("LIMIT_ROTATION")
        lim.name = "Limit_Finger_Curl"
        lim.owner_space = "LOCAL"
        lim.use_transform_limit = True
        lim.use_limit_x = True
        lim.use_limit_y = True
        lim.use_limit_z = True
        lim.min_x = math.radians(min_x)
        lim.max_x = math.radians(max_x)
        lim.min_y = 0.0
        lim.max_y = 0.0
        lim.min_z = math.radians(-z_lim)
        lim.max_z = math.radians(z_lim)

        pbone.rotation_euler = Euler((math.radians(info["idle_deg"]), 0.0, 0.0), "XYZ")

    bpy.context.view_layer.update()

    # Initialize ChildOf_hand_ik_L inverse matrix cleanly for zero-jump at idle pose (POSE space)
    con_mag.inverse_matrix = pb["hand_ik.L"].matrix.inverted()

    bpy.ops.object.mode_set(mode="OBJECT")
    return rig_obj, bone_rest_info, rig_frames, true_rolls


# ---------------------------------------------------------------------------
# Procedural pistol & articulated gloved hands meshes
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


def _add_phalanx_segment(
    bm: Any,
    bone_info: dict[str, Any],
    mat_idx: int,
    vert_group_map: dict[str, list[Any]],
    bname: str,
) -> None:
    """Create a beveled phalanx box along the rest bone with 1.6 mm joint gaps between segments."""
    head = bone_info["head"]
    tail = bone_info["tail"]
    length = bone_info["length"]
    rx, rz = bone_info["radius"]
    mid = 0.5 * (head + tail)
    rot4 = bone_info["matrix"].to_3x3().to_4x4()
    seg_len = max(length - 0.0016, 0.006)
    xform = Matrix.Translation(mid) @ rot4
    verts = _bm_add_box(bm, (rx * 2.0, seg_len, rz * 2.0), xform, mat_idx=mat_idx, bevel_width=min(rx, rz) * 0.30)
    vert_group_map.setdefault(bname, []).extend(verts)


def _add_forearm_mesh(
    bm: Any,
    head: Vector,
    tail: Vector,
    rot_mat: Matrix,
    radius_wrist: float,
    radius_elbow: float,
    mat_idx: int,
    vert_group_map: dict[str, list[Any]],
    bname: str,
) -> None:
    """Create a realistic tapered sleeve (~0.27 m long, ~0.064->0.090 m diameter) with beveled elbow cap."""
    vec = tail - head
    seg_len = vec.length
    mid = head + vec.normalized() * (0.5 * seg_len)
    rot4 = rot_mat.to_3x3().to_4x4()
    xform = Matrix.Translation(mid) @ rot4 @ Matrix.Rotation(-math.pi * 0.5, 4, "X")
    prev_verts = set(bm.verts)
    prev_faces = set(bm.faces)
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=14,
        radius1=radius_wrist,
        radius2=radius_elbow,
        depth=seg_len,
        matrix=xform,
    )
    # Gently bevel end-cap rings so sleeves have clean rounded cuffs/elbow ends
    new_verts = [v for v in bm.verts if v not in prev_verts]
    new_vert_set = set(new_verts)
    cap_edges = [
        e for e in bm.edges
        if e.verts[0] in new_vert_set and e.verts[1] in new_vert_set
        and any(len(f.verts) > 4 for f in e.link_faces)
    ]
    if cap_edges:
        bmesh.ops.bevel(
            bm,
            geom=cap_edges,
            offset=0.004,
            segments=1,
            affect="EDGES",
            clamp_overlap=True,
        )
        new_verts = [v for v in bm.verts if v not in prev_verts]
    for f in bm.faces:
        if f not in prev_faces:
            f.material_index = mat_idx
            f.smooth = True
    vert_group_map.setdefault(bname, []).extend(new_verts)


def build_hand_meshes(
    rig_obj: Any,
    bone_rest_info: dict[str, dict[str, Any]],
    rig_frames: dict[str, Any],
    collection: Any,
    mat_reg: dict[str, dict[str, Any]],
) -> None:
    # Distinct warm (R) vs cool (L) matte palettes; cuffs lifted from #647080 backdrop & #4B5563 floor
    mats_r = [
        make_matte_material("Mat_Hand_R_Palm", "#5E6454", roughness=0.80, specular_ior=0.14, material_registry=mat_reg),
        make_matte_material("Mat_Hand_R_Mid", "#7A836E", roughness=0.78, specular_ior=0.15, material_registry=mat_reg),
        make_matte_material("Mat_Hand_R_Tip", "#ADB296", roughness=0.76, specular_ior=0.15, material_registry=mat_reg),
        make_matte_material("Mat_Hand_R_Cuff", "#8A8172", roughness=0.82, specular_ior=0.12, material_registry=mat_reg),
    ]
    mats_l = [
        make_matte_material("Mat_Hand_L_Palm", "#3A4F63", roughness=0.80, specular_ior=0.14, material_registry=mat_reg),
        make_matte_material("Mat_Hand_L_Mid", "#567999", roughness=0.78, specular_ior=0.15, material_registry=mat_reg),
        make_matte_material("Mat_Hand_L_Tip", "#8AB4D6", roughness=0.76, specular_ior=0.15, material_registry=mat_reg),
        make_matte_material("Mat_Hand_L_Cuff", "#6F87A3", roughness=0.82, specular_ior=0.12, material_registry=mat_reg),
    ]

    grip_r = _grip_rot_matrix().to_4x4()

    # --- Right Hand Mesh (`mesh_hand_R`) ---
    bm_r = bmesh.new()
    vg_r: dict[str, list[Any]] = {}
    palm_r_verts = _bm_add_box(
        bm_r,
        (0.013, 0.068, 0.068),
        Matrix.Translation(grip_pt(0.0255, 0.000, 0.052)) @ grip_r,
        mat_idx=0,
        bevel_width=0.0022,
    )
    vg_r.setdefault("hand_ik.R", []).extend(palm_r_verts)

    # Backstrap web (behind grip, clears backstrap by ~4 mm)
    web_r_verts = _bm_add_box(
        bm_r,
        (0.036, 0.009, 0.058),
        Matrix.Translation(grip_pt(0.014, -0.032, 0.052)) @ grip_r,
        mat_idx=0,
        bevel_width=0.002,
    )
    vg_r.setdefault("hand_ik.R", []).extend(web_r_verts)

    # Metacarpal bridge connecting upper-front palm.R cleanly to index_01.R base (eliminates floating index!)
    idx_r_base = bone_rest_info["index_01.R"]["head"]
    bridge_idx_r = _bm_add_bridge_between(
        bm_r,
        grip_pt(0.0255, -0.004, 0.020),
        idx_r_base + Vector((0.0, -0.002, 0.0)),
        (0.0115, 0.014),
        mat_idx=0,
        bevel_width=0.0014,
    )
    vg_r.setdefault("hand_ik.R", []).extend(bridge_idx_r)

    # Wrist collar socket bridging palm.R back edge to forearm.R cuff
    fa_r = rig_frames["forearm.R"]
    wrist_r = _bm_add_box(
        bm_r,
        (0.024, 0.022, 0.030),
        Matrix.Translation(rig_frames["hand_ik.R"]["head"]) @ grip_r,
        mat_idx=0,
        bevel_width=0.003,
    )
    vg_r.setdefault("hand_ik.R", []).extend(wrist_r)

    _add_forearm_mesh(bm_r, fa_r["head"], fa_r["tail"], fa_r["matrix"], 0.032, 0.045, 3, vg_r, "forearm.R")

    for bname, info in bone_rest_info.items():
        if info["side"] == "R":
            _add_phalanx_segment(bm_r, info, info["index"] - 1, vg_r, bname)

    _finalize_mesh_obj("mesh_hand_R", bm_r, mats_r, rig_obj, vert_group_map=vg_r, collection=collection)

    # --- Left Hand Mesh (`mesh_hand_L`) ---
    bm_l = bmesh.new()
    vg_l: dict[str, list[Any]] = {}
    palm_l_verts = _bm_add_box(
        bm_l,
        (0.013, 0.084, 0.066),
        Matrix.Translation(grip_pt(-0.0415, 0.013, 0.058)) @ grip_r,
        mat_idx=0,
        bevel_width=0.0022,
    )
    vg_l.setdefault("hand_ik.L", []).extend(palm_l_verts)

    # Thenar / thumb-metacarpal bridge connecting palm.L directly up to thumb_01.L base (eliminates floating thumb!)
    th_l_base = bone_rest_info["thumb_01.L"]["head"]
    bridge_th_l = _bm_add_bridge_between(
        bm_l,
        grip_pt(-0.040, 0.004, 0.028),
        th_l_base + Vector((-0.002, -0.002, -0.001)),
        (0.012, 0.014),
        mat_idx=0,
        bevel_width=0.0015,
    )
    vg_l.setdefault("hand_ik.L", []).extend(bridge_th_l)

    # Wrist collar socket bridging palm.L back edge to forearm.L cuff
    fa_l = rig_frames["forearm.L"]
    wrist_l = _bm_add_box(
        bm_l,
        (0.024, 0.022, 0.030),
        Matrix.Translation(rig_frames["hand_ik.L"]["head"]) @ grip_r,
        mat_idx=0,
        bevel_width=0.003,
    )
    vg_l.setdefault("hand_ik.L", []).extend(wrist_l)

    _add_forearm_mesh(bm_l, fa_l["head"], fa_l["tail"], fa_l["matrix"], 0.031, 0.044, 3, vg_l, "forearm.L")

    for bname, info in bone_rest_info.items():
        if info["side"] == "L":
            _add_phalanx_segment(bm_l, info, info["index"] - 1, vg_l, bname)

    _finalize_mesh_obj("mesh_hand_L", bm_l, mats_l, rig_obj, vert_group_map=vg_l, collection=collection)


# ---------------------------------------------------------------------------
# Reference sockets, studio backdrop, lighting, and reload-safe cameras
# ---------------------------------------------------------------------------


def build_sockets(rig_obj: Any, collection: Any) -> dict[str, dict[str, Any]]:
    socket_defs = [
        ("socket_trigger", "wpn_root", Vector((0.0, 0.044, -0.012)), Matrix.Identity(3)),
        ("socket_grip", "wpn_root", grip_pt(0.0, 0.0, 0.052), _grip_rot_matrix()),
        ("socket_mag_well", "wpn_root", grip_pt(0.0, 0.0, 0.100), _grip_rot_matrix()),
        ("socket_slide_grab", "wpn_slide", Vector((0.0, -0.015, 0.038)), Matrix.Identity(3)),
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


def collect_manifest(
    scene: Any,
    rig_obj: Any,
    sockets: dict[str, dict[str, Any]],
    framing: dict[str, Any],
    collisions: dict[str, int],
    true_rolls: dict[str, float],
    mat_reg: dict[str, dict[str, Any]],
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
        "schema": "fps_animbench_scene_manifest_v2",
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
        "child_of_contract": {
            "bone": "wpn_mag",
            "constraint": "ChildOf_hand_ik_L",
            "target_bone": "hand_ik.L",
            "space": "POSE/POSE",
            "note": (
                "inverse_matrix is not keyframeable in Blender. For single-grab reloads, snap "
                "hand_ik.L to mag baseplate, update inverse_matrix = hand_ik.L.matrix.inverted(), "
                "and use CONSTANT interpolation on influence. For multi-stage reloads (drop old + "
                "grab fresh), bake per-frame transforms to wpn_mag. Always export glTF with "
                "export_bake_animation=True and export_force_sampling=True."
            ),
        },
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
    rig_obj, bone_rest_info, rig_frames, true_rolls = build_armature(scene, col_rig)
    build_weapon_meshes(rig_obj, col_rig, mat_reg)
    build_hand_meshes(rig_obj, bone_rest_info, rig_frames, col_rig, mat_reg)
    sockets = build_sockets(rig_obj, col_sock)
    build_studio_environment(scene, col_env, mat_reg)
    framing = build_cameras_and_check_framing(scene, col_env)

    collisions = check_all_collisions(scene, frame=1)
    total_hits = sum(collisions.values())
    manifest = collect_manifest(scene, rig_obj, sockets, framing, collisions, true_rolls, mat_reg)

    out_blend = Path(args.out).resolve()
    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))

    out_manifest = Path(args.manifest).resolve()
    out_manifest.parent.mkdir(parents=True, exist_ok=True)
    with open(out_manifest, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(manifest, indent=2) + "\n")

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
