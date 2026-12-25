// The shooting range behind the hands: a floor, a back wall and one target that moves when hit.
// The camera stays still and the range turns around it, so the hands keep the pose the AI made.

import * as THREE from "three";

const COLORS = { wall: 0x2a303a, panel: 0x232931, line: 0x3b4350, paper: 0xf3f1ec, ring: 0xf0682a, mark: 0x0f1216 };
const MAX_MARKS = 24;

export class Range {
  constructor(settings) {
    this.settings = settings;
    this.group = new THREE.Group();
    this.look = { yaw: 0, pitch: 0 };
    this.marks = [];
    this.ray = new THREE.Raycaster();
    const flat = (color) => new THREE.MeshBasicMaterial({ color });
    const distance = Number(settings.distance_m) || 9;

    this.wall = new THREE.Mesh(new THREE.PlaneGeometry(60, 16), flat(COLORS.wall));
    this.wall.position.set(0, 3, -distance - 1.5);
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(60, 40), flat(COLORS.panel));
    floor.rotation.x = -Math.PI / 2;
    floor.position.set(0, -1.6, -8);
    this.group.add(this.wall, floor);
    for (let x = -24; x <= 24; x += 3) {
      const lane = new THREE.Mesh(new THREE.PlaneGeometry(0.05, 30), flat(COLORS.line));
      lane.rotation.x = -Math.PI / 2;
      lane.position.set(x + 1.5, -1.595, -10);
      const post = new THREE.Mesh(new THREE.PlaneGeometry(0.05, 16), flat(COLORS.line));
      post.position.set(x + 1.5, 3, -distance - 1.49);
      this.group.add(lane, post);
    }

    this.target = new THREE.Group();
    const size = Number(settings.target_radius_m) || 0.45;
    [[1, COLORS.paper], [0.72, COLORS.ring], [0.44, COLORS.paper], [0.18, COLORS.ring]].forEach(([r, color], i) => {
      const disc = new THREE.Mesh(new THREE.CircleGeometry(size * r, 48), flat(color));
      disc.position.z = i * 0.004;
      this.target.add(disc);
    });
    this.group.add(this.target);
    this.distance = distance;
    this.spots = settings.target_spots?.length ? settings.target_spots : [[0, 0]];
    this.spot = 0;
    this.placeTarget(0);
  }

  // Places the range in front of the player's camera.
  attach(scene, camera) {
    this.camera = camera;
    scene.add(this.group);
    this.update();
  }

  turn(dx, dy) {
    const yaw = THREE.MathUtils.degToRad(Number(this.settings.max_turn_deg?.[0]) || 60);
    const pitch = THREE.MathUtils.degToRad(Number(this.settings.max_turn_deg?.[1]) || 25);
    this.look.yaw = THREE.MathUtils.clamp(this.look.yaw - dx, -yaw, yaw);
    this.look.pitch = THREE.MathUtils.clamp(this.look.pitch - dy, -pitch, pitch);
    this.update();
  }

  update() {
    if (!this.camera) return;
    const look = new THREE.Quaternion().setFromEuler(new THREE.Euler(this.look.pitch, this.look.yaw, 0, "YXZ"));
    this.group.position.copy(this.camera.position);
    this.group.quaternion.copy(this.camera.quaternion).multiply(look.invert());
    this.group.updateMatrixWorld(true);
  }

  // spots are [degrees right, degrees up] as seen by the player
  placeTarget(index) {
    this.spot = index;
    const [right, up] = this.spots[index].map(THREE.MathUtils.degToRad);
    this.target.position.set(Math.tan(right) * this.distance, Math.tan(up) * this.distance, -this.distance);
    this.target.scale.setScalar(1);
    this.fallen = 0;
  }

  // A bullet goes to the middle of the screen. Returns true for a hit.
  shoot() {
    if (!this.camera) return false;
    this.camera.updateMatrixWorld(true);
    this.ray.setFromCamera(new THREE.Vector2(0, 0), this.camera);
    if (!this.fallen && this.ray.intersectObject(this.target, true).length) {
      this.fallen = performance.now();
      return true;
    }
    const [spot] = this.ray.intersectObject(this.wall);
    if (spot) this.addMark(this.group.worldToLocal(spot.point));
    return false;
  }

  addMark(point) {
    const mark = this.marks.length < MAX_MARKS
      ? new THREE.Mesh(new THREE.CircleGeometry(0.05, 16), new THREE.MeshBasicMaterial({ color: COLORS.mark }))
      : this.marks.shift();
    mark.position.copy(point);
    mark.position.z += 0.02;
    this.group.add(mark);
    this.marks.push(mark);
  }

  // A hit target folds away and comes up somewhere else.
  tick(now) {
    if (!this.fallen) return;
    const t = (now - this.fallen) / (Number(this.settings.target_reset_ms) || 260);
    if (t < 1) this.target.scale.set(1, Math.max(0.02, 1 - t), 1);
    else this.placeTarget((this.spot + 1 + Math.floor(Math.random() * Math.max(1, this.spots.length - 1))) % this.spots.length);
  }
}
