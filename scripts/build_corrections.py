"""Builds the correction round: every model gets its own first attempt back, with the grader's notes, and one run to fix it.

    uv run python scripts/build_corrections.py <model key> --jobs jobs/v02_<key>_high_r1 [jobs/...] --out private/corrections

Rules, the same for every model:
- Always the first attempt, never the best one.
- Tasks that already scored SKIP_FROM or more are left out and keep their score.
- The notes are the grader's own sentences. Nothing is added by hand.
"""
import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_FROM = 9.5
VOID = {"ApiRateLimitError", "CancelledError"}

BRIEF = """# Correction round

`/workspace/scene.blend` already holds an animation: your earlier attempt at the task below. It was measured, and these faults were found (unfinished steps first, then the costliest faults):

{notes}

Fix these faults and keep what already works. Save the result to the same file. `/workspace/original.blend` is the untouched starting scene; use it if you want to compare or start over. The full task follows, and all of its rules still apply.

---

"""


def first_attempts(jobs: list[Path]) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for job in jobs:
        for result in sorted(job.glob("t*__*/result.json")):
            trial = result.parent
            error = (json.loads(result.read_text(encoding="utf-8")).get("exception_info") or {}).get("exception_type")
            if error in VOID or not (trial / "verifier" / "reward.json").is_file():
                continue
            task = trial.name.split("__")[0]
            if task in found:
                raise SystemExit(f"Two counted runs of {task}: {found[task].name}, {trial.name}")
            found[task] = trial
    return found


def notes_of(trial: Path) -> tuple[float, list[str]]:
    report = trial / "verifier" / "judge_report.json"
    if not report.is_file():  # the file broke a rule and was not measured
        failures = json.loads((trial / "verifier" / "prefilter_report.json").read_text(encoding="utf-8"))["failures"]
        return 0.0, [f"The file was rejected and scored 0, nothing else was measured. {text}" for text in failures]
    data = json.loads(report.read_text(encoding="utf-8"))
    lines = [f'Step not fully done: "{name}" ({value:.0%}).' for name, value in data["steps"].items() if value < 0.995]
    lines += [note["text"] for note in sorted(data["notes"], key=lambda n: -n["loss"])]
    return data["total_score"], lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model")
    parser.add_argument("--jobs", nargs="+", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "private" / "corrections")
    args = parser.parse_args()
    folder = args.out / args.model
    if folder.exists():
        raise SystemExit(f"{folder} exists already; the round is built once.")
    for task, trial in sorted(first_attempts(args.jobs).items()):
        score, notes = notes_of(trial)
        if score >= SKIP_FROM or not notes:
            print(f"{task}: {score} kept")
            continue
        target = folder / task
        shutil.copytree(ROOT / "tasks" / task, target, ignore=shutil.ignore_patterns("__pycache__"))
        environment = target / "environment"
        (environment / "scene.blend").rename(environment / "original.blend")
        shutil.copy2(trial / "artifacts" / "workspace" / "scene.blend", environment / "scene.blend")
        with (environment / "Dockerfile").open("a", encoding="utf-8", newline="\n") as f:
            f.write("\nCOPY original.blend /workspace/original.blend\n")
        brief = target / "instruction.md"
        text = BRIEF.format(notes="\n".join(f"- {line}" for line in notes)) + brief.read_text(encoding="utf-8")
        brief.write_text(text, encoding="utf-8", newline="\n")
        (target / "before.json").write_text(json.dumps({"trial": trial.name, "score": score, "notes": notes}, indent=2), encoding="utf-8")
        print(f"{task}: {score} -> to correct, {len(notes)} note(s)")


if __name__ == "__main__":
    main()
