# Hands

| File | What it is | How to change it |
|---|---|---|
| `hand.blend` | Bare right hand with forearm: `hand_mesh` (4,200 triangles) and `hand_rig` (17 bones) | Open in Blender, sculpt or reweight, save |
| `grip.json` | The two-handed idle grip: wrist position in mm, angles in degrees | Edit the numbers |

Then run `uv run python scripts/build_base_scene.py`. It mirrors the hand for the left side, puts both hands on the
pistol and presses the skin flat where it touches. The build stops if anything still clips.
