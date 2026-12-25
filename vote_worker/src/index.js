// Vote server for the blind A/B duels. Cloudflare Worker + D1; setup steps are in README.md.
//   POST /vote       { round, duel, winner, side, ms, source, room, lead }  -> { counted, tally: { clipId: votes } }
//   GET  /standings?round=v0.1                -> { total, rows: [{ id, wins, duels }], pairs: { duel: votes } }

import { buildDuels, standings } from "../../demo_viewer/js/report/duels.js";

const SITE_DATA_TTL_MS = 5 * 60 * 1000;
const RECHECK_MS = 15 * 1000; // an unknown pair may just be newer than our copy of the site
let siteData = null; // { at, manifest, config, duels }, shared by requests of one running instance

// Valid pairs come from the published site, so a new model needs no change here.
async function loadSite(env, maxAgeMs = SITE_DATA_TTL_MS) {
  if (siteData && Date.now() - siteData.at < maxAgeMs) return siteData;
  const read = async (name) => {
    const resp = await fetch(`${env.SITE_URL}data/${name}`);
    if (!resp.ok) throw new Error(`${name}: HTTP ${resp.status}`);
    return resp.json();
  };
  const [manifest, config] = await Promise.all([read("runs_manifest.json"), read("report_config.json")]);
  siteData = { at: Date.now(), manifest, config, duels: buildDuels(manifest, config) };
  return siteData;
}

// One visitor for one day. The address itself is never stored: only this keyed hash, which changes
// every day and is erased by the nightly cleanup below. IPv6 users own a whole /64 block.
async function voterId(request, env) {
  if (!env.VOTER_SECRET) throw new Error("VOTER_SECRET is not set");
  const ip = request.headers.get("cf-connecting-ip") || "unknown";
  const network = ip.includes(":") ? ip.split(":").slice(0, 4).join(":") : ip;
  const encoder = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", encoder.encode(env.VOTER_SECRET), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const day = new Date().toISOString().slice(0, 10);
  const mac = await crypto.subtle.sign("HMAC", key, encoder.encode(`${day}|${network}`));
  return [...new Uint8Array(mac)].slice(0, 16).map((b) => b.toString(16).padStart(2, "0")).join("");
}

// How the vote was made. It never decides whether a vote counts; anything unexpected is stored as empty.
function voteDetails({ side, ms, source, room, lead }) {
  return [
    ["A", "B"].includes(side) ? side : null,
    Number.isFinite(ms) && ms >= 0 ? Math.min(Math.round(ms), 3600000) : null,
    ["pairs", "game"].includes(source) ? source : null,
    typeof room === "string" && /^[a-z]{1,16}$/.test(room) ? room : null,
    Number.isInteger(lead) && Math.abs(lead) < 1000 ? lead : null,
  ];
}

async function postVote(request, env) {
  const body = await request.json().catch(() => null);
  const find = ({ config, duels }) => {
    const duel = body?.round === config.arena?.round ? duels.get(body?.duel) : null;
    const clip = duel?.clips.find((c) => c.id === body.winner);
    return clip && { duel, clip };
  };
  const match = find(await loadSite(env)) || find(await loadSite(env, RECHECK_MS));
  if (!match) return [400, { error: "Unknown pair" }];
  const { duel, clip } = match;
  const loser = duel.clips.find((c) => c !== clip);
  const voter = await voterId(request, env);

  // Both limits are checked in the same statement as the insert, so parallel requests cannot pass them.
  // The tallies table is updated by a trigger (schema.sql).
  const insert = await env.DB.prepare(
    `INSERT INTO votes (round, duel, winner, loser, voter, side, ms, source, room, lead)
     SELECT ?1, ?2, ?3, ?4, ?5, ?8, ?9, ?10, ?11, ?12
     WHERE (SELECT COUNT(*) FROM votes WHERE voter = ?5) < ?6
       AND (SELECT COUNT(*) FROM votes WHERE voter = ?5 AND round = ?1 AND duel = ?2) < ?7`
  )
    .bind(body.round, duel.key, clip.id, loser.id, voter, Number(env.MAX_VOTES_PER_DAY), Number(env.MAX_VOTES_PER_PAIR), ...voteDetails(body))
    .run();
  const { results } = await env.DB.prepare("SELECT winner, n FROM tallies WHERE round = ? AND duel = ?").bind(body.round, duel.key).all();
  return [200, { counted: insert.meta.changes > 0, tally: Object.fromEntries(results.map((r) => [r.winner, r.n])) }];
}

async function getStandings(url, env) {
  const { manifest } = await loadSite(env);
  const { results } = await env.DB.prepare("SELECT duel, winner, loser, n FROM tallies WHERE round = ?").bind(url.searchParams.get("round") || "").all();
  const pairs = {}; // the page offers the pairs with the fewest votes first
  for (const { duel, n } of results) pairs[duel] = (pairs[duel] || 0) + n;
  return [200, { total: results.reduce((sum, r) => sum + r.n, 0), rows: standings(results, manifest), pairs }];
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const origin = request.headers.get("origin");
    const allowed = env.ALLOWED_ORIGINS.split(",").map((o) => o.trim()).includes(origin);
    const headers = { "content-type": "application/json", vary: "origin" };
    if (allowed) headers["access-control-allow-origin"] = origin;
    const reply = ([status, data]) => new Response(status === 204 ? null : JSON.stringify(data), { status, headers });

    if (request.method === "OPTIONS") {
      headers["access-control-allow-methods"] = "GET, POST";
      headers["access-control-allow-headers"] = "content-type";
      headers["access-control-max-age"] = "86400";
      return reply([204]);
    }
    try {
      if (request.method === "POST" && url.pathname === "/vote") {
        return reply(allowed ? await postVote(request, env) : [403, { error: "Votes are accepted from the site only" }]);
      }
      if (request.method === "GET" && url.pathname === "/standings") return reply(await getStandings(url, env));
      return reply([404, { error: "Not found" }]);
    } catch (err) {
      console.error(err);
      return reply([500, { error: "Vote server error" }]);
    }
  },

  // Nightly: forget who voted, keep the votes. A hash is only needed on the day it was made.
  async scheduled(event, env) {
    await env.DB.prepare("UPDATE votes SET voter = NULL WHERE voter IS NOT NULL AND created_at < datetime('now', '-1 day')").run();
  },
};
