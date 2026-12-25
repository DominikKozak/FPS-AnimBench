// Shared by all clip styles: loads the runs and returns one picture of a run at any frame, from any camera.
import * as THREE from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

export const clamp = (t) => Math.min(1, Math.max(0, t));
export const ease = (t) => { const x = clamp(t); return x * x * x * (x * (6 * x - 15) + 10); };
export const mix = (a, b, k) => a + (b - a) * k;

export async function loadData(cfg) {
  const manifest = await fetch(`${cfg.data}data/runs_manifest.json`).then((r) => r.json());
  return { manifest, tiers: manifest.tiers.map((t) => t.id), models: cfg.models.map((id) => modelOf(manifest, cfg, id)) };
}

const mean = (list) => list.reduce((a, b) => a + b, 0) / list.length;

// One model with the average of its attempts, per task and overall.
function modelOf(manifest, cfg, id) {
  const attempts = manifest.models.filter((m) => (m.repeat_of || m.id) === id);
  const tasks = manifest.tiers.map((t) => attempts.map((m) => m.runs[t.id]).filter(Boolean).map((r) => r.summary_cache.total_score));
  const scores = tasks.map((list) => (list.length ? mean(list) : null));
  const run = attempts[0].runs[cfg.task];
  return { id, name: cfg.names[id] || attempts[0].name, attempts: tasks, icon: `../../demo_viewer/icons/${attempts[0].family.toLowerCase()}.svg`, scores, score: scores.includes(null) ? null : mean(scores), glb: run ? cfg.data + run.paths.glb : null, frames: run?.summary_cache.frame_count };
}

export class Studio {
  constructor({ width, height, look, scale = 1.5 }) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(scale);
    this.renderer.setClearColor(0, 0);
    this.renderer.toneMapping = THREE.NeutralToneMapping;
    this.renderer.toneMappingExposure = look.exposure ?? 1;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.environment = new THREE.PMREMGenerator(this.renderer).fromScene(new RoomEnvironment(), 0.04).texture;
    this.look = look;
    this.setSize(width, height);
  }

  setSize(width, height) {
    if (this.width === width && this.height === height) return;
    Object.assign(this, { width, height });
    this.renderer.setSize(width, height, false);
  }

  async load(model) {
    const { look } = this;
    const gltf = await new GLTFLoader().loadAsync(model.glb);
    const scene = new THREE.Scene();
    scene.environment = this.environment;
    scene.environmentIntensity = look.ambient ?? 0.6;
    const key = new THREE.DirectionalLight(look.key ?? "#ffffff", look.keyStrength ?? 2.4);
    key.position.set(...(look.keyFrom ?? [0.5, 1.2, 0.6]));
    key.castShadow = true;
    key.shadow.mapSize.set(2048, 2048);
    Object.assign(key.shadow.camera, { left: -0.5, right: 0.5, top: 0.5, bottom: -0.5, near: 0.1, far: 3 });
    key.shadow.radius = 5;
    key.shadow.normalBias = 0.002;
    scene.add(key);
    let rim = null;
    if (look.rim) {
      rim = new THREE.DirectionalLight(look.rim, look.rimStrength ?? 2);
      rim.position.set(...(look.rimFrom ?? [-0.8, 0.5, -1]));
      scene.add(rim);
    }
    const bones = {}, meshes = {};
    gltf.scene.traverse((o) => {
      if (o.isBone) bones[o.name] = o;
      if (!o.isMesh) return;
      o.frustumCulled = false;
      o.castShadow = o.receiveShadow = true;
      (meshes[o.material.name] ||= []).push(o);
      const color = look.materials?.[o.material.name];
      if (color) o.material.color.set(color);
    });
    scene.add(gltf.scene);
    scene.updateMatrixWorld(true);
    const mixer = new THREE.AnimationMixer(gltf.scene);
    const action = mixer.clipAction(gltf.animations[0]);
    action.loop = THREE.LoopOnce;
    action.clampWhenFinished = true;
    action.play();
    const eye = gltf.cameras[0];
    return { model, scene, key, rim, root: gltf.scene, bones, meshes, mixer, action, clip: gltf.animations[0], eye, frames: model.frames };
  }

  pose(actor, frame) {
    actor.action.enabled = true;
    actor.action.paused = false;
    actor.mixer.setTime(Math.min(actor.clip.duration, Math.max(0, (frame - 1) / 30)));
    actor.root.updateMatrixWorld(true);
  }

  // view: "eye" (the player's camera) or { from: [right, up, back], at: [x, y, z], fov }; zoom and shift move the picture.
  camera(actor, view) {
    const cam = new THREE.PerspectiveCamera(view.fov ?? 46, this.width / this.height, 0.01, 20);
    if (view.eye) {
      actor.eye.getWorldPosition(cam.position);
      actor.eye.getWorldQuaternion(cam.quaternion);
      cam.fov = actor.eye.fov;
    } else {
      cam.position.set(...view.from);
      cam.lookAt(...view.at);
    }
    cam.zoom = view.zoom ?? 1;
    if (view.shift) cam.setViewOffset(this.width, this.height, -view.shift[0] * this.width, -view.shift[1] * this.height, this.width, this.height);
    cam.updateProjectionMatrix();
    cam.updateMatrixWorld(true);
    return cam;
  }

  // Draws and returns the canvas; copy it (drawImage) before the next call.
  shoot(actor, frame, view) {
    this.pose(actor, frame);
    // three.js skips the upload of changed vertex data for a mesh that cast a shadow in the picture before; a new frame number prevents that.
    this.renderer.info.render.frame += 1;
    this.renderer.render(actor.scene, this.camera(actor, view));
    return this.renderer.domElement;
  }
}
