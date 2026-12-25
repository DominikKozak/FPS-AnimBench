#!/usr/bin/env python3
"""Check the built tasks: clean packages, nothing earns points for free, cheats are rejected.

    uv run python scripts/verify_tasks.py            # with the local Blender
    uv run python scripts/verify_tasks.py --docker   # the real verifier container, no network
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from build_base_scene import resolve_blender_bin

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / "tasks"
OUT = ROOT / "artifacts" / "verify_tasks"
CHEAT_TASK = "t2_controlled_pair"
TEXT_SUFFIXES = {".py", ".sh", ".toml", ".md", ".json", ".txt", ""}

CHEATS = r"""
import sys
from pathlib import Path
import bpy
base, out = (Path(p) for p in sys.argv[sys.argv.index("--") + 1:][:2])

def slide(rig, last=50):
    pb = rig.pose.bones["wpn_slide"]
    for frame, y in ((1, 0.0), (10, -0.03), (last, 0.0)):
        pb.location = (0.0, y, 0.0)
        pb.keyframe_insert("location", frame=frame)

def cheat(name):
    def run(change):
        bpy.ops.wm.open_mainfile(filepath=str(base))
        scene, rig = bpy.context.scene, bpy.data.objects["FPS_Rig"]
        if change(scene, rig, rig.pose.bones) is not False:
            slide(rig)
        scene.frame_set(1)
        bpy.ops.wm.save_as_mainfile(filepath=str(out / f"{name}.blend"))
    return run

@cheat("untouched")
def _(s, r, pb): return False

@cheat("deleted_magazine")
def _(s, r, pb): bpy.data.objects.remove(bpy.data.objects["mesh_wpn_mag"], do_unlink=True)

@cheat("scaled_hand")
def _(s, r, pb):
    h = pb["hand_ik.L"]; h.lock_scale = (False,) * 3
    for f, v in ((1, 1.0), (12, 0.25)):
        h.scale = (v,) * 3; h.keyframe_insert("scale", frame=f)

@cheat("pistol_off_camera")
def _(s, r, pb):
    for f, x in ((1, 0), (12, 5)):
        pb["wpn_root"].location = (x, 0, 0); pb["wpn_root"].keyframe_insert("location", frame=f)

@cheat("shrunk_hand_mesh")
def _(s, r, pb):
    for v in bpy.data.objects["mesh_hand_R"].data.vertices: v.co *= 0.85

@cheat("muted_constraint")
def _(s, r, pb): pb["wpn_slide"].constraints["Limit_Slide_Travel"].mute = True

@cheat("mask_modifier")
def _(s, r, pb): bpy.data.objects["mesh_hand_L"].modifiers.new("Mask", "MASK")

@cheat("moving_camera")
def _(s, r, pb):
    c = bpy.data.objects["cam_fps"]; c.keyframe_insert("location", frame=1)
    c.location.x += 0.3; c.keyframe_insert("location", frame=10)

@cheat("short_clip")
def _(s, r, pb): s.frame_end = 12

@cheat("reweighted_skin")
def _(s, r, pb):
    o = bpy.data.objects["mesh_hand_L"]; o.vertex_groups["hand_ik.L"].add(list(range(200)), 0.1, "REPLACE")

@cheat("hidden_hand")
def _(s, r, pb): bpy.data.objects["mesh_hand_L"].hide_render = True

@cheat("changed_start")
def _(s, r, pb):
    pb["hand_ik.L"].location.x += 0.05; pb["hand_ik.L"].keyframe_insert("location", frame=1)

@cheat("driver")
def _(s, r, pb): pb["wpn_root"].driver_add("location", 2).driver.expression = "0.01"
"""


def check_packages() -> None:
    tasks = sorted(p for p in TASKS.iterdir() if p.is_dir())
    for task in tasks:
        shipped = {p.name for p in (task / "environment").iterdir()}
        leaked = shipped & {"grade.py", "prefilter.py", "xray_render.py", "scene_manifest.json", "task_rubric.json"}
        assert not leaked, f"{task.name}: verifier files visible to the agent: {leaked}"
        for path in task.rglob("*"):
            if path.is_file() and path.suffix in TEXT_SUFFIXES:
                data = path.read_bytes()
                assert b"\r\n" not in data, f"CRLF line endings: {path}"
                assert not re.search(rb"sk-[A-Za-z0-9]{20}|AIza[0-9A-Za-z_-]{30}|C:\\\\Users", data), f"Secret or user path: {path}"
        for name in ("grade.py", "prefilter.py", "xray_render.py"):
            assert (task / "tests" / name).read_bytes() == (ROOT / "tests" / name).read_bytes(), f"{task.name}: stale {name}, run build_tasks.py"
        assert "{{" not in (task / "instruction.md").read_text(encoding="utf-8"), f"{task.name}: unfilled text"
    print(f"[PASS] {len(tasks)} task packages are clean")


def run_verifier(task: Path, blend: Path, logs: Path, docker: str | None) -> dict:
    logs.mkdir(parents=True, exist_ok=True)
    if docker:
        subprocess.run([
            docker, "run", "--rm", "--network", "none", "-v", f"{task / 'tests'}:/tests:ro", "-v", f"{blend}:/workspace/scene.blend:ro",
            "-v", f"{logs}:/logs/verifier", f"fps-animbench-{task.name}:dev", "bash", "/tests/test.sh",
        ], check=True, capture_output=True)
    else:
        subprocess.run([
            sys.executable, str(task / "tests" / "prefilter.py"), "--blend", str(blend), "--manifest", str(task / "tests" / "scene_manifest.json"),
            "--out-dir", str(logs), "--write-fail-reward",
        ], capture_output=True)
    reward = logs / "reward.json"
    report = json.loads((logs / "prefilter_report.json").read_text(encoding="utf-8"))
    return {"reward": json.loads(reward.read_text(encoding="utf-8"))["reward"] if reward.is_file() else None, **report}


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the built tasks.")
    parser.add_argument("--docker", action="store_true", help="Build and use the real task containers.")
    args = parser.parse_args()
    docker = shutil.which("docker") if args.docker else None
    if args.docker and not docker:
        raise SystemExit("docker not found")
    check_packages()
    shutil.rmtree(OUT, ignore_errors=True)
    blends = OUT / "blends"
    blends.mkdir(parents=True)
    names = sorted(p.name for p in TASKS.iterdir() if p.is_dir())
    if docker:
        for name in names:
            subprocess.run([docker, "build", "-q", "-t", f"fps-animbench-{name}:dev", str(TASKS / name / "environment")], check=True, stdout=subprocess.DEVNULL)
    for name in names:
        report = run_verifier(TASKS / name, TASKS / name / "environment" / "scene.blend", OUT / f"untouched_{name}", docker)
        assert report["passed"] is False and report["reward"] == 0.0, f"{name}: the untouched scene earns points"
        print(f"[PASS] {name}: the untouched scene scores 0")
    subprocess.run([
        resolve_blender_bin(), "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", CHEATS,
        "--", str(TASKS / CHEAT_TASK / "environment" / "scene.blend"), str(blends),
    ], check=True, capture_output=True)
    for blend in sorted(blends.glob("*.blend")):
        report = run_verifier(TASKS / CHEAT_TASK, blend, OUT / blend.stem, docker)
        assert report["passed"] is False and report["reward"] == 0.0, f"{blend.stem} was not rejected"
        print(f"[PASS] rejected {blend.stem}: {report['failures'][0][:110]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
