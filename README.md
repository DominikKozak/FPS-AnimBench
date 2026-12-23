# FPS-AnimBench

> **Pilot v0.1 — Research Preview.** Validates the end-to-end Harbor 3D animation benchmark pipeline across 3 escalating pistol tasks using a procedural **CC0 1.0** blockout rig (`40` bones: `38` deform + `2` static `elbow_anchor` targets) and an offline deterministic geometry grader (`geometry-grader-v1`, `$0/run`, no API keys).
> Full **v1.0** plans 50–80 tasks with a public/private split, mesh-invariant collision grading, production CC0 rigs, and a **blind human A/B arena for *gun feel*** built on the existing Compare A/B inspector (`demo_viewer/inspector.html?mode=compare`).

> **Technical documentation:** See [docs/METHODOLOGY.md](docs/METHODOLOGY.md) for the evaluation architecture, forensic VLM findings, in-sample collision calibration, harness/compute confounds, known limitations, and the v1.0 roadmap.

FPS-AnimBench is a headless Blender 4.5 LTS benchmark in **Harbor** format evaluating first-person skeletal hand animation and mechanical weapon manipulation — without requiring hand-authored oracle animations.

## Architecture (3 Pillars)

1. **Deterministic Anti-Cheat Pre-Filter & X-Ray Telemetry** (`tests/prefilter.py`, `tests/xray_render.py`) — verifies vertex/weight/**polygon-connectivity** SHA-256 hashes, canonical Frame 1 pose, per-frame modifier/constraint/shader/camera/anchor integrity, no drivers or non-pose F-curves, shortest-arc motion, BVH polygon overlaps, penetration depth and between-frame sweeps (painted bright red in X-Ray renders), and baked `.glb` export.
2. **Official Offline Grader `geometry-grader-v1`** (`tests/vlm_judge.py`, default mode) — runs with `network_mode = "no-network"` and zero API keys. Scores 5 criteria × `0–2` (`0–10` → `reward` `0.0–1.0`) purely from `telemetry.json`: Mechanics (including causal phase order, signed `+recoil`, cross-tier checks, and Tier 1 `support_grip`), Contacts & Anti-Telekinesis (parts must move with the hand that holds them; no one-frame teleports), BVH Collisions, Anatomy (wrist bend `<= 85°`, finger limits), and Readability (canonical F1 position & rotation idle return). A hard `mechanics == 0` cap keeps no-op animations at `<= 1/10`. An optional VLM layer (`--vlm` / `VLM_ENABLED=1`, off by default) is deterministically capped across all 5 criteria and never ranked.
3. **Static WebGL Playtest & Research Report Viewer** (`demo_viewer/`) — zero-build static Three.js (`three@0.170.0`) app for interactive inspection of exported `.glb` animations (`1` Discipline, `LMB` / `2` Fire, `R` / `3` Reload) and **Compare A vs B**.

## Exploratory Pilot v0.1 System Results

> **Caveat:** These are exploratory runs of whole systems (model + harness + reasoning effort), **not** a controlled model ranking. The high-effort Claude rows average 3 attempts per task; the first pilot pair (Sonnet 5.5 medium, Gemini 4 Neon) has a single attempt. All runs were scored offline by `geometry-grader-v1` (revision 3) and ran on user subscriptions; API cost is an estimate. See [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

| System | T1 · Discipline | T2 · Fire & Recoil | T3 · Empty Reload | Mean | Time (3 tasks) | API cost |
|---|---:|---:|---:|---:|---:|---:|
| **Claude Opus 5.6** (Claude Code, high, 3 attempts) | 10 (10, 10, 10) | 9.7 (9, 10, 10) | 3 (0, 0, 9) | **7.6** | 31 min 43 s | ≈ $3.62 |
| **Claude Sonnet 5.5** (Claude Code, high, 3 attempts) | 10 (10, 10, 10) | 9 (9, 9, 9) | 2 (3, 3, 0) | **7.0** | 10 min 51 s | ≈ $0.83 |
| **Claude Sonnet 5.5** (Claude Code, medium, 1 attempt) | 8 | 9 | 3 | **6.7** | 6 min 08 s | ≈ $0.50 |
| **Gemini 4 Neon** (Antigravity CLI, high, 1 attempt) | 10 | 9 | 1 | **6.7** | 31 min 26 s | ≈ $4.39 |
| **Claude Sonnet 5.6** (Claude Code, high, 3 attempts) | 10 (10, 10, 10) | 9 (9, 9, 9) | 0 (0, 0, 0) | **6.3** | 34 min 45 s | ≈ $1.48 |

Five of the zeros on T3 are runs that hit the 20-minute limit with an untouched scene (3× Sonnet 5.6, 2× Opus 5.6); the sixth (Sonnet 5.5) was rejected by the pre-filter. The task text does not mention the limit, which v0.2 has to fix.

## Quickstart & Local Verification

```powershell
# 1. Install Python dependencies (uv)
uv sync

# 2. Smoke-test headless preview renderer (requires local Blender 4.5)
uv run python environment/render_preview.py --smoke-test --start 1 --end 3 --make-video --out-dir artifacts/phase1_verify
uv run python scripts/verify_phase1.py

# 3. Run consistency & Red-Team regression tests (59 tests)
uv run pytest tests/test_judge_consistency.py -v

# 4. Run static viewer & manifest integrity checks
uv run python scripts/verify_phase5.py

# 5. Lint all 3 Harbor tasks
harbor lint tasks/tier1_trigger_discipline tasks/tier2_fire_and_recoil tasks/tier3_empty_reload
```

### Docker Preview Smoke Test

```bash
docker build -t fps-animbench-env:dev environment
docker run --rm -v "$(pwd)/artifacts:/workspace/artifacts" fps-animbench-env:dev \
  python3 /workspace/render_preview.py --smoke-test --start 1 --end 3 --make-video --out-dir /workspace/artifacts/docker_verify
```

### Research Report & WebGL Viewer (`demo_viewer/`)

Pure static HTML/CSS/JS deployed to GitHub Pages via `.github/workflows/pages.yml` (Pages → Source: *GitHub Actions*). All data is computed at page load from `demo_viewer/data/runs_manifest.json` and `demo_viewer/data/report_config.json`.

```powershell
uv run python -m http.server 8765 --bind 127.0.0.1 --directory demo_viewer
# Report:    http://127.0.0.1:8765/
# Inspector: http://127.0.0.1:8765/inspector.html
```

Controls: `1` (Trigger Discipline), `2` / `LMB` (Fire & Recoil), `R` / `3` (Empty Reload), `Space` (Play/Pause), `←` `→` (one frame), `N` (next problem), `[` `]` (previous/next model), `C` (copy link), `?` (all shortcuts).

Links are shareable: `index.html?model=<id>&tier=<id>&frame=<n>` opens one run, `inspector.html?model=<a>&b=<b>&tier=<id>&mode=compare` opens an A/B comparison.

**Voting:** the "Which looks better?" section shows two anonymous animations of the same task and reveals the models after one click. Its settings (round, task weights, speed, framing, server address) are in `report_config.json` -> `arena`. Votes are a separate ranking and never change the grader's score. Until `arena.endpoint` points to the vote server in [`vote_worker/`](vote_worker/README.md), votes stay in the visitor's browser and are not counted.

**What to edit by hand:** `demo_viewer/data/report_config.json` holds display names, short chart names, notes, demo labels, family names, the featured run, the verdict wording thresholds and `api_prices` (USD per 1M tokens behind the API cost column; add a line there for each new model). Scores always come from `runs_manifest.json`, which the export CLI writes. Colors and layout live in `report.css` (CSS variables at the top). `default_case` picks the run that plays behind the headline and first in the player; `hero` sets its speed and framing. `share.png` (1200×630) is the preview image for shared links; replace the file to change it. `icons/` holds the site logo, favicon and company icons (`family_icons` in the config maps them to model families), `breakdown_tier` picks the task shown frame by frame, and `brand/` keeps the logo sources plus the X avatar and banner.

### Syncing Tasks & Exporting Verifier Runs

```powershell
# Sync verifier scripts, rubrics, render_preview.py, task.toml & instruction.md without rebuilding .blend files
uv run python scripts/build_tasks.py --sync-only

# Refresh scene_manifest.json hashes/canonical F1 metadata read-only from untouched .blend files
uv run python scripts/build_tasks.py --refresh-manifests

# Export a Harbor verifier output directory into demo_viewer/
uv run python scripts/export_to_viewer.py `
  --run-dir <path_to_harbor_verifier_output> `
  --model-id claude-opus-5-6-high `
  --model-name "Claude Opus 5.6" `
  --provider anthropic --family Claude --harness "Claude Code" --effort high `
  --tier tier1_trigger_discipline `
  --harbor-trial <path_to_harbor_trial>   # reads time, tokens and cost; or --duration-s / --tokens-in / --tokens-cached / --tokens-out / --cost-usd

# Repeated attempt of the same configuration: own id, folded into the first attempt's row as a mean
#   --model-id claude-opus-5-6-high-r2 --repeat-of claude-opus-5-6-high --attempt 2
```

### Optional VLM Diagnostic Layer (Disabled by Default)

The official verifier uses `geometry-grader-v1` offline (`network_mode = "no-network"`). To opt in to the diagnostic VLM layer for a single job (never ranked):

```bash
harbor run ... --ve VLM_ENABLED=1 --ve GEMINI_API_KEY=<key> --allow-verifier-host generativelanguage.googleapis.com
```

Default VLM model is `gemini-4-helium` with fallbacks disabled (`VLM_MODEL_FALLBACKS=debug` opts into the fallback chain).

## Repository Layout

- `environment/` — base Docker image (`Blender 4.5.18 LTS`), `render_preview.py`, base `scene.blend` & `scene_manifest.json`
- `tasks/` — 3 self-contained Harbor tasks (`tier1_trigger_discipline`, `tier2_fire_and_recoil`, `tier3_empty_reload`)
- `tests/` — canonical `prefilter.py`, `xray_render.py`, `vlm_judge.py`, and `test_judge_consistency.py`
- `scripts/` — `build_base_scene.py`, `build_tasks.py`, `export_to_viewer.py`, `run_cheat_trials.py`, `verify_phase*.py`
- `agents/` — local `antigravity-cli-oauth` Harbor agent adapter (`agy_oauth.py`)
- `vote_worker/` — vote server for the blind A/B duels (Cloudflare Worker + D1, optional)
- `demo_viewer/` — static Research Report (`index.html`) + Compare A/B Inspector (`inspector.html`)
- `docs/METHODOLOGY.md` — full methodology, audit findings, limitations, and v1.0 roadmap

## License

Dual-licensed in [LICENSE](LICENSE):

- **Source code & documentation:** [MIT License](LICENSE)
- **Procedural 3D assets, rigs, `.blend` scenes & `.glb` fixtures:** **CC0 1.0 Universal (Public Domain Dedication)** (no Mixamo or CC-BY-NC assets)
