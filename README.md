# FPS-AnimBench

Pilotní 3D agentní benchmark ve formátu **Harbor** zaměřený na 1st-person skeletální animace rukou a mechanickou manipulaci se zbraní v headless Blenderu 4.5 LTS — bez nutnosti ručně vyrábět oracle animace.

## Architektura (3 pilíře)
1. **Deterministický pre-filter & rentgenový (X-Ray) render v Blender Pythonu** (`tests/prefilter.py`, `tests/xray_render.py`) — anti-cheat, BVH kolize, telemetrie a zvýraznění průniků červeně.
2. **Strukturovaný VLM porotce** (`tests/vlm_judge.py`) — hodnocení multi-angle rentgenových renderů a `telemetry.json` podle 5bodové rubriky (0–10 -> `reward` 0.0–1.0).
3. **Statický WebGL Playtest prohlížeč** (`demo_viewer/`) — Three.js demo pro přímé vyzkoušení vyexportovaných `.glb` animací (`LMB` výstřel, `R` přebití).

## Fáze vývoje
- [x] **Fáze 1:** Repo scaffold, Harbor CLI, Kaggle skill `write-kaggle-benchmarks`, `environment/Dockerfile`, `environment/render_preview.py`
- [x] **Fáze 2:** Zdrojová scéna a rig (`scripts/build_base_scene.py` -> `environment/scene.blend` + `environment/scene_manifest.json`)
- [x] **Fáze 3:** Rentgenový pre-filter, telemetrie a GLB export (`tests/prefilter.py`, `tests/xray_render.py`)
- [x] **Fáze 4:** VLM porotce (`tests/vlm_judge.py`) a 3 pilotní Harbor úlohy (`tasks/tier{1,2,3}_*`)
- [x] **Fáze 5:** Statický WebGL Playtest prohlížeč (`demo_viewer/`) + `scripts/export_to_viewer.py`

## Lokální ověření (Fáze 1)
```powershell
uv sync
uv run python environment/render_preview.py --smoke-test --start 1 --end 3 --make-video --out-dir artifacts/phase1_verify
uv run python scripts/verify_phase1.py
```

## Docker (na stroji s Docker Engine / WSL2)
```bash
docker build -t fps-animbench-env:dev environment
docker run --rm -v "$(pwd)/artifacts:/workspace/artifacts" fps-animbench-env:dev \
  python3 /workspace/render_preview.py --smoke-test --start 1 --end 3 --make-video --out-dir /workspace/artifacts/docker_verify
```

## WebGL Playtest Demo prohlížeč (`demo_viewer/`)
Čistě statická aplikace (HTML/CSS/JS + připnutý `three@0.170.0` ES modul importmap), bez build kroku a bez backendu (připraveno přímo pro GitHub Pages).

Lokální spuštění:
```powershell
uv run python -m http.server 8765 --bind 127.0.0.1 --directory demo_viewer
# otevřít http://127.0.0.1:8765/
```

Ovládání: `1` (Tier 1: Trigger Discipline), `LMB` / `2` (Tier 2: Fire & Recoil), `R` / `3` (Tier 3: Empty Reload), `Space` (Play/Pause), `0.25× / 0.5× / 1×`, přepínač `FPS (cam_fps · 82°)` vs `3D Orbit` a mód `Single` / `Compare A vs B`.

Přidání nového běhu modelu z Harbor verifikátoru:
```powershell
uv run python scripts/export_to_viewer.py `
  --run-dir <cesta_k_harbor_verifier_vystupu> `
  --model-id gemini-2.5-pro `
  --model-name "Gemini 2.5 Pro" `
  --provider google `
  --tier tier2_fire_and_recoil `
  --overwrite
```

## Licence
100% procedurálně generované nebo CC0 assety (žádné Mixamo ani CC-BY-NC).
