#!/usr/bin/env python3
"""Static integrity & CLI smoke verifier for Phase 5 (demo_viewer + export_to_viewer.py)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIEWER_DIR = ROOT / "demo_viewer"
MANIFEST_PATH = VIEWER_DIR / "data" / "runs_manifest.json"
EXPORT_CLI = ROOT / "scripts" / "export_to_viewer.py"
REPORT_CONFIG_PATH = VIEWER_DIR / "data" / "report_config.json"
PAGES_WORKFLOW = ROOT / ".github" / "workflows" / "pages.yml"
REPORT_MODULES = ["dom", "data", "verdicts", "charts", "stage", "report"]
HTML_PAGES = ["index.html", "inspector.html"]
# Only these external origins may be referenced by the static pages (pinned CDN + fonts).
ALLOWED_EXTERNAL = (
    "https://cdn.jsdelivr.net/npm/three@0.170.0/",
    "https://fonts.googleapis.com",
    "https://fonts.gstatic.com",
)


def check_lf(path: Path) -> None:
    raw = path.read_bytes()
    if b"\r\n" in raw:
        raise AssertionError(f"CRLF detected in {path}")


def main() -> int:
    print("[verify_phase5] Checking static viewer files & LF line endings...")
    required_files = [
        VIEWER_DIR / "index.html",
        VIEWER_DIR / "inspector.html",
        VIEWER_DIR / "styles.css",
        VIEWER_DIR / "report.css",
        VIEWER_DIR / "js" / "app.js",
        VIEWER_DIR / "js" / "viewport.js",
        VIEWER_DIR / "js" / "inspector.js",
        *[VIEWER_DIR / "js" / "report" / f"{name}.js" for name in REPORT_MODULES],
        REPORT_CONFIG_PATH,
        MANIFEST_PATH,
        EXPORT_CLI,
        PAGES_WORKFLOW,
    ]
    for p in required_files:
        if not p.is_file():
            raise FileNotFoundError(f"Missing required file: {p}")
        check_lf(p)
    data_jsons = sorted((VIEWER_DIR / "data").rglob("*.json"))
    for p in data_jsons:
        check_lf(p)
    print(f"  OK: {len(required_files)} core files + {len(data_jsons)} data JSON files exist with LF endings")

    # Confirm zero innerHTML / outerHTML / document.write in viewer JS
    forbidden_re = re.compile(r"\b(innerHTML|outerHTML|document\.write|insertAdjacentHTML)\b")
    js_files = sorted((VIEWER_DIR / "js").rglob("*.js"))
    for js_file in js_files:
        raw_text = js_file.read_text(encoding="utf-8")
        # Ignore comments when checking for executable DOM sinks
        code_only = re.sub(r"//.*?$|/\*.*?\*/", "", raw_text, flags=re.MULTILINE | re.DOTALL)
        match = forbidden_re.search(code_only)
        if match:
            raise AssertionError(f"Forbidden DOM sink {match.group(0)!r} in {js_file}")
    for js_file in js_files:
        check_lf(js_file)
        js_text = js_file.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
        if re.search(r"https?://", js_text):
            raise AssertionError(f"Absolute URL in {js_file}; JS modules must use relative paths/importmap only")
    print(f"  OK: 0 unsafe innerHTML/DOM sinks and 0 absolute URLs in {len(js_files)} demo_viewer/js/**/*.js modules")

    # Confirm pinned Three.js importmap (no floating @latest)
    for page in HTML_PAGES:
        html = (VIEWER_DIR / page).read_text(encoding="utf-8")
        if "three@0.170.0" not in html:
            raise AssertionError(f"Expected pinned three@0.170.0 importmap in {page}")
        if "@latest" in html:
            raise AssertionError(f"Floating @latest CDN URL found in {page}")
        for url in re.findall(r"https?://[^\s\"'<>)]+", html):
            if url.startswith("http://www.w3.org/2000/svg"):
                continue
            if not url.startswith(ALLOWED_EXTERNAL):
                raise AssertionError(f"Unexpected external URL in {page}: {url}")
        for ref in re.findall(r'(?:src|href)="([^"#]+)"', html):
            if ref.startswith(("data:", "https://")):
                continue
            if ref.startswith("/") or "\\" in ref or ".." in ref.split("/"):
                raise AssertionError(f"Non-relative local reference in {page}: {ref!r}")
            local = (VIEWER_DIR / ref.split("?")[0]).resolve()
            if not local.is_file():
                raise FileNotFoundError(f"{page} references missing local file: {ref}")
    report_html = (VIEWER_DIR / "index.html").read_text(encoding="utf-8")
    if "js/report/report.js" not in report_html or "report.css" not in report_html:
        raise AssertionError("index.html must load the research report (js/report/report.js + report.css)")
    # Stage camera UX: corner FPS/Orbit toggle, Back to FPS + Reset, +/- zoom, drag hint.
    stage_ids = ["view-controls", "stage-cam-fps", "stage-cam-orbit", "stage-back-fps",
                 "stage-reset-orbit", "zoom-controls", "stage-zoom-in", "stage-zoom-out", "drag-hint"]
    missing_ids = [i for i in stage_ids if f'id="{i}"' not in report_html]
    if missing_ids:
        raise AssertionError(f"index.html stage is missing camera controls: {missing_ids}")
    inspector_html = (VIEWER_DIR / "inspector.html").read_text(encoding="utf-8")
    if "js/app.js" not in inspector_html or 'id="xray-modal"' not in inspector_html:
        raise AssertionError("inspector.html must keep the full Compare debugger (js/app.js + X-Ray modal)")
    print(f"  OK: Pinned Three.js 0.170.0 importmap, allowed external origins & relative refs in {HTML_PAGES}")

    # Validate runs_manifest.json schema, relative POSIX paths, and asset existence
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if manifest.get("schema") != "fps_animbench_viewer_manifest_v1":
        raise AssertionError(f"Unexpected schema: {manifest.get('schema')!r}")
    models = manifest.get("models", [])
    tiers = manifest.get("tiers", [])
    if len(models) < 3 or len(tiers) != 3:
        raise AssertionError(f"Expected >=3 models and 3 tiers, got {len(models)} models, {len(tiers)} tiers")

    asset_count = 0
    for m in models:
        runs = m.get("runs", {})
        if not isinstance(runs, dict) or not runs:
            raise AssertionError(f"Model {m.get('id')} has no runs")
        for tier_id, run in runs.items():
            paths = run.get("paths", {})
            if "glb" not in paths:
                raise AssertionError(f"Missing glb path for {m.get('id')}/{tier_id}")
            for key, rel in paths.items():
                if not isinstance(rel, str) or rel.startswith("/") or "\\" in rel or ".." in rel.split("/"):
                    raise AssertionError(f"Invalid relative path for {m.get('id')}/{tier_id}.{key}: {rel!r}")
                if re.match(r"^[a-zA-Z]+:", rel):
                    raise AssertionError(f"Protocol URL not allowed in manifest: {rel!r}")
                target = VIEWER_DIR / rel
                if not target.is_file():
                    raise FileNotFoundError(f"Manifest target missing on disk: {target}")
                asset_count += 1
    print(f"  OK: runs_manifest.json valid ({len(models)} models, {asset_count} verified relative assets)")

    # Validate report_config.json: presentation-only, featured cases must point at real exported runs
    config = json.loads(REPORT_CONFIG_PATH.read_text(encoding="utf-8"))
    if config.get("schema") != "fps_animbench_report_config_v1":
        raise AssertionError(f"Unexpected report_config schema: {config.get('schema')!r}")
    tier_ids = {t["id"] for t in tiers}
    runs_by_model = {m["id"]: set(m.get("runs", {})) for m in models}
    cases = config.get("featured_cases", [])
    if not cases:
        raise AssertionError("report_config.json needs at least one featured case")
    case_ids = set()
    for case in cases:
        cid, mid, tid = case.get("id"), case.get("model"), case.get("tier")
        if not cid or cid in case_ids:
            raise AssertionError(f"Featured case id missing or duplicated: {cid!r}")
        case_ids.add(cid)
        if tid not in tier_ids:
            raise AssertionError(f"Featured case {cid!r} uses unknown tier {tid!r}")
        if tid not in runs_by_model.get(mid, set()):
            raise AssertionError(f"Featured case {cid!r} points at a run that is not exported: {mid}/{tid}")
    if config.get("default_case") not in case_ids:
        raise AssertionError(f"default_case {config.get('default_case')!r} is not a featured case id")
    forbidden_keys = {"reward", "total_score", "score", "scores", "summary_cache"}
    def _walk(node, path="config"):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in forbidden_keys:
                    raise AssertionError(f"report_config.json must not contain results ({path}.{k}); scores come from runs_manifest.json")
                _walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                _walk(v, f"{path}[{i}]")
    _walk(config)
    idle_tiers = config.get("verdict_rules", {}).get("idle_return", {}).get("tiers", [])
    if "tier1_trigger_discipline" in idle_tiers:
        raise AssertionError("idle_return rule must not apply to tier1_trigger_discipline (one-way transition task)")
    if not set(idle_tiers) <= tier_ids:
        raise AssertionError(f"idle_return.tiers contains unknown tiers: {sorted(set(idle_tiers) - tier_ids)}")
    print(f"  OK: report_config.json valid ({len(cases)} featured cases, presentation-only, Tier 1 excluded from idle-return)")

    # Verify export_to_viewer.py CLI round-trip + idempotent upsert into temp viewer dir
    with tempfile.TemporaryDirectory(prefix="fpsbench_export_test_") as tmp_str:
        tmp_viewer = Path(tmp_str) / "viewer"
        # Grade the phase-3 fixture with the official offline geometry-grader-v1 (no API key, no network),
        # so this check never depends on a stale live-VLM artifact.
        judge_dir = Path(tmp_str) / "judge_geometry_valid_action"
        fixture_dir = ROOT / "artifacts" / "phase3_verify" / "valid_action"
        grader_env = {k: v for k, v in os.environ.items() if not k.startswith("VLM_")}
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tests" / "vlm_judge.py"),
                "--telemetry", str(fixture_dir / "telemetry.json"),
                "--contact-sheet", str(fixture_dir / "xray_contact_sheet.png"),
                "--rubric", str(ROOT / "tasks" / "tier2_fire_and_recoil" / "tests" / "task_rubric.json"),
                "--out-dir", str(judge_dir),
            ],
            check=True,
            env=grader_env,
        )
        cmd_base = [
            sys.executable,
            str(EXPORT_CLI),
            "--run-dir",
            str(ROOT / "artifacts" / "phase3_verify" / "valid_action"),
            "--judge-dir",
            str(judge_dir),
            "--model-id",
            "gemini-2.5-pro",
            "--model-name",
            "Gemini 2.5 Pro (Test)",
            "--provider",
            "google",
            "--tier",
            "tier2_fire_and_recoil",
            "--viewer-dir",
            str(tmp_viewer),
        ]
        subprocess.run(cmd_base, check=True)
        # Re-run with --overwrite to verify idempotency (no duplicate model entries)
        subprocess.run([*cmd_base, "--overwrite"], check=True)
        tmp_manifest = json.loads((tmp_viewer / "data" / "runs_manifest.json").read_text(encoding="utf-8"))
        if len(tmp_manifest["models"]) != 1:
            raise AssertionError(f"Idempotency failed: expected 1 model, got {len(tmp_manifest['models'])}")
        tmp_cache = tmp_manifest["models"][0]["runs"]["tier2_fire_and_recoil"]["summary_cache"]
        assert tmp_cache["reward"] == 0.8
        provenance = (tmp_cache.get("judge_mode"), tmp_cache.get("judge_model"), tmp_cache.get("judge_locked"))
        if provenance != ("deterministic", "geometry-grader-v1", True):
            raise AssertionError(f"Expected geometry-grader-v1 provenance in summary_cache, got {provenance!r}")
        # Verify bad model-id traversal rejection ('../evil', '..', '.')
        for bad_id in ["../evil", "..", ".", ".hidden"]:
            bad_cmd = list(cmd_base)
            bad_cmd[bad_cmd.index("--model-id") + 1] = bad_id
            bad_cmd.append("--overwrite")
            bad = subprocess.run(bad_cmd, capture_output=True, text=True)
            if bad.returncode == 0:
                raise AssertionError(f"export_to_viewer.py accepted unsafe --model-id {bad_id!r}")
    print("  OK: export_to_viewer.py round-trip, idempotent overwrite, judge provenance, and slug validation PASS")

    print("[verify_phase5] ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
