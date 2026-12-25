// What flies around in "Try it yourself": pieces of a hit ball, empty cases, the muzzle flash and the trace of a bullet.
// All of it is ours and the same for every AI; only the hands and the pistol move as the AI animated them.

import * as THREE from "three";

const PIECES = 180;
const CASES = 8;
const random = (a, b) => a + Math.random() * (b - a);

function star(points, inner, outer, color, z) {
  const shape = new THREE.Shape();
  for (let i = 0; i < points * 2; i += 1) {
    const r = i % 2 ? inner : outer * (i % 4 ? 0.7 : 1), a = (i / points) * Math.PI;
    shape[i ? "lineTo" : "moveTo"](Math.cos(a) * r, Math.sin(a) * r);
  }
  const mesh = new THREE.Mesh(new THREE.ShapeGeometry(shape), new THREE.MeshBasicMaterial({ color }));
  mesh.position.z = z;
  return mesh;
}

export class TryEffects {
  constructor({ scene, range, camera, muzzle, slide, settings, calm }) {
    Object.assign(this, { scene, range, camera, muzzle, slide, settings, calm });
    // Pieces live in the room, so they stay in place when the player turns.
    this.pieces = new THREE.InstancedMesh(new THREE.TetrahedronGeometry(0.11), new THREE.MeshStandardMaterial({ roughness: 0.5 }), PIECES);
    this.pieces.frustumCulled = false;
    this.flying = Array.from({ length: PIECES }, () => ({ life: 0, at: new THREE.Vector3(), go: new THREE.Vector3(), turn: new THREE.Euler(), size: 1 }));
    this.next = 0;
    this.color = new THREE.Color();
    this.flying.forEach((_, i) => { this.pieces.setMatrixAt(i, new THREE.Matrix4().makeScale(0, 0, 0)); this.pieces.setColorAt(i, this.color); });
    range.group.add(this.pieces);

    const brass = new THREE.MeshStandardMaterial({ color: 0xe0a23c, roughness: 0.35, metalness: 0.2 });
    const body = new THREE.CylinderGeometry(0.0046, 0.0046, 0.019, 14);
    this.cases = Array.from({ length: CASES }, () => {
      const mesh = new THREE.Mesh(body, brass);
      mesh.visible = false;
      scene.add(mesh);
      return { mesh, life: 0, go: new THREE.Vector3(), spin: new THREE.Vector3() };
    });

    this.flash = new THREE.Group();
    this.flash.add(star(9, 0.03, 0.085, 0xf0682a, 0), star(7, 0.018, 0.05, 0xffd98a, 0.002), star(6, 0.008, 0.024, 0xffffff, 0.004));
    this.trace = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshBasicMaterial({ color: 0xffd98a, transparent: true }));
    for (const part of [this.flash, this.trace]) {
      part.visible = false;
      scene.add(part);
    }
    this.flashFor = 0;
  }

  // point is in the room; hit: a ball was there
  shot({ hit, point }, color) {
    const muzzle = this.muzzle.getWorldPosition(new THREE.Vector3());
    const end = this.range.group.localToWorld(point.clone());
    this.flash.position.copy(muzzle);
    this.flash.quaternion.copy(this.camera.quaternion);
    this.flash.rotateZ(random(0, 6.28));
    this.flash.scale.setScalar(random(0.85, 1.2));
    this.trace.position.copy(muzzle).lerp(end, 0.5);
    this.trace.lookAt(end);
    this.trace.scale.set(0.012, 0.012, muzzle.distanceTo(end));
    this.flashFor = Number(this.settings.flash_ms) || 50;
    this.eject();
    if (hit) this.burst(point, color);
  }

  burst(point, color) {
    const count = this.calm ? 8 : Number(this.settings.pieces) || 26;
    this.color.set(color);
    for (let i = 0; i < count; i += 1) {
      const p = this.flying[this.next], way = new THREE.Vector3().randomDirection();
      p.life = random(0.4, 0.8);
      p.size = random(0.5, 1.5);
      p.at.copy(point).addScaledVector(way, 0.25);
      p.go.copy(way).multiplyScalar(random(2, 7));
      p.go.z += 2;
      p.turn.set(random(0, 6), random(0, 6), 0);
      this.pieces.setColorAt(this.next, this.color);
      this.next = (this.next + 1) % PIECES;
    }
    this.pieces.instanceColor.needsUpdate = true;
  }

  // An empty case jumps out of the slide to the right.
  eject() {
    const c = this.cases[(this.caseIndex = ((this.caseIndex ?? -1) + 1) % CASES)];
    this.slide.getWorldPosition(c.mesh.position);
    const side = (x, y, z) => new THREE.Vector3(x, y, z).applyQuaternion(this.camera.quaternion);
    c.mesh.position.add(side(0.012, 0.012, 0));
    c.go.copy(side(random(0.55, 0.85), random(0.9, 1.25), random(0.1, 0.35)));
    c.spin.set(random(-20, 20), random(-6, 6), random(-28, -14));
    c.life = 0.9;
    c.mesh.visible = true;
  }

  get moving() {
    return this.flashFor > 0 || this.cases.some((c) => c.life > 0) || this.flying.some((p) => p.life > 0);
  }

  tick(ms) {
    const s = ms / 1000, matrix = new THREE.Matrix4(), turn = new THREE.Quaternion(), size = new THREE.Vector3();
    this.flash.visible = this.trace.visible = this.flashFor > 0;
    this.trace.material.opacity = Math.min(1, this.flashFor / 50);
    this.flashFor = Math.max(0, this.flashFor - ms);
    this.flying.forEach((p, i) => {
      if (p.life <= 0) return;
      p.life = Math.max(0, p.life - s);
      p.go.y -= 9 * s;
      p.go.multiplyScalar(Math.exp(-1.6 * s));
      p.at.addScaledVector(p.go, s);
      p.turn.x += 7 * s;
      p.turn.y += 5 * s;
      this.pieces.setMatrixAt(i, matrix.compose(p.at, turn.setFromEuler(p.turn), size.setScalar(p.size * Math.min(1, p.life * 3.5))));
      this.pieces.instanceMatrix.needsUpdate = true;
    });
    for (const c of this.cases) {
      if (c.life <= 0) continue;
      c.life -= s;
      c.go.y -= 4.5 * s;
      c.mesh.position.addScaledVector(c.go, s);
      c.mesh.rotation.x += c.spin.x * s;
      c.mesh.rotation.y += c.spin.y * s;
      c.mesh.rotation.z += c.spin.z * s;
      c.mesh.visible = c.life > 0;
    }
  }
}
