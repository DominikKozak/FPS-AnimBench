// Pistol sounds made in the browser, so there are no audio files. They are the same for every AI.

export class GunSounds {
  constructor(volume) {
    this.volume = volume;
    this.muted = false;
    this.ctx = null;
  }

  // Browsers allow sound only after a click, so call this from one.
  unlock() {
    if (!this.ctx) {
      this.ctx = new AudioContext();
      this.out = this.ctx.createGain();
      this.out.connect(this.ctx.destination);
      const noise = this.ctx.createBuffer(1, this.ctx.sampleRate / 2, this.ctx.sampleRate);
      const data = noise.getChannelData(0);
      for (let i = 0; i < data.length; i += 1) data[i] = Math.random() * 2 - 1;
      this.noise = noise;
      this.setMuted(this.muted);
    }
    this.ctx.resume();
  }

  setMuted(muted) {
    this.muted = muted;
    if (this.ctx) this.out.gain.value = muted ? 0 : this.volume;
  }

  play(name) {
    if (!this.ctx || this.muted) return;
    if (name === "shot") {
      this.burst({ type: "lowpass", from: 7000, to: 500, gain: 1, length: 0.22 });
      this.tone({ from: 170, to: 45, gain: 0.9, length: 0.14 });
    } else if (name === "magOut") {
      this.burst({ type: "bandpass", from: 2400, to: 1500, gain: 0.35, length: 0.05 });
    } else if (name === "magIn") {
      this.burst({ type: "bandpass", from: 1500, to: 900, gain: 0.6, length: 0.06 });
      this.tone({ from: 220, to: 120, gain: 0.25, length: 0.05 });
    } else if (name === "slide") {
      this.burst({ type: "bandpass", from: 3200, to: 1900, gain: 0.6, length: 0.07 });
    } else if (name === "empty") {
      this.burst({ type: "bandpass", from: 4200, to: 3800, gain: 0.3, length: 0.025 });
    } else if (name === "hit") {
      this.tone({ from: 1320, to: 1280, gain: 0.22, length: 0.25 });
    }
  }

  burst({ type, from, to, gain, length }) {
    const source = this.ctx.createBufferSource();
    source.buffer = this.noise;
    const filter = this.ctx.createBiquadFilter();
    filter.type = type;
    this.sweep(filter.frequency, from, to, length);
    source.connect(filter).connect(this.envelope(gain, length));
    source.start(0, Math.random() * 0.2, length);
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
