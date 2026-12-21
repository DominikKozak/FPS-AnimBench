#!/usr/bin/env python3
"""Cross-platform headless Blender 4.5 LTS dual-camera preview renderer.

Can be executed in two ways:
1. Directly via Python (recommended on host or in Docker):
       uv run python environment/render_preview.py --smoke-test --start 1 --end 3 --make-video
2. Directly inside Blender:
       blender -b scene.blend --factory-startup --python environment/render_preview.py -- --start 1 --end 1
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
    import bpy  # type: ignore
    from mathutils import Vector  # type: ignore

    INSIDE_BLENDER = True
except ImportError:
    bpy = None  # type: ignore
    Vector = None  # type: ignore
    INSIDE_BLENDER = False


DEFAULT_FPS_CAM = "cam_fps"
DEFAULT_SIDE_CAM = "cam_side"
HEADER_HEIGHT = 38
SUBHEADER_HEIGHT = 24


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    if argv is None:
        argv = sys.argv[1:]
    if INSIDE_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]

    parser = argparse.ArgumentParser(
        description="Render dual-camera (FPS + side) headless preview frames with HUD."
    )
    parser.add_argument("--blend", type=str, default=None, help="Path to input .blend file.")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Generate an in-memory procedural calibration scene instead of opening a .blend.",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        default="artifacts/preview",
        help="Directory for rendered PNGs, composited views, metadata, and optional MP4.",
    )
    parser.add_argument("--start", type=int, default=1, help="First frame to render.")
    parser.add_argument("--end", type=int, default=1, help="Last frame to render (inclusive).")
    parser.add_argument("--step", type=int, default=1, help="Frame step.")
    parser.add_argument(
        "--frames",
        type=str,
        default=None,
        help="Optional comma-separated explicit frame list (overrides start/end/step).",
    )
    parser.add_argument("--width", type=int, default=640, help="Per-camera render width.")
    parser.add_argument("--height", type=int, default=360, help="Per-camera render height.")
    parser.add_argument("--samples", type=int, default=16, help="Cycles CPU sample count.")
    parser.add_argument(
        "--engine",
        type=str,
        default="CYCLES",
        choices=["CYCLES", "BLENDER_WORKBENCH", "BLENDER_EEVEE_NEXT"],
        help="Blender render engine (default: CYCLES on CPU).",
    )
    parser.add_argument("--fps-cam", type=str, default=DEFAULT_FPS_CAM, help="FPS camera name.")
    parser.add_argument("--side-cam", type=str, default=DEFAULT_SIDE_CAM, help="Side camera name.")
    parser.add_argument(
        "--make-video",
        action="store_true",
        help="Encode side-by-side sequence into preview_side_by_side.mp4 via ffmpeg.",
    )
    parser.add_argument(
        "--video-fps",
        type=float,
        default=6.0,
        help="Framerate for preview_side_by_side.mp4 (default: 6.0).",
    )
    parser.add_argument(
        "--blender",
        type=str,
        default=None,
        help="Explicit path to Blender executable (wrapper mode only).",
    )
    parser.add_argument(
        "--no-composite",
        action="store_true",
        help="Internal flag: render raw camera PNGs and metadata only, skip compositing.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Stream raw Blender/Cycles output directly to stdout instead of writing a log file.",
    )
    parser.add_argument(
        "--log-file",
        type=str,
        default=None,
        help="Path for raw Blender/Cycles stdout/stderr when --verbose is not set (default: <tempdir>/render_preview.log).",
    )
    args = parser.parse_args(argv)
    if args.width <= 0 or args.height <= 0:
        parser.error("--width and --height must be > 0.")
    if args.samples <= 0:
        parser.error("--samples must be > 0.")
    if args.video_fps <= 0:
        parser.error("--video-fps must be > 0.")
    if args.frames:
        try:
            frame_list = [int(item.strip()) for item in args.frames.split(",") if item.strip()]
        except ValueError:
            parser.error("--frames must be a comma-separated list of integers.")
        if not frame_list:
            parser.error("--frames did not contain any valid integer frame numbers.")
        args.frame_list = frame_list
    else:
        if args.step <= 0:
            parser.error("--step must be > 0.")
        if args.end < args.start:
            parser.error("--end must be >= --start.")
        args.frame_list = list(range(args.start, args.end + 1, args.step))
        if args.end not in args.frame_list:
            args.frame_list.append(args.end)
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
        candidates.extend(
            [
                r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe",
            ]
        )
        candidates.extend(
            sorted(
                glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"),
                reverse=True,
            )
        )
    else:
        candidates.extend(["/usr/local/bin/blender", "/opt/blender/blender", "/usr/bin/blender"])

    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))

    raise FileNotFoundError(
        "Blender 4.5 executable not found. Pass --blender or set BLENDER_BIN."
    )


def _load_font(size: int, bold: bool = False) -> Any:
    from PIL import ImageFont

    names = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/seguisb.ttf",
            "DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "DejaVuSans.ttf",
        ]
    )
    for font_path in names:
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def composite_outputs(meta: dict[str, Any], out_dir: Path, make_video: bool, video_fps: float) -> dict[str, Any]:
    """Compose per-frame side-by-side HUD PNGs, contact sheet, and optional MP4."""
    from PIL import Image, ImageDraw

    frames_info: list[dict[str, Any]] = meta.get("frames", [])
    if not frames_info:
        return {}

    font_title = _load_font(16, bold=True)
    font_sub = _load_font(13, bold=True)
    engine = meta.get("engine", "CYCLES")
    device = meta.get("device", "CPU")
    width = int(meta.get("width", 640))
    height = int(meta.get("height", 360))
    samples = int(meta.get("samples", 16))
    fps_cam = meta.get("fps_cam", DEFAULT_FPS_CAM)
    side_cam = meta.get("side_cam", DEFAULT_SIDE_CAM)

    sbs_paths: list[Path] = []
    sheet_size: tuple[int, int] | None = None
    for entry in frames_info:
        frame_num = int(entry["frame"])
        elapsed = float(entry.get("total_sec", 0.0))
        with Image.open(out_dir / entry["fps_file"]) as raw_fps:
            fps_img = raw_fps.convert("RGB")
        with Image.open(out_dir / entry["side_file"]) as raw_side:
            side_img = raw_side.convert("RGB")
        if fps_img.size != (width, height):
            fps_img = fps_img.resize((width, height), Image.Resampling.LANCZOS)
        if side_img.size != (width, height):
            side_img = side_img.resize((width, height), Image.Resampling.LANCZOS)

        divider_w = 2
        canvas_w = width * 2 + divider_w
        canvas_h = HEADER_HEIGHT + SUBHEADER_HEIGHT + height
        # Ensure even dimensions for H.264 yuv420p compatibility.
        if canvas_w % 2 != 0:
            canvas_w += 1
        if canvas_h % 2 != 0:
            canvas_h += 1

        canvas = Image.new("RGB", (canvas_w, canvas_h), (15, 20, 29))
        draw = ImageDraw.Draw(canvas)

        # Header HUD bar
        draw.rectangle([0, 0, canvas_w - 1, HEADER_HEIGHT - 1], fill=(20, 25, 35))
        draw.rectangle([0, HEADER_HEIGHT - 2, canvas_w - 1, HEADER_HEIGHT - 1], fill=(240, 106, 26))
        header_text = (
            f"FPS-AnimBench Preview  |  Frame {frame_num}  |  "
            f"{engine} {device} {width}x{height} @ {samples}spp  |  {elapsed:.2f}s"
        )
        draw.text((14, 10), header_text, fill=(241, 245, 249), font=font_title)

        # Sub-header camera labels
        sub_y0 = HEADER_HEIGHT
        sub_y1 = HEADER_HEIGHT + SUBHEADER_HEIGHT
        draw.rectangle([0, sub_y0, canvas_w - 1, sub_y1 - 1], fill=(29, 36, 50))
        draw.text((14, sub_y0 + 5), f"FPS VIEW ({fps_cam})", fill=(251, 146, 60), font=font_sub)
        draw.text(
            (width + divider_w + 14, sub_y0 + 5),
            f"SIDE VIEW ({side_cam})",
            fill=(96, 165, 250),
            font=font_sub,
        )

        # Side-by-side images + center divider
        canvas.paste(fps_img, (0, sub_y1))
        draw.rectangle([width, sub_y0, width + divider_w - 1, canvas_h - 1], fill=(51, 65, 85))
        canvas.paste(side_img, (width + divider_w, sub_y1))

        sbs_name = f"frame_{frame_num:04d}_sbs.png"
        sbs_path = out_dir / sbs_name
        canvas.save(sbs_path, format="PNG")
        sheet_size = canvas.size
        entry["sbs_file"] = sbs_name
        sbs_paths.append(sbs_path)

    outputs: dict[str, Any] = {}
    preview_path = out_dir / "preview_side_by_side.png"
    shutil.copyfile(sbs_paths[0], preview_path)
    outputs["preview_side_by_side"] = preview_path.name

    if len(sbs_paths) > 1 and sheet_size is not None:
        gap = 8
        sheet_w = sheet_size[0]
        sheet_h = sheet_size[1] * len(sbs_paths) + gap * (len(sbs_paths) - 1)
        sheet = Image.new("RGB", (sheet_w, sheet_h), (10, 14, 21))
        y = 0
        for sbs_path in sbs_paths:
            with Image.open(sbs_path) as im:
                sheet.paste(im.convert("RGB"), (0, y))
                y += im.height + gap
        sheet_path = out_dir / "contact_sheet.png"
        sheet.save(sheet_path, format="PNG")
        outputs["contact_sheet"] = sheet_path.name

    if make_video and len(sbs_paths) > 1:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise FileNotFoundError("ffmpeg not found on PATH; required for --make-video.")
        mp4_path = out_dir / "preview_side_by_side.mp4"
        with tempfile.TemporaryDirectory(prefix="fpsbench_seq_") as seq_dir_str:
            seq_dir = Path(seq_dir_str)
            for idx, sbs in enumerate(sbs_paths, start=1):
                shutil.copyfile(sbs, seq_dir / f"seq_{idx:04d}.png")
            cmd = [
                ffmpeg_bin,
                "-y",
                "-loglevel",
                "error",
                "-framerate",
                str(video_fps),
                "-start_number",
                "1",
                "-i",
                str(seq_dir / "seq_%04d.png"),
                "-frames:v",
                str(len(sbs_paths)),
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
        outputs["video"] = mp4_path.name

    return outputs


# ---------------------------------------------------------------------------
# Blender-side scene generation and rendering
# ---------------------------------------------------------------------------


def _make_material(name: str, hex_color: str, roughness: float = 0.45, metallic: float = 0.0) -> Any:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        raise RuntimeError(f"Principled BSDF node missing in material '{name}'.")
    r = int(hex_color[1:3], 16) / 255.0
    g = int(hex_color[3:5], 16) / 255.0
    b = int(hex_color[5:7], 16) / 255.0

    # Convert sRGB hex to linear RGB for accurate Standard view transform output.
    def to_lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    bsdf.inputs["Base Color"].default_value = (to_lin(r), to_lin(g), to_lin(b), 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return mat


def _add_box(
    name: str,
    size: tuple[float, float, float],
    location: tuple[float, float, float],
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0),
    material: Any = None,
    parent: Any = None,
) -> Any:
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=location, rotation=rotation)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if material is not None:
        obj.data.materials.append(material)
    if parent is not None:
        obj.parent = parent
    return obj


def _look_at(obj: Any, target: tuple[float, float, float]) -> None:
    direction = Vector(target) - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _create_camera(
    name: str,
    location: tuple[float, float, float],
    target: tuple[float, float, float],
    fov_deg: float | None = None,
    lens_mm: float | None = None,
) -> Any:
    cam_data = bpy.data.cameras.new(name=name)
    cam_data.clip_start = 0.01
    cam_data.clip_end = 100.0
    cam_data.sensor_fit = "HORIZONTAL"
    cam_data.sensor_width = 36.0
    if fov_deg is not None:
        cam_data.lens_unit = "FOV"
        cam_data.angle = math.radians(fov_deg)
    elif lens_mm is not None:
        cam_data.lens_unit = "MILLIMETERS"
        cam_data.lens = lens_mm
    cam_obj = bpy.data.objects.new(name, cam_data)
    bpy.context.scene.collection.objects.link(cam_obj)
    cam_obj.location = Vector(location)
    _look_at(cam_obj, target)
    return cam_obj


def build_smoke_test_scene(frame_list: list[int], fps_cam_name: str, side_cam_name: str) -> None:
    """Create a procedural blockout pistol + gloved hands calibration scene in memory."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 30
    scene.frame_start = min(frame_list)
    scene.frame_end = max(frame_list)

    # World backdrop
    world = bpy.data.worlds.new("SmokeWorld")
    scene.world = world
    world.use_nodes = True
    bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
    if bg is None:
        raise RuntimeError("Background node missing in SmokeWorld.")
    bg.inputs["Color"].default_value = (0.045, 0.058, 0.085, 1.0)
    bg.inputs["Strength"].default_value = 0.9

    # Materials matching FPS-AnimBench color coding
    mat_frame = _make_material("Mat_Frame", "#2A2E35", roughness=0.55, metallic=0.25)
    mat_slide = _make_material("Mat_Slide", "#F06A1A", roughness=0.35, metallic=0.2)
    mat_mag = _make_material("Mat_Magazine", "#1E6EEB", roughness=0.40, metallic=0.15)
    mat_trigger = _make_material("Mat_Trigger", "#E02424", roughness=0.35, metallic=0.1)
    mat_barrel = _make_material("Mat_Barrel", "#6B7280", roughness=0.30, metallic=0.75)
    mat_glove = _make_material("Mat_Glove", "#4A5568", roughness=0.75, metallic=0.0)
    mat_cuff = _make_material("Mat_Cuff", "#8D99AE", roughness=0.65, metallic=0.0)
    mat_sight = _make_material("Mat_Sight", "#E2E8F0", roughness=0.35, metallic=0.1)
    mat_floor = _make_material("Mat_Floor", "#1E2532", roughness=0.90, metallic=0.0)
    mat_grid = _make_material("Mat_GridLine", "#334155", roughness=0.85, metallic=0.0)

    # Calibration floor & subtle grid strips
    _add_box("ref_floor", (2.8, 2.8, 0.01), (0.0, 0.2, -0.34), material=mat_floor)
    for i in range(-5, 6):
        offset = i * 0.2
        _add_box(f"grid_x_{i}", (2.4, 0.004, 0.002), (0.0, 0.2 + offset, -0.334), material=mat_grid)
        _add_box(f"grid_y_{i}", (0.004, 2.4, 0.002), (offset, 0.2, -0.334), material=mat_grid)

    # Pistol root Empty (+Y forward, +X right, +Z up)
    pistol_root = bpy.data.objects.new("pistol_root", None)
    scene.collection.objects.link(pistol_root)
    pistol_root.location = (0.0, 0.0, 0.0)

    # Frame (dark gray)
    _add_box("wpn_frame_receiver", (0.029, 0.215, 0.032), (0.0, 0.055, 0.020), material=mat_frame, parent=pistol_root)
    _add_box(
        "wpn_frame_grip",
        (0.030, 0.050, 0.120),
        (0.0, -0.018, -0.048),
        rotation=(math.radians(-15.0), 0.0, 0.0),
        material=mat_frame,
        parent=pistol_root,
    )
    # Trigger guard
    _add_box("wpn_guard_bottom", (0.016, 0.055, 0.007), (0.0, 0.048, -0.026), material=mat_frame, parent=pistol_root)
    _add_box("wpn_guard_front", (0.016, 0.007, 0.035), (0.0, 0.075, -0.010), material=mat_frame, parent=pistol_root)

    # Trigger (bright red)
    _add_box(
        "wpn_trigger",
        (0.009, 0.010, 0.024),
        (0.0, 0.048, -0.006),
        rotation=(math.radians(14.0), 0.0, 0.0),
        material=mat_trigger,
        parent=pistol_root,
    )

    # Barrel (steel)
    _add_box("wpn_barrel", (0.013, 0.155, 0.013), (0.0, 0.098, 0.052), material=mat_barrel, parent=pistol_root)

    # Magazine (bright blue, protruding slightly below grip for clear silhouette)
    mag_obj = _add_box(
        "wpn_mag_body",
        (0.023, 0.038, 0.130),
        (0.0, -0.024, -0.064),
        rotation=(math.radians(-15.0), 0.0, 0.0),
        material=mat_mag,
        parent=pistol_root,
    )
    _add_box(
        "wpn_mag_baseplate",
        (0.033, 0.054, 0.014),
        (0.0, -0.040, -0.125),
        rotation=(math.radians(-15.0), 0.0, 0.0),
        material=mat_mag,
        parent=mag_obj,
    )

    # Slide (bright orange, reciprocating along local Y)
    slide_root = bpy.data.objects.new("wpn_slide_pivot", None)
    scene.collection.objects.link(slide_root)
    slide_root.parent = pistol_root
    _add_box("wpn_slide_body", (0.028, 0.212, 0.033), (0.0, 0.055, 0.054), material=mat_slide, parent=slide_root)
    _add_box("wpn_rear_sight_l", (0.007, 0.010, 0.009), (-0.009, -0.038, 0.074), material=mat_sight, parent=slide_root)
    _add_box("wpn_rear_sight_r", (0.007, 0.010, 0.009), (0.009, -0.038, 0.074), material=mat_sight, parent=slide_root)
    _add_box("wpn_front_sight", (0.005, 0.009, 0.010), (0.0, 0.150, 0.075), material=mat_sight, parent=slide_root)

    # Gloved hand blockouts (clean non-clipping silhouette for framing check)
    _add_box(
        "hand_R_palm",
        (0.024, 0.072, 0.088),
        (0.030, -0.032, -0.042),
        rotation=(math.radians(-15.0), 0.0, math.radians(6.0)),
        material=mat_glove,
        parent=pistol_root,
    )
    _add_box(
        "hand_R_fingers",
        (0.026, 0.038, 0.070),
        (0.004, 0.005, -0.068),
        rotation=(math.radians(-15.0), 0.0, 0.0),
        material=mat_glove,
        parent=pistol_root,
    )
    _add_box(
        "hand_R_index_safe",
        (0.014, 0.062, 0.014),
        (0.025, 0.042, 0.006),
        material=mat_glove,
        parent=pistol_root,
    )
    _add_box(
        "hand_R_forearm",
        (0.060, 0.240, 0.060),
        (0.088, -0.175, -0.095),
        rotation=(math.radians(-14.0), 0.0, math.radians(20.0)),
        material=mat_cuff,
        parent=pistol_root,
    )

    _add_box(
        "hand_L_palm",
        (0.024, 0.076, 0.084),
        (-0.032, -0.020, -0.046),
        rotation=(math.radians(-15.0), 0.0, math.radians(-8.0)),
        material=mat_glove,
        parent=pistol_root,
    )
    _add_box(
        "hand_L_forearm",
        (0.058, 0.240, 0.058),
        (-0.096, -0.165, -0.105),
        rotation=(math.radians(-16.0), 0.0, math.radians(-22.0)),
        material=mat_cuff,
        parent=pistol_root,
    )

    # Animate recoil pulse across frame_list so idle, peak, and recovery frames visibly differ
    for idx, frame in enumerate(frame_list):
        if len(frame_list) == 1 or idx == 0:
            t = 0.0
        elif idx == 1:
            t = 1.0
        else:
            frac = (idx - 1) / max(len(frame_list) - 1, 1)
            t = max(0.25, 0.75 * (1.0 - frac))
        slide_root.location = (0.0, -0.048 * t, 0.0)
        slide_root.keyframe_insert(data_path="location", frame=frame)
        pistol_root.rotation_euler = (math.radians(10.0 * t), 0.0, 0.0)
        pistol_root.location = (0.0, -0.015 * t, 0.012 * t)
        pistol_root.keyframe_insert(data_path="rotation_euler", frame=frame)
        pistol_root.keyframe_insert(data_path="location", frame=frame)

    # Studio 3-point lighting
    def add_area_light(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], energy: float, size: float, color: tuple[float, float, float]) -> None:
        ldata = bpy.data.lights.new(name=name, type="AREA")
        ldata.energy = energy
        ldata.size = size
        ldata.color = color
        lobj = bpy.data.objects.new(name, ldata)
        scene.collection.objects.link(lobj)
        lobj.location = Vector(loc)
        _look_at(lobj, target)

    add_area_light("key_light", (0.7, -0.2, 0.65), (0.0, 0.03, 0.0), energy=12.0, size=0.8, color=(1.0, 0.97, 0.92))
    add_area_light("fill_light", (-0.8, -0.4, 0.25), (0.0, 0.03, 0.0), energy=7.5, size=1.0, color=(0.82, 0.90, 1.0))
    add_area_light("rim_light", (0.1, 0.75, 0.45), (0.0, 0.03, 0.0), energy=12.0, size=0.6, color=(1.0, 1.0, 1.0))

    # Fixed FPS (~70 deg horizontal FOV) and Side inspection cameras
    _create_camera(fps_cam_name, location=(0.075, -0.40, 0.145), target=(0.0, 0.05, -0.015), fov_deg=70.0)
    _create_camera(side_cam_name, location=(0.72, 0.00, -0.015), target=(0.0, 0.00, -0.015), lens_mm=45.0)


def configure_render_engine(engine: str, width: int, height: int, samples: int) -> str:
    scene = bpy.context.scene
    if engine == "CYCLES":
        import addon_utils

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
        device = "CPU"
    else:
        scene.render.engine = engine
        device = "RASTER"

    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.use_file_extension = True
    scene.display_settings.display_device = "sRGB"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    return device


def blender_main(args: argparse.Namespace) -> None:
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.blend and not args.smoke_test:
        bpy.ops.wm.open_mainfile(filepath=str(Path(args.blend).resolve()))
    elif args.smoke_test or not bpy.data.filepath:
        build_smoke_test_scene(args.frame_list, args.fps_cam, args.side_cam)
    # Otherwise keep the .blend file already opened via `blender -b scene.blend`.

    scene = bpy.context.scene
    fps_cam = bpy.data.objects.get(args.fps_cam)
    side_cam = bpy.data.objects.get(args.side_cam)
    if fps_cam is None or fps_cam.type != "CAMERA":
        raise RuntimeError(f"FPS camera '{args.fps_cam}' not found in scene.")
    if side_cam is None or side_cam.type != "CAMERA":
        raise RuntimeError(f"Side camera '{args.side_cam}' not found in scene.")

    device = configure_render_engine(args.engine, args.width, args.height, args.samples)

    frames_meta: list[dict[str, Any]] = []
    t_total_start = time.perf_counter()

    for frame in args.frame_list:
        scene.frame_set(frame)
        bpy.context.view_layer.update()

        fps_name = f"frame_{frame:04d}_fps.png"
        scene.camera = fps_cam
        scene.render.filepath = str(out_dir / fps_name)
        t0 = time.perf_counter()
        bpy.ops.render.render(write_still=True)
        fps_sec = time.perf_counter() - t0

        side_name = f"frame_{frame:04d}_side.png"
        scene.camera = side_cam
        scene.render.filepath = str(out_dir / side_name)
        t1 = time.perf_counter()
        bpy.ops.render.render(write_still=True)
        side_sec = time.perf_counter() - t1

        frames_meta.append(
            {
                "frame": frame,
                "fps_file": fps_name,
                "side_file": side_name,
                "fps_sec": round(fps_sec, 4),
                "side_sec": round(side_sec, 4),
                "total_sec": round(fps_sec + side_sec, 4),
            }
        )

    meta: dict[str, Any] = {
        "blender_version": bpy.app.version_string,
        "engine": args.engine,
        "device": device,
        "width": args.width,
        "height": args.height,
        "samples": args.samples,
        "fps_cam": args.fps_cam,
        "side_cam": args.side_cam,
        "smoke_test": bool(args.smoke_test or not args.blend),
        "total_render_sec": round(time.perf_counter() - t_total_start, 4),
        "frames": frames_meta,
    }

    if not args.no_composite:
        try:
            outputs = composite_outputs(meta, out_dir, args.make_video, args.video_fps)
            meta["outputs"] = outputs
        except ImportError:
            meta["composite_warning"] = (
                "Pillow not installed in Blender Python; raw camera PNGs saved without HUD."
            )

    with open(out_dir / "render_meta.json", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(meta, indent=2) + "\n")
    print(f"[render_preview] Rendered {len(frames_meta)} frame(s) in {meta['total_render_sec']:.2f}s -> {out_dir}")


# ---------------------------------------------------------------------------
# Host / Docker Python wrapper mode
# ---------------------------------------------------------------------------


def wrapper_main(args: argparse.Namespace) -> None:
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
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
        "--out-dir",
        str(out_dir),
        "--width",
        str(args.width),
        "--height",
        str(args.height),
        "--samples",
        str(args.samples),
        "--engine",
        args.engine,
        "--fps-cam",
        args.fps_cam,
        "--side-cam",
        args.side_cam,
        "--no-composite",
    ]
    if sys.platform.startswith("linux") and args.engine != "CYCLES" and not os.environ.get("DISPLAY"):
        xvfb_bin = shutil.which("xvfb-run")
        if xvfb_bin:
            cmd = [xvfb_bin, "-a", *cmd]
    if args.smoke_test or not args.blend:
        cmd.append("--smoke-test")
    else:
        cmd.extend(["--blend", str(Path(args.blend).resolve())])

    if args.frames:
        cmd.extend(["--frames", args.frames])
    else:
        cmd.extend(["--start", str(args.start), "--end", str(args.end), "--step", str(args.step)])

    if args.verbose:
        subprocess.run(cmd, check=True)
        log_path: Path | None = None
    else:
        log_path = (
            Path(args.log_file).resolve()
            if args.log_file
            else Path(tempfile.gettempdir()) / "render_preview.log"
        )
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "w", encoding="utf-8", newline="\n") as log_fh:
            proc = subprocess.run(cmd, stdout=log_fh, stderr=subprocess.STDOUT, check=False)
        if proc.returncode != 0:
            tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
            print(
                f"[render_preview] ERROR (exit {proc.returncode}); full log: {log_path}\n"
                + "\n".join(tail),
                file=sys.stderr,
            )
            raise SystemExit(proc.returncode)

    meta_path = out_dir / "render_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    outputs = composite_outputs(meta, out_dir, args.make_video, args.video_fps)
    meta["outputs"] = outputs
    with open(meta_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(meta, indent=2) + "\n")
    frames = meta.get("frames", [])
    key_paths = [str(out_dir / name) for name in outputs.values()]
    sbs_files = [str(out_dir / f["sbs_file"]) for f in frames if "sbs_file" in f]
    print(
        f"[render_preview] OK: {len(frames)} frame(s) in {meta['total_render_sec']:.2f}s "
        f"({meta.get('engine', 'CYCLES')} {meta.get('device', 'CPU')} "
        f"{meta.get('width')}x{meta.get('height')} @ {meta.get('samples')}spp)"
    )
    if key_paths:
        print(f"[render_preview] Key outputs: {', '.join(key_paths)}")
    if sbs_files:
        if len(sbs_files) == 1:
            print(f"[render_preview] SBS frames: {sbs_files[0]} (1 file)")
        else:
            print(f"[render_preview] SBS frames: {sbs_files[0]} .. {sbs_files[-1]} ({len(sbs_files)} files)")
    if log_path is not None:
        print(f"[render_preview] Raw Cycles log: {log_path}")


def main() -> None:
    args = parse_args()
    if INSIDE_BLENDER:
        blender_main(args)
    else:
        wrapper_main(args)


if __name__ == "__main__":
    main()
