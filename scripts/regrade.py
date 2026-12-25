#!/usr/bin/env python3
"""Grade finished runs again from their saved measurements, after a change of the grader. No Blender, no model, no cost.

    uv run python scripts/regrade.py "jobs/v02_*"

Every run gets the current `tests/grade.py` and the current limits of its task, so all models stay comparable.
"""

from __future__ import annotations

import glob
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    changed = total = 0
    for job in sorted(p for pattern in sys.argv[1:] for p in glob.glob(pattern)):
        for telemetry in sorted(Path(job).glob("*__*/verifier/telemetry.json")):
            task = telemetry.parent.parent.name.split("__")[0]
            rubric, details = ROOT / "tasks" / task / "tests" / "task_rubric.json", telemetry.parent / "reward_details.json"
            if not rubric.is_file() or not details.is_file():
                continue
            before = json.loads(details.read_text(encoding="utf-8"))["total_score"]
            subprocess.run([sys.executable, str(ROOT / "tests" / "grade.py"), "--telemetry", str(telemetry), "--rubric", str(rubric), "--out-dir", str(telemetry.parent)], check=True, capture_output=True)
            after = json.loads(details.read_text(encoding="utf-8"))["total_score"]
            total += 1
            if after != before:
                changed += 1
                print(f"{Path(job).name:28s} {task:18s} {before:4.1f} -> {after:4.1f}")
    print(f"{total} runs graded, {changed} changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
