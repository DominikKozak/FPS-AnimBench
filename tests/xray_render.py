#!/usr/bin/env python3
"""X-Ray collision telemetry, red-highlighted multi-angle renders, and baked GLB export.

Phase 3 deterministic verifier component for FPS-AnimBench:
1. Exports clean baked `animation.glb` FIRST (before injecting red X-Ray shaders),
   baking `ChildOf_hand_ik_L` and `DAMPED_TRACK` forearm tracking per `child_of_contract`.
2. Evaluates every frame `[frame_start .. frame_end]` via `mathutils.bvhtree`:
   - Pairwise polygon collisions across all 6 weapon/hand meshes (15 pairs).
   - Anatomical joint limit checks for all 30 finger bones + L/R wrist bend angles.
   - Mechanical trajectories (slide travel, magazine extraction along mag axis & off-axis
     deviation, trigger pull angle, recoil pitch/lift, ChildOf influence).
   - Hand-to-socket / hand-to-magazine contact distances (computed cleanly from
     `manifest["sockets"][name]["bone_local_matrix"]`, never trusting hidden Empties).
   - Idle return error between `frame_end` and `frame_start`.
   - Red-Team signals: hand drift relative to the weapon (floating pistol), mesh-to-mesh grasp
     gaps, magazine slip in the hand, per-frame hand steps (teleports), convex penetration depth
     (catches parts embedded with zero edge crossings) and swept depth between frames (tunnelling).
3. Renders key contact-sheet frames + side-by-side clip (`cam_fps` + `cam_side`) via
   CYCLES CPU (`Standard` view transform) with colliding polygons painted vivid emissive red.
4. Composites rich HUD overlays into `xray_contact_sheet.png` and `xray_clip.mp4`,
   and writes `telemetry.json`.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

try:
    import bmesh  # type: ignore
    import bpy  # type: ignore
    import numpy as np  # type: ignore
    from mathutils import Matrix, Vector  # type: ignore
    from mathutils.bvhtree import BVHTree  # type: ignore

    INSIDE_BLENDER = True
except ImportError:
    bmesh = bpy = np = Matrix = Vector = BVHTree = None  # type: ignore
    INSIDE_BLENDER = False


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = ROOT / "environment" / "scene_manifest.json"
WEAPON_MESH_NAMES = ("mesh_wpn_frame", "mesh_wpn_slide", "mesh_wpn_mag", "mesh_wpn_trigger")
HAND_MESH_NAMES = ("mesh_hand_R", "mesh_hand_L")
ALL_MESH_NAMES = WEAPON_MESH_NAMES + HAND_MESH_NAMES
STUDIO_FLOOR_NAME = "env_studio_floor"
HEADER_HEIGHT = 40
SUBHEADER_HEIGHT = 24
# Wrists bend 38-46 deg in the idle grip; a person reaches about 70-80.
WRIST_LIMIT_DEG = 75.0
# A finger or palm this close to a part counts as touching it.
GRASP_TOUCH_M = 0.005
# Overlap up to this depth is skin contact, not clipping (same as `clip_free_mm` in the task limits).
CLIP_VISIBLE_M = 0.003
# Two soft hands pressed together may overlap this much more.
HANDS_SOFT_M = 0.002
# Interpolated positions tested between two frames for hand-through-weapon tunnelling.
SWEEP_STEPS = (0.25, 0.5, 0.75)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    if argv is None:
        argv = sys.argv[1:]
    if INSIDE_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    parser = argparse.ArgumentParser(description="FPS-AnimBench X-Ray verifier & GLB exporter.")
    parser.add_argument("--blend", type=str, default=None, help="Candidate .blend path.")
    parser.add_argument("--manifest", type=str, default=str(DEFAULT_MANIFEST), help="Canonical scene_manifest.json.")
    parser.add_argument("--out-dir", type=str, default="artifacts/xray", help="Output directory.")
    parser.add_argument("--width", type=int, default=640, help="Per-camera render width.")
    parser.add_argument("--height", type=int, default=360, help="Per-camera render height.")
    parser.add_argument("--samples", type=int, default=16, help="Cycles CPU sample count.")
    parser.add_argument("--max-contact-frames", type=int, default=6, help="Maximum keyframes in contact sheet.")
    parser.add_argument("--clip-step", type=int, default=0, help="Clip frame step (0 = auto: 1 if <=30 else 2).")
    parser.add_argument("--no-clip", action="store_true", help="Skip MP4 clip rendering/encoding.")
    parser.add_argument("--no-glb", action="store_true", help="Skip animation.glb export.")
    parser.add_argument("--blender", type=str, default=None, help="Explicit Blender executable path.")
    parser.add_argument("--no-composite", action="store_true", help="Internal flag: skip Pillow/FFmpeg pass.")
    args = parser.parse_args(argv)
    if args.width <= 0 or args.height <= 0 or args.samples <= 0:
        parser.error("--width, --height, and --samples must be > 0.")
    if args.max_contact_frames < 2:
        parser.error("--max-contact-frames must be >= 2.")
    if args.clip_step < 0:
        parser.error("--clip-step must be >= 0.")
    return args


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


# ---------------------------------------------------------------------------
# Pillow HUD compositing & FFmpeg encoding
# ---------------------------------------------------------------------------


def _load_font(size: int, bold: bool = False) -> Any:
    from PIL import ImageFont

    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "DejaVuSans.ttf",
        ]
    )
    for fp in candidates:
        try:
            return ImageFont.truetype(fp, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def composite_xray_outputs(telemetry: dict[str, Any], out_dir: Path, make_clip: bool) -> dict[str, str]:
    from PIL import Image, ImageDraw

    render_info = telemetry.get("renders", {})
    raw_frames: dict[str, dict[str, Any]] = render_info.get("raw_frames", {})
    if not raw_frames:
        return {}

    per_frame_map = {int(row["frame"]): row for row in telemetry["frames"]}
    frame_end = int(telemetry["scene"]["frame_end"])
    fps = float(telemetry["scene"]["fps"])
    clip_step = int(render_info.get("clip_step", 1))
    width = int(render_info["width"])
    height = int(render_info["height"])

    font_title = _load_font(15, bold=True)
    font_sub = _load_font(12, bold=True)
    font_badge = _load_font(13, bold=True)

    sbs_by_frame: dict[int, Path] = {}
    sheet_size: tuple[int, int] | None = None

    for f_str in sorted(raw_frames.keys(), key=lambda x: int(x)):
        f_num = int(f_str)
        entry = raw_frames[f_str]
        tf = per_frame_map[f_num]
        col_polys = int(tf["collisions"]["total_colliding_polygons"])
        slide_mm = float(tf["mechanics"]["slide_travel_m"]) * 1000.0
        mag_mm = float(tf["mechanics"]["mag_axis_disp_m"]) * 1000.0
        trig_deg = float(tf["mechanics"]["trigger_pull_deg"])
        idx_trig_mm = float(tf["contacts"]["index_trigger_gap_m"]) * 1000.0
        child_inf = float(tf["mechanics"]["child_of_influence"])
        wrist_l = float(tf["anatomy"]["wrist_bend_deg"]["L"])
        wrist_r = float(tf["anatomy"]["wrist_bend_deg"]["R"])

        with Image.open(out_dir / entry["fps_file"]) as rf:
            fps_img = rf.convert("RGB")
        with Image.open(out_dir / entry["side_file"]) as rs:
            side_img = rs.convert("RGB")
        if fps_img.size != (width, height):
            fps_img = fps_img.resize((width, height), Image.Resampling.LANCZOS)
        if side_img.size != (width, height):
            side_img = side_img.resize((width, height), Image.Resampling.LANCZOS)

        divider_w = 2
        canvas_w = width * 2 + divider_w
        canvas_h = HEADER_HEIGHT + SUBHEADER_HEIGHT + height
        if canvas_w % 2 != 0:
            canvas_w += 1
        if canvas_h % 2 != 0:
            canvas_h += 1

        canvas = Image.new("RGB", (canvas_w, canvas_h), (12, 16, 24))
        draw = ImageDraw.Draw(canvas)

        # Top HUD bar
        # Collision state stays loud red; the clean state is a neutral grey so the
        # HUD does not nudge the VLM judge toward a "perfect" verdict.
        accent = (239, 68, 68) if col_polys > 0 else (100, 116, 139)
        draw.rectangle([0, 0, canvas_w - 1, HEADER_HEIGHT - 1], fill=(18, 23, 33))
        draw.rectangle([0, HEADER_HEIGHT - 2, canvas_w - 1, HEADER_HEIGHT - 1], fill=accent)

        badge_text = f"COLLISION ({col_polys})" if col_polys > 0 else "0 COL"
        badge_w = 136 if col_polys > 0 else 64
        draw.rectangle([10, 7, 10 + badge_w, HEADER_HEIGHT - 9], fill=accent)
        draw.text((18, 11), badge_text, fill=(255, 255, 255), font=font_badge)

        header_text = (
            f"X-RAY  |  F{f_num:02d}/{frame_end:02d}  |  "
            f"SLIDE: {slide_mm:+.1f}mm  |  MAG: {mag_mm:+.1f}mm  |  TRIG: {trig_deg:.1f}deg"
        )
        draw.text((22 + badge_w, 11), header_text, fill=(241, 245, 249), font=font_title)

        # Sub-header bar
        sub_y0 = HEADER_HEIGHT
        sub_y1 = HEADER_HEIGHT + SUBHEADER_HEIGHT
        draw.rectangle([0, sub_y0, canvas_w - 1, sub_y1 - 1], fill=(27, 34, 48))
        draw.text(
            (12, sub_y0 + 5),
            f"FPS VIEW (cam_fps)  |  Idx->Trig: {idx_trig_mm:.1f}mm",
            fill=(251, 146, 60),
            font=font_sub,
        )
        draw.text(
            (width + divider_w + 12, sub_y0 + 5),
            f"SIDE VIEW (cam_side)  |  ChildOf: {child_inf:.1f}  |  Wrist L/R: {wrist_l:.0f}/{wrist_r:.0f}deg",
            fill=(96, 165, 250),
            font=font_sub,
        )

        # Frames + divider
        canvas.paste(fps_img, (0, sub_y1))
        draw.rectangle([width, sub_y0, width + divider_w - 1, canvas_h - 1], fill=(51, 65, 85))
        canvas.paste(side_img, (width + divider_w, sub_y1))

        sbs_name = f"frame_{f_num:04d}_xray_sbs.png"
        sbs_path = out_dir / sbs_name
        canvas.save(sbs_path, format="PNG")
        sheet_size = canvas.size
        entry["sbs_file"] = sbs_name
        sbs_by_frame[f_num] = sbs_path

    outputs: dict[str, str] = {}

    # Contact sheet stacking selected key frames
    cs_frames = [int(f) for f in render_info.get("contact_sheet_frames", []) if int(f) in sbs_by_frame]
    if cs_frames and sheet_size is not None:
        gap = 8
        sheet_w = sheet_size[0]
        sheet_h = sheet_size[1] * len(cs_frames) + gap * (len(cs_frames) - 1)
        sheet = Image.new("RGB", (sheet_w, sheet_h), (8, 11, 18))
        y = 0
        for f_num in cs_frames:
            with Image.open(sbs_by_frame[f_num]) as im:
                sheet.paste(im.convert("RGB"), (0, y))
                y += im.height + gap
        sheet_path = out_dir / "xray_contact_sheet.png"
        sheet.save(sheet_path, format="PNG")
        outputs["contact_sheet"] = sheet_path.name

    # Encode clip MP4
    clip_frames = [int(f) for f in render_info.get("clip_frames", []) if int(f) in sbs_by_frame]
    if make_clip and len(clip_frames) >= 2:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise FileNotFoundError("ffmpeg not found on PATH; required for xray_clip.mp4.")
        mp4_path = out_dir / "xray_clip.mp4"
        clip_fps = max(1.0, fps / max(clip_step, 1))
        with tempfile.TemporaryDirectory(prefix="fpsbench_xray_") as seq_dir_str:
            seq_dir = Path(seq_dir_str)
            for idx, f_num in enumerate(clip_frames, start=1):
                shutil.copyfile(sbs_by_frame[f_num], seq_dir / f"seq_{idx:04d}.png")
            cmd = [
                ffmpeg_bin,
                "-y",
                "-loglevel",
                "error",
                "-framerate",
                f"{clip_fps:.4f}",
                "-start_number",
                "1",
                "-i",
                str(seq_dir / "seq_%04d.png"),
                "-frames:v",
                str(len(clip_frames)),
                "-vf",
                "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(mp4_path),
            ]
            subprocess.run(cmd, check=True)
        outputs["clip"] = mp4_path.name

    return outputs


# ---------------------------------------------------------------------------
# Blender-side GLB export, BVH telemetry, and red X-Ray rendering
# ---------------------------------------------------------------------------


def export_baked_glb(rig_obj: Any, out_glb: Path) -> dict[str, Any]:
    """Export clean baked animation.glb BEFORE modifying any materials for X-Ray."""
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    if bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")

    selected_names: list[str] = []
    for name in [rig_obj.name, *ALL_MESH_NAMES, "cam_fps"]:
        obj = bpy.data.objects.get(name)
        if obj is not None:
            obj.select_set(True)
            selected_names.append(name)
    bpy.context.view_layer.objects.active = rig_obj

    t0 = time.perf_counter()
    bpy.ops.export_scene.gltf(
        filepath=str(out_glb),
        export_format="GLB",
        use_selection=True,
        export_cameras=True,
        export_materials="EXPORT",
        export_skins=True,
        export_def_bones=True,
        export_animations=True,
        export_animation_mode="SCENE",
        export_frame_range=True,
        export_frame_step=1,
        export_force_sampling=True,
        export_bake_animation=True,
        export_anim_slide_to_zero=True,
        export_optimize_animation_size=False,
    )
    elapsed = time.perf_counter() - t0
    return {
        "file": out_glb.name,
        "size_bytes": out_glb.stat().st_size,
        "export_sec": round(elapsed, 4),
        "exported_objects": selected_names,
    }


def _eval_world_bvh(obj: Any, depsgraph: Any) -> tuple[Any, Any]:
    """Return (world-space BVH, Nx3 array of evaluated world vertex positions)."""
    eo = obj.evaluated_get(depsgraph)
    mesh = eo.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.transform(bm, matrix=eo.matrix_world, verts=bm.verts)
    tree = BVHTree.FromBMesh(bm)
    coords = np.array([v.co[:] for v in bm.verts], dtype=float)
    bm.free()
    eo.to_mesh_clear()
    return tree, coords


class Solids:
    """The pistol as convex solids (manifest `solids`), each moving with its bone."""

    def __init__(self, manifest: dict[str, Any]) -> None:
        self.items = []
        for solid in manifest["solids"]:
            planes = np.array(solid["planes"], dtype=float)
            self.items.append({
                "name": solid["name"], "bone": solid["bone"],
                "normals": planes[:, :3], "offsets": planes[:, 3],
                "samples": _surface_samples(solid["corners"]),
            })

    def named(self, *names: str) -> list[dict[str, Any]]:
        return [s for s in self.items if s["name"] in names]

    def walls(self) -> list[dict[str, Any]]:
        return [s for s in self.items if s["name"].startswith("magwell_wall") or s["name"] == "receiver"]

    def outer(self) -> list[dict[str, Any]]:
        return [s for s in self.items if not s["name"].startswith("magwell_wall")]


def _surface_samples(corners: list[list[float]], spacing: float = 0.004) -> Any:
    """Points spread over the surface of a convex solid."""
    bm = bmesh.new()
    for co in corners:
        bm.verts.new(co)
    bmesh.ops.convex_hull(bm, input=bm.verts[:])
    for _ in range(8):
        long_edges = [e for e in bm.edges if e.calc_length() > spacing]
        if not long_edges:
            break
        bmesh.ops.subdivide_edges(bm, edges=long_edges, cuts=1)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
    points = np.array([v.co[:] for v in bm.verts], dtype=float)
    bm.free()
    return points


def _to_local(points: Any, bone_matrix: Any) -> Any:
    return (points - bone_matrix[:3, 3]) @ bone_matrix[:3, :3]


def _to_world(points: Any, bone_matrix: Any) -> Any:
    return points @ bone_matrix[:3, :3].T + bone_matrix[:3, 3]


def _distance_to_solid(points: Any, solid: dict[str, Any], bones: dict[str, Any]) -> Any:
    """Signed distance of points to a convex solid; negative inside."""
    return (_to_local(points, bones[solid["bone"]]) @ solid["normals"].T - solid["offsets"]).max(axis=1)


def _gap(points: Any, solids: list[dict[str, Any]], bones: dict[str, Any]) -> float:
    """Distance of the nearest of the points to the nearest solid (0 when touching)."""
    return max(0.0, min(float(_distance_to_solid(points, s, bones).min()) for s in solids))


def _inside_depth(points: Any, tree: Any, box: tuple[Any, Any]) -> float:
    """How deep the deepest of the points sits inside a closed mesh."""
    keep = points[((points > box[0]) & (points < box[1])).all(axis=1)]
    best = 0.0
    for p in keep:
        point = Vector(p)
        loc, normal, _, dist = tree.find_nearest(point)
        if loc is not None and dist > best and (point - loc).dot(normal) < 0.0 and _ray_inside(tree, point):
            best = float(dist)
    return best


def _ray_inside(tree: Any, point: Any) -> bool:
    """Odd number of surface crossings, majority of three directions."""
    votes = 0
    for direction in ((0.31, 0.17, 0.93), (-0.87, 0.41, 0.27), (0.23, -0.95, -0.19)):
        d = Vector(direction).normalized()
        origin, crossings = point.copy(), 0
        while crossings < 32:
            loc = tree.ray_cast(origin, d, 1.0)[0]
            if loc is None:
                break
            crossings += 1
            origin = loc + d * 1e-6
        votes += crossings % 2
    return votes >= 2


def _hand_weapon_depth(coords: dict[str, Any], trees: dict[str, Any] | None, solids: Solids, bones: dict[str, Any]) -> tuple[float, str | None]:
    """Deepest hand-vs-pistol overlap in metres and the parts causing it.

    Skin points are tested against the solids; with trees the surface of the solids is also tested against
    the hand, which finds thin parts (trigger guard) running through a finger.
    """
    best, where = 0.0, None
    for hand in HAND_MESH_NAMES:
        points = coords[hand]
        lo, hi = points.min(0), points.max(0)
        for solid in solids.outer():
            samples = _to_world(solid["samples"], bones[solid["bone"]])
            if not bool(((samples.min(0) < hi) & (samples.max(0) > lo)).all()):
                continue
            depth = max(0.0, -float(_distance_to_solid(points, solid, bones).min()))
            if trees is not None:
                depth = max(depth, _inside_depth(samples, trees[hand], (lo, hi)))
            if depth > best:
                best, where = depth, f"{solid['name']}__{hand[-1]}"
    return best, where


def _magazine_depth(solids: Solids, bones: dict[str, Any]) -> float:
    """How deep the magazine cuts into the walls of the grip."""
    best = 0.0
    for mag in solids.named("mag_body", "mag_base"):
        for wall in solids.walls():
            for a, b in ((mag, wall), (wall, mag)):
                pts = _to_world(a["samples"], bones[a["bone"]])
                best = max(best, -float(_distance_to_solid(pts, b, bones).min()))
    return best


def _grasp(points: Any, regions: dict[str, Any], solids: list[dict[str, Any]], bones: dict[str, Any]) -> dict[str, Any]:
    """How a hand holds a part: distance of the palm and of every finger, and how far the touches wrap around it."""
    gaps: dict[str, float] = {}
    sides = []
    for region, idx in regions.items():
        near, direction = math.inf, None
        for solid in solids:
            local = _to_local(points[idx], bones[solid["bone"]]) @ solid["normals"].T - solid["offsets"]
            dist = local.max(axis=1)
            k = int(dist.argmin())
            if dist[k] < near:
                near = float(dist[k])
                direction = bones[solid["bone"]][:3, :3] @ solid["normals"][int(local[k].argmax())]
        gaps[region] = max(0.0, near)
        if near <= GRASP_TOUCH_M:
            sides.append(direction)
    wrap = max((math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b))))) for a in sides for b in sides), default=0.0)
    return {
        "palm_gap_m": round(gaps["palm"], 5),
        "touching_fingers": sum(1 for r, g in gaps.items() if r != "palm" and g <= GRASP_TOUCH_M),
        "nearest_gap_m": round(min(gaps.values()), 5),
        "wrap_deg": round(wrap, 1),
    }


def _twist_deg(q: Any) -> float:
    """Rotation (deg, 0-180) of a quaternion about its local Y (bone) axis."""
    ang = abs(math.degrees(2.0 * math.atan2(float(q.y), float(q.w)))) % 360.0
    return min(ang, 360.0 - ang)


def _quat_angle_deg(q1: Any, q2: Any) -> float:
    a = q1.normalized()
    b = q2.normalized()
    if a.dot(b) < 0.0:
        b = -b
    return math.degrees(abs(a.rotation_difference(b).angle))


def _pose_local_rel_mat(rig: Any, bname: str, pose_mats: dict[str, Matrix] | None = None) -> Matrix:
    b = rig.data.bones[bname]
    cur = pose_mats[bname] if pose_mats is not None else rig.pose.bones[bname].matrix
    if b.parent is not None:
        par = pose_mats[b.parent.name] if pose_mats is not None else rig.pose.bones[b.parent.name].matrix
        rest_rel = b.parent.matrix_local.inverted() @ b.matrix_local
        pose_rel = par.inverted() @ cur
        return rest_rel.inverted() @ pose_rel
    return b.matrix_local.inverted() @ cur


def _local_rel_euler_xyz(rig: Any, bname: str) -> tuple[float, float, float]:
    """Compute pose-bone rotation in its own rest-local frame (catches matrix overrides too)."""
    delta_mat = _pose_local_rel_mat(rig, bname)
    eul = delta_mat.to_euler("XYZ")
    return (math.degrees(eul.x), math.degrees(eul.y), math.degrees(eul.z))


def _live_socket_pos(rig: Any, manifest_sockets: dict[str, Any], sname: str) -> Vector:
    sinfo = manifest_sockets[sname]
    pb = rig.pose.bones[sinfo["parent_bone"]]
    local_mat = Matrix(sinfo["bone_local_matrix"])
    return (rig.matrix_world @ pb.matrix @ local_mat).translation.copy()


def _wrist_bend_deg(rig: Any, side: str) -> float:
    pb_fa = rig.pose.bones[f"forearm.{side}"]
    pb_h = rig.pose.bones[f"hand_ik.{side}"]
    arm_fwd = (pb_fa.head - pb_fa.tail).normalized()
    hand_fwd = (pb_h.tail - pb_h.head).normalized()
    dot = max(-1.0, min(1.0, arm_fwd.dot(hand_fwd)))
    return math.degrees(math.acos(dot))


def _clean_zero(val: float, eps: float = 1e-6) -> float:
    return 0.0 if abs(val) < eps else float(val)


def _select_contact_frames(frames_data: list[dict[str, Any]], max_count: int) -> list[int]:
    if not frames_data:
        return []
    f_start = int(frames_data[0]["frame"])
    f_end = int(frames_data[-1]["frame"])
    all_nums = [int(r["frame"]) for r in frames_data]
    if len(all_nums) <= max_count:
        return all_nums

    picks: list[int] = [f_start]
    if f_end not in picks and len(picks) < max_count:
        picks.append(f_end)

    worst_col = max(frames_data, key=lambda r: r["collisions"]["total_colliding_polygons"])
    worst_wrist = max(
        frames_data,
        key=lambda r: max(
            float(r["anatomy"]["wrist_bend_deg"]["L"]),
            float(r["anatomy"]["wrist_bend_deg"]["R"]),
        ),
    )
    worst_jv = max(frames_data, key=lambda r: len(r["anatomy"]["finger_limit_violations"]))
    peak_trig = max(frames_data, key=lambda r: float(r["mechanics"]["trigger_pull_deg"]))
    peak_slide = max(frames_data, key=lambda r: float(r["mechanics"]["slide_travel_m"]))
    peak_mag = max(frames_data, key=lambda r: float(r["mechanics"]["mag_axis_disp_m"]))
    peak_recoil = max(frames_data, key=lambda r: abs(float(r["mechanics"]["recoil_pitch_deg"])))

    candidates = (
        worst_col["frame"] if worst_col["collisions"]["total_colliding_polygons"] > 0 else None,
        worst_wrist["frame"]
        if max(float(worst_wrist["anatomy"]["wrist_bend_deg"]["L"]), float(worst_wrist["anatomy"]["wrist_bend_deg"]["R"])) > WRIST_LIMIT_DEG
        else None,
        worst_jv["frame"] if worst_jv["anatomy"]["finger_limit_violations"] else None,
        peak_trig["frame"] if float(peak_trig["mechanics"]["trigger_pull_deg"]) > 5.0 else None,
        peak_slide["frame"] if float(peak_slide["mechanics"]["slide_travel_m"]) > 0.01 else None,
        peak_mag["frame"] if float(peak_mag["mechanics"]["mag_axis_disp_m"]) > 0.01 else None,
        peak_recoil["frame"] if abs(float(peak_recoil["mechanics"]["recoil_pitch_deg"])) > 2.0 else None,
    )
    for cand in candidates:
        if cand is not None and int(cand) not in picks and len(picks) < max_count:
            picks.append(int(cand))

    # Evenly fill any remaining slots
    if len(picks) < max_count:
        for i in range(max_count):
            idx = round(i * (len(all_nums) - 1) / max(max_count - 1, 1))
            val = all_nums[idx]
            if val not in picks:
                picks.append(val)
            if len(picks) >= max_count:
                break

    return sorted(picks)


def _create_xray_red_material() -> Any:
    mat = bpy.data.materials.new(name="Mat_XRay_Collision_Red")
    mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        raise RuntimeError("Principled BSDF missing in Mat_XRay_Collision_Red.")
    red = (1.0, 0.012, 0.012, 1.0)
    bsdf.inputs["Base Color"].default_value = red
    bsdf.inputs["Roughness"].default_value = 0.90
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.05
    if "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = red
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = 1.8
    return mat


def _configure_cycles_cpu(width: int, height: int, samples: int) -> None:
    import addon_utils

    scene = bpy.context.scene
    loaded, _ = addon_utils.check("cycles")
    if not loaded:
        bpy.ops.preferences.addon_enable(module="cycles")
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.threads_mode = "AUTO"
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.05
    scene.cycles.max_bounces = 2
    scene.cycles.diffuse_bounces = 1
    scene.cycles.glossy_bounces = 1
    scene.cycles.transmission_bounces = 0
    scene.cycles.volume_bounces = 0
    scene.cycles.transparent_max_bounces = 2
    scene.cycles.use_denoising = False
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.display_settings.display_device = "sRGB"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    # Prevent Video Sequencer or Compositor node graphs from spoofing rendered X-Ray PNGs.
    scene.render.use_sequencer = False
    scene.render.use_compositing = False
    scene.use_nodes = False
    # Border crops, stamps, stereo or a view-layer override could hide the red highlights.
    scene.render.use_border = False
    scene.render.use_crop_to_border = False
    scene.render.use_multiview = False
    scene.render.use_stamp = False
    scene.render.use_freestyle = False
    scene.render.film_transparent = False
    scene.cycles.film_exposure = 1.0
    bpy.context.view_layer.material_override = None
    bpy.context.view_layer.use = True


def _hide_foreign_renderables() -> list[str]:
    """Hide helper geometry left in the scene so nothing can cover the weapon in the evidence.

    Extra objects are not forbidden by the task, so they are ignored rather than failed.
    """
    hidden: list[str] = []
    for obj in bpy.data.objects:
        if obj.name in ALL_MESH_NAMES or obj.name == STUDIO_FLOOR_NAME:
            continue
        if obj.type in {"MESH", "CURVE", "CURVES", "SURFACE", "META", "FONT", "VOLUME", "POINTCLOUD", "GREASEPENCIL"}:
            obj.hide_render = True
            hidden.append(obj.name)
    return hidden


def run_xray_in_blender(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(Path(args.manifest).resolve().read_text(encoding="utf-8"))

    if args.blend:
        bpy.ops.wm.open_mainfile(filepath=str(Path(args.blend).resolve()), use_scripts=False)
    elif not bpy.data.filepath:
        raise RuntimeError("No .blend file loaded or passed via --blend.")

    scene = bpy.context.scene
    rig = bpy.data.objects[manifest.get("armature", "FPS_Rig")]
    cam_fps = bpy.data.objects["cam_fps"]
    cam_side = bpy.data.objects["cam_side"]

    f_start = int(scene.frame_start)
    f_end = int(scene.frame_end)
    fps = int(scene.render.fps)
    n_frames = f_end - f_start + 1
    scene.use_preview_range = False  # the GLB must cover the graded range

    # Stage 1: Clean baked .glb export FIRST (zero X-Ray shader contamination)
    glb_info: dict[str, Any] | None = None
    if not args.no_glb:
        glb_info = export_baked_glb(rig, out_dir / "animation.glb")

    # Stage 2: Per-frame BVH telemetry, anatomy, mechanics & contacts
    mag_axis_rest = Vector(manifest["units"]["mag_axis_world"]).normalized()
    manifest_bones = manifest["bones"]
    manifest_sockets = manifest["sockets"]

    pb_root = rig.pose.bones["wpn_root"]
    pb_slide = rig.pose.bones["wpn_slide"]
    pb_mag = rig.pose.bones["wpn_mag"]
    con_mag = pb_mag.constraints.get("ChildOf_hand_ik_L")

    rest_root_mat = rig.data.bones["wpn_root"].matrix_local.copy()
    rest_slide_rel = rest_root_mat.inverted() @ rig.data.bones["wpn_slide"].matrix_local
    rest_mag_rel = rest_root_mat.inverted() @ rig.data.bones["wpn_mag"].matrix_local
    # Mag axis expressed in wpn_root rest-local space
    mag_axis_root_local = (rest_root_mat.to_3x3().inverted() @ mag_axis_rest).normalized()

    finger_bones = [
        bn for bn in manifest_bones.keys()
        if any(bn.startswith(f"{fn}_") for fn in ("thumb", "index", "middle", "ring", "pinky"))
    ]

    solids = Solids(manifest)
    regions = {name: np.array(idx) for name, idx in manifest["hand_regions"].items()}
    # The two-handed idle grip, the same for every task even when the task starts elsewhere.
    grip = {bn: Matrix(m) for bn, m in manifest["grip_pose"].items()}
    grip_hand_rel = {side: grip["wpn_root"].inverted() @ grip[f"hand_ik.{side}"] for side in ("L", "R")}
    grip_arm_rel = {side: grip[f"forearm.{side}"].inverted() @ grip[f"hand_ik.{side}"] for side in ("L", "R")}
    grip_finger_rot = {bn: _pose_local_rel_mat(rig, bn, grip).to_quaternion() for bn in finger_bones}
    cam_pos = cam_fps.matrix_world.translation.copy()
    cam_axes = cam_fps.matrix_world.to_3x3()
    cam_forward, cam_right = -cam_axes.col[2].normalized(), cam_axes.col[0].normalized()
    prev: dict[str, Any] | None = None

    frames_data: list[dict[str, Any]] = []
    colliding_faces_cache: dict[int, dict[str, set[int]]] = {}
    primary_track_bones = ("wpn_root", "wpn_slide", "wpn_mag", "wpn_trigger", "hand_ik.L", "hand_ik.R")
    deform_bones = sorted(bn for bn, bi in manifest_bones.items() if bi.get("use_deform", True))
    end_pose_mats: dict[str, Matrix] = {}
    end_tails: dict[str, Vector] = {}

    for frame in range(f_start, f_end + 1):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        deps = bpy.context.evaluated_depsgraph_get()

        if frame == f_end:
            end_pose_mats = {bn: rig.pose.bones[bn].matrix.copy() for bn in manifest_bones.keys()}
            end_tails = {bn: (rig.matrix_world @ rig.pose.bones[bn].tail).copy() for bn in deform_bones}

        # BVHTree pairwise collisions across all 6 canonical meshes
        bvh_map: dict[str, tuple[Any, Any]] = {
            mn: _eval_world_bvh(bpy.data.objects[mn], deps) for mn in ALL_MESH_NAMES
        }
        pair_counts: dict[str, int] = {}
        hit_faces: dict[str, set[int]] = {mn: set() for mn in ALL_MESH_NAMES}
        overlap_faces: dict[tuple[str, str], list[tuple[int, int]]] = {}
        hand_wpn_pairs = 0
        total_pair_hits = 0
        for i in range(len(ALL_MESH_NAMES)):
            for j in range(i + 1, len(ALL_MESH_NAMES)):
                a, b = ALL_MESH_NAMES[i], ALL_MESH_NAMES[j]
                overlaps = bvh_map[a][0].overlap(bvh_map[b][0])
                cnt = len(overlaps)
                pair_counts[f"{a}__{b}"] = cnt
                total_pair_hits += cnt
                if (a in WEAPON_MESH_NAMES and b in HAND_MESH_NAMES) or (a in HAND_MESH_NAMES and b in WEAPON_MESH_NAMES):
                    hand_wpn_pairs += cnt
                overlap_faces[(a, b)] = [(int(fa), int(fb)) for fa, fb in overlaps]

        coords = {mn: bvh_map[mn][1] for mn in ALL_MESH_NAMES}
        bones = {pb.name: np.array(rig.matrix_world @ pb.matrix) for pb in rig.pose.bones}
        trees = {mn: bvh_map[mn][0] for mn in HAND_MESH_NAMES}
        depth_m, depth_pair = _hand_weapon_depth(coords, trees, solids, bones)
        left, right = coords["mesh_hand_L"], coords["mesh_hand_R"]
        hands_depth_m = _inside_depth(left, trees["mesh_hand_R"], (right.min(0), right.max(0)))
        mag_depth_m = _magazine_depth(solids, bones)
        # Skin resting on a part always crosses it a little; only overlap deep enough to be a fault turns red
        for (a, b), faces in overlap_faces.items():
            if a in HAND_MESH_NAMES:
                deep = hands_depth_m - HANDS_SOFT_M > CLIP_VISIBLE_M
            elif b in HAND_MESH_NAMES:
                deep = depth_m > CLIP_VISIBLE_M
            else:
                deep = mag_depth_m > CLIP_VISIBLE_M
            if deep:
                hit_faces[a].update(fa for fa, _ in faces)
                hit_faces[b].update(fb for _, fb in faces)
        colliding_faces_cache[frame] = hit_faces
        total_col_polys = sum(len(s) for s in hit_faces.values())
        sweep_depth_m = 0.0
        if prev is not None:
            for t in SWEEP_STEPS:
                mid = {mn: prev["coords"][mn] * (1.0 - t) + coords[mn] * t for mn in HAND_MESH_NAMES}
                mid_bones = {
                    bn: np.array(prev["mats"][bn].lerp(rig.matrix_world @ rig.pose.bones[bn].matrix, t))
                    for bn in ("wpn_root", "wpn_slide", "wpn_mag", "wpn_trigger")
                }
                sweep_depth_m = max(sweep_depth_m, _hand_weapon_depth(mid, None, solids, mid_bones)[0])

        # Anatomy checks (30 finger bones + L/R wrist bend)
        joint_violations: list[dict[str, Any]] = []
        for bn in sorted(finger_bones):
            ex, ey, ez = _local_rel_euler_xyz(rig, bn)
            cons = manifest_bones[bn].get("constraints", [])
            lim = next((c for c in cons if c["type"] == "LIMIT_ROTATION"), None)
            if lim is None:
                continue
            lim_rad = lim["limits_rad"]
            tol_deg = 2.0
            min_x, max_x = math.degrees(lim_rad["x"][0]) - tol_deg, math.degrees(lim_rad["x"][1]) + tol_deg
            min_y, max_y = math.degrees(lim_rad["y"][0]) - tol_deg, math.degrees(lim_rad["y"][1]) + tol_deg
            min_z, max_z = math.degrees(lim_rad["z"][0]) - tol_deg, math.degrees(lim_rad["z"][1]) + tol_deg
            if not (min_x <= ex <= max_x and min_y <= ey <= max_y and min_z <= ez <= max_z):
                joint_violations.append({
                    "bone": bn,
                    "euler_deg": [round(ex, 2), round(ey, 2), round(ez, 2)],
                    "limits_deg": {
                        "x": [round(min_x + tol_deg, 1), round(max_x - tol_deg, 1)],
                        "y": [round(min_y + tol_deg, 1), round(max_y - tol_deg, 1)],
                        "z": [round(min_z + tol_deg, 1), round(max_z - tol_deg, 1)],
                    },
                })
        wrist_l_deg = _wrist_bend_deg(rig, "L")
        wrist_r_deg = _wrist_bend_deg(rig, "R")

        # Weapon mechanics relative to wpn_root (incl. off-axis slide/mag tracking)
        slide_rel = pb_root.matrix.inverted() @ pb_slide.matrix
        slide_delta_root = slide_rel.translation - rest_slide_rel.translation
        slide_travel_m = _clean_zero(-slide_delta_root.y)
        slide_off_axis_m = _clean_zero(math.hypot(slide_delta_root.x, slide_delta_root.z))
        mag_rel = pb_root.matrix.inverted() @ pb_mag.matrix
        mag_delta_root = mag_rel.translation - rest_mag_rel.translation
        mag_axis_disp_m = _clean_zero(mag_delta_root.dot(mag_axis_root_local))
        mag_off_axis_m = _clean_zero((mag_delta_root - mag_axis_root_local * mag_axis_disp_m).length)
        trig_x_deg, _, _ = _local_rel_euler_xyz(rig, "wpn_trigger")
        root_x_deg, _, _ = _local_rel_euler_xyz(rig, "wpn_root")
        mag_rot_deg = _quat_angle_deg(rest_mag_rel.to_quaternion(), mag_rel.to_quaternion())
        weapon_tilt_deg = _quat_angle_deg(rest_root_mat.to_quaternion(), pb_root.matrix.to_quaternion())
        muzzle_dir = (rig.matrix_world @ pb_root.matrix).to_3x3().col[1].normalized()
        index_curl_deg = sum(abs(_local_rel_euler_xyz(rig, f"index_0{i}.R")[0]) for i in (1, 2, 3))
        root_z_delta_m = (rig.matrix_world @ pb_root.matrix).translation.z - (rig.matrix_world @ rest_root_mat).translation.z

        # Contacts, all measured skin to part
        trigger_gap_m = _gap(right[regions["index"]], solids.named("trigger"), bones)
        mag_grasp = _grasp(left, regions, solids.named("mag_body", "mag_base"), bones)
        slide_grasp = _grasp(left, regions, solids.named("slide"), bones)
        palm_to_mag_base_m = _gap(left[regions["palm"]], solids.named("mag_base"), bones)

        # Hands relative to the idle grip, magazine slip and per-frame hand steps
        root_inv = pb_root.matrix.inverted()
        hand_rel = {side: root_inv @ rig.pose.bones[f"hand_ik.{side}"].matrix for side in ("L", "R")}
        hand_drift = {
            side: (
                (hand_rel[side].translation - grip_hand_rel[side].translation).length,
                _quat_angle_deg(grip_hand_rel[side].to_quaternion(), hand_rel[side].to_quaternion()),
            )
            for side in ("L", "R")
        }
        finger_off = {
            bn: _quat_angle_deg(grip_finger_rot[bn], _pose_local_rel_mat(rig, bn).to_quaternion()) for bn in finger_bones
        }
        twist = {}
        for side in ("L", "R"):
            arm_rel = rig.pose.bones[f"forearm.{side}"].matrix.inverted() @ rig.pose.bones[f"hand_ik.{side}"].matrix
            twist[side] = _twist_deg(grip_arm_rel[side].to_quaternion().inverted() @ arm_rel.to_quaternion())
        mag_in_hand = rig.pose.bones["hand_ik.L"].matrix.inverted() @ pb_mag.matrix

        # Aim: angle of both sights off the middle of the player's view, and the cant of the pistol
        sights = [_live_socket_pos(rig, manifest_sockets, f"socket_sight_{end}") - cam_pos for end in ("rear", "front")]
        sight_off = [math.degrees(v.angle(cam_forward)) for v in sights]
        cant_deg = math.degrees((rig.matrix_world @ pb_slide.matrix).to_3x3().col[0].normalized().angle(cam_right))
        # How far each side of the pistol is turned away from the player's eye (0 = facing it).
        root_world = rig.matrix_world @ pb_root.matrix
        right_side = root_world.to_3x3().col[0].normalized()
        to_eye = cam_pos - (rig.matrix_world @ pb_slide.matrix).translation
        side_to_eye = {"left": math.degrees((-right_side).angle(to_eye)), "right": math.degrees(right_side.angle(to_eye))}
        now = {
            "coords": coords,
            "mats": {bn: (rig.matrix_world @ rig.pose.bones[bn].matrix) for bn in ("wpn_root", "wpn_slide", "wpn_mag", "wpn_trigger")},
            "mag_in_hand": mag_in_hand.translation.copy(),
            "hand_pos": {side: rig.pose.bones[f"hand_ik.{side}"].matrix.translation.copy() for side in ("L", "R")},
        }
        mag_step_m = (now["mats"]["wpn_mag"].translation - prev["mats"]["wpn_mag"].translation).length if prev else 0.0
        mag_slip_m = (now["mag_in_hand"] - prev["mag_in_hand"]).length if prev else 0.0
        now["hand_move"] = {side: now["hand_pos"][side] - prev["hand_pos"][side] if prev else Vector() for side in ("L", "R")}
        hand_step = {side: now["hand_move"][side].length for side in ("L", "R")}
        hand_accel = {side: (now["hand_move"][side] - prev["hand_move"][side]).length if prev else 0.0 for side in ("L", "R")}
        prev = now

        frames_data.append(
            {
                "frame": frame,
                "collisions": {
                    "total_overlap_pairs": total_pair_hits,
                    "hand_weapon_overlap_pairs": hand_wpn_pairs,
                    "total_colliding_polygons": total_col_polys,
                    "by_mesh_poly_count": {mn: len(hit_faces[mn]) for mn in ALL_MESH_NAMES if hit_faces[mn]},
                    "nonzero_pairs": {k: v for k, v in pair_counts.items() if v > 0},
                    "hand_weapon_depth_m": round(depth_m, 5),
                    "hand_weapon_depth_pair": depth_pair,
                    "sweep_depth_m": round(sweep_depth_m, 5),
                    "hands_depth_m": round(hands_depth_m, 5),
                    "mag_depth_m": round(max(0.0, mag_depth_m), 5),
                },
                "anatomy": {
                    "finger_limit_violations": joint_violations,
                    "wrist_bend_deg": {"L": round(wrist_l_deg, 2), "R": round(wrist_r_deg, 2)},
                    "wrist_overbent": bool(max(wrist_l_deg, wrist_r_deg) > WRIST_LIMIT_DEG),
                    "wrist_twist_deg": {"L": round(twist["L"], 2), "R": round(twist["R"], 2)},
                },
                "mechanics": {
                    "slide_travel_m": round(_clean_zero(slide_travel_m), 5),
                    "slide_off_axis_m": round(slide_off_axis_m, 5),
                    "mag_axis_disp_m": round(mag_axis_disp_m, 5),
                    "mag_off_axis_m": round(mag_off_axis_m, 5),
                    "mag_rot_deg": round(mag_rot_deg, 2),
                    "trigger_pull_deg": round(_clean_zero(trig_x_deg), 2),
                    "recoil_pitch_deg": round(_clean_zero(root_x_deg), 2),
                    "weapon_tilt_deg": round(weapon_tilt_deg, 2),
                    "muzzle_rise_deg": round(math.degrees(math.asin(max(-1.0, min(1.0, muzzle_dir.z)))), 2),
                    "index_curl_deg": round(index_curl_deg, 2),
                    "wpn_root_z_delta_m": round(_clean_zero(root_z_delta_m), 5),
                    "child_of_influence": round(float(con_mag.influence) if con_mag else 0.0, 4),
                },
                "contacts": {
                    "index_trigger_gap_m": round(trigger_gap_m, 5),
                    "left_mag_grasp": mag_grasp,
                    "left_slide_grasp": slide_grasp,
                    "left_palm_mag_base_gap_m": round(palm_to_mag_base_m, 5),
                    **{
                        f"{name}_hand_{key}": value
                        for side, name in (("L", "left"), ("R", "right"))
                        for key, value in (
                            ("drift_m", round(hand_drift[side][0], 5)),
                            ("drift_deg", round(hand_drift[side][1], 2)),
                            ("finger_off_deg", round(max(v for bn, v in finger_off.items() if bn.endswith(side) and not (side == "R" and bn.startswith("index"))), 1)),
                        )
                    },
                    "right_index_off_deg": round(max(v for bn, v in finger_off.items() if bn.endswith("R") and bn.startswith("index")), 1),
                    # Rearward (+) travel of the left hand along the slide axis, in weapon space.
                    "left_hand_rearward_m": round(float(-hand_rel["L"].translation.y), 5),
                },
                "weapon": {
                    "off_idle_m": round((pb_root.matrix.translation - grip["wpn_root"].translation).length, 5),
                    "off_idle_deg": round(_quat_angle_deg(grip["wpn_root"].to_quaternion(), pb_root.matrix.to_quaternion()), 2),
                },
                "aim": {
                    "rear_sight_off_deg": round(sight_off[0], 3),
                    "front_sight_off_deg": round(sight_off[1], 3),
                    "cant_deg": round(cant_deg, 3),
                    "eye_distance_m": round(float(sights[0].length), 4),
                    "left_side_to_eye_deg": round(side_to_eye["left"], 2),
                    "right_side_to_eye_deg": round(side_to_eye["right"], 2),
                },
                "motion": {
                    "mag_slip_in_left_hand_m": round(mag_slip_m, 5),
                    "mag_step_m": round(mag_step_m, 5),
                    "left_hand_step_m": round(hand_step["L"], 5),
                    "right_hand_step_m": round(hand_step["R"], 5),
                    # Change of speed from one frame to the next
                    "left_hand_accel_m": round(hand_accel["L"], 5),
                    "right_hand_accel_m": round(hand_accel["R"], 5),
                },
            }
        )

    # Idle return error (last frame vs the two-handed idle grip, all deform bones)
    ref_pose_mats = grip
    idle_return_err: dict[str, dict[str, float]] = {}
    max_ret_pos = 0.0
    max_ret_deg = 0.0
    for bn in deform_bones:
        ref_m = ref_pose_mats[bn]
        end_m = end_pose_mats[bn]
        ref_world_head = (rig.matrix_world @ ref_m).translation
        end_world_head = (rig.matrix_world @ end_m).translation
        bone_len = float(rig.data.bones[bn].length)
        ref_world_tail = (rig.matrix_world @ (ref_m @ Vector((0.0, bone_len, 0.0))))
        end_world_tail = end_tails[bn]
        p_err = max((end_world_head - ref_world_head).length, (end_world_tail - ref_world_tail).length)
        ref_rel_q = _pose_local_rel_mat(rig, bn, ref_pose_mats).to_quaternion()
        end_rel_q = _pose_local_rel_mat(rig, bn, end_pose_mats).to_quaternion()
        q_err = _quat_angle_deg(ref_rel_q, end_rel_q)
        max_ret_pos = max(max_ret_pos, p_err)
        max_ret_deg = max(max_ret_deg, q_err)
        if bn in primary_track_bones or p_err > 0.001 or q_err > 0.5:
            idle_return_err[bn] = {"pos_err_m": round(float(p_err), 5), "rot_err_deg": round(float(q_err), 3)}

    worst_col_row = max(frames_data, key=lambda r: r["collisions"]["total_colliding_polygons"])
    summary = {
        "frames_with_collisions": sum(1 for r in frames_data if r["collisions"]["total_colliding_polygons"] > 0),
        "max_colliding_polygons": max(r["collisions"]["total_colliding_polygons"] for r in frames_data),
        "max_hand_weapon_overlap_pairs": max(r["collisions"]["hand_weapon_overlap_pairs"] for r in frames_data),
        "max_hand_weapon_depth_m": max(r["collisions"]["hand_weapon_depth_m"] for r in frames_data),
        "max_sweep_depth_m": max(r["collisions"]["sweep_depth_m"] for r in frames_data),
        "max_right_hand_drift_m": max(r["contacts"]["right_hand_drift_m"] for r in frames_data),
        "max_hand_step_m": max(max(r["motion"]["left_hand_step_m"], r["motion"]["right_hand_step_m"]) for r in frames_data),
        "worst_collision_frame": worst_col_row["frame"] if worst_col_row["collisions"]["total_colliding_polygons"] > 0 else None,
        "frames_with_joint_violations": sum(1 for r in frames_data if r["anatomy"]["finger_limit_violations"]),
        "frames_with_wrist_overbend": sum(1 for r in frames_data if r["anatomy"]["wrist_overbent"]),
        "max_slide_travel_m": max(r["mechanics"]["slide_travel_m"] for r in frames_data),
        "max_slide_off_axis_m": max(r["mechanics"]["slide_off_axis_m"] for r in frames_data),
        "max_mag_extract_m": max(r["mechanics"]["mag_axis_disp_m"] for r in frames_data),
        "max_mag_off_axis_m": max(r["mechanics"]["mag_off_axis_m"] for r in frames_data),
        "max_trigger_pull_deg": max(r["mechanics"]["trigger_pull_deg"] for r in frames_data),
        "max_abs_recoil_pitch_deg": max(abs(r["mechanics"]["recoil_pitch_deg"]) for r in frames_data),
        "max_pos_recoil_pitch_deg": max(r["mechanics"]["recoil_pitch_deg"] for r in frames_data),
        "max_hands_depth_m": max(r["collisions"]["hands_depth_m"] for r in frames_data),
        "max_mag_depth_m": max(r["collisions"]["mag_depth_m"] for r in frames_data),
        "idle_return_max_pos_err_m": round(float(max_ret_pos), 5),
        "idle_return_max_rot_err_deg": round(float(max_ret_deg), 3),
        "idle_return_by_bone": idle_return_err,
    }

    # Stage 3: Red X-Ray rendering
    contact_frames = _select_contact_frames(frames_data, args.max_contact_frames)
    clip_step = args.clip_step if args.clip_step > 0 else (1 if n_frames <= 30 else 2)
    clip_frames: list[int] = [] if args.no_clip else list(range(f_start, f_end + 1, clip_step))
    if not args.no_clip and f_end not in clip_frames:
        clip_frames.append(f_end)
    render_frames = sorted(set(contact_frames) | set(clip_frames))

    _configure_cycles_cpu(args.width, args.height, args.samples)
    ignored_objects = _hide_foreign_renderables()
    red_mat = _create_xray_red_material()
    orig_mat_indices: dict[str, list[int]] = {}
    red_slot_index: dict[str, int] = {}
    for mn in ALL_MESH_NAMES:
        obj = bpy.data.objects[mn]
        orig_mat_indices[mn] = [int(p.material_index) for p in obj.data.polygons]
        red_slot_index[mn] = len(obj.data.materials)
        obj.data.materials.append(red_mat)

    raw_frames: dict[str, dict[str, Any]] = {}
    t_render_start = time.perf_counter()
    try:
        for frame in render_frames:
            scene.frame_set(frame)
            bpy.context.view_layer.update()

            # Restore original material slots, then highlight colliding polygons bright red
            hit_map = colliding_faces_cache[frame]
            for mn in ALL_MESH_NAMES:
                mesh = bpy.data.objects[mn].data
                orig = orig_mat_indices[mn]
                hits = hit_map[mn]
                r_idx = red_slot_index[mn]
                if hits:
                    for pi, p in enumerate(mesh.polygons):
                        p.material_index = r_idx if pi in hits else orig[pi]
                else:
                    for pi, p in enumerate(mesh.polygons):
                        p.material_index = orig[pi]
                mesh.update()

            fps_name = f"frame_{frame:04d}_xray_fps.png"
            scene.camera = cam_fps
            scene.render.filepath = str(out_dir / fps_name)
            t0 = time.perf_counter()
            bpy.ops.render.render(write_still=True)
            fps_sec = time.perf_counter() - t0

            side_name = f"frame_{frame:04d}_xray_side.png"
            scene.camera = cam_side
            scene.render.filepath = str(out_dir / side_name)
            t1 = time.perf_counter()
            bpy.ops.render.render(write_still=True)
            side_sec = time.perf_counter() - t1

            raw_frames[str(frame)] = {
                "fps_file": fps_name,
                "side_file": side_name,
                "render_sec": round(fps_sec + side_sec, 4),
            }
    finally:
        # Cleanly restore original materials on in-memory meshes
        for mn in ALL_MESH_NAMES:
            obj = bpy.data.objects[mn]
            orig = orig_mat_indices[mn]
            for pi, p in enumerate(obj.data.polygons):
                p.material_index = orig[pi]
            if len(obj.data.materials) > red_slot_index[mn]:
                obj.data.materials.pop(index=red_slot_index[mn])
            obj.data.update()

    total_render_sec = round(time.perf_counter() - t_render_start, 4)

    telemetry: dict[str, Any] = {
        "schema": "fps_animbench_telemetry_v2",
        "blender_version": bpy.app.version_string,
        "scene": {
            "frame_start": f_start,
            "frame_end": f_end,
            "frame_count": n_frames,
            "fps": fps,
        },
        "glb": glb_info,
        "summary": summary,
        "renders": {
            "width": args.width,
            "height": args.height,
            "samples": args.samples,
            "clip_step": clip_step,
            "contact_sheet_frames": contact_frames,
            "clip_frames": clip_frames,
            "total_render_sec": total_render_sec,
            "ignored_objects": ignored_objects,
            "raw_frames": raw_frames,
        },
        "frames": frames_data,
    }

    if not args.no_composite:
        try:
            outputs = composite_xray_outputs(telemetry, out_dir, make_clip=not args.no_clip)
            telemetry["renders"]["outputs"] = outputs
        except (ImportError, FileNotFoundError) as exc:
            telemetry["renders"]["composite_warning"] = str(exc)

    _write_json(out_dir / "telemetry.json", telemetry)
    print(
        f"[xray_render] Done | frames={n_frames} | rendered={len(render_frames)} ({total_render_sec:.2f}s) | "
        f"col_frames={summary['frames_with_collisions']} | max_col_polys={summary['max_colliding_polygons']} | "
        f"slide={summary['max_slide_travel_m']*1000:.1f}mm | mag={summary['max_mag_extract_m']*1000:.1f}mm"
    )
    return 0


def wrapper_main(args: argparse.Namespace) -> int:
    if not args.blend:
        raise ValueError("--blend is required when invoking xray_render.py outside Blender.")
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    blender_bin = resolve_blender_bin(args.blender)
    cmd = [
        blender_bin,
        "-b",
        "--factory-startup",
        "--disable-autoexec",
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
        str(out_dir),
        "--width",
        str(args.width),
        "--height",
        str(args.height),
        "--samples",
        str(args.samples),
        "--max-contact-frames",
        str(args.max_contact_frames),
        "--clip-step",
        str(args.clip_step),
        "--no-composite",
    ]
    if args.no_clip:
        cmd.append("--no-clip")
    if args.no_glb:
        cmd.append("--no-glb")
    subprocess.run(cmd, check=True)

    telemetry_path = out_dir / "telemetry.json"
    telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
    outputs = composite_xray_outputs(telemetry, out_dir, make_clip=not args.no_clip)
    telemetry["renders"]["outputs"] = outputs
    _write_json(telemetry_path, telemetry)
    print(f"[xray_render] Outputs: {outputs}")
    return 0


def main() -> int:
    args = parse_args()
    if INSIDE_BLENDER:
        return run_xray_in_blender(args)
    return wrapper_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
