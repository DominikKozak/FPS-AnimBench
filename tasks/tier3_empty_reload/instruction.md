# Tier 3: Empty Magazine Reload & Slide Rack

Edit `/workspace/scene.blend` in headless Blender 4.5 LTS and save your animated result back to **`/workspace/scene.blend`** (overwrite in place).

## Objective (1–60 @ 30 FPS)
Animate a complete **60-frame @ 30 FPS** empty pistol reload starting and ending at the neutral idle pose:
1. Detach `hand_ik.L` and move it down to firmly grasp the blue magazine baseplate (`wpn_mag`).
2. Enable `ChildOf_hand_ik_L` on `wpn_mag` (use `CONSTANT` interpolation on `influence`, snap `inverse_matrix = hand_ik.L.matrix.inverted()` with zero jump) and pull the magazine cleanly **straight down along the 16° magwell axis** (`>= 0.095 m`, minimal off-axis drift).
3. Pause briefly with the magazine clear below the grip (fully visible in `cam_side`), then re-insert the magazine cleanly straight up back into the magwell and switch `ChildOf_hand_ik_L.influence` back to `0.0` (`CONSTANT`).
4. Move `hand_ik.L` up to the rear slide serrations (`socket_slide_grab`), grip and rack `wpn_slide` rearward (`-0.035` to `-0.045 m`), then release so `wpn_slide` snaps forward to battery.
5. Return `hand_ik.L` smoothly back to the Frame 1 two-handed idle grip by Frame 60.

`cam_fps` frames the idle pistol as a hip-fire viewmodel (slightly right of centre, lower half of the frame). During the reload you may raise or tilt the weapon slightly when `ChildOf_hand_ik_L.influence == 0.0`, **but keep `wpn_root` stationary whenever `ChildOf_hand_ik_L.influence == 1.0`** — because `wpn_mag` is bone-parented to `wpn_root` while carrying a `POSE/POSE` `ChildOf` constraint targeting `hand_ik.L`, moving `wpn_root` and `hand_ik.L` together applies a **2× double transform** to `wpn_mag`.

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
- **ChildOf tip:** `ChildOf_hand_ik_L.inverse_matrix` is not keyframeable. For single-grab reloads, snap `hand_ik.L` to the mag baseplate, set `inverse_matrix = hand_ik.L.matrix.inverted()`, and use **`CONSTANT` interpolation** on `influence`. **Keep `wpn_root` stationary while `ChildOf_hand_ik_L.influence == 1.0`** (moving `wpn_root` and `hand_ik.L` simultaneously double-transforms `wpn_mag`).

## Self-Preview Command
Before finishing, inspect your animation with dual-camera (`cam_fps` + `cam_side`) CPU renders:
```bash
python3 /workspace/render_preview.py --blend /workspace/scene.blend --start 1 --end 60 --step 2 --out-dir /workspace/preview
```
