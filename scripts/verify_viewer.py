#!/usr/bin/env python3
"""Static integrity & CLI smoke verifier for Phase 5 (demo_viewer + export_to_viewer.py)."""

from __future__ import annotations

import json
import math
import re
import struct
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
REPORT_MODULES = ["dom", "data", "links", "issues", "verdicts", "charts", "race", "pointers", "picker", "stage", "hero", "duels", "votes", "arena", "playground", "blind", "duel-box", "game-vote", "share-card", "playground-clips", "range", "round", "try-effects", "gun-sounds", "report"]
HTML_PAGES = ["index.html", "inspector.html"]
# Only these external origins may be referenced by the static pages (pinned CDN + fonts, own site + repo).
ALLOWED_EXTERNAL = (
    "https://cdn.jsdelivr.net/npm/three@0.170.0/",
    "https://fonts.googleapis.com",
    "https://fonts.gstatic.com",
    "https://dominikkozak.github.io/FPS-AnimBench/",
    "https://github.com/DominikKozak/FPS-AnimBench",
)


def check_lf(path: Path) -> None:
    raw = path.read_bytes()
    if b"\r\n" in raw:
        raise AssertionError(f"CRLF detected in {path}")


def _read_glb_accessor_floats(gltf: dict, bin_chunk: bytes, accessor_idx: int) -> tuple[int, list[tuple[float, ...]]]:
    acc = gltf["accessors"][accessor_idx]
    if acc.get("componentType") != 5126:  # FLOAT
        raise AssertionError(f"Accessor {accessor_idx} is not FLOAT (componentType={acc.get('componentType')})")
    comp_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    n_comp = comp_map.get(acc.get("type"))
    if not n_comp:
        raise AssertionError(f"Unsupported accessor type {acc.get('type')!r} at index {accessor_idx}")
    bv = gltf["bufferViews"][acc["bufferView"]]
    base = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride") or (4 * n_comp)
    count = int(acc["count"])
    fmt = "<" + ("f" * n_comp)
    values = [struct.unpack_from(fmt, bin_chunk, base + i * stride) for i in range(count)]
    return n_comp, values


def check_glb_motion(glb_path: Path) -> tuple[int, float, float, float]:
    """Parse GLB v2 binary chunks and return (anim_count, duration_sec, max_trans_delta_m, max_rot_delta_deg)."""
    data = glb_path.read_bytes()
    if len(data) < 20:
        raise AssertionError(f"GLB too short: {glb_path}")
    magic, version, total_len = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67 or version != 2:
        raise AssertionError(f"Invalid GLB v2 header in {glb_path}: magic={magic:#x}, version={version}")
    if total_len > len(data):
        raise AssertionError(f"Truncated GLB {glb_path}: header={total_len}, actual={len(data)}")
    offset = 12
    gltf = None
    bin_chunk = b""
    while offset + 8 <= total_len:
        chunk_len, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk_data = data[offset : offset + chunk_len]
        offset += chunk_len
        if chunk_type == 0x4E4F534A:  # JSON
            gltf = json.loads(chunk_data.decode("utf-8"))
        elif chunk_type == 0x004E4942:  # BIN
            bin_chunk = chunk_data
    if gltf is None:
        raise AssertionError(f"Missing JSON chunk in {glb_path}")
    anims = gltf.get("animations") or []
    if not anims:
        return 0, 0.0, 0.0, 0.0
    anim = anims[0]
    samplers = anim.get("samplers") or []
    channels = anim.get("channels") or []
    duration_sec = 0.0
    max_trans_delta = 0.0
    max_rot_delta_deg = 0.0
    for ch in channels:
        sampler = samplers[ch["sampler"]]
        path = ch["target"]["path"]
        _, times = _read_glb_accessor_floats(gltf, bin_chunk, sampler["input"])
        if times:
            duration_sec = max(duration_sec, max(t[0] for t in times) - min(t[0] for t in times))
        if path == "translation":
            _, vals = _read_glb_accessor_floats(gltf, bin_chunk, sampler["output"])
            if len(vals) >= 2:
                x0, y0, z0 = vals[0]
                for x, y, z in vals[1:]:
                    d = math.sqrt((x - x0) ** 2 + (y - y0) ** 2 + (z - z0) ** 2)
                    if d > max_trans_delta:
                        max_trans_delta = d
        elif path == "rotation":
            _, vals = _read_glb_accessor_floats(gltf, bin_chunk, sampler["output"])
            if len(vals) >= 2:
                q0 = vals[0]
                n0 = math.sqrt(sum(c * c for c in q0)) or 1.0
                for q in vals[1:]:
                    nq = math.sqrt(sum(c * c for c in q)) or 1.0
                    dot = abs(sum(q0[k] * q[k] for k in range(4)) / (n0 * nq))
                    dot = max(-1.0, min(1.0, dot))
                    ang = math.degrees(2.0 * math.acos(dot))
                    if ang > max_rot_delta_deg:
                        max_rot_delta_deg = ang
    return len(anims), duration_sec, max_trans_delta, max_rot_delta_deg


def main() -> int:
    print("[verify_phase5] Checking static viewer files & LF line endings...")
    required_files = [
        VIEWER_DIR / "index.html",
        VIEWER_DIR / "inspector.html",
        VIEWER_DIR / "styles.css",
        VIEWER_DIR / "report.css",
        VIEWER_DIR / "film.css",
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
        own_site = "https://dominikkozak.github.io/FPS-AnimBench/"
        share = re.search(rf'property="og:image" content="{re.escape(own_site)}([^"]+)"', html)
        if not share or not (VIEWER_DIR / share.group(1)).is_file():
            raise AssertionError(f"{page} needs an og:image that exists in demo_viewer/")
        for ref in re.findall(r'(?:src|href)="([^"#]+)"', html):
            if ref.startswith(("data:", "https://")):
                continue
            if ref.startswith("/") or "\\" in ref or ".." in ref.split("/"):
                raise AssertionError(f"Non-relative local reference in {page}: {ref!r}")
            local = (VIEWER_DIR / ref.split("?")[0]).resolve()
            if ref.endswith("/"):
                local = local / "index.html"
            if not local.is_file():
                raise FileNotFoundError(f"{page} references missing local file: {ref}")
    report_html = (VIEWER_DIR / "index.html").read_text(encoding="utf-8")
    if "js/report/report.js" not in report_html or "report.css" not in report_html:
        raise AssertionError("index.html must load the research report (js/report/report.js + report.css)")
    # Stage UX: camera controls, model picker, share/compare links, timeline problems, shortcuts.
    stage_ids = ["view-controls", "stage-cam-fps", "stage-cam-orbit", "stage-back-fps",
                 "stage-reset-orbit", "zoom-controls", "stage-zoom-in", "stage-zoom-out", "drag-hint",
                 "model-picker", "case-copy-link", "case-compare-link", "stage-issues", "help-dialog"]
    missing_ids = [i for i in stage_ids if f'id="{i}"' not in report_html]
    if missing_ids:
        raise AssertionError(f"index.html stage is missing controls: {missing_ids}")
    inspector_html = (VIEWER_DIR / "inspector.html").read_text(encoding="utf-8")
    if "js/app.js" not in inspector_html or 'id="xray-modal"' not in inspector_html:
        raise AssertionError("inspector.html must keep the full Compare debugger (js/app.js + X-Ray modal)")
    print(f"  OK: Pinned Three.js 0.170.0 importmap, allowed external origins & relative refs in {HTML_PAGES}")

    # Validate runs_manifest.json schema, relative POSIX paths, and asset existence
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if manifest.get("schema") != "fps_animbench_viewer_manifest_v2":
        raise AssertionError(f"Unexpected schema: {manifest.get('schema')!r}")
    models = manifest.get("models", [])
    tiers = manifest.get("tiers", [])
    task_ids = sorted(p.parent.name for p in (ROOT / "task_src").glob("*/task.json"))
    # Private tasks have scores only. They must not bring along any file, note or measurement.
    private_ids = {t["id"] for t in tiers if t.get("private")}
    for m in models:
        for tier_id in private_ids & set(m.get("runs", {})):
            run = m["runs"][tier_id]
            if run.get("paths") or run["summary_cache"].get("criteria") or (VIEWER_DIR / "data" / m["id"] / tier_id).exists():
                raise AssertionError(f"Private task {m['id']}/{tier_id} publishes more than its score")
    public_runs = lambda m: [(t, run) for t, run in m.get("runs", {}).items() if t not in private_ids]
    if not models or sorted(t["id"] for t in tiers if not t.get("private")) != task_ids:
        raise AssertionError(f"Manifest tasks {[t['id'] for t in tiers]} differ from task_src/ {task_ids}, or there are no models")

    asset_count = 0
    for m in models:
        runs = m.get("runs", {})
        if not isinstance(runs, dict) or not runs:
            raise AssertionError(f"Model {m.get('id')} has no runs")
        for tier_id, run in public_runs(m):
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

    # Verify every animated GLB contains real non-zero bone motion & viewport.js clears LoopOnce pause
    vp_js = (VIEWER_DIR / "js" / "viewport.js").read_text(encoding="utf-8")
    pause_idx = vp_js.find("this.action.paused = false")
    set_time_idx = vp_js.find("this.mixer.setTime(")
    if pause_idx == -1 or set_time_idx == -1 or pause_idx > set_time_idx:
        raise AssertionError("viewport.js must clear this.action.paused = false before calling this.mixer.setTime()")
    glb_checked = 0
    for m in models:
        if m.get("id") == "nop_idle" or m.get("provider") == "baseline-nop":
            continue
        for tier_id, run in public_runs(m):
            # An agent that ran out of time without saving hands in the untouched start scene.
            if (run.get("stats") or {}).get("timed_out") and run.get("visual_fallback") and not run["summary_cache"].get("reward"):
                continue
            glb_path = VIEWER_DIR / run["paths"]["glb"]
            anim_cnt, dur_s, max_t, max_r = check_glb_motion(glb_path)
            if anim_cnt < 1 or dur_s <= 0.0 or max_t <= 0.005:
                raise AssertionError(
                    f"Animated GLB appears static ({m['id']}/{tier_id}): "
                    f"anims={anim_cnt}, dur={dur_s:.3f}s, max_trans={max_t:.5f}m, max_rot={max_r:.2f}deg"
                )
            glb_checked += 1
    print(f"  OK: {glb_checked} animated GLBs contain non-zero bone motion (>5 mm) & LoopOnce unpause guard present")

    # Validate report_config.json: presentation-only, featured cases must point at real exported runs
    config = json.loads(REPORT_CONFIG_PATH.read_text(encoding="utf-8"))
    if config.get("schema") != "fps_animbench_report_config_v1":
        raise AssertionError(f"Unexpected report_config schema: {config.get('schema')!r}")
    tier_ids = {t["id"] for t in tiers} - private_ids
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
    for key, price in config.get("api_prices", {}).get("models", {}).items():
        for field in ("input", "cached_input", "output"):
            if not isinstance(price.get(field), (int, float)) or price[field] < 0:
                raise AssertionError(f"api_prices.models[{key!r}].{field} must be a non-negative number (USD per 1M tokens)")
    arena = config.get("arena", {})
    for key in ("tier_weights", "playback_speed", "task_hints"):
        if set(arena.get(key, {})) != tier_ids:
            raise AssertionError(f"arena.{key} must name exactly the tasks {sorted(tier_ids)}")
    if config.get("breakdown_tier") not in tier_ids:
        raise AssertionError(f"breakdown_tier {config.get('breakdown_tier')!r} is not a task")
    print(f"  OK: report_config.json valid ({len(cases)} featured cases, presentation-only, voting covers all tasks)")

    # Grade every published run again from its published telemetry: the site must show what the grader gives today.
    regraded = 0
    with tempfile.TemporaryDirectory(prefix="fpsbench_regrade_") as tmp_str:
        for m in models:
            for tier_id, run in public_runs(m):
                cache = run["summary_cache"]
                if cache.get("stage") != "grade":
                    continue
                subprocess.run(
                    [
                        sys.executable, str(ROOT / "tests" / "grade.py"),
                        "--telemetry", str(VIEWER_DIR / run["paths"]["telemetry"]),
                        "--rubric", str(ROOT / "tasks" / tier_id / "tests" / "task_rubric.json"),
                        "--out-dir", tmp_str,
                    ],
                    check=True, stdout=subprocess.DEVNULL,
                )
                report = json.loads((Path(tmp_str) / "judge_report.json").read_text(encoding="utf-8"))
                if abs(report["total_score"] - cache["total_score"]) > 1e-6:
                    raise AssertionError(f"{m['id']}/{tier_id}: site shows {cache['total_score']}, grader gives {report['total_score']}")
                regraded += 1
    print(f"  OK: {regraded} published scores match a fresh run of the grader")

    # Verify export_to_viewer.py CLI round-trip + idempotent upsert into temp viewer dir
    with tempfile.TemporaryDirectory(prefix="fpsbench_export_test_") as tmp_str:
        tmp_viewer = Path(tmp_str) / "viewer"
        sample, tier_id = next(
            (m, t) for m in models for t, run in public_runs(m) if run["summary_cache"].get("stage") == "grade"
        )
        cmd_base = [
            sys.executable, str(EXPORT_CLI),
            "--run-dir", str(VIEWER_DIR / "data" / sample["id"] / tier_id),
            "--model-id", "test-model",
            "--model-name", "Test model",
            "--provider", "google",
            "--tier", tier_id,
            "--viewer-dir", str(tmp_viewer),
        ]
        subprocess.run(cmd_base, check=True)
        # Re-run with --overwrite to verify idempotency (no duplicate model entries)
        subprocess.run([*cmd_base, "--overwrite"], check=True)
        tmp_manifest = json.loads((tmp_viewer / "data" / "runs_manifest.json").read_text(encoding="utf-8"))
        if len(tmp_manifest["models"]) != 1:
            raise AssertionError(f"Idempotency failed: expected 1 model, got {len(tmp_manifest['models'])}")
        tmp_cache = tmp_manifest["models"][0]["runs"][tier_id]["summary_cache"]
        if tmp_cache["total_score"] != sample["runs"][tier_id]["summary_cache"]["total_score"]:
            raise AssertionError("Exporting an exported run again changed its score")
        provenance = (tmp_cache.get("judge_mode"), tmp_cache.get("judge_model"), tmp_cache.get("judge_locked"))
        if provenance != ("deterministic", config["official_judge_model"], True):
            raise AssertionError(f"Unexpected grader provenance in summary_cache: {provenance!r}")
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
