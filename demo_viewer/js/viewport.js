import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const gltfLoader = new GLTFLoader();

function degToRad(deg) {
  return (deg * Math.PI) / 180;
}

function radToDeg(rad) {
  return (rad * 180) / Math.PI;
}

function hFovToVFov(hFovDeg, aspect) {
  const halfTan = Math.tan(degToRad(hFovDeg) * 0.5) / Math.max(aspect, 0.1);
  return radToDeg(2 * Math.atan(halfTan));
}

function vFovToHFov(vFovDeg, aspect) {
  const halfTan = Math.tan(degToRad(vFovDeg) * 0.5) * Math.max(aspect, 0.1);
  return radToDeg(2 * Math.atan(halfTan));
}

function disposeObjectTree(root) {
  if (!root) return;
  const geometries = new Set();
  const materials = new Set();
  const textures = new Set();
  const skeletons = new Set();

  root.traverse((obj) => {
    if (obj.geometry) {
      geometries.add(obj.geometry);
    }
    if (obj.skeleton && typeof obj.skeleton.dispose === "function") {
      skeletons.add(obj.skeleton);
    }
    if (obj.material) {
      const matList = Array.isArray(obj.material) ? obj.material : [obj.material];
      for (const mat of matList) {
        if (!mat) continue;
        materials.add(mat);
        for (const key of Object.keys(mat)) {
          const val = mat[key];
          if (val && val.isTexture) {
            textures.add(val);
          }
        }
      }
    }
  });

  for (const skel of skeletons) skel.dispose();
  for (const tex of textures) tex.dispose();
  for (const mat of materials) mat.dispose();
  for (const geo of geometries) geo.dispose();
}

export class PlaytestViewport {
  constructor(canvas, container, slotId, options = {}) {
    this.canvas = canvas;
    this.container = container;
    this.slotId = slotId;
    // Optional stage styling; defaults keep the technical inspector look unchanged
    // `background: null` keeps the canvas transparent, so the page's own backdrop shows through.
    const transparent = options.background === null;
    const background = Number.isFinite(options.background) ? options.background : 0x3b4454;
    const gridMajor = Number.isFinite(options.gridMajor) ? options.gridMajor : 0x64748b;
    const gridMinor = Number.isFinite(options.gridMinor) ? options.gridMinor : 0x475569;
    // Optional per-model zoom limits (factors of the rig's bounding radius / default orbit
    // distance). Without them the inspector keeps its fixed 0.14–2.8 m range.
    this.zoomLimits = options.zoomLimits || null;
    // Optional framing of the FPS camera: `cover` lets a tall window crop the sides instead of
    // shrinking the hands; `zoom` enlarges it; `shift` moves it by a fraction of the window ({x, y}).
    this.cover = options.cover === true;
    this.fpsZoom = Number(options.zoom) || 1;
    this.shift = options.shift || null;

    this.renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: transparent,
      powerPreference: "high-performance",
      preserveDrawingBuffer: true,
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.NoToneMapping;
    this.renderer.setClearColor(background, transparent ? 0 : 1);

    this.scene = new THREE.Scene();
    this.scene.background = transparent ? null : new THREE.Color(background);

    // Balanced studio lighting matching our matte Blender shading
    const hemi = new THREE.HemisphereLight(0xeef4ff, 0x2f3642, 1.35);
    this.scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0xfffaf0, 1.65);
    keyLight.position.set(1.2, 1.8, 1.4);
    this.scene.add(keyLight);

    const fillLight = new THREE.DirectionalLight(0xdbeafe, 0.75);
    fillLight.position.set(-1.6, 0.7, 0.9);
    this.scene.add(fillLight);

    const rimLight = new THREE.DirectionalLight(0xc7d2fe, 0.9);
    rimLight.position.set(-0.4, 1.1, -1.8);
    this.scene.add(rimLight);

    // Subtle spatial reference grid visible strictly in 3D Orbit mode
    this.gridHelper = new THREE.GridHelper(2.0, 20, gridMajor, gridMinor);
    this.gridHelper.position.y = -0.26;
    this.gridHelper.visible = false;
    this.scene.add(this.gridHelper);

    // Default FPS camera (replaced/synced from GLB cam_fps on load)
    this.fpsCamera = new THREE.PerspectiveCamera(45.942, 16 / 9, 0.01, 50);
    this.fpsCamera.position.set(-0.1, 0.08, 0.41);
    this.hasCamFps = false;
    this.nativeFpsVFov = 45.942;
    this.nativeFpsHFov = 74.0;

    // Free 3D Orbit inspection camera
    this.orbitBaseFov = 45;
    this.orbitCamera = new THREE.PerspectiveCamera(this.orbitBaseFov, 16 / 9, 0.01, 50);
    this.camAnim = null; // optional smooth orbit-camera transition (see animateOrbit)
    this.controls = new OrbitControls(this.orbitCamera, this.canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.minDistance = 0.14;
    this.controls.maxDistance = 2.8;
    this.controls.enabled = false;
    this.defaultOrbitPos = new THREE.Vector3(0.46, 0.14, 0.36);
    this.defaultOrbitTarget = new THREE.Vector3(0.0, -0.02, 0.0);
    this.orbitSphereRadius = 0.25;
    this.orbitBoxCenter = new THREE.Vector3(0.0, -0.02, 0.0);
    this.orbitUserMoved = false;
    this.orbitCamera.position.copy(this.defaultOrbitPos);
    this.controls.target.copy(this.defaultOrbitTarget);
    this.controls.addEventListener("start", () => {
      this.orbitUserMoved = true;
    });
    this.controls.update();

    this.cameraMode = "fps";
    this.loadToken = 0;

    this.modelRoot = null;
    this.mixer = null;
    this.clip = null;
    this.action = null;
    this.bonesByName = new Map();
    this.boneCount = 0;

    this.runMeta = null;
    this.sourceFrameStart = 1;
    this.sourceFrameEnd = 1;
    this.clipFrameStart = 1;
    this.clipFrameEnd = 1;
    this.fps = 30;
    this.currentFrame = 1;
    this.lastProgress = 0;

    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(this.container);
    this.resize();
  }

  get activeCamera() {
    return this.cameraMode === "orbit" ? this.orbitCamera : this.fpsCamera;
  }

  setCameraMode(mode) {
    this.cameraMode = mode === "orbit" ? "orbit" : "fps";
    const isOrbit = this.cameraMode === "orbit";
    this.controls.enabled = isOrbit;
    this.gridHelper.visible = isOrbit;
    this.syncCameraProjection();
    this.render();
  }

  computeDefaultOrbitPose() {
    const aspect = Math.max(0.25, this.orbitCamera.aspect || 16 / 9);
    const vFovRad = degToRad(this.orbitBaseFov);
    const hFovRad = 2 * Math.atan(Math.tan(vFovRad * 0.5) * aspect);
    const minHalfFov = Math.max(0.18, Math.min(vFovRad, hFovRad) * 0.5);
    const dist = (this.orbitSphereRadius / Math.sin(minHalfFov)) * 1.12;
    // Crisp side-3/4 elevated view so forearms do not occlude the pistol grip/trigger
    const dir = new THREE.Vector3(0.94, 0.30, 0.28).normalize();
    this.defaultOrbitTarget.copy(this.orbitBoxCenter);
    this.defaultOrbitPos.copy(this.defaultOrbitTarget).addScaledVector(dir, dist);
  }

  resetOrbit() {
    this.orbitUserMoved = false;
    this.camAnim = null;
    this.orbitCamera.fov = this.orbitBaseFov;
    this.orbitCamera.updateProjectionMatrix();
    this.computeDefaultOrbitPose();
    this.orbitCamera.position.copy(this.defaultOrbitPos);
    this.controls.target.copy(this.defaultOrbitTarget);
    this.controls.update();
    this.render();
  }

  // ---------- Smooth orbit transitions (used by the research report stage) ----------

  // Start an orbit-camera tween. Any of toPos / toTarget / toFov / toDist may be given;
  // toDist keeps the live view direction, so it composes with user rotation.
  animateOrbit({ toPos, toTarget, toFov, toDist, durationMs = 320, lockControls = false, onDone } = {}) {
    const cam = this.orbitCamera;
    this.camAnim = {
      start: performance.now(),
      dur: Math.max(1, durationMs),
      fromPos: cam.position.clone(),
      toPos: toPos ? toPos.clone() : null,
      fromTarget: this.controls.target.clone(),
      toTarget: toTarget ? toTarget.clone() : null,
      fromFov: cam.fov,
      toFov: Number.isFinite(toFov) ? toFov : null,
      fromDist: cam.position.distanceTo(this.controls.target),
      toDist: Number.isFinite(toDist) ? toDist : null,
      lockControls,
      onDone: typeof onDone === "function" ? onDone : null,
    };
    if (lockControls) this.controls.enabled = false;
    this.render();
  }

  stepOrbitAnimation() {
    const a = this.camAnim;
    if (!a) return;
    const t = Math.min(1, (performance.now() - a.start) / a.dur);
    const e = 1 - Math.pow(1 - t, 3); // ease-out cubic
    const cam = this.orbitCamera;
    if (a.toTarget) this.controls.target.lerpVectors(a.fromTarget, a.toTarget, e);
    if (a.toPos) cam.position.lerpVectors(a.fromPos, a.toPos, e);
    if (a.toDist !== null) {
      const dir = cam.position.clone().sub(this.controls.target);
      if (dir.lengthSq() < 1e-10) dir.set(0, 0, 1);
      dir.normalize();
      cam.position.copy(this.controls.target).addScaledVector(dir, a.fromDist + (a.toDist - a.fromDist) * e);
    }
    if (a.toFov !== null) {
      cam.fov = a.fromFov + (a.toFov - a.fromFov) * e;
      cam.updateProjectionMatrix();
    }
    if (t >= 1) {
      this.camAnim = null;
      if (a.lockControls && this.cameraMode === "orbit") this.controls.enabled = true;
      if (a.onDone) a.onDone();
    }
  }

  isAnimatingCamera() {
    return Boolean(this.camAnim);
  }

  // A point on the FPS camera's view ray at the depth of the rig centre: orbiting around it
  // starts with exactly the player's view (no jump), then eases onto the rig centre.
  fpsPivot() {
    const fwd = new THREE.Vector3(0, 0, -1).applyQuaternion(this.fpsCamera.quaternion);
    const depth = Math.max(0.05, this.orbitBoxCenter.clone().sub(this.fpsCamera.position).dot(fwd));
    return this.fpsCamera.position.clone().addScaledVector(fwd, depth);
  }

  // Switch to orbit starting from the exact FPS pose. flyToDefault=true glides to the 3/4 view
  // (button press); false only eases the pivot onto the rig so a drag can rotate immediately.
  enterOrbitFromFps({ flyToDefault = false, durationMs = 420 } = {}) {
    this.syncCameraProjection();
    this.orbitCamera.position.copy(this.fpsCamera.position);
    this.orbitCamera.fov = this.fpsCamera.fov;
    this.orbitCamera.updateProjectionMatrix();
    this.controls.target.copy(this.fpsPivot());
    this.orbitUserMoved = true;
    this.setCameraMode("orbit");
    if (flyToDefault) {
      this.computeDefaultOrbitPose();
      this.animateOrbit({
        toPos: this.defaultOrbitPos,
        toTarget: this.defaultOrbitTarget,
        toFov: this.orbitBaseFov,
        durationMs,
        lockControls: true,
      });
    } else {
      this.animateOrbit({ toTarget: this.orbitBoxCenter, toFov: this.orbitBaseFov, durationMs });
    }
  }

  // Glide from the current orbit pose back into the player's view, then switch to FPS.
  returnToFps({ durationMs = 380, onDone } = {}) {
    if (this.cameraMode !== "orbit") {
      if (onDone) onDone();
      return;
    }
    this.syncCameraProjection();
    this.animateOrbit({
      toPos: this.fpsCamera.position,
      toTarget: this.fpsPivot(),
      toFov: this.fpsCamera.fov,
      durationMs,
      lockControls: true,
      onDone: () => {
        this.setCameraMode("fps");
        if (onDone) onDone();
      },
    });
  }

  flyToDefaultOrbit(durationMs = 360) {
    this.computeDefaultOrbitPose();
    this.animateOrbit({
      toPos: this.defaultOrbitPos,
      toTarget: this.defaultOrbitTarget,
      toFov: this.orbitBaseFov,
      durationMs,
      lockControls: true,
      onDone: () => {
        this.orbitUserMoved = false;
      },
    });
  }

  // Places the orbit camera close to the weapon, seen from the default direction.
  frameWeapon(radiusFactor) {
    const weapon = this.bonesByName.get("wpn_root");
    if (!weapon) return;
    const dir = this.defaultOrbitPos.clone().sub(this.defaultOrbitTarget).normalize();
    weapon.getWorldPosition(this.controls.target);
    this.orbitCamera.position.copy(this.controls.target).addScaledVector(dir, this.orbitSphereRadius * radiusFactor);
    this.orbitUserMoved = true; // a resize must not undo this framing
    this.controls.update();
    this.render();
  }

  // factor < 1 zooms in, > 1 zooms out; clamped to the controls' distance limits.
  zoomBy(factor, durationMs = 200) {
    if (this.cameraMode !== "orbit") return;
    const dist = this.orbitCamera.position.distanceTo(this.controls.target);
    const next = Math.min(this.controls.maxDistance, Math.max(this.controls.minDistance, dist * factor));
    this.orbitUserMoved = true;
    this.animateOrbit({ toDist: next, durationMs });
  }

  getZoomState() {
    const dist = this.orbitCamera.position.distanceTo(this.controls.target);
    return {
      distance: dist,
      min: this.controls.minDistance,
      max: this.controls.maxDistance,
      atMin: dist <= this.controls.minDistance * 1.01,
      atMax: dist >= this.controls.maxDistance * 0.99,
    };
  }

  setWheelZoom(enabled) {
    this.controls.enableZoom = Boolean(enabled);
  }

  applyZoomLimits() {
    if (!this.zoomLimits) return;
    const defaultDist = this.defaultOrbitPos.distanceTo(this.defaultOrbitTarget);
    const fpsDist = this.fpsCamera.position.distanceTo(this.orbitBoxCenter);
    const minF = Number(this.zoomLimits.minRadiusFactor) || 0.6;
    const maxF = Number(this.zoomLimits.maxDefaultFactor) || 2.5;
    // Never let the limits clamp the FPS starting pose, or drag-to-orbit would jump.
    this.controls.minDistance = Math.max(0.05, Math.min(this.orbitSphereRadius * minF, fpsDist * 0.9));
    this.controls.maxDistance = Math.max(defaultDist * maxF, fpsDist * 1.1, this.controls.minDistance * 2);
  }

  clearModel() {
    if (this.mixer) {
      this.mixer.stopAllAction();
      if (this.modelRoot) {
        this.mixer.uncacheRoot(this.modelRoot);
      }
      this.mixer = null;
    }
    if (this.modelRoot) {
      this.scene.remove(this.modelRoot);
      disposeObjectTree(this.modelRoot);
      this.modelRoot = null;
    }
    this.clip = null;
    this.action = null;
    this.bonesByName.clear();
    this.boneCount = 0;
    this.hasCamFps = false;
    this.runMeta = null;
  }

  async loadRun(runRecord, telemetry) {
    const token = ++this.loadToken;
    if (!runRecord || !runRecord.glbUrl) {
      this.clearModel();
      this.render();
      return { loaded: false, token };
    }

    const gltf = await gltfLoader.loadAsync(runRecord.glbUrl);
    if (token !== this.loadToken) {
      disposeObjectTree(gltf.scene);
      return { loaded: false, stale: true, token };
    }

    this.clearModel();
    this.runMeta = runRecord;
    this.modelRoot = gltf.scene;

    // Collect unique deform bones and disable frustum culling on animated skinned meshes
    this.bonesByName.clear();
    this.modelRoot.traverse((obj) => {
      if (obj.isMesh || obj.isSkinnedMesh) {
        obj.frustumCulled = false;
      }
      if (obj.isSkinnedMesh && obj.skeleton && Array.isArray(obj.skeleton.bones)) {
        for (const bone of obj.skeleton.bones) {
          if (bone && bone.name && !this.bonesByName.has(bone.name)) {
            this.bonesByName.set(bone.name, bone);
          }
        }
      }
    });
    this.boneCount = this.bonesByName.size;

    this.scene.add(this.modelRoot);
    this.modelRoot.updateMatrixWorld(true);

    // Extract cam_fps exported from Blender with exact world transform & FOV
    const camNode =
      (gltf.cameras || []).find((c) => c.name === "cam_fps") ||
      (gltf.cameras && gltf.cameras[0]) ||
      null;
    if (camNode && camNode.isPerspectiveCamera) {
      const worldPos = new THREE.Vector3();
      const worldQuat = new THREE.Quaternion();
      camNode.getWorldPosition(worldPos);
      camNode.getWorldQuaternion(worldQuat);

      this.fpsCamera.position.copy(worldPos);
      this.fpsCamera.quaternion.copy(worldQuat);
      this.fpsCamera.near = Math.max(0.005, camNode.near || 0.01);
      this.fpsCamera.far = Math.max(20, camNode.far || 50);

      const camAspect = camNode.aspect && camNode.aspect > 0 ? camNode.aspect : 16 / 9;
      this.nativeFpsVFov = camNode.fov || 45.942;
      this.nativeFpsHFov = vFovToHFov(this.nativeFpsVFov, camAspect);
      this.hasCamFps = true;
    } else {
      this.hasCamFps = false;
    }

    // Setup animation clip & deterministic frame range
    const sceneInfo = (telemetry && telemetry.scene) || {};
    this.fps = Number(sceneInfo.fps) || Number(runRecord.summary_cache?.fps) || 30;
    this.sourceFrameStart = Number(sceneInfo.frame_start) || 1;
    this.sourceFrameEnd =
      Number(sceneInfo.frame_end) ||
      Number(runRecord.summary_cache?.frame_count) ||
      this.sourceFrameStart;

    if (Array.isArray(runRecord.clip_range) && runRecord.clip_range.length === 2) {
      this.clipFrameStart = Math.max(this.sourceFrameStart, Number(runRecord.clip_range[0]));
      this.clipFrameEnd = Math.min(this.sourceFrameEnd, Number(runRecord.clip_range[1]));
    } else {
      this.clipFrameStart = this.sourceFrameStart;
      this.clipFrameEnd = this.sourceFrameEnd;
    }
    if (this.clipFrameEnd < this.clipFrameStart) {
      this.clipFrameEnd = this.clipFrameStart;
    }

    if (gltf.animations && gltf.animations.length > 0) {
      this.mixer = new THREE.AnimationMixer(this.modelRoot);
      this.clip = gltf.animations[0];
      this.action = this.mixer.clipAction(this.clip);
      this.action.clampWhenFinished = true;
      this.action.loop = THREE.LoopOnce;
      this.action.play();
      this.setNormalizedProgress(0);
    } else {
      this.currentFrame = this.clipFrameStart;
    }

    // Auto-frame orbit camera cleanly on idle weapon+hands silhouette using bounding sphere & min FOV
    this.modelRoot.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(this.modelRoot);
    if (!box.isEmpty()) {
      const sphere = new THREE.Sphere();
      box.getBoundingSphere(sphere);
      this.orbitBoxCenter.copy(sphere.center);
      this.orbitSphereRadius = Math.max(sphere.radius, 0.14);
      this.gridHelper.position.set(sphere.center.x, box.min.y - 0.06, sphere.center.z);
      this.orbitUserMoved = false;
      this.camAnim = null;
      this.orbitCamera.fov = this.orbitBaseFov;
      this.syncCameraProjection();
      this.computeDefaultOrbitPose();
      this.controls.target.copy(this.defaultOrbitTarget);
      this.orbitCamera.position.copy(this.defaultOrbitPos);
      this.applyZoomLimits();
      this.controls.update();
    }

    this.syncCameraProjection();
    this.render();
    return {
      loaded: true,
      token,
      boneCount: this.boneCount,
      hasCamFps: this.hasCamFps,
      clipFrameStart: this.clipFrameStart,
      clipFrameEnd: this.clipFrameEnd,
    };
  }

  getTotalFrames() {
    return Math.max(1, this.clipFrameEnd - this.clipFrameStart + 1);
  }

  getDurationSec() {
    return Math.max(1 / this.fps, (this.getTotalFrames() - 1) / this.fps);
  }

  setNormalizedProgress(p) {
    const clamped = Math.max(0, Math.min(1, Number(p) || 0));
    this.lastProgress = clamped;

    const totalFrames = this.getTotalFrames();
    const frameOffset = Math.round(clamped * (totalFrames - 1));
    const exactFrameFloat = this.clipFrameStart + clamped * (totalFrames - 1);
    this.currentFrame = this.clipFrameStart + frameOffset;

    if (this.mixer && this.clip && this.action) {
      const timeSec = Math.max(
        0,
        Math.min(this.clip.duration, (exactFrameFloat - this.sourceFrameStart) / this.fps)
      );
      this.action.enabled = true;
      this.action.paused = false;
      this.mixer.setTime(timeSec);
    }

    if (this.modelRoot) {
      this.modelRoot.updateMatrixWorld(true);
    }
    this.render();
    return this.currentFrame;
  }

  syncCameraProjection(w = Math.max(1, this.container.clientWidth), h = Math.max(1, this.container.clientHeight)) {
    const aspect = w / h;

    // Preserve exact native (74°) horizontal FOV AND never drop below native vertical FOV
    const requiredVFovForH = this.cover ? 0 : hFovToVFov(this.nativeFpsHFov, aspect);
    this.fpsCamera.fov = Math.min(110, Math.max(this.nativeFpsVFov, requiredVFovForH));
    this.fpsCamera.aspect = aspect;
    this.fpsCamera.zoom = this.fpsZoom;
    this.fpsCamera.updateProjectionMatrix();

    this.orbitCamera.aspect = aspect;
    this.orbitCamera.updateProjectionMatrix();

    this.fpsCamera.clearViewOffset();
    if (this.shift) {
      this.fpsCamera.setViewOffset(w, h, -this.shift.x * w, -this.shift.y * h, w, h);
    }
  }

  // Changes the FPS framing; see `zoom` and `shift` above.
  setFraming({ zoom, shift }) {
    this.fpsZoom = Number(zoom) || 1;
    this.shift = shift || null;
    this.syncCameraProjection();
    this.render();
  }

  resize() {
    const w = Math.max(1, this.container.clientWidth);
    const h = Math.max(1, this.container.clientHeight);
    this.renderer.setSize(w, h, false);
    this.syncCameraProjection();
    if (!this.orbitUserMoved && this.modelRoot) {
      this.computeDefaultOrbitPose();
      this.controls.target.copy(this.defaultOrbitTarget);
      this.orbitCamera.position.copy(this.defaultOrbitPos);
      this.controls.update();
    }
    this.render();
  }

  render() {
    if (this.cameraMode === "orbit") {
      this.stepOrbitAnimation();
      this.controls.update();
    }
    this.renderer.render(this.scene, this.activeCamera);
  }

  // A picture of one moment in any size, on a canvas of its own. The window on the page looks the same afterwards.
  capture(width, height, progress, { zoom = this.fpsZoom, shift = this.shift } = {}) {
    const before = { progress: this.lastProgress, ratio: this.renderer.getPixelRatio(), zoom: this.fpsZoom, shift: this.shift };
    const picture = Object.assign(document.createElement("canvas"), { width, height });
    this.renderer.setPixelRatio(1);
    this.renderer.setSize(width, height, false);
    [this.fpsZoom, this.shift] = [zoom, shift];
    this.syncCameraProjection(width, height);
    this.setNormalizedProgress(progress);
    picture.getContext("2d").drawImage(this.canvas, 0, 0);
    [this.fpsZoom, this.shift] = [before.zoom, before.shift];
    this.renderer.setPixelRatio(before.ratio);
    this.resize();
    this.setNormalizedProgress(before.progress);
    return picture;
  }

  getCameraReadout() {
    const cam = this.activeCamera;
    const hFov = vFovToHFov(cam.fov, cam.aspect);
    return {
      vFov: Number(cam.fov.toFixed(1)),
      hFov: Number(hFov.toFixed(1)),
      aspect: Number(cam.aspect.toFixed(3)),
    };
  }

  sampleBoneWorldPositions() {
    const out = {};
    if (!this.modelRoot) return out;
    this.modelRoot.updateMatrixWorld(true);
    const v = new THREE.Vector3();
    for (const [name, bone] of this.bonesByName.entries()) {
      bone.getWorldPosition(v);
      out[name] = [
        Number(v.x.toFixed(5)),
        Number(v.y.toFixed(5)),
        Number(v.z.toFixed(5)),
      ];
    }
    return out;
  }

  getDebugInfo() {
    const readout = this.getCameraReadout();
    return {
      slot: this.slotId,
      loaded: Boolean(this.modelRoot),
      boneCount: this.boneCount,
      hasCamFps: this.hasCamFps,
      cameraMode: this.cameraMode,
      cameraFovH: readout.hFov,
      cameraFovV: readout.vFov,
      nativeFpsHFov: Number(this.nativeFpsHFov.toFixed(2)),
      nativeFpsVFov: Number(this.nativeFpsVFov.toFixed(2)),
      sourceFrameStart: this.sourceFrameStart,
      sourceFrameEnd: this.sourceFrameEnd,
      clipFrameStart: this.clipFrameStart,
      clipFrameEnd: this.clipFrameEnd,
      currentFrame: this.currentFrame,
      totalFrames: this.getTotalFrames(),
      progress: Number(this.lastProgress.toFixed(4)),
      clipDurationSec: this.clip ? Number(this.clip.duration.toFixed(4)) : 0,
      cameraAnimating: Boolean(this.camAnim),
      orbitDistance: Number(this.orbitCamera.position.distanceTo(this.controls.target).toFixed(4)),
      orbitMinDistance: Number(this.controls.minDistance.toFixed(4)),
      orbitMaxDistance: Number(this.controls.maxDistance.toFixed(4)),
      wheelZoom: this.controls.enableZoom,
      orbitPosition: this.orbitCamera.position.toArray().map((v) => Number(v.toFixed(4))),
      fpsPosition: this.fpsCamera.position.toArray().map((v) => Number(v.toFixed(4))),
      controlsEnabled: this.controls.enabled,
    };
  }

  dispose() {
    this.resizeObserver.disconnect();
    this.clearModel();
    this.controls.dispose();
    this.renderer.dispose();
  }
}
