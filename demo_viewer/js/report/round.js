// The rules of one timed round: seconds, hits and the streak. No pictures and no sounds, only counting.

export class Round {
  constructor(seconds) {
    this.length = seconds * 1000;
    this.reset();
  }

  reset() {
    this.left = this.length;
    this.running = false; // the clock starts with the first shot
    this.hits = 0;
    this.shots = 0;
    this.streak = 0;
    this.best = 0;
  }

  shot(hit) {
    this.running = true;
    this.shots += 1;
    this.hits += hit ? 1 : 0;
    this.streak = hit ? this.streak + 1 : 0;
    this.best = Math.max(this.best, this.streak);
  }

  // Returns true at the moment the time runs out.
  tick(ms) {
    if (!this.running) return false;
    this.left = Math.max(0, this.left - ms);
    if (this.left) return false;
    this.running = false;
    return true;
  }

  get accuracy() {
    return this.shots ? Math.round((this.hits / this.shots) * 100) : 0;
  }
}
