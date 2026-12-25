// The vote inside the game: right after a blind round both animations play side by side in the same frame, one click votes,
// the names appear and the next round is one click away. An ordinary vote, counted by the voting section (arena.js).

import { tallyText, verdictText } from "./arena.js";
import { DuelBox } from "./duel-box.js";
import { canShareFiles, copyPicture, drawShareCard, leavesRoom, savePicture, toBlob } from "./share-card.js";

const $ = (id) => document.getElementById(id);

export class GameVote {
  // onNext(ev) starts the next round, share: report_config.json -> try_it.share
  constructor({ arena, share, onNext }) {
    this.arena = arena;
    this.share = share;
    this.onNext = onNext;
    this.open = false;
    this.onScreen = false;
    this.root = $("judge");
    this.box = new DuelBox($("judge-duel"), arena.settings, { name: "judge", onVote: (side) => this.vote(side) });
    $("judge-skip").addEventListener("click", (ev) => {
      this.game.finished = true;
      this.next(ev);
    });
    $("judge-next").addEventListener("click", (ev) => this.next(ev));
    $("judge-share").addEventListener("click", () => this.toggleShare(true));
    $("share-back").addEventListener("click", () => this.toggleShare(false));
    $("share-copy").addEventListener("click", async () => {
      const copied = await copyPicture(this.blob);
      this.note(copied ? "Copied. Paste it anywhere." : "Your browser does not allow copying. Save it instead.");
    });
    $("share-save").addEventListener("click", () => savePicture(this.blob, this.file));
    $("share-post").addEventListener("click", () => this.post());
    window.addEventListener("keydown", (ev) => this.onKey(ev), true); // before the other keys of the page
  }

  // Is the frame of the game on screen? The animations and the time only run then.
  setVisible(on) {
    this.onScreen = on;
    this.box.visible = on && this.open;
  }

  // round: { hits, length }, line: text next to the score, question: what the vote is about
  show({ game, duel, round, line, question }) {
    this.game = game;
    this.duel = duel;
    this.round = { hits: round.hits, seconds: round.length / 1000, shots: [...game.shots], byAi: [...game.hits] };
    this.blob = null;
    this.open = true;
    this.root.hidden = false;
    document.body.classList.add("is-playing"); // hides the vote bar on phones, it would cover the buttons
    this.root.dataset.step = "vote";
    $("judge-sharing").hidden = true;
    $("judge-share").disabled = true;
    $("judge-hits").textContent = String(round.hits);
    $("judge-line").textContent = line;
    $("judge-task").textContent = question;
    this.setVisible(this.onScreen);
    return this.box.show(duel.tier, this.arena.runs(duel));
  }

  close() {
    this.open = false;
    document.body.classList.remove("is-playing");
    this.root.hidden = true;
    this.box.close();
    this.setVisible(this.onScreen);
  }

  next(ev) {
    this.close();
    this.onNext(ev);
  }

  async vote(side) {
    const { game, duel, round } = this;
    const i = side === "left" ? 0 : 1;
    const other = side === "left" ? "right" : "left";
    const { agreed, names, result } = this.arena.castVote(this.box, duel, side, {
      source: "game",
      room: game.rooms[i].name,
      lead: round.byAi[i] - round.byAi[1 - i],
    });
    this.root.dataset.step = "done";
    $("judge-task").textContent = `${round.byAi[0]} with ${names.left.short}, ${round.byAi[1]} with ${names.right.short}`;
    $("judge-verdict").textContent = verdictText(agreed, names);
    $("judge-tally").textContent = "";
    $("judge-next").focus({ preventScroll: true });
    game.reveal();
    const counted = await result;
    if (this.duel !== duel || !this.open) return;
    this.box.renderShares(counted.share);
    $("judge-tally").textContent = tallyText(counted);
    let fact = agreed === null ? "" : agreed ? "The grader agrees" : "The grader disagrees";
    if (counted.share && counted.total >= (Number(this.share.fact_from) || 5)) fact = `${counted.share[side]}% of ${counted.total} voters agree`;
    await this.makeCard({ side, other, names, fact }).catch((err) => console.warn("[try] Could not make the picture:", err));
  }

  // ---------- Sharing ----------

  async makeCard({ side, other, names, fact }) {
    const { duel, round, share } = this;
    const i = side === "left" ? 0 : 1;
    const { moment = 0.5, zoom = 1.3, x = 0, y = 0 } = share.hands[duel.tier] || {};
    let picture;
    for (let down = 0; down < 0.4; down += 0.05) { // every AI holds the pistol elsewhere: lower the hands until the names are free
      picture = this.box.sides[side].capture(1200, 675, moment, { zoom, shift: { x, y: y + down } });
      if (leavesRoom(picture)) break;
    }
    const canvas = await drawShareCard({
      hits: round.hits,
      seconds: round.seconds,
      shots: round.shots,
      pickedSide: i,
      picked: { label: names[side].short, icon: names[side].icon, hits: round.byAi[i] },
      other: { label: names[other].short, hits: round.byAi[1 - i] },
      picture,
      fact,
      challenge: share.challenge,
      address: share.address,
    });
    const blob = await toBlob(canvas);
    if (this.round !== round) return;
    this.blob = blob;
    this.file = `fps-animbench-${round.hits}-hits.png`;
    this.text = share.text
      .replace("{hits}", round.hits)
      .replace("{seconds}", round.seconds)
      .replace("{picked}", names[side].short)
      .replace("{other}", names[other].short);
    URL.revokeObjectURL($("share-picture").src);
    $("share-picture").src = URL.createObjectURL(blob);
    $("judge-share").disabled = false;
  }

  async toggleShare(on) {
    if (on && !this.blob) return;
    if (on && canShareFiles()) {
      const files = [new File([this.blob], this.file, { type: "image/png" })];
      await navigator.share({ files, text: `${this.text} ${this.share.url}` }).catch(() => {});
      return;
    }
    $("judge-sharing").hidden = !on;
    this.note(on ? this.share.note : "");
  }

  note(text) {
    $("share-note").textContent = text;
  }

  // X cannot take a picture from a link, so it goes to the clipboard first.
  async post() {
    const copied = await copyPicture(this.blob);
    this.note(copied ? "The picture is copied. Paste it into the post (Ctrl+V)." : "Save the picture and add it to the post.");
    const url = new URL(this.share.post_url);
    url.searchParams.set("text", this.text);
    url.searchParams.set("url", this.share.url);
    window.open(url, "_blank", "noopener");
  }

  onKey(ev) {
    if (!this.open || !this.onScreen || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    const key = ev.key.toLowerCase();
    if (key === "escape" && !$("judge-sharing").hidden) this.toggleShare(false);
    else if (key !== "a" && key !== "b") return;
    else if (this.box.phase === "voting") this.vote(key === "a" ? "left" : "right");
    ev.preventDefault();
    ev.stopImmediatePropagation();
  }
}
