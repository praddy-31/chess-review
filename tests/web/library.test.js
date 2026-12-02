// node --test tests/web/*.test.js : the Library's filter (web/library.js), which takes all it needs (no install)
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
Object.assign(globalThis, require("../../web/util.js"), { VIEWS: {} });   // what library.js finds in the page
const { filterGames } = require("../../web/library.js");

const ALL = { q: "", outcome: "all", tc: "all", status: "all", side: "all", period: "all", oppMin: "", oppMax: "", fresh: false };
const NOW = Date.parse("2026-11-20T12:00:00Z");
// 1,000 games with every field the filters read
const GAMES = Array.from({ length: 1000 }, (_, i) => ({
  id: `g${i}`, white: "Me", black: i % 10 === 0 ? "Zoë_Grandmaster" : `rival${i}`,
  outcome: ["win", "loss", "draw", "unknown"][i % 4], tc_category: ["blitz", "rapid", "daily"][i % 3], me: i % 2 ? "Black" : "White",
  analysed: i % 5 === 0, played_at: new Date(NOW - i * 86400e3).toISOString(), opp_elo: i % 50 === 0 ? null : 800 + i,
  imported_at: i, opening: i % 8 === 0 ? "King's Indian Defense: Classical" : "Italian Game", eco: i % 8 === 0 ? "E90" : "C50",
  tags: i % 100 === 0 ? ["time-trouble"] : undefined,
}));
const ids = (f, ctx = {}) => filterGames(GAMES, { ...ALL, ...f }, { now: NOW, ...ctx }).map(g => g.id);
const want = keep => GAMES.filter((g, i) => keep(g, i)).map(g => g.id);

test("no filter keeps every game, in order, and changes nothing", () => {
  const before = JSON.stringify(GAMES);
  assert.deepEqual(ids({}), want(() => true));
  assert.equal(JSON.stringify(GAMES), before);
});

test("each filter, and filters together", () => {
  assert.deepEqual(ids({ outcome: "loss" }), want((g, i) => i % 4 === 1));
  assert.deepEqual(ids({ tc: "daily" }), want((g, i) => i % 3 === 2));
  assert.deepEqual(ids({ side: "Black" }), want((g, i) => i % 2 === 1));
  assert.deepEqual(ids({ status: "analysed" }), want((g, i) => i % 5 === 0));
  assert.deepEqual(ids({ status: "new" }), want((g, i) => i % 5 !== 0));
  assert.deepEqual(ids({ tag: "time-trouble" }), want((g, i) => i % 100 === 0));
  assert.deepEqual(ids({ outcome: "win", tc: "blitz", side: "White" }), want((g, i) => i % 12 === 0));
});

test("date: counted back from the time given, by day", () => {
  assert.deepEqual(ids({ period: "7" }), want((g, i) => i <= 7));
  assert.deepEqual(ids({ period: "7" }, { now: NOW + 5 * 86400e3 }), want((g, i) => i <= 2));
});

test("opponent rating: either end alone or both; a game without a rating only passes when neither is set", () => {
  assert.deepEqual(ids({ oppMin: "1700" }), want((g, i) => i >= 900 && i % 50 !== 0));
  assert.deepEqual(ids({ oppMax: "810" }), want((g, i) => i <= 10 && i % 50 !== 0));
  assert.deepEqual(ids({ oppMin: "900", oppMax: "902" }), ["g101", "g102"]);
  assert.equal(ids({}).includes("g50"), true);
});

test("new from last sync needs both the filter and the Sync's time", () => {
  assert.deepEqual(ids({ fresh: true }, { syncedAt: 990 }), want((g, i) => i >= 990));
  assert.equal(ids({ fresh: true }).length, 1000);
  assert.equal(ids({ fresh: false }, { syncedAt: 990 }).length, 1000);
});

test("search: every word, any order, case, accents, apostrophes and hyphens; tags and ECO; notes found by the engine", () => {
  const indian = want((g, i) => i % 8 === 0);
  for (const q of ["kings indian", "INDIAN king’s", "e90", "classical defense"]) assert.deepEqual(ids({ q }), indian, q);
  assert.deepEqual(ids({ q: "zoe grandmaster" }), want((g, i) => i % 10 === 0));
  assert.deepEqual(ids({ q: "time trouble" }), want((g, i) => i % 100 === 0));
  assert.deepEqual(ids({ q: "nothing like it" }), []);
  assert.deepEqual(ids({ q: "nothing like it", noteIds: new Set(["g3", "g7"]) }), ["g3", "g7"]);
  assert.deepEqual(ids({ q: "nothing like it", noteIds: new Set(["g3", "g7"]), side: "Black", outcome: "unknown" }), ["g3", "g7"]);
});
