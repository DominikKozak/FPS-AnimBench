# Vote server

Counts the blind A/B votes from the site. It runs on Cloudflare's free plan (Workers + D1).
Without it the voting still works, but votes stay in the visitor's browser and are not counted.

## Setup (once)

Needs a free Cloudflare account and Node.js. Run in this folder:

```sh
npx wrangler login                                                   # opens the browser, click Allow
npx wrangler d1 create fps-animbench-votes                           # copy database_id into wrangler.toml
npx wrangler d1 execute fps-animbench-votes --remote --file schema.sql
npx wrangler deploy                                                  # prints the server's address
npx wrangler secret put VOTER_SECRET                                 # paste any long random text
```

Then put the printed address into `demo_viewer/data/report_config.json` -> `arena.endpoint` and publish the site.

## What you can change

| What | Where |
|---|---|
| Vote limits, site address | `wrangler.toml` -> `[vars]` |
| Round, task weights, playback speed, framing, when the ranking appears | `demo_viewer/data/report_config.json` -> `arena` |
| Which clips can meet | `demo_viewer/js/report/duels.js`, shared by the site and this server |

Change `arena.round` whenever the animations change (new hands, new tasks). Old votes stay stored under the old round.

## Rules

- A pair is two configurations on the same task. Each configuration is represented by its first attempt that passed
  the integrity checks.
- Votes never change the grader's score.
- No names, cookies or addresses are stored. To limit repeated votes the server keeps a keyed hash of the network
  address that changes daily and is erased by the nightly job.
- Each vote also keeps which picture was clicked (A or B), how long the pair was on screen and whether the visitor came from
  the game. Votes from the game also keep the color of the winner's room and the difference in hits. This says nothing about the
  person. It shows careless clicking, and whether players vote for a color or for the hands they scored more with.
- The limits stop casual ballot stuffing, not a determined attacker with many addresses. If that happens, add
  [Cloudflare Turnstile](https://developers.cloudflare.com/turnstile/), also free.

## Try it locally

```sh
npx wrangler d1 execute fps-animbench-votes --local --file schema.sql
npx wrangler dev --port 8799 --var VOTER_SECRET:test --var ALLOWED_ORIGINS:http://localhost:8791
```
Set `arena.endpoint` to `http://localhost:8799` while testing, and empty it again before publishing.

A database made before 26 December 2026 needs `migrations/2026-12-vote-details.sql` once, before the new server is deployed.

Check the votes from the game before the ranking opens. `audit.sql` prints the share of A, of each room and of the hands with
more hits, and the same pairs judged in the game and outside it:
`npx wrangler d1 execute fps-animbench-votes --remote --file audit.sql`.

Read the totals: `npx wrangler d1 execute fps-animbench-votes --remote --command "SELECT * FROM tallies ORDER BY n DESC"`.
