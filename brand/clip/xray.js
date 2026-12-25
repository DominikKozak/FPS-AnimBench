// The x-ray look: hands turn to glass, skin that touches the weapon glows, skin inside it turns red.
import * as THREE from "three";
import { MeshBVH } from "three-mesh-bvh";

const VERTEX = `
#include <common>
#include <skinning_pars_vertex>
attribute float reach; varying float vReach; varying vec3 vN; varying vec3 vEye;
void main() {
  #include <beginnormal_vertex>
  #include <skinbase_vertex>
  #include <skinnormal_vertex>
  #include <begin_vertex>
  #include <skinning_vertex>
  vec4 seen = modelViewMatrix * vec4(transformed, 1.0);
  vN = normalize(normalMatrix * objectNormal);
  vEye = normalize(-seen.xyz);
  vReach = reach;
  gl_Position = projectionMatrix * seen;
}`;
// reach: millimetres to the weapon's surface, negative inside it.
const SHELL = `
uniform vec3 skin; varying vec3 vN; varying vec3 vEye; varying float vReach;
void main() {
  float edge = pow(1.0 - abs(dot(normalize(vN), normalize(vEye))), 1.7);
  gl_FragColor = vec4(skin * (0.35 + edge), 0.16 + 0.75 * edge);
  #include <colorspace_fragment>
}`;
const GLOW = `
uniform vec3 good; uniform vec3 bad; uniform float touch; uniform vec2 deep; varying float vReach;
void main() {
  float on = 1.0 - smoothstep(touch * 0.45, touch, vReach);
  float through = smoothstep(deep.x, deep.y, -vReach);
  gl_FragColor = vec4(mix(good, bad, through), on * mix(0.9, 1.0, through));
  #include <colorspace_fragment>
}`;

// Adds both looks to a loaded actor. actor.wear("solid" | "xray") switches, xray also measures the current pose.
export function addXray(actor, { colors: c, xray }) {
  actor.parts = Object.entries(actor.meshes).filter(([k]) => !["Mat_Skin", "Mat_Wpn_Sight"].includes(k)).flatMap(([, list]) => list)
    .map((mesh) => ({ mesh, bvh: new MeshBVH(mesh.geometry), back: new THREE.Matrix4() }));
  const weapon = Object.entries(actor.meshes).filter(([k]) => k !== "Mat_Skin").map(([k, list]) => ({ material: list[0].material, solid: list[0].material.color.clone(), xray: new THREE.Color(xray.weapon[k] ?? "#6d7580") }));
  actor.hands = actor.meshes.Mat_Skin.map((mesh) => {
    const reach = new THREE.BufferAttribute(new Float32Array(mesh.geometry.attributes.position.count), 1);
    mesh.geometry.setAttribute("reach", reach);
    const make = (fragmentShader, uniforms, extra) => new THREE.ShaderMaterial({ vertexShader: VERTEX, fragmentShader, uniforms, transparent: true, depthWrite: false, ...extra });
    const glow = new THREE.SkinnedMesh(mesh.geometry, make(GLOW, { good: { value: new THREE.Color(c.touch) }, bad: { value: new THREE.Color(c.bad) }, touch: { value: xray.touch }, deep: { value: new THREE.Vector2(...xray.deep) } }, { depthTest: false, side: THREE.DoubleSide }));
    glow.bind(mesh.skeleton, mesh.bindMatrix);
    glow.frustumCulled = false;
    glow.renderOrder = 2;
    mesh.parent.add(glow);
    glow.position.copy(mesh.position);
    glow.quaternion.copy(mesh.quaternion);
    glow.scale.copy(mesh.scale);
    return { mesh, glow, reach, solid: mesh.material, shell: make(SHELL, { skin: { value: new THREE.Color(c.skin) } }, {}) };
  });

  // A weapon part is a skinned mesh hanging on one bone: this is where that bone has carried it.
  const carried = new THREE.Matrix4();
  function placeOf(mesh) {
    if (!mesh.isSkinnedMesh) return mesh.matrixWorld;
    const bone = mesh.geometry.attributes.skinIndex.getX(0);
    return carried.copy(mesh.matrixWorld).multiply(mesh.bindMatrixInverse).multiply(mesh.skeleton.bones[bone].matrixWorld).multiply(mesh.skeleton.boneInverses[bone]).multiply(mesh.bindMatrix);
  }

  // The grader's own closed shapes of the pistol, when a film asks for them: depth is then the number the score uses.
  const solids = (actor.solids ?? []).filter((s) => !s.name.startsWith("magwell_wall")).map((s) => ({ planes: s.planes, bone: actor.bones[s.bone], back: new THREE.Matrix4() }));

  const v = new THREE.Vector3(), p = new THREE.Vector3(), near = {}, ray = new THREE.Ray();
  ray.direction.set(0.31, 0.87, 0.38).normalize(); // any direction not parallel to a face
  const isInside = (bvh, point) => {
    ray.origin.copy(point);
    let out = 0;
    for (const cross of bvh.raycast(ray, THREE.DoubleSide)) out += Math.sign(cross.face.normal.dot(ray.direction));
    return out > 0;
  };
  function measure() {
    for (const part of actor.parts) part.back.copy(placeOf(part.mesh)).invert();
    for (const s of solids) s.back.copy(s.bone.matrixWorld).invert();
    let deepest = 0;
    for (const { mesh, reach } of actor.hands) {
      for (let i = 0; i < reach.count; i += 1) {
        mesh.getVertexPosition(i, v).applyMatrix4(mesh.matrixWorld);
        let gap = 1000, depth = 0;
        for (const { bvh, back } of actor.parts) {
          p.copy(v).applyMatrix4(back);
          if (!bvh.closestPointToPoint(p, near, 0, 0.03)) continue;
          const mm = near.distance * 1000;
          if (isInside(bvh, p)) depth = Math.max(depth, mm);
          else gap = Math.min(gap, mm);
        }
        for (const { planes, back } of solids) {
          p.copy(v).applyMatrix4(back);
          let out = -Infinity;
          for (const [x, y, z, off] of planes) out = Math.max(out, x * p.x + y * p.y + z * p.z - off);
          depth = Math.max(depth, -out * 1000);
        }
        reach.setX(i, depth > 0 ? -depth : gap);
        if (depth > deepest) { deepest = depth; (actor.deepest ||= new THREE.Vector3()).copy(v); }
      }
      reach.needsUpdate = true;
    }
    return deepest;
  }

  actor.wear = (look) => {
    const on = look === "xray";
    if (on) measure();
    for (const hand of actor.hands) {
      hand.mesh.material = on ? hand.shell : hand.solid;
      hand.mesh.castShadow = !on;
      hand.mesh.renderOrder = on ? 1 : 0;
      hand.glow.visible = on;
    }
    for (const w of weapon) w.material.color.copy(on ? w.xray : w.solid);
  };
  return actor;
}
