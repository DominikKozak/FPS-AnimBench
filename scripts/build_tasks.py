#!/usr/bin/env python3
"""Build the Harbor tasks in `tasks/` from the editable sources in `task_src/`.

    uv run python scripts/build_tasks.py               # everything, needs Blender
    uv run python scripts/build_tasks.py --text-only   # texts, limits and scripts only

Edit: `task_src/<task>/task.json` (frames, start pose, limits), `goal.md` (what the agent reads),
`task_src/common/` (shared text, limits and Harbor files). `tasks/` is generated, do not edit it by hand.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from build_base_scene import DEFAULT_OUT_BLEND, HAND_GRIP, resolve_blender_bin

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "task_src"
COMMON = SOURCE / "common"
TASKS = ROOT / "tasks"
AGENT_FILES = ("render_preview.py", "requirements.txt")
VERIFIER_FILES = ("prefilter.py", "xray_render.py", "grade.py")


def fill(template: str, values: dict[str, Any]) -> str:
    text = re.sub(r"\{\{(\w+)\}\}", lambda m: str(values[m.group(1)]), template)
    return text.rstrip() + "\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def idle_grip_text() -> str:
    """The target grip in numbers, for the task that does not start in it."""
    grip = json.loads(HAND_GRIP.read_text(encoding="utf-8"))
    lines = [
        "\n\n## The idle grip\n",
        "`wpn_root`, `hand_ik.R` and `hand_ik.L` have zero location and rotation. Finger rotations in degrees:\n",
        "| Finger | `_01` X | `_02` X | `_03` X | `_01` Z |", "|---|---|---|---|---|",
    ]
    for side, key, sign in (("R", "right", 1), ("L", "left", -1)):
        for finger, pose in grip[key]["fingers_deg"].items():
            curl = " | ".join(f"{v:.1f}" for v in pose["curl"])
            lines.append(f"| `{finger}.{side}` | {curl} | {sign * pose['spread']:.1f} |")
    return "\n".join(lines)


def build(spec_path: Path, blender: str | None, tasks: Path) -> None:
    slug = spec_path.parent.name
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    limits = {**json.loads((COMMON / "limits.json").read_text(encoding="utf-8")), **spec["limits"]}
    out = tasks / slug
    starts_idle = "weapon" not in spec["start"] and "left_hand" not in spec["start"]
    values = {
        **spec, "slug": slug, "frame_count": spec["frame_end"], "minutes": spec["timeout_sec"] // 60,
        "goal": (spec_path.parent / "goal.md").read_text(encoding="utf-8").strip(),
        "clip_free_mm": f"{limits['clip_free_mm']:g}", "wrist_bend": f"{limits['wrist_bend_deg'][0]:g}",
        "rest_note": " It is the two-handed idle grip." if starts_idle else idle_grip_text(),
    }
    write(out / "instruction.md", fill((COMMON / "instruction.md").read_text(encoding="utf-8"), values))
    write(out / "task.toml", fill((COMMON / "task.toml").read_text(encoding="utf-8"), values))
    write(out / "tests" / "test.sh", (COMMON / "test.sh").read_text(encoding="utf-8"))
    rubric = {"task_id": slug, "task_type": spec["task_type"], "title": spec["title"], "frame_range": [1, spec["frame_end"]], "fps": 30, "limits": limits}
    write(out / "tests" / "task_rubric.json", json.dumps(rubric, indent=2) + "\n")
    for name in VERIFIER_FILES:
        shutil.copyfile(ROOT / "tests" / name, out / "tests" / name)
    (out / "environment").mkdir(parents=True, exist_ok=True)
    for name in AGENT_FILES:
        shutil.copyfile(ROOT / "environment" / name, out / "environment" / name)
    dockerfile = (ROOT / "environment" / "Dockerfile").read_text(encoding="utf-8").rstrip()
    write(out / "environment" / "Dockerfile", dockerfile + "\n\nCOPY scene.blend /workspace/scene.blend\n")
    if blender:
        subprocess.run([
            blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(ROOT / "scripts" / "pose_task_scene.py"),
            "--", str(spec_path), str(out / "environment" / "scene.blend"), str(out / "tests" / "scene_manifest.json"),
        ], check=True)
    print(f"[build_tasks] {slug}: {spec['frame_end']} frames")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the Harbor tasks.")
    parser.add_argument("--text-only", action="store_true", help="Keep the existing scenes, rewrite everything else.")
    parser.add_argument("--only", nargs="+", help="Build only these tasks, by folder name.")
    parser.add_argument("--out", type=Path, default=TASKS, help="Write somewhere else, for example while runs read `tasks/`.")
    args = parser.parse_args()
    if not DEFAULT_OUT_BLEND.is_file():
        raise SystemExit("Run scripts/build_base_scene.py first.")
    specs = sorted(p for p in SOURCE.glob("*/task.json") if args.only is None or p.parent.name in args.only)
    for stale in args.out.glob("*"):
        if not args.only and stale.name not in {p.parent.name for p in specs}:
            shutil.rmtree(stale)
    blender = None if args.text_only else resolve_blender_bin()
    for spec_path in specs:
        build(spec_path, blender, args.out.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
