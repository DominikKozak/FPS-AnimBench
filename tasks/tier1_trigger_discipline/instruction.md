# Tier 1: Trigger Discipline & Safe Two-Handed Grip

Edit `/workspace/scene.blend` in headless Blender 4.5 LTS and save your animated result back to **`/workspace/scene.blend`** (overwrite in place).

## Objective (1–16 @ 30 FPS)
Animate a clean **16-frame @ 30 FPS** transition from the unsafe/relaxed starting pose on Frame 1:
1. Bring the left support hand (`hand_ik.L`) smoothly into a firm thumbs-forward support grip around the pistol grip/right knuckles.
2. Straighten the right index finger (`index_01.R` -> `index_03.R`) cleanly along the right side of the dark frame, **completely outside the trigger guard** (`wpn_trigger` must NOT move: `trigger_pull_deg == 0`).
3. Hold the safe, steady two-handed grip through Frame 16 with **0 BVH mesh collisions**.
4. Keep all finger curls strictly around local `+X` within the existing `LIMIT_ROTATION` constraints.

## Reference Track (Optional Video-Ref Hook)
This is a **Zero-Ref** pilot task: `/workspace/reference/` is intentionally empty (no reference video supplied). If a future benchmark run mounts reference frames or videos into `/workspace/reference/`, consult them for timing and posing.

## Rig & Scene Contract (Enforced by Anti-Cheat Verifier)
- **Armature:** `FPS_Rig` (scale `(1, 1, 1)`, locked).
  - Weapon bones: `wpn_root` → `wpn_slide` (local Y `[-0.045, 0.0]`), `wpn_mag` (has pre-rigged `ChildOf_hand_ik_L` targeting `hand_ik.L` in `POSE/POSE` space), `wpn_trigger` (local X `[0°, 28°]`).
  - Hand control bones: `hand_ik.R`, `hand_ik.L` (plus auto-tracked `forearm.R/L`).
  - Finger bones (30 total): `thumb/index/middle/ring/pinky_01..03.L/R`. All bend **inward toward the palm with positive local `+X` rotation** within their `LOCAL LIMIT_ROTATION` constraints (`*_02`/`*_03` lock Y and Z; `*_01` allows small realistic Z splay).
- **Hidden Reference Sockets** (bone-parented Empties): `socket_trigger`, `socket_grip`, `socket_mag_well`, `socket_slide_grab`.
- **DO NOT** modify mesh geometry/vertex groups, remove/mute/alter constraints or locks, add modifiers or shape keys, scale bones or objects, hide meshes/materials, move `cam_fps`/`cam_side`, or change `frame_start`/`frame_end`/`fps`.

## Self-Preview Command
Before finishing, inspect your animation with dual-camera (`cam_fps` + `cam_side`) CPU renders:
```bash
python3 /workspace/render_preview.py --blend /workspace/scene.blend --start 1 --end 16 --step 2 --out-dir /workspace/preview
```
