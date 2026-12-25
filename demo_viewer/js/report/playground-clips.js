// Turns the exported animations of one AI into something playable: every frame is baked into poses,
// and the moments a game needs (shots, magazine in and out, slide home) are read from the motion itself.
// The same rules apply to every AI, so any difference you feel comes from its animation.

import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const loader = new GLTFLoader();
const STRIDE = 7; // position xyz + rotation xyzw per bone

const SLIDE_MOVED = 0.003; // metres the slide moves back when a shot breaks
const SLIDE_HOME = 0.001;
const MAG_OUT = 0.015;
const MAG_SEATED = 0.003;

// -> { names, count, poses: Float32Array[], slide: [], mag: [Vector3] } with one entry per frame
export async function bakeClip(url, fps) {
  const gltf = await loader.loadAsync(url);
  const clip = gltf.animations[0];
  if (!clip) return null;
  const nodes = [];
  gltf.scene.traverse((o) => o.isBone && nodes.push(o));
  const byName = new Map(nodes.map((n) => [n.name, n]));
  const [root, mag, slide] = ["wpn_root", "wpn_mag", "wpn_slide"].map((n) => byName.get(n));
  const mixer = new THREE.AnimationMixer(gltf.scene);
  mixer.clipAction(clip).setLoop(THREE.LoopOnce).play().clampWhenFinished = true;

  const baked = { names: nodes.map((n) => n.name), count: Math.round(clip.duration * fps) + 1, poses: [], slide: [], mag: [] };
  const inverse = new THREE.Matrix4();
  for (let f = 0; f < baked.count; f += 1) {
    mixer.clipAction(clip).paused = false;
    mixer.setTime(Math.min(clip.duration, f / fps));
    gltf.scene.updateMatrixWorld(true);
    const pose = new Float32Array(nodes.length * STRIDE);
    nodes.forEach((n, i) => {
      n.position.toArray(pose, i * STRIDE);
      n.quaternion.toArray(pose, i * STRIDE + 3);
    });
    baked.poses.push(pose);
    baked.slide.push(slide.position.y);
    inverse.copy(root.matrixWorld).invert();
    baked.mag.push(new THREE.Vector3().setFromMatrixPosition(mag.matrixWorld).applyMatrix4(inverse));
  }
  gltf.scene.traverse((o) => {
    o.geometry?.dispose();
    o.material?.dispose?.();
  });
  return baked;
}

// Where the slide and the magazine sit in a closed, loaded pistol: the first frame of the shooting task.
export function restOf(shooting) {
  return { slide: shooting.slide[0], mag: shooting.mag[0] };
}

// [{ fire, ready }]: the frame a shot breaks, and the frame the slide is home and the next can follow.
export function findShots(clip, rest) {
  const back = clip.slide.map((y) => rest.slide - y);
  const shots = [];
  for (let f = 1; f < clip.count; f += 1) {
    if (back[f] <= SLIDE_MOVED || back[f - 1] > SLIDE_MOVED) continue;
    let ready = f;
    while (ready < clip.count - 1 && back[ready] > SLIDE_HOME) ready += 1;
    shots.push({ fire: f, ready });
    f = ready;
  }
  return shots;
}

// [{ frame, sound }] for a reload.
export function findReloadSounds(clip, rest) {
  const events = [];
  const away = clip.mag.map((p) => p.distanceTo(rest.mag));
  const out = away.findIndex((d) => d > MAG_OUT);
  if (out >= 0) events.push({ frame: out, sound: "magOut" });
  const seated = lastCrossing(away, MAG_SEATED);
  if (seated > out) events.push({ frame: seated, sound: "magIn" });
  const home = lastCrossing(clip.slide.map((y) => rest.slide - y), SLIDE_MOVED);
  if (home > 0) events.push({ frame: home, sound: "slide" });
  return events;
}

// The last frame at which the value drops below the limit, or -1.
function lastCrossing(values, limit) {
  for (let f = values.length - 1; f > 0; f -= 1) if (values[f] <= limit && values[f - 1] > limit) return f;
  return -1;
}

const qa = new THREE.Quaternion();
const qb = new THREE.Quaternion();

// out = mix of two poses
export function mixPoses(a, b, t, out) {
  for (let i = 0; i < a.length; i += STRIDE) {
    for (let k = 0; k < 3; k += 1) out[i + k] = a[i + k] + (b[i + k] - a[i + k]) * t;
    qa.fromArray(a, i + 3).slerp(qb.fromArray(b, i + 3), t).toArray(out, i + 3);
  }
  return out;
}

export function samplePose(clip, frame, out) {
  const f = Math.max(0, Math.min(clip.count - 1, frame));
  const low = Math.floor(f);
  return mixPoses(clip.poses[low], clip.poses[Math.min(clip.count - 1, low + 1)], f - low, out);
}

export function applyPose(names, pose, bones) {
  names.forEach((name, i) => {
    const bone = bones.get(name);
    if (!bone) return;
    bone.position.fromArray(pose, i * STRIDE);
    bone.quaternion.fromArray(pose, i * STRIDE + 3);
  });
}
