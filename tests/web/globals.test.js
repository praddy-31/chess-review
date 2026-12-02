// node --test tests/web/*.test.js : the page's scripts share one global scope, so two files must not declare
// the same name (a second const throws on load; a second function silently replaces the first).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const WEB = path.join(__dirname, "../../web");
const scripts = [...fs.readFileSync(path.join(WEB, "index.html"), "utf8").matchAll(/<script src="([^"]+)"/g)].map(m => m[1]);

test("the scripts compile together, in the order index.html loads them", () => {
  assert.ok(scripts.length > 5, `scripts found in index.html: ${scripts}`);
  const all = scripts.map(f => fs.readFileSync(path.join(WEB, f), "utf8")).join("\n;\n");
  assert.doesNotThrow(() => new vm.Script(all));
});

test("no top-level name is declared in two files", () => {
  const seen = {};
  for (const f of scripts)
    for (const m of fs.readFileSync(path.join(WEB, f), "utf8").matchAll(/^(?:async +)?(?:function\*?|const|let|var|class) +([A-Za-z_$][\w$]*)/gm))
      (seen[m[1]] ||= new Set()).add(f);
  const twice = Object.entries(seen).filter(([, fs]) => fs.size > 1).map(([n, fs]) => `${n}: ${[...fs].join(", ")}`);
  assert.deepEqual(twice, []);
});
