#!/usr/bin/env python3
"""Export Harbor verifier artifacts into demo_viewer/data/ and update runs_manifest.json.

Pure stdlib CLI (no extra dependencies). All manifest paths are strictly POSIX
relative paths (no leading '/' or backslashes) for GitHub Pages compatibility.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA = "fps_animbench_viewer_manifest_v1"

TIERS_SPEC: list[dict[str, Any]] = [
    {
        "id": "tier1_trigger_discipline",
        "short_label": "T1 · Discipline",
        "title": "Tier 1: Trigger Discipline",
        "hotkey": "1",
        "frame_count": 16,
        "fps": 30,
        "description": "Safe two-handed grip with straight index finger along the frame outside the trigger guard.",
    },
    {
        "id": "tier2_fire_and_recoil",
        "short_label": "T2 · Fire & Recoil",
        "title": "Tier 2: Fire & Recoil",
        "hotkey": "LMB / 2",
        "frame_count": 24,
        "fps": 30,
        "description": "Trigger pull, slide reciprocation, wrist recoil pitch, and clean return to idle.",
    },
    {
        "id": "tier3_empty_reload",
        "short_label": "T3 · Empty Reload",
        "title": "Tier 3: Empty Reload",
        "hotkey": "R / 3",
        "frame_count": 60,
        "fps": 30,
        "description": "Full reload: extract magazine along magwell axis, insert new mag, rack slide, return to idle.",
    },
]

TIER_IDS = [t["id"] for t in TIERS_SPEC]
MODEL_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")

# (manifest_key, filename, source_group)
# source_group: "visual" searches run_dir then fallback_assets_dir
#               "eval" searches run_dir then judge_dir
ARTIFACT_SPECS: list[tuple[str, str, str]] = [
    ("glb", "animation.glb", "visual"),
    ("telemetry", "telemetry.json", "visual"),
    ("xray_contact_sheet", "xray_contact_sheet.png", "visual"),
    ("xray_clip", "xray_clip.mp4", "visual"),
    ("reward", "reward.json", "eval"),
    ("reward_details", "reward_details.json", "eval"),
    ("judge_report", "judge_report.json", "eval"),
    ("prefilter_report", "prefilter_report.json", "eval"),
]


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) else None


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _parse_clip_range(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        raise ValueError(f"--clip-range must be 'start,end', got: {raw!r}")
    start, end = int(parts[0]), int(parts[1])
    if start < 0 or end < start:
        raise ValueError(f"Invalid --clip-range bounds: start={start}, end={end}")
    return [start, end]


def _find_source(filename: str, candidates: list[Path | None]) -> Path | None:
    for d in candidates:
        if d is None:
            continue
        candidate = d / filename
        if candidate.is_file():
            return candidate
    return None


def _to_posix_rel(viewer_dir: Path, target_file: Path) -> str:
    rel = target_file.resolve().relative_to(viewer_dir.resolve()).as_posix()
    if rel.startswith("/") or ".." in rel.split("/") or "\\" in rel:
        raise ValueError(f"Refusing non-relative manifest path: {rel!r}")
    return rel


CRITERIA = ("mechanics", "contacts", "collisions", "anatomy", "readability")


def _build_summary_cache(
    copied_files: dict[str, Path],
    clip_range: list[int] | None,
) -> dict[str, Any]:
    reward_obj = _load_json(copied_files["reward"]) if "reward" in copied_files else None
    details_obj = _load_json(copied_files["reward_details"]) if "reward_details" in copied_files else None
    judge_obj = _load_json(copied_files["judge_report"]) if "judge_report" in copied_files else None
    prefilter_obj = _load_json(copied_files["prefilter_report"]) if "prefilter_report" in copied_files else None
    telemetry_obj = _load_json(copied_files["telemetry"]) if "telemetry" in copied_files else None

    reward: float | None = None
    if details_obj and isinstance(details_obj.get("reward"), (int, float)):
        reward = float(details_obj["reward"])
    elif reward_obj and isinstance(reward_obj.get("reward"), (int, float)):
        reward = float(reward_obj["reward"])
    elif judge_obj and isinstance(judge_obj.get("reward"), (int, float)):
        reward = float(judge_obj["reward"])

    stage: str | None = None
    if details_obj and isinstance(details_obj.get("stage"), str):
        stage = details_obj["stage"]
    elif prefilter_obj and prefilter_obj.get("passed") is False:
        stage = "prefilter"
    elif judge_obj is not None:
        stage = "vlm_judge"

    prefilter_passed: bool | None = None
    if prefilter_obj is not None and isinstance(prefilter_obj.get("passed"), bool):
        prefilter_passed = prefilter_obj["passed"]
    elif details_obj is not None and isinstance(details_obj.get("passed"), bool):
        prefilter_passed = details_obj["passed"]
    elif reward_obj is not None and isinstance(reward_obj.get("prefilter_passed"), (int, float)):
        prefilter_passed = float(reward_obj["prefilter_passed"]) >= 0.5
    elif stage == "prefilter":
        prefilter_passed = False
    elif stage == "vlm_judge":
        prefilter_passed = True

    total_score: int | None = None
    max_score = 10
    if details_obj and isinstance(details_obj.get("total_score"), (int, float)):
        total_score = int(round(float(details_obj["total_score"])))
    elif judge_obj and isinstance(judge_obj.get("total_score"), (int, float)):
        total_score = int(round(float(judge_obj["total_score"])))
    elif reward is not None and stage == "prefilter":
        total_score = 0
    if judge_obj and isinstance(judge_obj.get("max_score"), (int, float)):
        max_score = int(round(float(judge_obj["max_score"])))

    tele_flags: list[str] = []
    if details_obj and isinstance(details_obj.get("telekinesis_flags"), list):
        tele_flags = [str(f) for f in details_obj["telekinesis_flags"]]
    elif judge_obj and isinstance(judge_obj.get("deterministic_telekinesis_flags"), list):
        tele_flags = [str(f) for f in judge_obj["deterministic_telekinesis_flags"]]

    telem_summary = (telemetry_obj or {}).get("summary", {})
    telem_scene = (telemetry_obj or {}).get("scene", {})

    frame_count = telem_scene.get("frame_count")
    if isinstance(frame_count, (int, float)):
        frame_count = int(frame_count)
    else:
        frame_count = None

    fps = telem_scene.get("fps")
    if isinstance(fps, (int, float)):
        fps = float(fps)
    else:
        fps = 30.0

    # If a clip_range slice is specified, clamp summary playback info clearly
    playback_frame_count = (clip_range[1] - clip_range[0] + 1) if clip_range else frame_count

    # Judge provenance lets the research report separate Verified runs (official deterministic
    # geometry-grader-v1, or prefilter rejection) from Provisional ones (legacy heuristic dry-run,
    # optional VLM layer). Prefilter rejections are deterministic with no scoring model.
    judge_mode: str | None = None
    judge_model: str | None = None
    judge_locked: bool | None = None
    if judge_obj and isinstance(judge_obj.get("judge_locked"), bool):
        judge_locked = judge_obj["judge_locked"]
    for src in (details_obj, judge_obj):
        if src and judge_mode is None and isinstance(src.get("mode"), str):
            judge_mode = src["mode"]
        if src and judge_model is None and isinstance(src.get("model"), str):
            judge_model = src["model"]
    if judge_mode is None and stage == "prefilter":
        judge_mode = "deterministic"

    col_obj = (judge_obj or {}).get("collision_check") if isinstance((judge_obj or {}).get("collision_check"), dict) else {}
    grip_obj = (judge_obj or {}).get("support_grip_check") if isinstance((judge_obj or {}).get("support_grip_check"), dict) else {}
    eval_obj = (judge_obj or {}).get("evaluation") if isinstance((judge_obj or {}).get("evaluation"), dict) else {}

    collision_band = int(col_obj["band"]) if isinstance(col_obj.get("band"), (int, float)) else None
    collision_severe = col_obj["severe"] if isinstance(col_obj.get("severe"), bool) else None
    support_grip_seated = grip_obj["seated"] if isinstance(grip_obj.get("seated"), bool) else None
    mechanics_score = int(eval_obj["mechanics"]) if isinstance(eval_obj.get("mechanics"), (int, float)) else None

    # Points (0-2) per grader criterion, for the "how the score builds up" chart. None when unscored.
    criteria = {k: int(eval_obj[k]) for k in CRITERIA if isinstance(eval_obj.get(k), (int, float))}

    return {
        "reward": round(reward, 4) if reward is not None else None,
        "total_score": total_score,
        "max_score": max_score,
        "stage": stage,
        "prefilter_passed": prefilter_passed,
        "frames_with_collisions": int(telem_summary["frames_with_collisions"])
        if telemetry_obj is not None and isinstance(telem_summary.get("frames_with_collisions"), (int, float))
        else None,
        "max_colliding_polygons": int(telem_summary["max_colliding_polygons"])
        if telemetry_obj is not None and isinstance(telem_summary.get("max_colliding_polygons"), (int, float))
        else None,
        "collision_band": collision_band,
        "collision_severe": collision_severe,
        "support_grip_seated": support_grip_seated,
        "mechanics_score": mechanics_score,
        "criteria": criteria if len(criteria) == len(CRITERIA) else None,
        "frame_count": frame_count,
        "playback_frame_count": playback_frame_count,
        "fps": fps,
        "telekinesis_count": len(tele_flags),
        "contact_flags": sorted({f.split(":", 1)[0] for f in tele_flags}),
        "grader_revision": (judge_obj or {}).get("grader_revision"),
        "judge_mode": judge_mode,
        "judge_model": judge_model,
        "judge_locked": judge_locked,
    }


def _parse_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _harbor_stats(trial_dir: Path) -> dict[str, Any]:
    """Agent wall time, token usage and recorded cost from a Harbor trial's result.json."""
    result = _load_json(trial_dir / "result.json")
    if result is None:
        raise FileNotFoundError(f"--harbor-trial has no result.json: {trial_dir}")
    stats: dict[str, Any] = {}
    phase = result.get("agent_execution") or {}
    start, end = _parse_iso(phase.get("started_at")), _parse_iso(phase.get("finished_at"))
    if start and end:
        stats["duration_s"] = round((end - start).total_seconds(), 1)
    usage = result.get("agent_result") or {}
    for src, dst in (("n_input_tokens", "tokens_in"), ("n_cache_tokens", "tokens_cached"), ("n_output_tokens", "tokens_out")):
        if isinstance(usage.get(src), (int, float)):
            stats[dst] = int(usage[src])
    if isinstance(usage.get("cost_usd"), (int, float)):
        stats["cost_usd"] = round(float(usage["cost_usd"]), 4)
    if (result.get("exception_info") or {}).get("exception_type") == "AgentTimeoutError":
        stats["timed_out"] = True
    return stats


def _run_stats(args: argparse.Namespace) -> dict[str, Any]:
    stats = _harbor_stats(Path(args.harbor_trial).resolve()) if args.harbor_trial else {}
    for key in ("duration_s", "tokens_in", "tokens_cached", "tokens_out", "cost_usd", "steps", "step_unit"):
        value = getattr(args, key)
        if value is not None:
            stats[key] = value
    return stats


def _load_or_init_manifest(manifest_path: Path) -> dict[str, Any]:
    existing = _load_json(manifest_path)
    if existing and existing.get("schema") == MANIFEST_SCHEMA:
        existing["tiers"] = TIERS_SPEC
        if not isinstance(existing.get("models"), list):
            existing["models"] = []
        return existing
    return {
        "schema": MANIFEST_SCHEMA,
        "project": "FPS-AnimBench",
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "tiers": TIERS_SPEC,
        "models": [],
    }


def export_run(args: argparse.Namespace) -> Path:
    if args.model_id in {".", ".."} or not MODEL_ID_RE.match(args.model_id):
        raise ValueError(f"Invalid --model-id {args.model_id!r}; must match {MODEL_ID_RE.pattern}")

    run_dir = Path(args.run_dir).resolve()
    if not run_dir.is_dir():
        raise FileNotFoundError(f"--run-dir does not exist: {run_dir}")

    judge_dir = Path(args.judge_dir).resolve() if args.judge_dir else None
    if judge_dir is not None and not judge_dir.is_dir():
        raise FileNotFoundError(f"--judge-dir does not exist: {judge_dir}")

    fallback_dir = Path(args.fallback_assets_dir).resolve() if args.fallback_assets_dir else None
    if fallback_dir is not None and not fallback_dir.is_dir():
        raise FileNotFoundError(f"--fallback-assets-dir does not exist: {fallback_dir}")

    if args.repeat_of and args.repeat_of == args.model_id:
        raise ValueError("--repeat-of must name another --model-id (the first attempt).")

    stats = _run_stats(args)
    clip_range = _parse_clip_range(args.clip_range)
    viewer_dir = Path(args.viewer_dir).resolve()
    data_dir = (viewer_dir / "data").resolve()
    dest_dir = (data_dir / args.model_id / args.tier).resolve()
    if not dest_dir.is_relative_to(data_dir):
        raise ValueError(f"Refusing destination outside data directory: {dest_dir}")

    if dest_dir.exists() and not args.overwrite:
        raise FileExistsError(f"Destination exists ({dest_dir}); pass --overwrite to replace.")

    # Resolve all sources before modifying destination
    resolved_sources: dict[str, Path] = {}
    for key, filename, group in ARTIFACT_SPECS:
        candidates = [run_dir, fallback_dir] if group == "visual" else [judge_dir, run_dir]
        src = _find_source(filename, candidates)
        if src is not None:
            resolved_sources[key] = src

    if "glb" not in resolved_sources:
        raise FileNotFoundError(
            f"Required animation.glb not found in --run-dir ({run_dir}) "
            f"or --fallback-assets-dir ({fallback_dir})."
        )

    # Validate clip_range against telemetry frame range when available
    if clip_range is not None and "telemetry" in resolved_sources:
        telem = _load_json(resolved_sources["telemetry"]) or {}
        scene_info = telem.get("scene", {})
        f_start = int(scene_info.get("frame_start", 1))
        f_end = int(scene_info.get("frame_end", f_start))
        if clip_range[0] < f_start or clip_range[1] > f_end:
            raise ValueError(
                f"--clip-range {clip_range} is outside telemetry range [{f_start}, {f_end}]."
            )

    # Atomic swap via sibling staging directory so I/O failures never destroy an existing export
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=f".stage_{args.tier}_", dir=str(dest_dir.parent)))
    backup_dir: Path | None = None
    copied_files: dict[str, Path] = {}
    manifest_paths: dict[str, str] = {}
    try:
        for key, filename, _group in ARTIFACT_SPECS:
            if key not in resolved_sources:
                continue
            staged_dst = stage_dir / filename
            shutil.copy2(resolved_sources[key], staged_dst)
            copied_files[key] = dest_dir / filename
            manifest_paths[key] = _to_posix_rel(viewer_dir, dest_dir / filename)

        if dest_dir.exists():
            backup_dir = Path(tempfile.mkdtemp(prefix=f".bak_{args.tier}_", dir=str(dest_dir.parent)))
            shutil.rmtree(backup_dir)
            os.replace(dest_dir, backup_dir)
        os.replace(stage_dir, dest_dir)
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir)
    except Exception:
        if backup_dir is not None and backup_dir.exists() and not dest_dir.exists():
            os.replace(backup_dir, dest_dir)
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        raise

    summary_cache = _build_summary_cache(copied_files, clip_range)
    used_fallback_visuals = (
        fallback_dir is not None
        and "glb" in resolved_sources
        and resolved_sources["glb"].parent == fallback_dir
    )

    manifest_path = data_dir / "runs_manifest.json"
    manifest = _load_or_init_manifest(manifest_path)

    model_entry: dict[str, Any] | None = None
    for m in manifest["models"]:
        if m.get("id") == args.model_id:
            model_entry = m
            break
    if model_entry is None:
        model_entry = {
            "id": args.model_id,
            "name": args.model_name,
            "provider": args.provider,
            "notes": args.notes or "",
            "runs": {},
        }
        manifest["models"].append(model_entry)
    else:
        model_entry["name"] = args.model_name
        model_entry["provider"] = args.provider
        if args.notes is not None:
            model_entry["notes"] = args.notes
        if not isinstance(model_entry.get("runs"), dict):
            model_entry["runs"] = {}

    # Configuration metadata: the report shows, filters and groups by these fields.
    for key in ("family", "harness", "effort", "repeat_of", "attempt"):
        value = getattr(args, key)
        if value is not None:
            model_entry[key] = value

    run_record: dict[str, Any] = {
        "tier": args.tier,
        "label": args.label or args.tier,
        "visual_fallback": used_fallback_visuals,
        "paths": manifest_paths,
        "summary_cache": summary_cache,
    }
    if clip_range is not None:
        run_record["clip_range"] = clip_range
    if stats:
        run_record["stats"] = stats
    if args.run_notes:
        run_record["notes"] = args.run_notes

    model_entry["runs"][args.tier] = run_record
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    _atomic_write_json(manifest_path, manifest)

    print(
        f"[export_to_viewer] Exported {args.model_id}/{args.tier} "
        f"({len(manifest_paths)} files, reward={summary_cache['reward']}) -> {manifest_path}"
    )
    return manifest_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, help="Harbor verifier output directory.")
    parser.add_argument(
        "--judge-dir",
        default=None,
        help="Optional secondary directory containing reward/judge JSON reports.",
    )
    parser.add_argument(
        "--fallback-assets-dir",
        default=None,
        help="Optional fallback directory providing animation.glb / telemetry / X-Ray for prefilter-failed runs.",
    )
    parser.add_argument("--model-id", required=True, help="Slug ID for model (^[a-zA-Z0-9._-]+$).")
    parser.add_argument("--model-name", required=True, help="Human-readable model display name.")
    parser.add_argument("--tier", required=True, choices=TIER_IDS, help="Target benchmark tier.")
    parser.add_argument("--provider", default="unknown", help="Provider tag (e.g. openai, anthropic, google).")
    parser.add_argument("--label", default=None, help="Short run label shown in inspector.")
    parser.add_argument("--notes", default=None, help="Optional model-level notes.")
    parser.add_argument("--run-notes", default=None, help="Optional run-level notes.")
    parser.add_argument(
        "--clip-range",
        default=None,
        help="Optional 1-based inclusive playback frame range 'start,end' inside animation.glb.",
    )
    meta = parser.add_argument_group("configuration (shown in the report table and model picker)")
    meta.add_argument("--family", default=None, help="Model family used for grouping, e.g. Claude, Gemini, GPT.")
    meta.add_argument("--harness", default=None, help="Agent harness, e.g. 'Claude Code'.")
    meta.add_argument("--effort", default=None, help="Reasoning effort, e.g. low, standard, high, max.")
    meta.add_argument(
        "--repeat-of",
        default=None,
        help="Model id of the first attempt. Repeats are averaged into that row instead of adding a new one.",
    )
    meta.add_argument("--attempt", type=int, default=None, help="Attempt number of a repeated run (2, 3, ...).")
    usage = parser.add_argument_group("run cost (API cost and Time / Tokens columns)")
    usage.add_argument(
        "--harbor-trial",
        default=None,
        help="Harbor trial directory; agent time, tokens and cost are read from its result.json.",
    )
    usage.add_argument("--duration-s", type=float, default=None, help="Agent wall time in seconds.")
    usage.add_argument("--tokens-in", type=int, default=None, help="Input tokens, cached tokens included.")
    usage.add_argument(
        "--tokens-cached",
        type=int,
        default=None,
        help="Input tokens read from the prompt cache (part of --tokens-in; 0 if none). Needed to estimate the API cost.",
    )
    usage.add_argument("--tokens-out", type=int, default=None, help="Output tokens.")
    usage.add_argument(
        "--cost-usd",
        type=float,
        default=None,
        help="API cost reported by the harness. Without it the report uses api_prices from report_config.json.",
    )
    usage.add_argument("--steps", type=int, default=None, help="Agent steps or turns.")
    usage.add_argument("--step-unit", default=None, help="What a step is, e.g. 'turns' or 'planner steps'.")
    parser.add_argument("--viewer-dir", default="demo_viewer", help="Target demo_viewer directory.")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing model/tier directory.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    export_run(parse_args(argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
