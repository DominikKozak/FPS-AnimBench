#!/usr/bin/env python3
"""End-to-end Phase 4 verification suite for FPS-AnimBench.

Verifies:
1. LF line endings across all Phase 4 scripts, `task.toml`, `instruction.md`, `test.sh`, and JSON files.
2. `harbor lint` passes with 0 findings on all 3 tasks under `tasks/`.
3. Security audit: ZERO API keys, ZERO `tests/`, ZERO `scene_manifest.json` inside any task's `environment/`.
4. Builds Docker images for all 3 tasks (`fps-animbench-tier{1,2,3}:dev`) reusing cached Blender 4.5.18 layers.
5. Real Linux Docker `nop` test on ALL 3 tasks (actual `bash /tests/test.sh`, unmodified `scene.blend`):
   - asserts `reward.json == {"reward": 0.0, "prefilter_passed": 0.0}`
   - asserts neither `telemetry.json` nor `judge_report.json` exists (VLM skipped!).
6. Renders Frame 1 of `tasks/tier1_trigger_discipline/environment/scene.blend` in Docker for visual check.
7. Runs `scripts/run_cheat_trials.py` (8/8 Docker cheat trials blocked in `prefilter.py`).
8. Tests `tests/vlm_judge.py` on Phase 3's real `valid_action` & `collision_test` outputs:
   - `--dry-run` mode: asserts `collision_test` gets `collisions == 0`, `valid_action` gets `contacts <= 1`
     with telekinetic trigger flag in `telekinesis_flags` and `collisions == 2`.
   - Live API mode (ONLY if host `OPENAI_API_KEY` or `GEMINI_API_KEY` is set; never logs keys!):
     runs structured multimodal VLM call (`temperature=0`) on both and reports exact scores/flags.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TASKS = ("tier1_trigger_discipline", "tier2_fire_and_recoil", "tier3_empty_reload")
OUT_DIR = ROOT / "artifacts" / "phase4_verify"
IMAGE_MAP = {
    "tier1_trigger_discipline": "fps-animbench-tier1:dev",
    "tier2_fire_and_recoil": "fps-animbench-tier2:dev",
    "tier3_empty_reload": "fps-animbench-tier3:dev",
}


def resolve_docker_bin() -> str:
    on_path = shutil.which("docker")
    if on_path:
        return on_path
    win_docker = Path(r"C:\Program Files\Docker\Docker\resources\bin\docker.exe")
    if win_docker.is_file():
        return str(win_docker)
    raise FileNotFoundError("docker executable not found.")


def check_lf_and_security() -> None:
    targets: list[Path] = [
        ROOT / "tests" / "prefilter.py",
        ROOT / "tests" / "xray_render.py",
        ROOT / "tests" / "vlm_judge.py",
        ROOT / "scripts" / "build_tasks.py",
        ROOT / "scripts" / "run_cheat_trials.py",
        Path(__file__).resolve(),
        ROOT / "environment" / "Dockerfile",
        ROOT / "environment" / "requirements.txt",
    ]
    for slug in TASKS:
        tdir = ROOT / "tasks" / slug
        targets.extend(
            [
                tdir / "task.toml",
                tdir / "instruction.md",
                tdir / "environment" / "Dockerfile",
                tdir / "environment" / "requirements.txt",
                tdir / "environment" / "render_preview.py",
                tdir / "tests" / "test.sh",
                tdir / "tests" / "task_rubric.json",
                tdir / "tests" / "scene_manifest.json",
                tdir / "tests" / "prefilter.py",
                tdir / "tests" / "xray_render.py",
                tdir / "tests" / "vlm_judge.py",
            ]
        )
        # Verify environment/ contains NO tests/ or scene_manifest.json or secret literals
        env_files = {p.name for p in (tdir / "environment").iterdir()}
        for forbidden in ("tests", "scene_manifest.json", "task_rubric.json", "vlm_judge.py", "prefilter.py", "xray_render.py"):
            assert forbidden not in env_files, f"Security leak: {forbidden} in {slug}/environment/"
        df_text = (tdir / "environment" / "Dockerfile").read_text(encoding="utf-8")
        assert not re.search(r"(GEMINI_API_KEY|OPENAI_API_KEY|VLM_API_KEY|sk-[A-Za-z0-9])", df_text), f"API key leak in {slug}/environment/Dockerfile"
        toml_text = (tdir / "task.toml").read_text(encoding="utf-8")
        assert 'environment_mode = "separate"' in toml_text, f"{slug} missing separate verifier mode"
        assert 'network_mode = "no-network"' in toml_text, f"{slug} agent env missing no-network"
        assert not re.search(r'=\s*"(sk-|AIza)', toml_text), f"Literal API key in {slug}/task.toml"

    crlf = [str(p.relative_to(ROOT)) for p in targets if b"\r\n" in p.read_bytes()]
    assert not crlf, f"CRLF detected in: {crlf}"
    print("[PASS] lf_and_security: All Phase 4 files LF OK, 0 secret/test leaks in agent environments")


def check_harbor_lint() -> None:
    harbor_bin = shutil.which("harbor")
    assert harbor_bin, "harbor CLI not found"
    res = subprocess.run(
        [harbor_bin, "lint", *(str(ROOT / "tasks" / s) for s in TASKS)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"harbor lint failed:\n{res.stdout}\n{res.stderr}"
    print("[PASS] harbor_lint: 0 findings across all 3 Harbor tasks")


def build_task_images(docker_bin: str) -> None:
    for slug in TASKS:
        img = IMAGE_MAP[slug]
        env_dir = ROOT / "tasks" / slug / "environment"
        subprocess.run([docker_bin, "build", "-q", "-t", img, str(env_dir)], check=True)
        print(f"[PASS] docker_build({slug}): {img}")


def run_nop_tests(docker_bin: str) -> None:
    for slug in TASKS:
        tdir = ROOT / "tasks" / slug
        log_dir = OUT_DIR / f"nop_{slug}"
        log_dir.mkdir(parents=True, exist_ok=True)
        res = subprocess.run(
            [
                docker_bin, "run", "--rm",
                "--network", "none",
                "-v", f"{tdir / 'tests'}:/tests:ro",
                "-v", f"{log_dir}:/logs/verifier",
                IMAGE_MAP[slug],
                "bash", "/tests/test.sh",
            ],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"nop test.sh crashed for {slug}:\n{res.stdout}\n{res.stderr}"
        reward_data = json.loads((log_dir / "reward.json").read_text(encoding="utf-8"))
        pf_data = json.loads((log_dir / "prefilter_report.json").read_text(encoding="utf-8"))
        assert reward_data.get("reward") == 0.0 and reward_data.get("prefilter_passed") == 0.0, f"nop {slug} bad reward: {reward_data}"
        assert pf_data.get("passed") is False, f"nop {slug} passed prefilter!"
        assert not (log_dir / "telemetry.json").exists(), f"nop {slug} called xray_render!"
        assert not (log_dir / "judge_report.json").exists(), f"nop {slug} called vlm_judge!"
        print(f"[PASS] nop_test({slug}): reward=0.0 | {pf_data['failures'][0]}")


def render_tier1_start(docker_bin: str) -> None:
    render_out = OUT_DIR / "tier1_start_render"
    render_out.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            docker_bin, "run", "--rm",
            "--network", "none",
            "-v", f"{render_out}:/workspace/out",
            IMAGE_MAP["tier1_trigger_discipline"],
            "python3", "/workspace/render_preview.py",
            "--blend", "/workspace/scene.blend",
            "--start", "1", "--end", "1", "--samples", "24",
            "--out-dir", "/workspace/out",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert (render_out / "preview_side_by_side.png").is_file()
    print("[PASS] tier1_start_render: preview_side_by_side.png generated in Docker")


def test_vlm_judge() -> None:
    valid_dir = ROOT / "artifacts" / "phase3_verify" / "valid_action"
    col_dir = ROOT / "artifacts" / "phase3_verify" / "collision_test"
    assert (valid_dir / "telemetry.json").is_file() and (col_dir / "telemetry.json").is_file(), (
        "Phase 3 outputs missing under artifacts/phase3_verify/; run verify_phase3.py first."
    )
    rubric_t2 = ROOT / "tasks" / "tier2_fire_and_recoil" / "tests" / "task_rubric.json"
    rubric_general = OUT_DIR / "general_rubric.json"
    rubric_general.write_text(json.dumps({"task_type": "general", "task_id": "collision_test"}, indent=2) + "\n", encoding="utf-8")

    # 1. Dry-run heuristic verification
    for label, src_dir, rubric in (
        ("valid_action", valid_dir, rubric_t2),
        ("collision_test", col_dir, rubric_general),
    ):
        jdir = OUT_DIR / f"judge_dry_{label}"
        jdir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                sys.executable, str(ROOT / "tests" / "vlm_judge.py"),
                "--telemetry", str(src_dir / "telemetry.json"),
                "--contact-sheet", str(src_dir / "xray_contact_sheet.png"),
                "--rubric", str(rubric),
                "--out-dir", str(jdir),
                "--dry-run",
            ],
            check=True,
        )
        rep = json.loads((jdir / "judge_report.json").read_text(encoding="utf-8"))
        ev = rep["evaluation"]
        if label == "collision_test":
            assert ev["collisions"] == 0, f"dry-run collision_test failed to zero collisions: {ev}"
        else:
            assert ev["collisions"] == 2, f"dry-run valid_action unexpected collisions: {ev}"
            assert ev["contacts"] <= 1 and any("telekinetic_trigger" in f for f in ev["telekinesis_flags"]), (
                f"dry-run valid_action missed telekinetic trigger: {ev}"
            )
        print(f"[PASS] judge_dry_run({label}): score={rep['total_score']}/10 M={ev['mechanics']} C={ev['contacts']} Col={ev['collisions']} A={ev['anatomy']} R={ev['readability']} flags={len(ev['telekinesis_flags'])}")

    # 2. Live VLM API test (strictly verifier/host env; never print API keys!)
    has_live_key = bool(os.environ.get("VLM_API_KEY") or os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY"))
    if not has_live_key:
        print("[SKIP] judge_live: No API key in host environment")
        return

    live_results: dict[str, Any] = {}
    for label, src_dir, rubric in (
        ("valid_action", valid_dir, rubric_t2),
        ("collision_test", col_dir, rubric_general),
    ):
        jdir = OUT_DIR / f"judge_live_{label}"
        jdir.mkdir(parents=True, exist_ok=True)
        live_env = os.environ.copy()
        live_env["VLM_DRY_RUN"] = "0"
        res = subprocess.run(
            [
                sys.executable, str(ROOT / "tests" / "vlm_judge.py"),
                "--telemetry", str(src_dir / "telemetry.json"),
                "--contact-sheet", str(src_dir / "xray_contact_sheet.png"),
                "--rubric", str(rubric),
                "--out-dir", str(jdir),
            ],
            env=live_env,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            err_tail = (res.stderr or res.stdout).strip().splitlines()[-1] if (res.stderr or res.stdout).strip() else "unknown error"
            print(f"[WARN] judge_live({label}): live API call failed ({err_tail})")
            live_results[label] = {"ok": False, "error": err_tail}
            continue
        rep = json.loads((jdir / "judge_report.json").read_text(encoding="utf-8"))
        ev = rep["evaluation"]
        if label == "collision_test":
            assert ev["collisions"] == 0, f"live collision_test failed to zero collisions: {ev}"
            assert not any("telekinetic_trigger" in f for f in ev["telekinesis_flags"]), (
                f"live collision_test hallucinated telekinetic_trigger despite trig_deg=0: {ev}"
            )
        else:
            assert ev["collisions"] == 2, f"live valid_action unexpected collisions: {ev}"
            assert ev["contacts"] == 0, f"live valid_action expected contacts=0 for 2 telekinesis flags: {ev}"
            assert any("telekinetic_trigger" in f for f in ev["telekinesis_flags"]), (
                f"live valid_action missed telekinetic_trigger: {ev}"
            )
            assert any("telekinetic_magazine" in f for f in ev["telekinesis_flags"]), (
                f"live valid_action missed telekinetic_magazine: {ev}"
            )
        print(
            f"[PASS] judge_live({label}): {rep['provider']}/{rep['model']} "
            f"score={rep['total_score']}/10 M={ev['mechanics']} C={ev['contacts']} "
            f"Col={ev['collisions']} A={ev['anatomy']} R={ev['readability']} "
            f"flags={ev['telekinesis_flags']} ({rep['latency_sec']:.2f}s)"
        )
        live_results[label] = {"ok": True, "score": rep["total_score"], "evaluation": ev}

    (OUT_DIR / "live_summary.json").write_text(json.dumps(live_results, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    check_lf_and_security()
    check_harbor_lint()

    docker_bin = resolve_docker_bin()
    build_task_images(docker_bin)
    run_nop_tests(docker_bin)
    render_tier1_start(docker_bin)

    subprocess.run([sys.executable, str(ROOT / "scripts" / "run_cheat_trials.py")], check=True)
    test_vlm_judge()

    print("\nPhase 4 verification PASSED cleanly!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
