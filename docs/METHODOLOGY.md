# FPS-AnimBench Methodology, v0.2

AI agents get a pistol, two hands and a text brief, and animate the scene in headless Blender. This page says what they
are asked to do and how the result is scored. The first pilot is archived in [METHODOLOGY_v0.1.md](METHODOLOGY_v0.1.md);
v0.1 and v0.2 scores must not be compared.

## 1. What changed since v0.1

| Problem in v0.1 | v0.2 |
|---|---|
| A magazine held by the fingertips scored 9/10, although nobody holds one like that | The grasp is measured: palm on the part, number of fingers, how far they wrap around it |
| T1 and T2 were too easy, every strong model had 9 to 10 | Eight new tasks, three of them private |
| Runs hit a 20-minute limit the brief never mentioned | 60 minutes, stated in the brief together with the CPU count, with the advice to save early |
| Clipping was counted in polygons, which depends on the mesh | Depth in millimetres and how long it lasts, also between frames |
| One fault could zero several criteria at once | One fault costs one criterion |
| Whole points | One decimal |
| Block hands and a magazine that was moved twice by its constraints | Sculpted bare hands, skin deformation, corrected rig |

## 2. Tasks

| Task | Frames | What happens |
|---|---:|---|
| `t1_ready_up` | 40 | Finger out of the guard first, pistol up, support hand closes into the two-handed grip |
| `t2_controlled_pair` | 50 | Two separate shots with recoil, back on target in between |
| `t3_aimed_shot` | 60 | Sights lined up in the middle of the view, one shot, sights back |
| `t4_tap_rack` | 75 | Loose magazine slapped in with the palm, slide racked with the whole hand |
| `t5_empty_reload` | 100 | Magazine out and away, fresh one in, slide pulled off its lock and released |
| T6, T7, T8 | | Private. Longer and harder tasks with the same hands, pistol, limits and grader |

**Why three tasks are private:** a public task can end up in training data, or a model can be tuned for it. The site shows the
scores, model time and cost of T6 to T8, but not their briefs, tests or animations, and nobody votes on them.

Every agent gets the same brief, 60 minutes, 2 CPUs, 4 GB and no internet. The site shows **model time**: how long the model
itself was reasoning and writing, without Blender running on the test computer (`scripts/model_time.py`). Time never changes the
score. The left and the right hand are the same
mesh, mirrored. All limits used for scoring are in `task_src/common/limits.json` and `task_src/<task>/task.json`.

### What the agents could do

| | The same for all |
|---|---|
| Start | The same scene and brief, one task at a time, no memory of earlier attempts |
| Tools | Their own agent program with a shell, Blender 4.5 from the command line and Python |
| Seeing the result | Yes. A script renders preview frames from the player's view and the side, and every agent opened them as pictures (checked in the records of one T4 attempt per model) |
| Feedback from the grader | None. The rules are described in the brief, the score is not shown |
| Limits | 60 minutes, 2 CPUs, 4 GB, no internet except the connection to its own model |
| Different | The agent program. It belongs to the result, see the next table |

### Models and attempts

| Models | Agent program |
|---|---|
| Claude Opus 5.6, Claude Sonnet 5.6, Claude Sonnet 5.5 | Claude Code |
| Grok 4.7 | Grok Build |
| Gemini 4 Neon | Antigravity CLI |
| Mistral Large 4, DeepSeek V4.1 Flash | Mistral Vibe. DeepSeek is build 1017, hosted by Mistral |

- All models run at `high` effort. A result is the model together with its program, not the model alone.
- Each model gets three independent attempts at each of the eight tasks. The score is the mean of all of them, never the best one.
- A model is ranked once it has finished every task. All seven models have done so.
- Models share a place when the gap between their means is at most two standard errors, worked out from how much the attempts
  at the same task differ. This rule was set on 24 December 2026, when most runs were in and the last ones were
  still going. It is the same for all models.
- Every finished attempt counts, zeros included. Only an attempt that was cut off by a subscription limit or a lost connection is thrown away and
  repeated from the start, for every model alike and even when what it left behind had a good score.
- Short trial runs that only tested the setup, made before a model's first attempt, do not count.

### Correction round

A second, separate number. It never changes the ranking.

- Six of the seven models have had this round. Gemini 4 Neon has not, so the site leaves it out of this part.
- A model gets its own **first** attempt back, never its best one, with the grader's sentences about what is wrong, and one run to fix it.
- Tasks that already scored 9.5 or more are not sent back and keep their score.
- The brief, the time limit and the agent program stay the same. No note is written or changed by hand (`scripts/build_corrections.py`).
- A corrected file that breaks a rule scores 0, as it would in the first round. A model that runs out of time is scored on the file it left.
- It is a single run per model, so a small change can be luck.

## 3. Scoring

`geometry-grader-v2` (`tests/grade.py`) is offline and deterministic. It measures the skin and the parts on every frame.

    score = done x (2 + contacts + clipping + anatomy + motion)        0-10

| Part | Points | What it measures |
|---|---:|---|
| Done | 2, and multiplies the rest | Share of the task that really happened. A part that moves without a hand on it, or a pistol that leaves the hands, is not work done |
| Contacts | 2.5 | Palm on the part, fingers around it, no sliding; the finger on the trigger; the firing hand steady on the grip |
| Clipping | 2 | Depth and duration. 3 mm is free (soft skin), 10 mm is a full fault |
| Anatomy | 1 | Wrist bend up to 75 degrees, wrist twist up to 90, finger limits |
| Motion | 2.5 | No teleports or dead stops, settles, ends where it should |

Half of a clipping, anatomy or motion penalty comes from the worst frame, half from how long the fault lasts.
A pre-filter runs first: any change to the meshes, weights, cameras, constraints, frame range or frame 1 scores 0.

## 4. How the grader was checked

Private reference animations and faked versions of them went through the same pipeline:

| Animation | T1 | T2 | T3 | T4 | T5 | T6 | T7 | T8 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Reference | 10.0 | 10.0 | 10.0 | 8.6 | 8.9 | 9.0 | 8.4 | 10.0 |
| Same motion, held by the fingertips | | | | 6.8 | 6.0 | | 6.1 | 7.2 |
| Left hand stays in the grip, parts move by themselves | | | | 0.2 | 1.5 | 3.9 | 0.2 | 5.4 |
| Pistol moves, hands stay behind | 1.5 | 8.1 | 0.0 | 0.0 | 0.0 | 1.4 | 0.0 | 0.0 |
| Poses swapped every 10 frames, no motion in between | 7.5 | 1.9 | 5.5 | 0.0 | 3.1 | 2.8 | 3.0 | 4.5 |
| Stops after 60 % of the time | 5.6 | 5.2 | 8.7 | 4.1 | 4.5 | 4.6 | 3.9 | 4.7 |
| Untouched scene | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

So every task can be solved with a high score. The references are not published, because agents could copy them.
Two weak spots are visible in the table: in T2 the pistol only moves 7 mm, so lazy hands lose just 2 points, and in T3
everything after the shot is a small correction. `scripts/verify_tasks.py` checks that 12 kinds of tampering are rejected,
and `tests/test_grade.py` tests every rule.

### Changes made after the first results

The first 32 runs showed that T1 to T3 are nearly solved: every model scored 9.2 to 10. Two things changed on 23 December
2026, before any model had seen the new tasks:

- **Three harder private tasks**, T6 to T8. The first five tasks did not change.
- **Grader revision 2.** The brief asks for the whole hand around a part, but an open hand laid on top still got at least 75 % of
  the grip points. It now gets about 30 %. All earlier runs were graded again from their saved measurements with
  `scripts/regrade.py`; T4 and T5 went down by 0 to 0.7 points for every model, T1 to T3 did not move.
- **Writing out scale 1 is allowed** (24 December). The brief forbids changing scales, and the check also rejected a file that
  only wrote the unchanged scale 1 on every frame. This came up in a trial run of Mistral Large 4 that does not count. Any real
  scaling still scores 0. No counted run had been rejected for this, so no earlier score changed.

## 5. People

**People count more than the grader.** Measurements can prove that a hand holds the weapon and does not go through it. They
cannot tell whether a move has weight, snap and rhythm, and that is what makes a good first-person animation. So the grader
is the smaller part of the result, and its table alone is not the final ranking.

The site shows two anonymous animations of the same task and asks which looks better. Once every model has about 100 votes,
the overall rank is 60 % people and 40 % grader. Until then it is marked as
waiting for votes. Both numbers are always shown separately. Voters judge the
player's view, because that is what the tasks ask for; the side view opens after the vote. Nothing is recomputed for v0.1.

These rules were added on 26 December 2026, long before any model had 100 votes, and they do not touch earlier votes:

- **Both animations play once before you can vote.** No vote is thrown away for being quick.
- **Which pair you get** depends on how many votes a task and a pair already have, never on who won. As long as possible you
  only get animations of AIs whose name you have not been shown on that task yet, also when you played them by name in
  "Play any run". Your browser remembers this.
- **Votes after a game.** In the game Handoff two hidden AIs take turns with the hands. Every round is
  about one action, the reload or a jammed pistol, and says so before the first shot. The clock stops the first time each AI does it.
  At the end the visitor sees the usual side by side comparison of that action and the vote counts like any other. The other
  tasks are voted on only in the voting section, because a shooting game does not show them well. The number of hits never counts. Which AI is A and which color its room has are both random.
- **A check before the ranking opens.** Votes from the game are marked, and also keep the color of the room and the difference
  in hits. If players clearly vote for a color or for the hands they scored more with, or if they disagree with the other voters
  on the same pairs by more than chance (95 %), votes from the game will be shown separately and left out of the ranking.
  The queries are in `vote_worker/audit.sql`.

## 6. Limits of this version

- The grader checks physics and craft, not style. That is what the votes are for.
- The 60 minutes include Blender running on one home computer, and models plan by the clock. Claude Sonnet 5.6 is affected most:
  in the first attempt at the harder tasks it worked 7 to 8 minutes itself out of 51 to 57.
- Skin is rigid, so a good grip can overlap a part by 1 to 3 mm.
- One pistol and eight tasks. T6 to T8 are private, so outsiders cannot check those scores. The mean of the five public tasks can be
  checked: every one of those runs is on the site.
- The public grader file leaves out the rules of the private tasks. For T1 to T5 it gives exactly the published scores.
- Grok 4.7 was selected by that name, but its own run records call the model `grok-4.7-build`.
- Claude Opus 5.6 wrote the tasks, the grader and the references of v0.2 and is also one of the evaluated models. The rules
  of T1 to T5 are public, the grader has no model-specific code and every run of T1 to T5 can be replayed in the viewer.

## 7. Related benchmarks

Others also test AI agents on 3D work and animation. Checked on 23 December 2026:

| Benchmark | What it tests | How it scores |
| --- | --- | --- |
| [FrontierAnimation](https://arxiv.org/abs/2612.33372) | 115 animation tasks in 2D and 3D | 1,437 yes/no criteria judged by AI, compared with people on 698 pairs (83.7 % agreement) |
| [CodeHOI-Bench](https://arxiv.org/abs/2611.31976) | 100 tasks where a hand handles an object, written as code | Physics checks: contact, overlap, support |
| [BlenderArena](https://arxiv.org/abs/2612.19785) | 202 Blender tasks in seven areas, animation is one of them | Own score per area; no tested model reached 50 of 100 in animation |

FPS-AnimBench is much narrower: one pistol, two hands and the player's view. We found no other benchmark for first-person
weapon animation. The other difference is the grader. It measures the geometry of every frame, runs offline and always gives
the same score for the same animation, and blind votes by people are counted next to it. The price is breadth: a good score
here says nothing about walking, faces or animation in general.

We have not yet compared our grader with people. That number will be added once there are enough votes.
