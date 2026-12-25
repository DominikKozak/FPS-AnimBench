# Aimed Shot

You are animating first-person pistol handling for a game. Open `/workspace/scene.blend` in headless Blender 4.5 LTS, animate it, and save the result to the same file.

## What to animate

**60 frames, 1 to 60, at 30 FPS.**

Aim down the sights and fire **one shot**:

1. Raise the pistol with both hands until the rear and the front sight are both in the exact centre of `cam_fps`, within 0.6 degrees, without tilting the pistol sideways. The rear sight should be 0.20 to 0.45 m from the camera. Use `socket_sight_rear` and `socket_sight_front`.
2. Move the index finger onto the trigger and hold the sights on target for at least 6 frames.
3. Press the trigger past 15 degrees. Within 2 frames the slide flies back at least 38 mm, then closes, and the muzzle kicks up 2 to 12 degrees.
4. Both hands stay on the pistol all the time.
5. Bring the sights back to the centre within 12 frames and keep them there until frame 60. The clip ends aiming, not in the idle pose.

## What good looks like

Your animation is measured in 3D on every frame and judged by people who see it next to other animations.

- **Finish the task.** Quality only counts for the part of the task that really happens.
- **Whole hands, not fingertips.** A held part lies in the palm with the fingers wrapped around it. Pinching it with fingertips scores low even when nothing clips.
- **No part moves by itself.** A hand that moves a part touches it and moves with it.
- **Nothing clips.** Fingers go around parts, not through them. Contact is fine; up to 3 mm of overlap is ignored. Fast moves are also checked between frames.
- **Human wrists.** Keep the wrist bend at or below 75 degrees (it is 38 on the right and 46 on the left in the idle grip).
- **Weight and timing.** Ease in and out, let the pistol react, settle at the end. No pops, no constant-speed slides.

## Time

- You have **60 minutes** in total, then the file is taken as it is. **Save a complete rough version early**, then improve it.
- The machine has 2 CPU cores and no internet. A preview frame takes a few seconds, so check single frames before long ranges.

## The rig

Armature `FPS_Rig`. World units are metres; the pistol points along +Y, +Z is up, +X is the shooter's right.

| Bone | What it does |
|---|---|
| `wpn_root` | The whole pistol |
| `wpn_slide` | Slide; local Y from 0 (closed) to -0.045 (fully back) |
| `wpn_trigger` | Trigger; local X rotation from 0 to 28 degrees |
| `wpn_mag` | Magazine; no parent, see below |
| `hand_ik.R`, `hand_ik.L` | Hands: free position and rotation. Local +Y points from the wrist to the fingers, local +Z out of the palm |
| `thumb/index/middle/ring/pinky_01..03.R/L` | Fingers: +X rotation curls, `_01` also spreads on Z. Limits are built in |
| `forearm.R/L` | Follow by themselves, do not animate |

- The hands are **not** children of the pistol. When the pistol moves, move the hands with it.
- **Magazine:** `wpn_mag` has two Child Of constraints, `ChildOf_wpn_root` (influence 1 at the start) and `ChildOf_hand_ik_L` (influence 0). To hand it over, key both influences with `CONSTANT` interpolation and set `inverse_matrix` of the hand constraint so that nothing jumps. With zero local pose on `wpn_mag`, that is `hand.matrix.inverted() @ mag.matrix @ mag.bone.matrix_local.inverted()`, read on the frame of the grab. `inverse_matrix` cannot be keyed. You may also set both influences to 0 and key `wpn_mag` directly in armature space.
- Hidden empties mark useful places: `socket_trigger`, `socket_grip`, `socket_mag_well`, `socket_mag_base`, `socket_slide_grab`, `socket_sight_rear`, `socket_sight_front`.
- Cameras: `cam_fps` is what the player sees, `cam_side` is a side view.
- Frame 1 is already posed. It is the two-handed idle grip.

## Do not change

Frame 1, the frame range, FPS and resolution; meshes, weights, materials and visibility; cameras; constraints other than the two magazine influences and their `inverse_matrix`; rotation modes (`XYZ`), locks and scales; the `elbow_anchor` bones. No drivers, shape keys or new modifiers. Animate pose bones only. A file that breaks these rules scores 0.

## Preview

```bash
python3 /workspace/render_preview.py --blend /workspace/scene.blend --start 1 --end 60 --step 6 --out-dir /workspace/preview
```
