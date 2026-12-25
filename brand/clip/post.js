// Screen effects for a finished 2D picture: symbols() rebuilds it from a grid of small signs, screen() is a bent monitor with glow.
const VERTEX = `#version 300 es
in vec2 p; out vec2 uv; void main() { uv = p * 0.5 + 0.5; gl_Position = vec4(p, 0.0, 1.0); }`;

const HEAD = `#version 300 es
precision highp float; in vec2 uv; out vec4 color; uniform sampler2D tex; uniform vec2 size; uniform float time;
float rand(vec2 v) { return fract(sin(dot(v, vec2(12.9898, 78.233))) * 43758.5453); }
float luma(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }`;

// Dark cells get a thin sign, bright cells a full tile with a dot. cover: how much of the grid is on, 0..1. under: brightness of the picture where it is off.
const SYMBOLS = `${HEAD}
uniform float cell, cover, under, gain;
void main() {
  vec2 at = uv * size / cell, id = floor(at), f = fract(at) - 0.5;
  vec4 plain = texture(tex, uv);
  vec3 c = textureLod(tex, (id + 0.5) * cell / size, max(0.0, log2(cell) - 0.7)).rgb * gain;
  float l = luma(c) + (rand(id + floor(time * 12.0)) - 0.5) * 0.05, w = 1.4 / cell + 0.035;
  float line = 1.0 - smoothstep(w * 0.6, w * 1.4, abs(f.x - f.y) * 0.707), cross2 = max(line, 1.0 - smoothstep(w * 0.6, w * 1.4, abs(f.x + f.y) * 0.707));
  float inside = step(max(abs(f.x), abs(f.y)), 0.42), box = inside * step(0.42 - w * 1.5, max(abs(f.x), abs(f.y)));
  float ring = 1.0 - smoothstep(w * 0.6, w * 1.4, abs(length(f) - 0.31)), dot1 = 1.0 - smoothstep(0.09, 0.13, length(f));
  float sign1 = 0.0;
  if (l > 0.62) sign1 = inside * (1.0 - dot1);
  else if (l > 0.48) sign1 = inside * (1.0 - cross2);
  else if (l > 0.36) sign1 = max(box, cross2 * inside);
  else if (l > 0.25) sign1 = max(box, line * inside);
  else if (l > 0.16) sign1 = ring;
  else if (l > 0.09) sign1 = cross2 * step(max(abs(f.x), abs(f.y)), 0.33);
  else if (l > 0.045) sign1 = line * inside * 0.7;
  vec3 tint = c / max(0.12, max(c.r, max(c.g, c.b)));
  vec3 made = tint * clamp(0.25 + l * 1.15, 0.0, 1.0) * sign1;
  float on = step(rand(id * 1.37 + 4.0), cover);
  color = vec4(mix(plain.rgb * under, made, on), 1.0);
}`;

const SCREEN = `${HEAD}
uniform float bend, lines, glow, fringe, soft, invert, flash, zoom, turn, grain, corner; uniform vec2 smear, move; uniform vec3 paper;
vec3 look(vec2 at, float lod) {
  vec3 sum = vec3(0.0);
  if (dot(smear, smear) < 1e-7 && lod < 0.05) return textureLod(tex, at, 0.0).rgb;
  float j = rand(uv * size) - 0.5;
  for (int i = 0; i < 14; i++) {
    float k = (float(i) + 0.5 + j) / 14.0 - 0.5, a = float(i) * 2.39996;
    sum += textureLod(tex, at + smear * k + vec2(cos(a), sin(a)) * sqrt((float(i) + 0.5) / 14.0) * lod * 5.0 / size, max(0.0, lod - 0.6)).rgb;
  }
  return sum / 14.0;
}
void main() {
  vec2 p = uv * 2.0 - 1.0;
  float ratio = size.x / size.y, cs = cos(turn), sn = sin(turn);
  p.x *= ratio; p = mat2(cs, -sn, sn, cs) * p; p.x /= ratio;
  float r = dot(p, p);
  p *= (1.0 + bend * r) / (1.0 + bend * 2.0) / zoom;
  vec2 at = p * 0.5 + 0.5 + move, side = p * r * fringe / size * 2.0;
  float lod = soft * smoothstep(0.45, 1.5, length(p * vec2(1.0, 0.75)) * 1.25);
  vec3 c = vec3(look(at + side, lod).r, look(at, lod).g, look(at - side, lod).b);
  vec3 light = vec3(0.0);
  float spin = rand(uv * size + time) * 6.283;
  for (int i = 0; i < 18; i++) {
    float a = float(i) * 2.39996 + spin, k = (float(i) + 0.5) / 18.0;
    vec3 s = textureLod(tex, at + vec2(cos(a), sin(a) * ratio) * k * k * 0.075, 2.0 + 3.5 * k).rgb;
    light += max(s - 0.42, 0.0) * (1.0 - k * 0.75);
  }
  c += light / 18.0 * glow * 3.0;
  c = mix(c, 1.0 - c, invert);
  c *= 1.0 - lines * (0.5 + 0.5 * cos(uv.y * size.y * 6.2832 / 4.0));
  c *= 1.0 - corner * smoothstep(0.5, 2.1, r);
  c += (rand(uv * size + fract(time) * 91.0) - 0.5) * grain;
  color = vec4(mix(c, paper, flash), 1.0);
}`;

export class Post {
  constructor(w, h) {
    this.canvas = Object.assign(document.createElement("canvas"), { width: w, height: h });
    const gl = (this.gl = this.canvas.getContext("webgl2", { preserveDrawingBuffer: true, alpha: false }));
    this.size = [w, h];
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    this.programs = { symbols: this.build(SYMBOLS), screen: this.build(SCREEN) };
  }

  build(fragment) {
    const { gl } = this, program = gl.createProgram();
    for (const [type, code] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, fragment]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, code);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      gl.attachShader(program, shader);
    }
    gl.bindAttribLocation(program, 0, "p");
    gl.linkProgram(program);
    return program;
  }

  // Reads the picture from ctx, runs one effect and draws the result back.
  run(name, ctx, values) {
    const { gl, size } = this, program = this.programs[name];
    gl.viewport(0, 0, ...size);
    gl.useProgram(program);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, ctx.canvas);
    gl.generateMipmap(gl.TEXTURE_2D);
    for (const [key, v] of Object.entries({ size, ...values })) {
      const place = gl.getUniformLocation(program, key);
      if (place) Array.isArray(v) ? gl[`uniform${v.length}f`](place, ...v) : gl.uniform1f(place, v);
    }
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = "copy";
    ctx.drawImage(this.canvas, 0, 0);
    ctx.restore();
  }

  symbols(ctx, time, values) { this.run("symbols", ctx, { time, cell: 24, cover: 1, under: 0, gain: 1.3, ...values }); }
  screen(ctx, time, values) { this.run("screen", ctx, { time, bend: 0, lines: 0, glow: 0, fringe: 0, soft: 0, invert: 0, flash: 0, zoom: 1, turn: 0, grain: 0, corner: 0, smear: [0, 0], move: [0, 0], paper: [1, 1, 1], ...values }); }
}
