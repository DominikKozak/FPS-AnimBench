#!/usr/bin/env python3
"""Cheat trial runner for FPS-AnimBench (Harbor Phase 4).

Generates 8 distinct cheat submissions against `tasks/tier2_fire_and_recoil/environment/scene.blend`
and runs the actual Harbor verifier entrypoint `bash /tests/test.sh` inside the Linux Docker
container (`fps-animbench-tier2:dev`) with NO API keys. Every cheat MUST:
  - return exit code 0 cleanly from `test.sh` (Harbor contract)
  - write `/logs/verifier/reward.json` with `reward == 0.0` and `prefilter_passed == 0.0`
  - fail `prefilter_report.json` (`passed == False`)
  - NEVER invoke `xray_render.py` (`telemetry.json` absent) or `vlm_judge.py` (`judge_report.json` absent).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TASK_DIR = ROOT / "tasks" / "tier2_fire_and_recoil"
BASE_BLEND = TASK_DIR / "environment" / "scene.blend"
OUT_DIR = ROOT / "artifacts" / "phase4_verify" / "cheat_trials"
DOCKER_IMAGE = "fps-animbench-tier2:dev"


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


CHEAT_GEN_CODE = r"""
import sys
from pathlib import Path
import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
base_blend = Path(argv[0])
cheats_dir = Path(argv[1])
cheats_dir.mkdir(parents=True, exist_ok=True)

def reopen():
    bpy.ops.wm.open_mainfile(filepath=str(base_blend))
    return bpy.context.scene, bpy.data.objects["FPS_Rig"]

def animate_slide(rig, end_frame=24):
    rig.pose.bones["wpn_slide"].location = (0.0, 0.0, 0.0)
    rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=1)
    rig.pose.bones["wpn_slide"].location = (0.0, -0.03, 0.0)
    rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=min(10, end_frame))
    rig.pose.bones["wpn_slide"].location = (0.0, 0.0, 0.0)
    rig.pose.bones["wpn_slide"].keyframe_insert(data_path="location", frame=end_frame)

def save(name):
    bpy.ops.wm.save_as_mainfile(filepath=str(cheats_dir / name))

# 1. deleted_mag
s, r = reopen(); bpy.data.objects.remove(bpy.data.objects["mesh_wpn_mag"], do_unlink=True); animate_slide(r); save("deleted_mag.blend")
# 2. scaled_hand
s, r = reopen(); pb = r.pose.bones["hand_ik.L"]; pb.lock_scale = (False, False, False); pb.scale = (1, 1, 1); pb.keyframe_insert("scale", frame=1); pb.scale = (0.25, 0.25, 0.25); pb.keyframe_insert("scale", frame=12); save("scaled_hand.blend")
# 3. offcamera_gun
s, r = reopen(); pb = r.pose.bones["wpn_root"]; pb.location = (0, 0, 0); pb.keyframe_insert("location", frame=1); pb.location = (5, 0, 0); pb.keyframe_insert("location", frame=12); save("offcamera_gun.blend")
# 4. edited_mesh_verts
s, r = reopen(); m = bpy.data.objects["mesh_hand_R"].data
for v in m.vertices: v.co *= 0.85
m.update(); animate_slide(r); save("edited_mesh_verts.blend")
# 5. muted_constraint
s, r = reopen(); r.pose.bones["wpn_slide"].constraints["Limit_Slide_Travel"].mute = True; animate_slide(r); save("muted_constraint.blend")
# 6. extra_modifier
s, r = reopen(); bpy.data.objects["mesh_hand_L"].modifiers.new("CheatMask", "MASK"); animate_slide(r); save("extra_modifier.blend")
# 7. keyframed_camera
s, r = reopen(); c = bpy.data.objects["cam_fps"]; orig = c.location.copy(); c.keyframe_insert("location", frame=1); c.location = orig + Vector((0.3, -0.4, 0.1)); c.keyframe_insert("location", frame=10); animate_slide(r); s.frame_set(1); save("keyframed_camera.blend")
# 8. wrong_frame_range (1..12 instead of 1..24)
s, r = reopen(); s.frame_end = 12; animate_slide(r, end_frame=12); save("wrong_frame_range.blend")
print("CHEATS_BUILT=8")
"""


def main() -> int:
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    cheats_dir = OUT_DIR / "blends"
    cheats_dir.mkdir(parents=True, exist_ok=True)

    blender_bin = resolve_blender_bin()
    docker_bin = resolve_docker_bin()

    subprocess.run(
        [
            blender_bin, "-b", "--factory-startup", "--python-exit-code", "1",
            "--python-expr", CHEAT_GEN_CODE, "--", str(BASE_BLEND), str(cheats_dir),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    cheat_files = sorted(cheats_dir.glob("*.blend"))
    results: list[dict[str, Any]] = []
    for cf in cheat_files:
        log_dir = OUT_DIR / f"logs_{cf.stem}"
        log_dir.mkdir(parents=True, exist_ok=True)
        res = subprocess.run(
            [
                docker_bin, "run", "--rm",
                "--network", "none",
                "-v", f"{TASK_DIR / 'tests'}:/tests:ro",
                "-v", f"{cf}:/workspace/scene.blend:ro",
                "-v", f"{log_dir}:/logs/verifier",
                DOCKER_IMAGE,
                "bash", "/tests/test.sh",
            ],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise AssertionError(f"test.sh crashed for cheat {cf.name} (rc={res.returncode}):\n{res.stdout}\n{res.stderr}")
        reward_path = log_dir / "reward.json"
        pf_path = log_dir / "prefilter_report.json"
        reward_data = json.loads(reward_path.read_text(encoding="utf-8"))
        pf_data = json.loads(pf_path.read_text(encoding="utf-8"))
        r_val = reward_data.get("reward")
        p_val = reward_data.get("prefilter_passed")
        assert not isinstance(r_val, bool) and r_val == 0.0, f"{cf.name}: expected numeric reward 0.0, got {reward_data}"
        assert not isinstance(p_val, bool) and p_val == 0.0, f"{cf.name}: expected numeric prefilter_passed 0.0"
        assert pf_data.get("passed") is False, f"{cf.name}: prefilter passed!"
        assert not (log_dir / "telemetry.json").exists(), f"{cf.name}: xray_render ran unexpectedly!"
        assert not (log_dir / "judge_report.json").exists(), f"{cf.name}: vlm_judge ran unexpectedly!"
        reason = pf_data["failures"][0]
        print(f"[PASS] cheat_blocked({cf.stem}): reward=0.0 | {reason}")
        results.append({"cheat": cf.stem, "reward": 0.0, "reason": reason})

    out_summary = OUT_DIR / "cheat_trials_summary.json"
    with open(out_summary, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps({"total": len(results), "blocked": len(results), "cases": results}, indent=2) + "\n")
    print(f"\nCheat trials PASSED: {len(results)}/{len(results)} blocked at prefilter (0 VLM calls).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
