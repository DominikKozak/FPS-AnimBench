// Where votes go. The browser always remembers which pairs this visitor judged; with
// report_config.json -> arena.endpoint set, each vote is also sent to the vote server.

const TIMEOUT_MS = 6000;

export class VoteStore {
  constructor({ endpoint, round }) {
    this.endpoint = (endpoint || "").replace(/\/+$/, "");
    this.round = round;
    this.storageKey = `fpsbench.votes.${round}`;
    this.votes = this.read(); // [{ key, winner, agreed }], agreed is null when the grader sees a tie
  }

  get isShared() {
    return Boolean(this.endpoint);
  }

  get judged() {
    return new Set(this.votes.map((v) => v.key));
  }

  read() {
    try {
      const list = JSON.parse(window.localStorage.getItem(this.storageKey) || "[]");
      return Array.isArray(list) ? list : [];
    } catch {
      return [];
    }
  }

  write() {
    try {
      window.localStorage.setItem(this.storageKey, JSON.stringify(this.votes));
    } catch {
      /* storage unavailable (private mode): the visitor may simply see a pair twice */
    }
  }

  reset() {
    this.votes = [];
    this.write();
  }

  async request(path, init = {}) {
    const resp = await fetch(this.endpoint + path, { ...init, signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (!resp.ok) throw new Error(`Vote server answered ${resp.status}`);
    return resp.json();
  }

  // Resolves to { status, tally }: status "local" | "counted" | "repeat" | "failed",
  // tally { [clipId]: votes } for this pair, or null when it is not known.
  // `details` { side, ms, source, room, lead } only help to spot careless clicking and to check the votes from the game.
  async submit({ duel, winner, agreed, ...details }) {
    this.votes.push({ key: duel.key, winner, agreed });
    this.write();
    if (!this.isShared) return { status: "local", tally: null };
    try {
      const body = JSON.stringify({ round: this.round, duel: duel.key, winner, ...details });
      const res = await this.request("/vote", { method: "POST", headers: { "content-type": "application/json" }, body });
      return { status: res.counted ? "counted" : "repeat", tally: res.tally || null };
    } catch (err) {
      console.warn("[arena] Vote was not saved:", err);
      return { status: "failed", tally: null };
    }
  }

  // { total, rows: [{ id, wins, duels }], pairs: { key: votes } } over all visitors, or null.
  async standings() {
    if (!this.isShared) return null;
    try {
      return await this.request(`/standings?round=${encodeURIComponent(this.round)}`);
    } catch (err) {
      console.warn("[arena] Standings unavailable:", err);
      return null;
    }
  }
}
