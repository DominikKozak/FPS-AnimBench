# FPS-AnimBench Methodology — Pilot v0.1 (Research Preview)

This document records the verified evaluation methodology, empirical calibration findings, pilot baselines, and v1.0 roadmap for **FPS-AnimBench**, an agentic 3D benchmark in Harbor format for first-person skeletal hand animation and weapon manipulation in headless Blender 4.5 LTS.

---

## 1. Problem & Pilot v0.1 Scope (Research Preview)

Writing syntactically valid Blender Python is easy for frontier coding agents. Producing a first-person animation where every moving mechanical part moves *because a finger or hand actually touched it* — with zero severe clipping, anatomically plausible wrists and fingers, and clean readability from both the player camera and a side view — is not.

Pilot v0.1 validates the full end-to-end agentic pipeline before scaling:

- **Isolated Harbor / Docker execution:** Every agent edits `/workspace/scene.blend` in headless Blender 4.5 LTS inside a sandboxed container (`network_mode = "no-network"` at the task level; only explicit LLM API/OAuth hosts are allowlisted during agent execution). The verifier runs in a **separate offline container** (`network_mode = "no-network"`, no API keys).
- **100% procedural / CC0 blockout rig (`FPS_Rig`):** A 38-bone first-person pistol rig with `wpn_root`, `wpn_slide`, `wpn_mag` (including a `ChildOf_hand_ik_L` constraint), `wpn_trigger`, `hand_ik.L/R`, auto-tracked forearms, and 30 constrained finger bones with `LOCAL LIMIT_ROTATION` limits.
- **Zero-Ref track:** `/workspace/reference/` is mounted empty. No reference animation is provided; agents must solve pose, contact, and timing from written specifications and their own visual self-previews (`render_preview.py`).
- **Three escalating pilot tasks:**
  1. `tier1_trigger_discipline` — **16 frames @ 30 FPS** (one-way transition from an unsafe relaxed pose into a safe two-handed grip with the index finger straight along the frame outside the trigger guard, trigger held at `0°`).
  2. `tier2_fire_and_recoil` — **24 frames @ 30 FPS** (cyclic shot: trigger pull ~18–26°, slide reciprocation 35–45 mm, recoil pitch +6° to +12°, clean return to idle).
  3. `tier3_empty_reload` — **60 frames @ 30 FPS** (cyclic empty reload: extract magazine ≥ 95 mm along the 16° magwell axis via `ChildOf_hand_ik_L`, reinsert, rack slide 35–45 mm at the rear serrations, clean return to idle).
- **Deterministic anti-cheat pre-filter (`tests/prefilter.py`):** Runs before any grading and rejects tampered or trivial submissions immediately (`reward = 0.0`). It checks SHA-256 hashes of mesh vertex positions and skin weights, rig rest pose and bone locks, `cam_fps` and `cam_side` transforms/FOV, mesh/material visibility, frame range and FPS integrity, constraint/modifier tampering, and minimum motion thresholds.

---

## 2. Empirical Finding — Why VLM Judges Alone Fail in 3D

During Pilot v0.1 calibration, we evaluated live Vision-Language Model (VLM) judges on dual-camera X-Ray contact sheets (`cam_fps` + `cam_side`) from real agent runs.

**Concrete pilot failure:** On `tier1_trigger_discipline`, both **`gpt-4o`** and **`gemini-3.8-flash`** failed spatial hand-contact verification and awarded **`10/10`** to a run whose left support hand stopped noticeably short of the weapon grip:

- Measured `hand_ik.L → socket_grip` final distance: **`78.2 mm`**
- Rig's own seated two-handed grip reference (Tier 2/3 Frame 1): **`55.6 mm`**
- Maximum allowed threshold (`reference + 15.0 mm` tolerance): **`70.6 mm`**

Why 2D VLM judging alone is unreliable for 3D manipulation:

- **Perspective foreshortening and depth ambiguity:** From a single first-person view or a fixed orthographic side view, a floating hand separated by 20–25 mm along the camera axis projects onto the grip silhouette and looks "seated."
- **Cost, variance, and model drift:** API-billed VLM judges introduce non-determinism across reruns, network dependencies, and drift whenever provider model checkpoints change.

**Architectural decision:** The official benchmark verdict runs **100% offline** via the deterministic **`geometry-grader-v1`** (`tests/vlm_judge.py`, default mode):

- `network_mode = "no-network"`, **`$0/run`**, zero variance, versioned and locked (`judge_locked = true`).
- Scores 5 criteria × `0–2` points (**`0–10` total**, `reward = total / 10.0`) directly from per-frame BVH and kinematic `telemetry.json`: **Mechanics**, **Contacts & Anti-Telekinesis**, **BVH Collisions**, **Anatomy**, and **Readability** (plus Tier 1 `support_grip` verification against `tasks/tier1_trigger_discipline/tests/task_rubric.json`).
- The VLM judge remains strictly an **opt-in diagnostic layer** (`--vlm` / `VLM_ENABLED=1`, disabled by default). When enabled, its scores are capped by the same deterministic geometric checks, flagged as *Provisional*, and never ranked on the leaderboard.

---

## 3. Collision Calibration — AAA Micro-Compression vs. AI Spatial Blindness

Naive zero-tolerance BVH overlap penalties conflate two fundamentally different phenomena:

1. **Intentional AAA micro-compression:** In professional first-person games, soft tissue (fingertip pads pressing against a trigger shoe or pistol grip) intentionally compresses by **1–3 mm**, and brief **1–2 frame** high-speed contacts during a snap or recoil cycle are masked by motion blur without breaking readability.
2. **AI spatial blindness:** Agents lacking true 3D spatial grounding routinely drive an entire palm, knuckles, or forearm straight through solid steel frames, magazines, and slides for dozens of frames.

To separate these cleanly, `geometry-grader-v1` enforces calibrated collision severity bands defined once in every `task_rubric.json` (`collision_severity`), mirrored in `demo_viewer/data/report_config.json`, and guarded by `tests/test_judge_consistency.py`:

| Band | Condition | `Collisions` score | Cascading caps |
|---|---|---:|---|
| **Clean** | `0` colliding polygons across all frames | **2 / 2** | None |
| **Light graze** | `max_col_polys <= 30` (regardless of duration) | **1 / 2** | None |
| **Significant clip** | `max_col_polys > 30` (below severe thresholds) | **0 / 2** | Readability reduced |
| **Severe penetration** | `max_col_polys >= 80` **OR** `> 30` polys on `> 30%` of evaluated frames | **0 / 2** | `Contacts = 0`, `Readability = 0`, `Mechanics <= 1` |

The cascading cap on `Contacts` closes a critical loophole: a hand buried inside the weapon mesh has a distance of `0 mm` to internal sockets and would otherwise pass naive contact/anti-telekinesis checks.

**Empirical validation from Pilot v0.1:**

- **Tier 2 (`tier2_fire_and_recoil`):** Both verified agents produced a minor local fingertip graze on the trigger during the pull — **20 max polys** (16/24 frames) for Claude Sonnet 5.5 and **17 max polys** (14/24 frames) for Gemini Neon (High). Under the calibrated bands, both score **`Collisions = 1/2`** and **`9/10` overall**, reflecting a minor contact polish issue rather than a broken animation.
- **Tier 3 (`tier3_empty_reload`):** Both agents drove the left hand and forearm through solid weapon geometry across most of the reload — **210 max polys** (56/60 frames; 54/60 > 30 polys) for Sonnet 5.5 and **171 max polys** (48/60 frames; 40/60 > 30 polys) for Gemini Neon (High). Both trigger `severe_collision` caps and drop to **`1–3/10`**.

**Planned v1.0 refinement:** Introduce a **zero-penalty micro-compression zone (`<= 2 mm`)** scoped specifically to fingertip-pad contact regions on the trigger and grip, plus an explicit exemption for **1–2 frame** high-speed contact spikes that preserve the `cam_fps` weapon silhouette.

---

## 4. Pilot v0.1 Baseline Results Table

Both real-agent baselines ran in isolated Harbor Docker containers on subscription OAuth (**$0 API**), with all 3 tiers graded identically offline by **`geometry-grader-v1`** (`judge_locked = true`, zero exceptions, zero telekinesis flags):

| Model (harness) | Tier | M | C | Col | A | R | **Total** | **Reward** | Key metrics (grip / collisions / anatomy) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **Claude Sonnet 5.5** (`claude-code`, OAuth) | T1 · Discipline | 1 | 1 | 2 | 2 | 2 | **8/10** | 0.800 | `LH→Grip 106.7 → 78.2 mm` (limit `70.6 mm`) · `0/16` col (`0` poly) · `0` telekinesis |
| **Claude Sonnet 5.5** (`claude-code`, OAuth) | T2 · Fire & Recoil | 2 | 2 | 1 | 2 | 2 | **9/10** | 0.900 | `16/24` col (`20` poly, graze) · `0` telekinesis · `0` overbend |
| **Claude Sonnet 5.5** (`claude-code`, OAuth) | T3 · Empty Reload | 1 | 0 | 0 | 2 | 0 | **3/10** | 0.300 | `56/60` col (`210` poly, **severe**) · `0` telekinesis · `0` wrist overbend |
| **Sonnet 5.5 Mean** | **3/3 tiers** | — | — | — | — | — | **20/30** | **0.667** | Conservative, stiff Tier 3 trajectory; stopped short on Tier 1 |
| **Gemini Neon (High)** (`antigravity-cli-oauth`, `gemini-4-neon-high`, OAuth) | T1 · Discipline | 2 | 2 | 2 | 2 | 2 | **10/10** | 1.000 | `LH→Grip 106.7 → 55.9 mm` (`0.3 mm` from ref `55.6 mm`) · `0/16` col (`0` poly) · `0` telekinesis |
| **Gemini Neon (High)** (`antigravity-cli-oauth`, `gemini-4-neon-high`, OAuth) | T2 · Fire & Recoil | 2 | 2 | 1 | 2 | 2 | **9/10** | 0.900 | `14/24` col (`17` poly, graze) · `slide 43.0 mm`, `trig 24.0°`, `recoil 10.8°` · `0` telekinesis |
| **Gemini Neon (High)** (`antigravity-cli-oauth`, `gemini-4-neon-high`, OAuth) | T3 · Empty Reload | 1 | 0 | 0 | 0 | 0 | **1/10** | 0.100 | `48/60` col (`171` poly, **severe**) · `mag 112.9 mm` (`0.0 mm` off-axis) · **`13` wrist overbend frames (90°)** |
| **Gemini Neon Mean** | **3/3 tiers** | — | — | — | — | — | **20/30** | **0.667** | Flawless Tier 1 & tighter Tier 2 graze; ambitious Tier 3 broke wrist limit |

Both model families tie at **`0.667` (`20/30`)** with mirror-image failure profiles across Tier 1 and Tier 3.

---

## 5. Open-Ended Trade-Off — Conservatism vs. Ambition (Execution vs. Difficulty)

Tier 3 exposed a fundamental benchmark design question. Both **`3/10`** (Sonnet 5.5) and **`1/10`** (Gemini Neon High) are unambiguous physical **Failures**, yet their point gap hides a subtle qualitative contrast:

- **Claude Sonnet 5.5 (`3/10`):** Chose a conservative, upright, stiff trajectory. It stayed within wrist limits (`Anatomy = 2/2`, `0` overbend frames), but suffered more collision frames (`56/60`) and a deeper peak penetration (`210` max polys).
- **Gemini Neon (High) (`1/10`):** Attempted a more realistic tactical choreography — canting the weapon during the reload, extracting the magazine cleanly (`112.9 mm` along the 16° magwell axis, `ChildOf = 1.0`, `0.0 mm` off-axis), and executing an overhand slide rack (`42.0 mm` slide travel) with fewer colliding frames (`48/60`) and a lower peak (`171` max polys). However, the overhand reach broke the left wrist angle to **`90°`** across **`13` frames**, losing both anatomy points (`Anatomy = 0/2`).

**Why we do NOT add "ambition / effort bonuses" to `geometry-grader-v1`:** Any heuristic reward for weapon rotation, arc length, or dramatic pose change inside the deterministic grader immediately invites trivial reward hacking (waving the weapon around to earn bonus points while remaining physically broken).

**Gymnastics-style two-axis evaluation:** The clean solution mirrors Olympic gymnastics, separating *Execution* from *Difficulty*:

1. **Axis 1 — Physical Execution (`geometry-grader-v1`, automated & offline):** A strict, ungameable floor enforcing mechanics, valid contact / anti-telekinesis, clean BVH collisions, and valid joint anatomy.
2. **Axis 2 — Difficulty & *Gun Feel* (Blind Human A/B Arena, planned for v1.0):** Once candidate animations clear the physical floor, blind side-by-side human evaluation inside an interactive shooting range naturally penalizes robotic minimalism and rewards believable weight, snappy timing, and tactical choreography.

---

## 6. Full Release v1.0 Roadmap

- **50–80 tasks with public/private split:** Expand into a public dev-set and a hidden private test-set (to prevent benchmark contamination) spanning additional weapon archetypes (**AR/AK rifles, pump-action shotguns, revolvers, SMGs**) and tactical actions (**tactical reloads, malfunction clearing / jams, ADS transitions, press checks**).
- **Tier 4 — Asset-to-Engine:** Agents receive a raw, unrigged static CC0 weapon mesh and must rig it themselves following explicit bone naming conventions (`bone_slide`, `bone_mag`, `bone_trigger`) before animating it. The Blender verifier automatically articulates each bone across its declared range of motion to detect mesh tearing, misassigned vertex weights, and internal clipping.
- **Playable WebGL FPS Shooting Range & Blind A/B Arena:** Build on the existing static Three.js inspector (`demo_viewer/inspector.html?mode=compare`) with interactive targets, ammo counter, mouselook, sight-alignment response, and procedural audio. Players and a panel of professional 3D animators cast blind *Model A vs. Model B* votes to maintain a live **Elo leaderboard for *gun feel***.
- **Production 100% CC0 rigs:** Upgrade the procedural blockout pistol and hands to production-quality hand and weapon assets released strictly under CC0 (no Mixamo or CC-BY-NC licensing restrictions).
