// The shooting range: a room of one color of paper, three balls to hit and the number of hits on the back wall.
// The camera stays still and the room turns around it, so the hands keep the pose the AI made.
// Colors, sizes and places come from report_config.json -> try_it.range and try_it.papers.

import * as THREE from "three";

const ROOM = { min: new THREE.Vector3(-9, -1.7, -10.5), max: new THREE.Vector3(9, 5.8, 5) };
const WAVE_SPEED = 26; // metres per second, how fast a new paper runs over the walls
const MAX_BALLS = 4;
const MAX_RINGS = 4;
const MAX_MARKS = 24;
const { clamp, degToRad } = THREE.MathUtils;
const backOut = (t) => { const x = clamp(t, 0, 1) - 1; return 1 + 2.7 * x * x * x + 1.7 * x * x; };

// Walls with a grid, soft corners, shadows of the balls, rings from hits, and a new paper that spreads as a wave.
function roomMaterial() {
  return new THREE.ShaderMaterial({
    side: THREE.BackSide,
    uniforms: {
      wall: { value: [new THREE.Color(), new THREE.Color()] }, // old paper, new paper
      line: { value: [new THREE.Color(), new THREE.Color()] },
      dark: { value: [0, 0] }, // how strong shadows and corners are on each paper
      wave: { value: 99 }, // how far the new paper has come, in metres
      from: { value: new THREE.Vector3(0, -0.5, 0) },
      low: { value: ROOM.min },
      high: { value: ROOM.max },
      balls: { value: Array.from({ length: MAX_BALLS }, () => new THREE.Vector4()) }, // place, radius
      rings: { value: Array.from({ length: MAX_RINGS }, () => new THREE.Vector4(0, 0, 0, 9)) }, // place, age in seconds
      ringColor: { value: new THREE.Color() },
    },
    vertexShader: `
      uniform vec3 low, high;
      varying vec3 p, n;
      void main() {
        p = position + (low + high) * 0.5;
        n = normal;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      uniform vec3 wall[2], line[2], from, low, high, ringColor;
      uniform float dark[2], wave;
      uniform vec4 balls[${MAX_BALLS}], rings[${MAX_RINGS}];
      varying vec3 p, n;
      void main() {
        vec3 a = abs(n);
        vec2 uv = a.z > 0.5 ? p.xy : a.y > 0.5 ? p.xz : p.zy;
        vec2 w = fwidth(uv);
        vec2 g = abs(fract(uv - 0.5) - 0.5) / max(w, vec2(1e-4));
        float grid = (1.0 - clamp(min(g.x, g.y) - 0.35, 0.0, 1.0)) * clamp(1.0 - max(w.x, w.y) * 5.0, 0.0, 1.0);
        float reach = distance(p, from);
        float fresh = step(reach, wave);
        float k = mix(dark[0], dark[1], fresh);
        vec3 color = mix(mix(wall[0], line[0], grid), mix(wall[1], line[1], grid), fresh);
        // light: floor and side walls a little darker, corners darker still
        float shade = a.y > 0.5 ? (p.y < 0.0 ? 0.16 : 0.05) : a.x > 0.5 ? 0.1 : 0.0;
        vec3 d = min(p - low, high - p) + a * 99.0;
        shade += 0.2 * exp(-min(d.x, min(d.y, d.z)) * 1.1);
        for (int i = 0; i < ${MAX_BALLS}; i++) {
          vec4 b = balls[i];
          if (b.w <= 0.0) continue;
          float s = a.z > 0.5 && p.z < 0.0 ? distance(p.xy, b.xy + vec2(0.28, -0.42)) : a.y > 0.5 && p.y < 0.0 ? distance(p.xz, b.xz + vec2(0.1, 0.1)) * 0.8 : 99.0;
          shade += 0.24 * (1.0 - smoothstep(b.w * 0.35, b.w * 1.7, s));
        }
        color *= 1.0 - min(shade, 0.6) * k;
        for (int i = 0; i < ${MAX_RINGS}; i++) {
          float t = rings[i].w;
          float r = 3.4 * (1.0 - exp(-t * 5.0));
          float ring = (1.0 - smoothstep(0.0, 0.10 + 0.1 * t, abs(distance(p, rings[i].xyz) - r))) * max(0.0, 1.0 - t * 2.4);
          color = mix(color, ringColor, ring * 0.85);
        }
        // the bright front edge of the wave
        color = mix(color, ringColor, (1.0 - smoothstep(0.0, 0.35, abs(reach - wave))) * step(wave, 40.0));
        gl_FragColor = vec4(color, 1.0);
        #include <colorspace_fragment>
      }`,
  });
}

export class Range {
  constructor(settings, papers, calm = false) {
    this.settings = settings;
    this.papers = papers;
    this.calm = calm; // the visitor asked for less motion
    this.group = new THREE.Group();
    this.look = { yaw: 0, pitch: 0 };
    this.kick = 0;
    this.marks = [];
    this.distance = Number(settings.distance_m) || 8;
    this.radius = Number(settings.target_radius_m) || 0.45;
    this.spots = settings.target_spots?.length ? settings.target_spots : [[0, 0]];

    this.room = new THREE.Mesh(new THREE.BoxGeometry(...new THREE.Vector3().subVectors(ROOM.max, ROOM.min).toArray()), roomMaterial());
    this.room.position.addVectors(ROOM.min, ROOM.max).multiplyScalar(0.5);
    this.u = this.room.material.uniforms;
    this.group.add(this.room);
    this.addCounter();

    this.ballMaterial = new THREE.MeshStandardMaterial({ roughness: 0.42 });
    const ball = new THREE.SphereGeometry(this.radius, 40, 28);
    this.balls = Array.from({ length: Math.min(MAX_BALLS, this.spots.length, Number(settings.targets) || 3) }, () => {
      const mesh = new THREE.Mesh(ball, this.ballMaterial);
      this.group.add(mesh);
      return { mesh, spot: -1, age: 0 };
    });
    this.setPaper(0);
    this.reset();
  }

  // ---------- The number on the wall ----------

  addCounter() {
    const canvas = document.createElement("canvas");
    canvas.width = 1024;
    canvas.height = 512;
    this.counter = { ctx: canvas.getContext("2d"), texture: new THREE.CanvasTexture(canvas), text: "" };
    this.counter.texture.anisotropy = 4;
    this.counter.mesh = new THREE.Mesh(
      new THREE.PlaneGeometry(11, 5.5),
      new THREE.MeshBasicMaterial({ map: this.counter.texture, transparent: true, depthWrite: false })
    );
    this.counter.mesh.position.set(0, 2.15, ROOM.min.z + 0.02);
    this.group.add(this.counter.mesh);
    document.fonts?.load('600 470px "Archivo"').then(() => this.write(this.counter.text, true)).catch(() => {});
  }

  write(text, again = false) {
    if (text === this.counter.text && !again) return;
    const { ctx, texture } = this.counter;
    this.counter.text = text;
    ctx.clearRect(0, 0, 1024, 512);
    ctx.font = '600 470px "Archivo", sans-serif';
    ctx.textAlign = "center";
    ctx.fillStyle = "#fff";
    ctx.fillText(text, 512, 425);
    texture.needsUpdate = true;
  }

  // ---------- Paper ----------

  get paper() {
    return this.papers[this.paperIndex];
  }

  // The new color runs over the room from the player's hands.
  setPaper(index, wave = false) {
    this.paperIndex = index % this.papers.length;
    const { paper, u } = this;
    for (const key of ["wall", "line"]) {
      u[key].value[0].copy(u[key].value[1]);
      u[key].value[1].set(paper[key]);
    }
    u.dark.value = [u.dark.value[1], Number(paper.shadow ?? 1)];
    u.ringColor.value.set(paper.ring);
    u.wave.value = wave && !this.calm ? 0 : 99;
    this.ballMaterial.color.set(paper.ball);
    this.ballMaterial.emissive.set(paper.ball).multiplyScalar(Number(paper.ball_glow) || 0);
    if (this.u.wave.value) this.counter.mesh.material.color.set(paper.number); // otherwise when the wave gets there, see tick
  }

  // ---------- Looking around ----------

  attach(scene, camera) {
    this.camera = camera;
    scene.add(this.group);
    this.update();
  }

  turn(dx, dy) {
    const [yaw, pitch] = (this.settings.max_turn_deg || [35, 20]).map(degToRad);
    this.look.yaw = clamp(this.look.yaw - dx, -yaw, yaw);
    this.look.pitch = clamp(this.look.pitch - dy, -pitch, pitch);
    this.update();
  }

  update() {
    if (!this.camera) return;
    const look = new THREE.Quaternion().setFromEuler(new THREE.Euler(this.look.pitch + this.kick, this.look.yaw, 0, "YXZ"));
    this.group.position.copy(this.camera.position);
    this.group.quaternion.copy(this.camera.quaternion).multiply(look.invert());
    this.group.updateMatrixWorld(true);
  }

  // ---------- Balls ----------

  reset() {
    this.balls.forEach((b) => (b.spot = -1));
    this.balls.forEach((b, i) => this.place(b, i));
    this.marks.forEach((m) => (m.visible = false));
  }

  // spots are [degrees right, degrees up] as seen by the player
  place(ball, spot = null) {
    const free = this.spots.map((_, i) => i).filter((i) => this.balls.every((b) => b.spot !== i));
    ball.spot = spot ?? free[Math.floor(Math.random() * free.length)];
    const [right, up] = this.spots[ball.spot].map(degToRad);
    ball.mesh.position.set(Math.tan(right) * this.distance, Math.tan(up) * this.distance, -this.distance);
    ball.age = 0;
  }

  // A bullet goes to the middle of the screen. Returns { hit, point } with point in the room.
  shoot() {
    this.camera.updateMatrixWorld(true);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2(0, 0), this.camera);
    ray.ray.applyMatrix4(this.group.matrixWorld.clone().invert());
    this.kick = this.calm ? 0 : degToRad(Number(this.settings.kick_deg) || 0);
    const size = this.radius * (Number(this.settings.hit_forgiving) || 1);
    const ball = this.balls.find((b) => ray.ray.distanceToPoint(b.mesh.position) < size);
    if (ball) {
      const point = ball.mesh.position.clone();
      this.ring(new THREE.Vector3(point.x, point.y, ROOM.min.z));
      this.place(ball);
      return { hit: true, point };
    }
    const point = ray.ray.at((ROOM.min.z - ray.ray.origin.z) / ray.ray.direction.z, new THREE.Vector3());
    this.addMark(point);
    return { hit: false, point };
  }

  ring(at) {
    const rings = this.u.rings.value;
    rings.unshift(rings.pop().set(at.x, at.y, at.z, 0));
  }

  addMark(point) {
    const mark = this.marks.length < MAX_MARKS
      ? new THREE.Mesh(new THREE.CircleGeometry(0.06, 16), new THREE.MeshBasicMaterial({ color: 0x0a0b0e }))
      : this.marks.shift();
    mark.visible = true;
    mark.position.copy(point);
    mark.position.z += 0.04;
    this.group.add(mark);
    this.marks.push(mark);
  }

  // Is anything still moving, so the picture has to be drawn?
  get moving() {
    return this.u.wave.value < 40 || this.kick > 0 || this.balls.some((b) => b.age < 400) || this.u.rings.value.some((r) => r.w < 0.5);
  }

  tick(ms) {
    if (this.u.wave.value < 40) {
      this.u.wave.value += (ms / 1000) * WAVE_SPEED;
      if (this.u.wave.value > -ROOM.min.z) this.counter.mesh.material.color.set(this.paper.number);
    }
    for (const ring of this.u.rings.value) ring.w = Math.min(9, ring.w + ms / 1000);
    this.balls.forEach((b, i) => {
      b.age += ms;
      const size = Math.max(0.001, backOut(b.age / (Number(this.settings.target_grow_ms) || 180)));
      b.mesh.scale.setScalar(size);
      this.u.balls.value[i].set(...b.mesh.position.toArray(), this.radius * size);
    });
    if (this.kick) {
      this.kick *= Math.exp(-ms / 45);
      if (this.kick < 0.0003) this.kick = 0;
      this.update();
    }
  }
}
