# Empty Reload

You are animating first-person pistol handling for a game. Open `/workspace/scene.blend` in headless Blender 4.5 LTS, animate it, and save the result to the same file.

## What to animate

**100 frames, 1 to 100, at 30 FPS.**

The pistol is empty and its slide is locked back 38 mm. Reload it:

1. Take the left hand off the grip, bring it under the pistol and take the magazine: its base in the **palm**, fingers wrapped around it.
2. Pull the magazine straight out along the grip and carry it at least 180 mm away. The same magazine model then comes back as the fresh one.
3. Push it straight in until it is fully seated.
4. Bring the left hand over the top of the slide, wrap the whole hand around its rear part, pull it back past the lock to at least 43 mm, and let go. The slide snaps shut. It stays locked back until then.
5. Return the left hand to the two-handed idle grip by frame 100.

The right index finger stays straight along the frame the whole time.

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
python3 /workspace/render_preview.py --blend /workspace/scene.blend --start 1 --end 100 --step 6 --out-dir /workspace/preview
```
