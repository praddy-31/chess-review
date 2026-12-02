// node --test tests/web/*.test.js : the pure helpers in web/util.js (no install)
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const u = require("../../web/util.js");

test("esc: hostile text cannot open a tag or leave an attribute", () => {
  assert.equal(u.esc(`<img src=x onerror="a('b')">&`), "&lt;img src=x onerror=&quot;a(&#39;b&#39;)&quot;&gt;&amp;");
  for (const s of ["</textarea><script>1</script>", `" autofocus onfocus="1`, "' onclick='1", "&lt;b&gt;"]) {
    assert.doesNotMatch(u.esc(s), /[<>"']/);
    assert.doesNotMatch(u.esc(s), /&(?!(amp|lt|gt|quot|#39);)/);
  }
  assert.deepEqual([u.esc(null), u.esc(undefined), u.esc(0), u.esc(false)], ["", "", "0", "false"]);
});

test("cap, normSearch, opName", () => {
  assert.deepEqual([u.cap("rapid"), u.cap(""), u.cap(null)], ["Rapid", "", null]);
  for (const s of ["King's Indian", "king’s-indian", "  KINGS   INDIAN "]) assert.equal(u.normSearch(s), "kings indian");
  assert.equal(u.normSearch("Grünfeld: Exchange (B12)"), "grunfeld exchange b12");
  assert.equal(u.normSearch(undefined), "");
  assert.deepEqual([u.opName("B12 Caro-Kann"), u.opName("Caro-Kann"), u.opName(null)], ["Caro-Kann", "Caro-Kann", ""]);
});

test("time formatters, which differ on purpose", () => {
  assert.deepEqual(["600", "600+5", "90+2", "30", "180+0", "1/86400", "", null].map(u.fmtTC),
    ["10+0", "10+5", "1.5+2", "30s+0", "3+0", "1/86400", "—", "—"]);
  assert.deepEqual([u.fmtClock(null), u.fmtClock(0), u.fmtClock(59.9), u.fmtClock(605.4)], ["", "0:00", "0:59", "10:05"]);
  assert.deepEqual([u.fmtS(0), u.fmtS(7.6), u.fmtS(60), u.fmtS(125.4)], ["0 s", "8 s", "1:00", "2:05"]);
  assert.deepEqual([u.plFmt(-3), u.plFmt(9.44), u.plFmt(10), u.plFmt(185.9)], ["0:00.0", "0:09.4", "0:10", "3:05"]);
  const now = Date.now() / 1000;
  assert.deepEqual([10, 200, 7200].map(s => u.ago(now - s)), ["just now", "3 min ago", "2 h ago"]);
  assert.deepEqual([u.whenTxt(now - 5), u.whenTxt(now + 600)], ["now", "in 10 min"]);
  assert.match(u.whenTxt(now + 7200), /^at \d/);
});

test("percentages and evals", () => {
  assert.deepEqual([u.pct(null), u.pct(0), u.pct(41.5)], ["—", "0%", "41.5%"]);
  assert.deepEqual([u.jobPct({ done: 0, total: 0 }), u.jobPct({ done: 1, total: 3 }), u.jobPct({})], [0, 33, 0]);
  assert.deepEqual([u.signed(null), u.signed(0), u.signed(3), u.signed(-2.5)], ["", "±0", "+3", "−2.5"]);
  assert.deepEqual([u.evalTxt(null), u.evalTxt(0), u.evalTxt(1.5), u.evalTxt(-0.333)], ["", "0.00", "+1.50", "−0.33"]);
  assert.deepEqual([{ cp: 0 }, { cp: 150 }, { cp: -20 }, { mate: 3 }, { mate: -2 }].map(u.evalStr), ["0.00", "+1.50", "−0.20", "#3", "#-2"]);
  assert.deepEqual([{ cp: 150 }, {}, { mate: 3 }, { mate: -2 }].map(u.evalWhite), [1.5, 0, 99, -99]);
});

// engine/chess_analysis.win_percent(cp, None), to 9 decimals; it clamps cp to ±1000
const WIN = [[-1500, 2.455256366], [-1200, 2.455256366], [-1001, 2.455256366], [-1000, 2.455256366], [-999, 2.464090305],
  [-800, 4.994184358], [-500, 13.692834003], [-300, 24.887449906], [-150, 36.532817385], [-100, 40.897410281], [-50, 45.41035624],
  [-10, 49.079583987], [-1, 49.907948104], [0, 50], [1, 50.092051896], [10, 50.920416013], [50, 54.58964376], [100, 59.102589719],
  [150, 63.467182615], [300, 75.112550094], [500, 86.307165997], [800, 95.005815642], [999, 97.535909695], [1000, 97.544743634],
  [1001, 97.544743634], [1200, 97.544743634], [1500, 97.544743634]];

test("winPct agrees with the engine's win_percent", () => {
  for (const [cp, want] of WIN) {
    const got = u.winPct(cp / 100);
    assert.ok(Math.abs(got - want) < 1e-8, `cp ${cp}: ${got} != ${want}`);
  }
  for (let cp = -1500; cp <= 1500; cp++)   // and every value in between, by the engine's formula
    assert.ok(Math.abs(u.winPct(cp / 100) - (50 + 50 * (2 / (1 + Math.exp(-0.00368208 * Math.max(-1000, Math.min(1000, cp)))) - 1))) < 1e-8, `cp ${cp}`);
  // a mate is 100 or 0 in the engine; the page's ±99 pawns for a live mate come to the same
  assert.ok(Math.abs(u.winPct(u.evalWhite({ mate: 1 })) - 100) < 1e-9);
  assert.ok(Math.abs(u.winPct(u.evalWhite({ mate: -5 }))) < 1e-9);
});

test("move numbers", () => {
  const w = "8/8/8/8/8/8/8/8 w - - 0 12", b = "8/8/8/8/8/8/8/8 b - - 0 12";
  assert.deepEqual([u.turnOf(w), u.turnOf(b), u.moveNo(w), u.moveNo("8/8/8/8/8/8/8/8 w - -")], ["White", "Black", 12, 1]);
  assert.deepEqual([u.labelFrom(w), u.labelFrom(b)], ["12.", "12..."]);
  assert.equal(u.sanLine(["e4", "e5", "Nf3"]), "1.e4 e5 2.Nf3");
  assert.equal(u.sanLine(["e5", "Nf3", "Nc6"], 1), "1...e5 2.Nf3 Nc6");
});
