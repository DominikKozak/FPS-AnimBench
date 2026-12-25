// Sounds of "Try it yourself", the same for every AI. Recordings come from demo_viewer/sounds/ (made by brand/game-sounds/build.py),
// report_config.json -> try_it.sounds says which files belong to which moment and how loud they are. The rest is made here.

const SCALE = [0, 3, 5, 7, 10]; // D minor, five notes: any order sounds good

export class GunSounds {
  constructor(volume, sounds = {}) {
    this.volume = volume;
    this.sounds = sounds;
    this.muted = false;
    this.ctx = null;
    this.buffers = new Map();
    this.turn = new Map(); // which take comes next
  }

  // The files are fetched early, so the first shot is not silent. They can be decoded only after a click.
  preload() {
    const names = new Set(Object.values(this.sounds).flatMap((s) => s.files));
    this.files ||= new Map([...names].map((name) => [name, fetch(`./sounds/${name}.wav`).then((r) => (r.ok ? r.arrayBuffer() : null)).catch(() => null)]));
  }

  // Browsers allow sound only after a click, so call this from one.
  unlock() {
    if (!this.ctx) {
      this.ctx = new AudioContext({ latencyHint: "interactive" });
      this.out = this.ctx.createGain();
      this.out.connect(this.ctx.destination);
      const noise = this.ctx.createBuffer(1, this.ctx.sampleRate / 2, this.ctx.sampleRate);
      const data = noise.getChannelData(0);
      for (let i = 0; i < data.length; i += 1) data[i] = Math.random() * 2 - 1;
      this.noise = noise;
      this.setMuted(this.muted);
      this.preload();
      for (const [name, file] of this.files) {
        file.then((bytes) => bytes && this.ctx.decodeAudioData(bytes)).then((buffer) => buffer && this.buffers.set(name, buffer)).catch((err) => console.warn("[try] Sound", name, err));
      }
    }
    this.ctx.resume();
  }

  setMuted(muted) {
    this.muted = muted;
    if (this.ctx) this.out.gain.value = muted ? 0 : this.volume;
  }

  play(name) {
    if (!this.ctx || this.muted) return;
    if (this.sounds[name]) this.take(name);
    else if (name === "empty") {
      this.burst({ type: "bandpass", from: 4200, to: 3800, gain: 0.3, length: 0.025 });
    } else if (name === "turn") {
      this.burst({ type: "lowpass", from: 300, to: 5200, gain: 0.3, length: 0.34 });
      this.tone({ from: 98, to: 49, gain: 0.4, length: 0.35 });
    } else if (name === "tick") {
      this.tone({ from: 990, to: 980, gain: 0.2, length: 0.06 });
    } else if (name === "over") {
      for (const f of [146.8, 220, 293.7, 349.2, 440]) this.tone({ from: f, to: f * 0.998, gain: 0.16, length: 1.4 });
    }
  }

  // A ball bursts a moment after the shot, so both are heard. Every hit in a row pops one note higher: a streak plays a melody.
  hit(streak) {
    if (!this.ctx || this.muted) return;
    const wait = (Number(this.sounds.balloon?.delay_ms) || 0) / 1000, step = Math.min(streak - 1, 14);
    this.take("balloon", { wait });
    this.take("pop", { wait, semitones: SCALE[step % 5] + 12 * Math.floor(step / 5) });
  }

  // Plays the next recording of a sound, each time a little different.
  take(name, { wait = 0, semitones = 0 } = {}) {
    const sound = this.sounds[name];
    if (!sound) return;
    const i = this.turn.get(name) || 0;
    this.turn.set(name, i + 1);
    const buffer = this.buffers.get(sound.files[i % sound.files.length]);
    if (!buffer) return;
    const source = this.ctx.createBufferSource(), level = this.ctx.createGain(), vary = Number(sound.vary) || 0;
    source.buffer = buffer;
    source.playbackRate.value = 2 ** (semitones / 12) * (1 + (Math.random() * 2 - 1) * vary);
    level.gain.value = (Number(sound.gain) || 1) * (1 - Math.random() * vary * 2);
    source.connect(level).connect(this.out);
    source.start(this.ctx.currentTime + wait);
  }

  burst({ type, from, to, gain, length }) {
    const source = this.ctx.createBufferSource();
    source.buffer = this.noise;
    const filter = this.ctx.createBiquadFilter();
    filter.type = type;
    this.sweep(filter.frequency, from, to, length);
    source.connect(filter).connect(this.envelope(gain, length));
    source.start(0, Math.random() * 0.1, length);
  }

  tone({ from, to, gain, length }) {
    const osc = this.ctx.createOscillator();
    this.sweep(osc.frequency, from, to, length);
    osc.connect(this.envelope(gain, length));
    osc.start();
    osc.stop(this.ctx.currentTime + length);
  }

  sweep(param, from, to, length) {
    param.setValueAtTime(from, this.ctx.currentTime);
    param.exponentialRampToValueAtTime(to, this.ctx.currentTime + length);
  }

  envelope(gain, length) {
    const node = this.ctx.createGain();
    this.sweep(node.gain, gain, 0.001, length);
    node.connect(this.out);
    return node;
  }
}
