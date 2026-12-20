#!/usr/bin/env python3
"""Static integrity & CLI smoke verifier for Phase 5 (demo_viewer + export_to_viewer.py)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIEWER_DIR = ROOT / "demo_viewer"
MANIFEST_PATH = VIEWER_DIR / "data" / "runs_manifest.json"
EXPORT_CLI = ROOT / "scripts" / "export_to_viewer.py"


def check_lf(path: Path) -> None:
    raw = path.read_bytes()
    if b"\r\n" in raw:
        raise AssertionError(f"CRLF detected in {path}")


def main() -> int:
    print("[verify_phase5] Checking static viewer files & LF line endings...")
    required_files = [
        VIEWER_DIR / "index.html",
        VIEWER_DIR / "styles.css",
        VIEWER_DIR / "js" / "app.js",
        VIEWER_DIR / "js" / "viewport.js",
        VIEWER_DIR / "js" / "inspector.js",
        MANIFEST_PATH,
        EXPORT_CLI,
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
    for js_file in sorted((VIEWER_DIR / "js").glob("*.js")):
        raw_text = js_file.read_text(encoding="utf-8")
        # Ignore comments when checking for executable DOM sinks
        code_only = re.sub(r"//.*?$|/\*.*?\*/", "", raw_text, flags=re.MULTILINE | re.DOTALL)
        match = forbidden_re.search(code_only)
        if match:
            raise AssertionError(f"Forbidden DOM sink {match.group(0)!r} in {js_file}")
    print("  OK: 0 unsafe innerHTML/DOM sinks in demo_viewer/js/")

    # Confirm pinned Three.js importmap (no floating @latest)
    index_html = (VIEWER_DIR / "index.html").read_text(encoding="utf-8")
    if "three@0.170.0" not in index_html:
        raise AssertionError("Expected pinned three@0.170.0 importmap in index.html")
    if "@latest" in index_html:
        raise AssertionError("Floating @latest CDN URL found in index.html")
    print("  OK: Pinned Three.js 0.170.0 ES module importmap")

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

    # Verify export_to_viewer.py CLI round-trip + idempotent upsert into temp viewer dir
    with tempfile.TemporaryDirectory(prefix="fpsbench_export_test_") as tmp_str:
        tmp_viewer = Path(tmp_str) / "viewer"
        cmd_base = [
            sys.executable,
            str(EXPORT_CLI),
            "--run-dir",
            str(ROOT / "artifacts" / "phase3_verify" / "valid_action"),
            "--judge-dir",
            str(ROOT / "artifacts" / "phase4_verify" / "judge_live_valid_action"),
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
        assert tmp_manifest["models"][0]["runs"]["tier2_fire_and_recoil"]["summary_cache"]["reward"] == 0.8
        # Verify bad model-id traversal rejection ('../evil', '..', '.')
        for bad_id in ["../evil", "..", ".", ".hidden"]:
            bad_cmd = list(cmd_base)
            bad_cmd[bad_cmd.index("--model-id") + 1] = bad_id
            bad_cmd.append("--overwrite")
            bad = subprocess.run(bad_cmd, capture_output=True, text=True)
            if bad.returncode == 0:
                raise AssertionError(f"export_to_viewer.py accepted unsafe --model-id {bad_id!r}")
    print("  OK: export_to_viewer.py round-trip, idempotent overwrite, and slug validation PASS")

    print("[verify_phase5] ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
