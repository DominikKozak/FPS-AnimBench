# FPS-AnimBench Methodology — Pilot v0.1 (Research Preview)

This document records the evaluation methodology, forensic calibration findings, exploratory pilot baselines, known limitations, and v1.0 roadmap for **FPS-AnimBench**, an agentic 3D benchmark in Harbor format for first-person skeletal hand animation and weapon manipulation in headless Blender 4.5 LTS.

---

## 1. Problem & Pilot v0.1 Scope (Research Preview)

Writing syntactically valid Blender Python is easy for frontier coding agents. Producing a first-person animation where every moving mechanical part moves *because a finger or hand actually touched it* — with no severe clipping, anatomically plausible wrists and fingers, and clean readability from both the player camera and a side view — is not.

Pilot v0.1 validates the end-to-end agentic pipeline before scaling:

- **Isolated Harbor / Docker execution:** Every agent edits `/workspace/scene.blend` in headless Blender 4.5 LTS inside a Docker container (`network_mode = "no-network"` in `task.toml`, with only explicit LLM API/OAuth hosts allowlisted during agent execution; see Section 4). The verifier runs in a **separate offline container** (`network_mode = "no-network"`, zero API keys, `$0/run`).
- **Blender version note:** The static base and task `.blend` scenes were generated on **Blender 4.5.10 LTS** (`environment/scene_manifest.json`), while the Harbor Docker images pin **Blender 4.5.18 LTS** (`environment/Dockerfile`).
- **100% procedural / CC0 1.0 blockout rig (`FPS_Rig`):** A **40-bone** first-person pistol rig (**38 deform rig bones** — `wpn_root`, `wpn_slide`, `wpn_mag` with `ChildOf_hand_ik_L`, `wpn_trigger`, `hand_ik.L/R`, auto-tracked `forearm.L/R`, and 30 constrained finger bones with `LOCAL LIMIT_ROTATION` limits — plus **2 static non-deform `elbow_anchor.L/R` tracking targets**).
- **Zero-Ref track:** `/workspace/reference/` is mounted empty. No reference animation is provided; agents must solve pose, contact, and timing from written specifications and their own visual self-previews (`render_preview.py`).
- **Three escalating pilot tasks:**
  1. `tier1_trigger_discipline` — **16 frames @ 30 FPS** (one-way transition from an unsafe relaxed pose into a safe two-handed grip with the index finger straight along the frame outside the trigger guard, trigger held at `0°`).
  2. `tier2_fire_and_recoil` — **24 frames @ 30 FPS** (cyclic shot: trigger pull ~18–26°, slide reciprocation 35–45 mm, recoil pitch +6° to +12°, clean return to idle).
  3. `tier3_empty_reload` — **60 frames @ 30 FPS** (cyclic empty reload: extract magazine ≥ 95 mm along the 16° magwell axis via `ChildOf_hand_ik_L`, reinsert, rack slide 35–45 mm at the rear serrations, clean return to idle).
- **Tamper-checked, exploit-hardened pre-filter & grader (commit `a20adb8`):** Runs before any grading and rejects tampered or trivial submissions immediately (`reward = 0.0`). `tests/prefilter.py` resets to `frame_start` before static checks and enforces SHA-256 hashes of vertex coordinates, skin weights, **and polygon connectivity (`polygons_sha256`)**; canonical **Frame 1 pose** matching; per-frame re-validation of `ARMATURE` modifiers, collection/object visibility, `Material Output -> Surface` Principled BSDF opacity, camera matrix/optics, constraints, and `use_limit_*` / `use_min/max_*` / `use_location/rotation_*` / `use_connect` / `bbone_segments` flags; static `elbow_anchor.L/R` anchors; locked-axis pose channels; a ban on drivers and non-pose F-curves (including Blender 4.5 layered actions and NLA tracks); shortest-arc quaternion motion angles; and minimum motion thresholds. In `tests/vlm_judge.py`, causal phase-order checks, signed `+recoil`, cross-tier immobility checks, canonical F1 position **and rotation** idle-return checks across all 38 deform bones, and a hard `mechanics == 0` cap guarantee that a degenerate 2° pinky-twitch no-op scores **`<= 1/10`** on every tier (mean `<= 0.10`).
- **Second red-team pass (`grader_revision = 3`):** The grader and pre-filter were attacked again with purpose-built `.blend` cheats, and every real hole became a rule plus a regression test:
  - **Pre-filter:** rejects F-curves hidden in NLA meta strips, switched-off rotation inheritance, legacy limit order, `REST` pose display, and NaN or far-away poses. A candidate file that crashes the verifier scores `0` instead of leaving the trial without a reward. Auto-run scripts are off.
  - **X-Ray:** measures penetration **depth** and the depth **between frames** (a hand can no longer tunnel through the gun in one step). Foreign meshes are hidden and view-layer overrides reset, so they cannot cover a red area.
  - **Grader (`contact_integrity` in every `task_rubric.json`):** a part counts as held only if the hand is within `12 mm` **and** moves with it; the firing hand must stay on the pistol; the support hand must follow the recoil; one-frame teleports, sideways magazine paths, a hand on the wrong side of the grip and a wrist twisted past `120°` lose points.
  - **False positives removed:** trigger over-travel after the shot and the spring-driven slide return are no longer flagged.
  - All six pilot scores are unchanged under revision 3.

---

## 2. Why Ungrounded VLM Judges Alone Are Unreliable in 3D

During Pilot v0.1 development, we evaluated live Vision-Language Model (VLM) judges on dual-camera X-Ray contact sheets (`cam_fps` + `cam_side`) from two distinct earlier Tier 1 runs. Forensic inspection of the saved verifier artifacts revealed two separate failure modes:

1. **`gpt-4o` (`10/10`) on `pilot_tier1_claude_sonnet46` (`claude-sonnet-4-6`):**
   - Evaluated *before* commit `b289329` added the `left_hand_to_grip_m` telemetry metric or reference guidance to the VLM prompt.
   - In that run, the left support hand actually moved **away** from `socket_grip` (`106.7 → 147.25 mm`), with `idle_return_max_pos_err_m = 0.0876 m` and `rot_err = 21.04°` (`artifacts/phase5_verify/judge_live_claude_tier1/`).
2. **`gemini-3.8-flash` (`10/10`) on `live_tier1_claude_sonnet55_gemini` (`claude-sonnet-5-5`):**
   - Evaluated the run whose left support hand stopped noticeably short of the grip: `hand_ik.L → socket_grip` ended at **`78.2 mm`** vs. the rig's seated two-handed reference of **`55.6 mm`** and maximum allowed threshold **`70.6 mm`** (`reference + 15.0 mm`).
   - Crucially, `gemini-3.8-flash` was invoked only as the **4th fallback** after HTTP `429/503` failures on `gemini-4-helium`, `gemini-helium`, and `gemini-4-hydrogen` — the declared default VLM (`gemini-4-helium`) never returned a verdict. Moreover, it ran against a pre-`765e418` prompt that lacked `support_grip_check` and the `55.6 mm` seated reference, asking only whether distance decreased (`106.7 → 78.2 mm`).

**Narrowed takeaway:** Purely 2D VLM judges without deterministic 3D references are vulnerable both to **missing spatial references / perspective ambiguity in the prompt** and to **silent API quota fallback chains, non-determinism, and checkpoint drift**. They are therefore unsuited to act as an ungrounded primary judge.

**Architectural decision:** The official benchmark verdict runs **100% offline** via the deterministic **`geometry-grader-v1`** (`tests/vlm_judge.py`, default mode):

- `network_mode = "no-network"`, **`$0/run`**, zero variance, versioned and locked (`judge_locked = true`).
- Scores 5 criteria × `0–2` points (**`0–10` total**, `reward = total / 10.0`) directly from per-frame BVH and kinematic `telemetry.json`: **Mechanics**, **Contacts & Anti-Telekinesis**, **BVH Collisions**, **Anatomy**, and **Readability** (plus Tier 1 `support_grip` verification against `tasks/tier1_trigger_discipline/tests/task_rubric.json`).
- The VLM judge remains strictly an **opt-in diagnostic layer** (`--vlm` / `VLM_ENABLED=1`, disabled by default, fallbacks off unless opted in). When enabled, **all 5 criteria** are deterministically capped by `_reconcile_live_evaluation` against `geometry-grader-v1`, flagged as *Provisional*, and never ranked on the leaderboard.

---

## 3. Collision Calibration — Exploratory In-Sample Calibration

Naive zero-tolerance BVH overlap penalties conflate two different phenomena:

1. **Intentional AAA micro-compression:** In professional first-person games, soft tissue (fingertip pads pressing against a trigger shoe or pistol grip) intentionally compresses by **1–3 mm**, and brief **1–2 frame** high-speed contacts during a snap or recoil cycle are masked by motion blur without breaking readability.
2. **AI spatial blindness:** Agents lacking true 3D spatial grounding routinely drive an entire palm, knuckles, or forearm straight through solid steel frames, magazines, and slides for dozens of frames.

To separate these in Pilot v0.1, `geometry-grader-v1` uses collision severity bands defined in every `task_rubric.json` (`collision_severity`), mirrored in `demo_viewer/data/report_config.json`, and guarded by `tests/test_judge_consistency.py`:

| Band | Condition | `Collisions` score | Cascading caps |
|---|---|---:|---|
| **Clean** | `0` colliding polygons across all frames | **2 / 2** | None |
| **Light graze** | `max_col_polys <= 30` **AND** depth `<= 10 mm` (regardless of duration) | **1 / 2** | None |
| **Significant clip** | `max_col_polys > 30` **OR** depth `> 10 mm`, also between frames (below severe thresholds) | **0 / 2** | Readability capped at `1` |
| **Severe penetration** | `max_col_polys >= 80` **OR** `> 30` polys on `> 30%` of evaluated frames **OR** depth `>= 20 mm` | **0 / 2** | `Contacts = 0`, `Readability = 0`, `Mechanics <= 1` |

The cascading cap on `Contacts` closes a loophole where a hand buried inside the weapon mesh reports `0 mm` distance to internal sockets and would otherwise pass naive contact checks.

**Exploratory calibration from Pilot v0.1 (in-sample):**

> **Note:** The `30` / `80` polygon thresholds were calibrated **in-sample** on the Pilot v0.1 runs (`claude-sonnet-5-5` T1/T2/T3: T1 `10 → 8`, T2 `8 → 9`, T3 `7 → 3`) and do **not** constitute independent out-of-sample validation. Because the procedural blockout pistol has only **`398` polygons total** (`mesh_wpn_trigger` = `26` polys, `mesh_wpn_mag` = `52`, `mesh_wpn_frame` = `116`, `mesh_wpn_slide` = `204`), raw polygon counts are mesh-density-dependent and will be replaced by mesh-invariant penetration depth / overlap volume in v1.0 (see Section 6).

- **Tier 2 (`tier2_fire_and_recoil`):** Both pilot runs peaked during the fingertip-trigger graze — **`20` max polys** (16/24 frames) for Claude Sonnet 5.5 and **`17` max polys** (14/24 frames) for Gemini 4 Neon (High). However, collisions were **not** limited to the trigger during the pull: telemetry also records minor `mesh_wpn_frame` grazing while `trig = 0.0°` (`2–5` polygons on the frame mesh, up to **`13` total colliding polygons** combining `mesh_wpn_frame + mesh_hand_R` on F02/F18/F19 for Sonnet 5.5 and F02/F17 for Gemini 4 Neon High). Both score **`Collisions = 1/2`** and **`9/10` overall**.
- **Tier 3 (`tier3_empty_reload`):** Both runs drove the left hand and forearm through solid weapon geometry across most of the reload — **`210` max polys** (56/60 frames; 54/60 > 30 polys) for Sonnet 5.5 and **`171` max polys** (48/60 frames; 40/60 > 30 polys) for Gemini 4 Neon (High). Both trigger `severe` caps and score **`1–3/10`**.

---

## 4. Exploratory Pilot v0.1 System Results (`N=1`)

> **Important framing:** The table below reports **exploratory single-trial (`N=1`) `(model + harness + reasoning effort)` system runs**, **not** a controlled apples-to-apples model ranking. The two agents used different scaffolds, step definitions, reasoning efforts, and compute budgets (`antigravity-cli-oauth` ran `5.1×` longer and consumed `9.9×` more input tokens / `7.1×` more output tokens; on Tier 3 alone, `9.4×` wall-clock and `37.4×` input tokens). Both agents ran on user OAuth subscriptions (`$0` API cost) inside allowlisted Docker containers; all **6 saved `.blend` artifacts** were uniformly re-evaluated offline by the exact same hardened `prefilter.py`, `xray_render.py`, and `geometry-grader-v1` (commit `a20adb8`).

| System (`model` + `harness` + `effort`) | Tier | Time (Harbor) | Steps | Tokens (in / out) | M | C | Col | A | R | **Total** | **Reward** | Key metrics |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Claude Sonnet 5.5** (`claude-code`, medium) | T1 · Discipline | 147.3 s | 14 turns | 312.6k / 6.0k | 1 | 1 | 2 | 2 | 2 | **8/10** | 0.800 | `LH→Grip 106.7 → 78.2 mm` (limit `70.6 mm`) · `0/16` col |
| **Claude Sonnet 5.5** (`claude-code`, medium) | T2 · Fire & Recoil | 102.2 s | 13 turns | 290.1k / 7.3k | 2 | 2 | 1 | 2 | 2 | **9/10** | 0.900 | `16/24` col (`20` poly, graze; frame hits at `trig=0°`) |
| **Claude Sonnet 5.5** (`claude-code`, medium) | T3 · Empty Reload | 118.3 s | 6 turns | 120.5k / 6.7k | 1 | 0 | 0 | 2 | 0 | **3/10** | 0.300 | `56/60` col (`210` poly, **severe**) · `0` wrist overbend |
| **Sonnet 5.5 Total / Mean** | **3/3 tiers** | **367.8 s** | **33 turns** | **723k / 19.9k** | — | — | — | — | — | **20/30** | **0.667** | `ret=(4.1 mm, 2.00°)` on T2; `0.0` on T3 |
| **Gemini 4 Neon (High)** (`antigravity-cli-oauth`, `-high`, `allowNonWorkspaceAccess=True`) | T1 · Discipline | 351.6 s | 25 steps | 1.34M / 32.4k | 2 | 2 | 2 | 2 | 2 | **10/10** | 1.000 | `LH→Grip 106.7 → 55.9 mm` (`0.3 mm` from ref `55.6 mm`) |
| **Gemini 4 Neon (High)** (`antigravity-cli-oauth`, `-high`, `allowNonWorkspaceAccess=True`) | T2 · Fire & Recoil | 427.1 s | 24 steps | 1.30M / 36.3k | 2 | 2 | 1 | 2 | 2 | **9/10** | 0.900 | `14/24` col (`17` poly, graze; frame hits at `trig=0°`) |
| **Gemini 4 Neon (High)** (`antigravity-cli-oauth`, `-high`, `allowNonWorkspaceAccess=True`) | T3 · Empty Reload | 1,106.8 s | 44 steps | 4.50M / 73.3k | 1 | 0 | 0 | 0 | 0 | **1/10** | 0.100 | `48/60` col (`171` poly, **severe**) · **`13` wrist overbend (peak `92.84°`)** |
| **Gemini 4 Neon (High) Total / Mean** | **3/3 tiers** | **1,885.5 s (`5.1×`)** | **93 steps** | **7.15M (`9.9×`) / 142.0k (`7.1×`)** | — | — | — | — | — | **20/30** | **0.667** | `ret=(0.0 mm, 0.00°)` on T2 & T3 |

- **API-equivalent cost (estimate, not billed):** Sonnet 5.5 ≈ `$0.17` / `$0.19` / `$0.14` (T1 / T2 / T3), `$0.50` in total, as recorded by the harness (`cost_usd`). Gemini 4 Neon ≈ `$0.99` / `$1.05` / `$2.35`, `$4.39` in total, computed from tokens at list prices (`$3` input, `$0.15` cached input, `$15` output per 1M, 22 Dec 2026). About 92-96 % of Gemini input and 86-94 % of Sonnet input was read from the prompt cache.
- **Task checksum note:** Prior to the commit `a20adb8` hardening, `task_checksum` differed between the Claude and Gemini executions on all three tiers (`75be2f68` vs `b42f4e52` on T1, `10294009` vs `d3ad32f6` on T2, `8fb34a8d` vs `7ed7f421` on T3). All 6 saved `.blend` outputs passed the hardened `prefilter.py` and were scored identically offline by `geometry-grader-v1`.
- **Excluded exploratory runs:** Two earlier single-tier jobs are omitted from the 3-tier table:
  - `pilot_tier1_claude_sonnet46` (`claude-sonnet-4-6`, `claude-code`, T1 only) — terminated with `AgentTimeoutError` at `605.5 s` before the Tier 1 agent timeout was raised to `900 s` and before `left_hand_to_grip_m` telemetry existed.
  - `smoke_tier1_gpt54mini` (`gpt-5.4-mini`, `terminus-2`, T1 only) — `75.4 s` infrastructure smoke test; rejected by `prefilter.py` (`reward = 0.0`).
- **Synthetic calibration fixtures (`grader_revision = 3`):** `valid_action` scores **`6/10`** under the T2 rubric and **`1/10`** under T3 (parts move without a hand; it scored `7/10` on both before revision 3), `collision_test` scores **`0/10`** (`severe` + `mechanics == 0`), and `nop_idle` is rejected by `prefilter.py` (**`0/10`**).

### 4.1 Repeated runs (`N=3`, 22-23 Dec 2026)

Claude Sonnet 5.5, Claude Sonnet 5.6 and Claude Opus 5.6, each 3 attempts on all 3 tasks (27 runs), Claude Code 2.1.356, `--effort high`, Harbor 0.30.0, 2 CPUs / 4 GB per trial, 3 trials at a time, unchanged v0.1 tasks.

| System | T1 | T2 | T3 | Mean | Mean time (3 tasks) | Mean tokens (in / out) | API cost |
|---|---|---|---|---:|---:|---:|---:|
| Claude Opus 5.6 | 10, 10, 10 | 9, 10, 10 | 0ᵗ, 0ᵗ, 9 | **7.6** | 1,903 s | 2.36M / 74.9k | ≈ $3.62 |
| Claude Sonnet 5.5 | 10, 10, 10 | 9, 9, 9 | 3, 3, 0ʳ | **7.0** | 651 s | 1.14M / 39.1k | ≈ $0.83 |
| Claude Sonnet 5.6 | 10, 10, 10 | 9, 9, 9 | 0ᵗ, 0ᵗ, 0ᵗ | **6.3** | 2,085 s | 2.14M / 64.6k | ≈ $1.48 |

ᵗ agent timeout (1,200 s) with nothing saved, ʳ rejected by the pre-filter (left-hand fingers opened on Frame 1).

- **What counts:** every attempt that ran to its own end or to the task timeout, in start order, without selection. Seven Opus trials that were cut off by the subscription's usage limit were discarded whatever their score and run again.
- **Effort correction:** the pilot Sonnet 5.5 runs used Claude Code's `medium` effort. Earlier versions of this document called it "standard".
- **Conflict of interest:** the matrix was launched and exported by Claude Opus 5.6 working in Claude Code, which is also one of the evaluated models. Scores come only from the offline grader, and every run can be replayed in the viewer.
- **Reading the result:** T1 and T2 no longer separate systems. T3 does, but it is dominated by the time limit, which the task text never states. `nproc` also reports 12 cores although the container may use 2.

---

## 5. Qualitative Observation (`N=1`) — Conservatism vs. Ambition

On Tier 3, both **`3/10`** (Claude Sonnet 5.5) and **`1/10`** (Gemini 4 Neon High) are unambiguous physical **Failures**, yet their symmetric mechanics highlight a design trade-off worth tracking in v1.0:

- **Claude Sonnet 5.5 (`3/10`, 6 turns / 118.3 s):** Extracted **`110.0 mm`** (`0.0 mm` off-axis), racked slide **`40.0 mm`**, held `ChildOf = 1.0` for **`28/60` frames**, and stayed within wrist limits (`Anatomy = 2/2`, `0` overbend frames), using an upright trajectory with **`56/60`** colliding frames (**`210` max polys**, `54/60 > 30`).
- **Gemini 4 Neon (High) (`1/10`, 44 planner steps / 1,106.8 s):** Extracted **`112.9 mm`** (`0.0 mm` off-axis), racked slide **`42.0 mm`**, held `ChildOf = 1.0` for **`22/60` frames**, and canted the weapon for an overhand rack with fewer colliding frames (**`48/60`**, **`171` max polys**, `40/60 > 30`). However, the overhand reach broke the left wrist angle across **`13` frames**, peaking at **`92.84°`** on F50 (`> 90°` on 11 of 13 overbent frames), dropping `Anatomy` to **`0/2`**.

This contrast is strictly a **qualitative observation from a single `N=1` pilot pair** (further confounded by `6 turns / 118.3 s` vs. `44 planner steps / 1,106.8 s`), **not** a general conclusion about either model family.

**Why we do NOT add "ambition / effort bonuses" to `geometry-grader-v1`:** Any heuristic reward for weapon rotation, arc length, or dramatic pose change inside the deterministic grader invites trivial reward hacking (waving the weapon around for bonus points while remaining physically broken).

**Gymnastics-style two-axis evaluation (planned for v1.0):**

1. **Axis 1 — Physical Execution (`geometry-grader-v1`, automated & offline):** A **tamper-checked and exploit-hardened** floor (hardened in commit `a20adb8` with canonical F1 checks, polygon topology hashing, causal phase ordering, anti-telekinesis slide-rack fix, and a `mechanics == 0` no-op cap) enforcing mechanics, valid contact, BVH collisions, and joint anatomy.
2. **Axis 2 — Difficulty & *Gun Feel* (Blind Human A/B Arena, planned for v1.0):** Once candidate animations clear the physical floor, blind side-by-side human evaluation inside an interactive shooting range naturally penalizes robotic minimalism and rewards believable weight, snappy timing, and tactical choreography.

---

## 6. Limitations & Path to v1.0

Pilot v0.1 is a small research preview with explicit limitations that must be resolved before making leaderboard-grade or statistical claims:

1. **Public-only 3-task pilot (contamination risk):** All 3 tasks, rubrics, and `.blend` scenes are public in-repo. There is no private held-out evaluation split yet.
2. **Few rollouts (`N=1` to `3`) & unequal harnesses/compute:** Three attempts show the spread but are too few for confidence intervals or `pass@k`. Pilot runs paired different harnesses (`claude-code` vs. `antigravity-cli-oauth`), reasoning efforts (medium vs. `-high`), and compute budgets (`5.1×` time, `9.9×` input tokens).
3. **No human-alignment study yet:** `geometry-grader-v1` has not yet been correlated against blinded professional 3D animator ratings of FPS quality / *gun feel*.
4. **Limited external reproducibility of the local `agy` OAuth runner:** `agents/agy_oauth.py` relies on a local `agy` binary and Google AI Pro OAuth credentials (`~/.fps_bench/agy-home`) rather than a standard pinned API runner.
5. **Mesh-density-dependent collision counts & deferred rig fixes:** Raw polygon thresholds (`30` / `80` polys) depend on the `398`-poly blockout pistol (`mesh_wpn_trigger` = `26` polys) and will not transfer unchanged to 10k+ poly production meshes. Hand self-overlap (`i == j`) is also skipped in `xray_render.py`. Three rig-level fixes were intentionally deferred from v0.1 so the 6 pilot `.blend` files remain offline-regradable: (a) curling Tier 1 Frame 1 `index.R` inside `< 30 mm` of the trigger, (b) parenting `socket_trigger` to `wpn_trigger` instead of `wpn_root`, and (c) decoupling `wpn_mag` from `wpn_root` to eliminate the `ChildOf_hand_ik_L` double-transform when `wpn_root` moves during reload.

### Full Release v1.0 Roadmap

- **50–80 tasks with public/private split:** Expand into a public dev-set and a hidden private test-set spanning **AR/AK rifles, pump-action shotguns, revolvers, and SMGs**, plus **tactical reloads, malfunction clearing / jams, ADS transitions, and press checks**.
- **Mesh-invariant collision & self-BVH grading:** Replace raw polygon counts with penetration depth (mm) / overlap volume ratios, add a scoped `<= 2 mm` fingertip micro-compression zone, and enable non-adjacent hand self-BVH collision checks.
- **Unified API runner & `N >= 5` evaluation:** Benchmark all models through a single reproducible scaffold with matched budgets, frozen task checksums, `pass@k`, and confidence intervals.
- **Tier 4 — Asset-to-Engine:** Agents receive a raw, unrigged static CC0 weapon mesh and must rig it themselves (`bone_slide`, `bone_mag`, `bone_trigger`) before animating it; the verifier articulates each bone across its declared range to catch mesh tearing, bad skin weights, and internal clipping.
- **Playable WebGL FPS Shooting Range & Blind A/B Arena:** Build on `demo_viewer/inspector.html?mode=compare` with interactive targets, ammo counter, mouselook, sight alignment, and procedural audio, collecting blind *Model A vs. Model B* votes to publish a **gun-feel Elo leaderboard** and validate correlation with `geometry-grader-v1`.
- **Production 100% CC0 1.0 rigs:** Upgrade the procedural blockout pistol and hands to production-quality CC0 1.0 assets with the deferred rig fixes applied.
