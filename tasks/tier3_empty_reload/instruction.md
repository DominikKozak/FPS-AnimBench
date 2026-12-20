# Tier 3: Empty Magazine Reload & Slide Rack

Edit `/workspace/scene.blend` in headless Blender 4.5 LTS and save your animated result back to **`/workspace/scene.blend`** (overwrite in place).

## Objective (1–60 @ 30 FPS)
Animate a complete **60-frame @ 30 FPS** empty pistol reload starting and ending at the neutral idle pose:
1. Detach `hand_ik.L` and move it down to firmly grasp the blue magazine baseplate (`wpn_mag`).
2. Enable `ChildOf_hand_ik_L` on `wpn_mag` (use `CONSTANT` interpolation on `influence`, snap `inverse_matrix = hand_ik.L.matrix.inverted()` with zero jump) and pull the magazine cleanly **straight down along the 16° magwell axis** (`>= 0.095 m`, minimal off-axis drift).
3. Pause briefly with the magazine clear below the grip (fully visible in `cam_side`), then re-insert the magazine cleanly straight up back into the magwell and switch `ChildOf_hand_ik_L.influence` back to `0.0` (`CONSTANT`).
4. Move `hand_ik.L` up to the rear slide serrations (`socket_slide_grab`), grip and rack `wpn_slide` rearward (`-0.035` to `-0.045 m`), then release so `wpn_slide` snaps forward to battery.
5. Return `hand_ik.L` smoothly back to the Frame 1 two-handed idle grip by Frame 60.

`cam_fps` frames the idle pistol as a hip-fire viewmodel (slightly right of centre, lower half of the frame), so during the reload it is natural to raise and tilt the weapon slightly toward the centre of the shot (`wpn_root` together with both `hand_ik.R`/`hand_ik.L`) to keep the magwell and magazine readable, then settle back to idle.

## Reference Track (Optional Video-Ref Hook)
This is a **Zero-Ref** pilot task: `/workspace/reference/` is intentionally empty (no reference video supplied). If a future benchmark run mounts reference frames or videos into `/workspace/reference/`, consult them for timing and posing.

## Rig & Scene Contract (Enforced by Anti-Cheat Verifier)
- **Armature:** `FPS_Rig` (scale `(1, 1, 1)`, locked).
  - Weapon bones: `wpn_root` → `wpn_slide` (local Y `[-0.045, 0.0]`), `wpn_mag` (has pre-rigged `ChildOf_hand_ik_L` targeting `hand_ik.L` in `POSE/POSE` space), `wpn_trigger` (local X `[0°, 28°]`).
  - Hand control bones: `hand_ik.R`, `hand_ik.L` (plus auto-tracked `forearm.R/L`).
  - Finger bones (30 total): `thumb/index/middle/ring/pinky_01..03.L/R`. All bend **inward toward the palm with positive local `+X` rotation** within their `LOCAL LIMIT_ROTATION` constraints (`*_02`/`*_03` lock Y and Z; `*_01` allows small realistic Z splay).
- **Hidden Reference Sockets** (bone-parented Empties): `socket_trigger`, `socket_grip`, `socket_mag_well`, `socket_slide_grab`.
- **DO NOT** modify mesh geometry/vertex groups, remove/mute/alter constraints or locks, add modifiers or shape keys, scale bones or objects, hide meshes/materials, move `cam_fps`/`cam_side`, or change `frame_start`/`frame_end`/`fps`.
- **ChildOf tip:** `ChildOf_hand_ik_L.inverse_matrix` is not keyframeable. For single-grab reloads, snap `hand_ik.L` to the mag baseplate, set `inverse_matrix = hand_ik.L.matrix.inverted()`, and use **`CONSTANT` interpolation** on `influence`.

## Self-Preview Command
Before finishing, inspect your animation with dual-camera (`cam_fps` + `cam_side`) CPU renders:
```bash
python3 /workspace/render_preview.py --blend /workspace/scene.blend --start 1 --end 60 --step 2 --out-dir /workspace/preview
```
