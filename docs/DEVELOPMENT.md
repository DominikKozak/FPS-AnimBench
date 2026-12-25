# Development

For people who want to change the benchmark, the grader or the site. To run a model, see the [README](../README.md).

## Check everything locally

```powershell
uv sync
uv run pytest tests                             # grader rules
uv run python scripts/build_base_scene.py       # hands + pistol -> environment/scene.blend (needs Blender 4.5)
uv run python scripts/build_tasks.py            # task_src/ -> tasks/   (--text-only without Blender)
uv run python scripts/verify_tasks.py --docker  # clean packages, zero for nothing, cheats rejected
uv run python scripts/verify_viewer.py          # site data
harbor lint tasks/t1_ready_up tasks/t2_controlled_pair tasks/t3_aimed_shot tasks/t4_tap_rack tasks/t5_empty_reload
```

### What to edit by hand

| Want to change | Edit |
|---|---|
| Brief of a task | `task_src/<task>/goal.md`, shared part `task_src/common/instruction.md` |
| Frames, start pose, limits | `task_src/<task>/task.json` |
| Scoring limits for all tasks | `task_src/common/limits.json` |
| Hands and the idle grip | `environment/hands/` ([README](../environment/hands/README.md)) |

Then run `build_tasks.py`. The `tasks/` folder is generated.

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

Controls: `1` to `5` (tasks), `LMB` (fire), `R` (reload), `Space` (Play/Pause), `←` `→` (one frame), `N` (next problem), `[` `]` (previous/next model), `C` (copy link), `?` (all shortcuts).

Links are shareable: `index.html?model=<id>&tier=<id>&frame=<n>` opens one run, `inspector.html?model=<a>&b=<b>&tier=<id>&mode=compare` opens an A/B comparison.

**Voting:** the "Which looks better?" section shows two anonymous animations of the same task and reveals the models after one click. Its settings (round, task weights, speed, framing, server address) are in `report_config.json` -> `arena`. Voters see the player's view; the side view opens after the vote. Votes never change the grader's score; once every model has 100 votes, people decide 60% of the overall ranking.

**Try it yourself:** the playable range uses the same clips as the voting and does not count towards any score. A round is 30 seconds with three balls up at a time; the room changes its color after every reload. Everything to adjust is in `report_config.json` -> `try_it`: round length, magazine, targets, mouse speed, sound volume, blending, colors of the room, the hands and the pistol. The code is in `js/report/`: `playground.js` (controls and animation), `round.js` (rules), `range.js` (room and balls), `try-effects.js` (flash, cases, pieces), `gun-sounds.js`.

**Vote server:** Until `arena.endpoint` points to the vote server in [`vote_worker/`](../vote_worker/README.md), votes stay in the visitor's browser and are not counted.

**What to edit by hand:** `demo_viewer/data/report_config.json` holds display names, short chart names, notes, demo labels, family names, the featured run and `api_prices` (USD per 1M tokens behind the API cost column; add a line there for each new model). Scores always come from `runs_manifest.json`, which the export CLI writes. Colors and layout live in `report.css` (CSS variables at the top). `default_case` picks the run that plays behind the headline and first in the player; `hero` sets its speed and framing. `share.png` (1200×630) is the preview image for shared links; replace the file to change it. `icons/` holds the site logo, favicon and company icons (`family_icons` in the config maps them to model families), `breakdown_tier` picks the task shown frame by frame, and `brand/` keeps the logo sources plus the X avatar and banner.

### Exporting Verifier Runs

```powershell
# Export a Harbor verifier output directory into demo_viewer/
uv run python scripts/export_to_viewer.py `
  --run-dir <path_to_harbor_verifier_output> `
  --model-id claude-opus-5-6-high `
  --model-name "Claude Opus 5.6" `
  --provider anthropic --family Claude --harness "Claude Code" --effort high `
  --tier t1_ready_up `
  --harbor-trial <path_to_harbor_trial>   # reads time, tokens and cost; or --duration-s / --tokens-in / --tokens-cached / --tokens-out / --cost-usd

# Repeated attempt of the same configuration: own id, folded into the first attempt's row as a mean
#   --model-id claude-opus-5-6-high-r2 --repeat-of claude-opus-5-6-high --attempt 2
```

## Repository Layout

- `environment/` — base Docker image (`Blender 4.5.18 LTS`), `render_preview.py`, base `scene.blend` & `scene_manifest.json`
- `task_src/`: editable task sources; `tasks/`: the 5 Harbor tasks built from them
- `tests/`: `prefilter.py`, `xray_render.py`, `grade.py` and `test_grade.py`
- `scripts/`: `build_base_scene.py`, `build_tasks.py`, `verify_tasks.py`, `export_to_viewer.py`, `verify_viewer.py`
- `agents/`: Harbor adapters for Antigravity CLI, Grok Build and Mistral Vibe
- `vote_worker/` — vote server for the blind A/B duels (Cloudflare Worker + D1, optional)
- `demo_viewer/` — static Research Report (`index.html`) + Compare A/B Inspector (`inspector.html`)
- `docs/`: methodology of v0.2 and of the archived v0.1 pilot
