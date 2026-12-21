# Tier 2: Fire, Slide Reciprocation & Recoil Recovery

Edit `/workspace/scene.blend` in headless Blender 4.5 LTS and save your animated result back to **`/workspace/scene.blend`** (overwrite in place).

## Objective (1–24 @ 30 FPS)
Animate a crisp **24-frame @ 30 FPS** firing cycle starting and ending at the neutral idle pose:
1. Move/curl the right index finger (`index_01..03.R`) onto the red trigger (`socket_trigger`) and physically pull `wpn_trigger` (positive local X, ~18°–26°). **Do NOT pull the trigger telekinetically while `index_03.R` stays parked outside the guard!**
2. Cycle the orange slide (`wpn_slide`) cleanly rearward (`-0.035` to `-0.045 m` along local Y) as the shot breaks.
3. Drive realistic upward recoil pitch (`wpn_root` + BOTH `hand_ik.R` and `hand_ik.L` moving together around the wrist so hands don't clip through the grip, ~+6° to +12° pitch).
4. Release `wpn_trigger`, return `wpn_slide` forward to battery, straighten `index.R` back to safe position, and settle smoothly back to the Frame 1 idle pose on Frame 24.

## Reference Track (Optional Video-Ref Hook)
This is a **Zero-Ref** pilot task: `/workspace/reference/` is intentionally empty (no reference video supplied). If a future benchmark run mounts reference frames or videos into `/workspace/reference/`, consult them for timing and posing.

## Rig & Scene Contract (Enforced by Anti-Cheat Verifier)
- **Armature:** `FPS_Rig` (scale `(1, 1, 1)`, locked; 38 deform bones + 2 non-deform `elbow_anchor.L/R` tracking targets = 40 bones total).
  - Weapon bones: `wpn_root` → `wpn_slide` (local Y `[-0.045, 0.0]`), `wpn_mag` (has pre-rigged `ChildOf_hand_ik_L` targeting `hand_ik.L` in `POSE/POSE` space), `wpn_trigger` (local X `[0°, 28°]`).
  - Hand control bones: `hand_ik.R`, `hand_ik.L` (plus auto-tracked `forearm.R/L` targeting static `elbow_anchor.L/R`).
  - Finger bones (30 total): `thumb/index/middle/ring/pinky_01..03.L/R`. All bend **inward toward the palm with positive local `+X` rotation** within their `LOCAL LIMIT_ROTATION` constraints (`*_02`/`*_03` lock Y and Z; `*_01` allows small realistic Z splay).
  - **Wrist anatomy limit:** Resting neutral idle wrist bend is ~`50–51°`; keep wrist bend **`<= 85°`** across all frames (`~34°` headroom before the anatomy check penalizes overbending).
- **Hidden Reference Sockets** (bone-parented Empties): `socket_trigger`, `socket_grip`, `socket_mag_well`, `socket_slide_grab`.
- **DO NOT** alter the canonical Frame 1 starting pose (cyclic tiers must return to canonical Frame 1 in both position `<= 5 mm` and rotation `<= 3°`), modify mesh geometry/polygon connectivity/vertex groups, change any bone's `rotation_mode` (must remain `"XYZ"`), animate `elbow_anchor.L/R`, remove/mute/alter constraints or limit flags, add modifiers/shape keys/drivers/non-pose F-curves, scale bones or objects, hide meshes/materials/collections, move `cam_fps`/`cam_side`, or change `frame_start`/`frame_end`/`fps`, `resolution_x`/`resolution_y`, or `pixel_aspect_x`/`pixel_aspect_y`.

## Self-Preview Command
Before finishing, inspect your animation with dual-camera (`cam_fps` + `cam_side`) CPU renders:
```bash
python3 /workspace/render_preview.py --blend /workspace/scene.blend --start 1 --end 24 --step 2 --out-dir /workspace/preview
```
