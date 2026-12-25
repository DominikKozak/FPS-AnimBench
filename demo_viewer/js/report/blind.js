// One blind game: two hidden AIs take turns with the hands, each in a room of its own color, and the other one takes
// over after every reload or cleared jam. Only bookkeeping: what the round is about, who plays, which room belongs to it
// and who made which hits. Settings: report_config.json -> try_it.blind.

export const LETTERS = ["A", "B"];

export class BlindGame {
  // `action` is what the player watches and votes on, `rules` its entry in try_it.blind.actions,
  // `kits` are the animations of A and B, `rooms` the papers of A and B: [{ index, name }].
  constructor({ duel, action, rules, kits, rooms }) {
    this.duel = duel; // the pair to vote on after the round
    this.action = action;
    this.rules = rules;
    this.kits = kits;
    this.rooms = rooms;
    this.finished = false; // judged or skipped: the next round gets a new pair
    this.reset();
  }

  reset() {
    this.turn = 0;
    this.hits = [0, 0];
    this.shots = []; // [{ side, hit }] in order, for the picture to share
  }

  get side() {
    return this.turn % 2;
  }

  get letter() {
    return LETTERS[this.side];
  }

  get kit() {
    return this.kits[this.side];
  }

  get room() {
    return this.rooms[this.side];
  }

  get names() {
    return this.kits.map((kit) => kit.model.name);
  }

  // One of the texts of this kind of round.
  text(name) {
    return (this.rules[name] || "").replace("{hands}", this.letter);
  }

  next() {
    this.turn += 1;
  }

  shot(hit) {
    this.shots.push({ side: this.side, hit });
    if (hit) this.hits[this.side] += 1;
  }
}
