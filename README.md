# FPS-AnimBench

> **Pilot v0.1 — Research Preview.** Tato verze validuje celou pipeline na 3 klíčových úlohách s procedurálním CC0 blockout rigem a deterministickým 3D geometry graderem (`geometry-grader-v1`), který běží offline za $0, bez API klíčů a bez sítě.
> Plná verze **v1.0** přinese 50+ úloh, produkční rigy a **slepé lidské A/B hodnocení „game feelu“**. Staví na už hotovém režimu Compare A/B v inspektoru (`demo_viewer/inspector.html?mode=compare`).

> **Metodika a nálezy Pilotu v0.1 (EN):** kompletní technická dokumentace kalibrace kolizí, selhání VLM porotců v 3D, baseline tabulky a roadmapy pro v1.0 je v [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

Pilotní 3D agentní benchmark ve formátu **Harbor** zaměřený na 1st-person skeletální animace rukou a mechanickou manipulaci se zbraní v headless Blenderu 4.5 LTS — bez nutnosti ručně vyrábět oracle animace.

## Architektura (3 pilíře)
1. **Deterministický pre-filter & rentgenový (X-Ray) render v Blender Pythonu** (`tests/prefilter.py`, `tests/xray_render.py`) — anti-cheat, BVH kolize, telemetrie a zvýraznění průniků červeně.
2. **Oficiální deterministický porotce `geometry-grader-v1`** (`tests/vlm_judge.py`, výchozí režim) — hodnotí 5bodovou rubriku (0–10 → `reward` 0.0–1.0) čistě z `telemetry.json`: mechanika, kontakty a anti-telekineze, BVH kolize, anatomie, čitelnost a u Tier 1 také kontrola, že podpůrná ruka opravdu dosedla na rukojeť (`support_grip` v `task_rubric.json`). Volitelná VLM vrstva (`--vlm` / `VLM_ENABLED=1`, ve výchozím stavu vypnutá) navíc čte rentgenový contact sheet. Její skóre omezují stejné geometrické kontroly a v leaderboardu se neřadí.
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

## Research report + WebGL Playtest prohlížeč (`demo_viewer/`)
Čistě statická aplikace (HTML/CSS/JS + připnutý `three@0.170.0` ES modul importmap), bez build kroku a bez backendu. Nasazuje se na GitHub Pages workflowem `.github/workflows/pages.yml` (v nastavení repa: Pages → Source „GitHub Actions“).

- `index.html` — **Research report** (hero, interaktivní 3D pódium se Summary/Technical verdiktem, leaderboard + SVG grafy, úlohy, metodika, roadmapa). Vše počítané z `data/runs_manifest.json` při načtení stránky.
- `inspector.html` — plný technický **Compare A vs B** debugger (deep link: `inspector.html?model=<id>&b=<id>&tier=<tier>&mode=compare`).
- `data/report_config.json` — ručně upravitelná prezentační vrstva bez výsledků: featured cases a výchozí případ, zobrazovaná jména modelů, mapování `provider` → třída důkazu (`pilot-fixture`, `baseline-nop`) a prahy pro lidské verdikty (`verdict_rules`; idle-return se kontroluje jen u cyklických Tier 2/3).
- Třídy důkazů: *Verified* (reálný agent ohodnocený oficiálním `geometry-grader-v1` (`report_config.json → official_judge_model`), nebo odmítnutý pre-filtrem), *Provisional* (starý heuristický dry-run nebo volitelná VLM vrstva), *Pilot fixture*, *Calibration baseline*. Pořadí (#) dostávají jen *Verified* modely se všemi 3 tiery.

Lokální spuštění:
```powershell
uv run python -m http.server 8765 --bind 127.0.0.1 --directory demo_viewer
# report: http://127.0.0.1:8765/   ·   inspektor: http://127.0.0.1:8765/inspector.html
```

Ovládání inspektoru: `1` (Tier 1: Trigger Discipline), `LMB` / `2` (Tier 2: Fire & Recoil), `R` / `3` (Tier 3: Empty Reload), `Space` (Play/Pause), `0.25× / 0.5× / 1×`, přepínač `FPS (cam_fps · 74°)` vs `3D Orbit` a mód `Single` / `Compare A vs B`.

## Hodnocení (verifikátor)
- Výchozí `harbor run` hodnotí přes `geometry-grader-v1`. Verifikátor má `network_mode = "no-network"` a nepotřebuje žádné klíče.
- Volitelná VLM vrstva se zapíná jen pro konkrétní job:
  `harbor run ... --ve VLM_ENABLED=1 --ve GEMINI_API_KEY=<key> --allow-verifier-host generativelanguage.googleapis.com`
  (výchozí model je `gemini-4-helium`, fallbacky jsou vypnuté; ladicí řetězec zapne `VLM_MODEL_FALLBACKS=debug`).
- Prah dosednutí ruky v Tier 1 je v `tasks/tier1_trigger_discipline/tests/task_rubric.json → support_grip` a musí odpovídat `demo_viewer/data/report_config.json → verdict_rules.tier1_grip`. Hlídá to `tests/test_judge_consistency.py`.
- Kolizní pásma jsou ve všech rubrikách (`collision_severity`) a v `report_config.json → verdict_rules.collision_severity`: 0 polygonů = 2 body, lokální dotyk do 30 polygonů (třeba špička prstu na spoušti) = 1 bod bez ohledu na délku, víc = 0. Hrubý průnik (špička aspoň 80 polygonů, nebo víc než 30 % snímků nad 30 polygony) navíc nastaví Contacts = 0, Readability = 0 a Mechanics nejvýš 1, protože ruka uvnitř zbraně má k dílům vzdálenost 0 a kontrola kontaktů by ji jinak uznala.
- Textové soubory úloh (task.toml, test.sh, rubriky, skripty verifikátoru) se synchronizují bez přestavby scén příkazem `uv run python scripts/build_tasks.py --sync-only`.

Přidání nového běhu modelu z Harbor verifikátoru (`summary_cache` nese `judge_mode` / `judge_model` / `judge_locked`, podle kterých report rozliší ověřené a provizorní běhy):
```powershell
uv run python scripts/export_to_viewer.py `
  --run-dir <cesta_k_harbor_verifier_vystupu> `
  --model-id claude-sonnet-5-5 `
  --model-name "Claude Sonnet 5.5" `
  --provider anthropic `
  --tier tier1_trigger_discipline `
  --overwrite
```

## Licence
100% procedurálně generované nebo CC0 assety (žádné Mixamo ani CC-BY-NC).
