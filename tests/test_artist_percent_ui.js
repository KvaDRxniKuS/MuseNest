/* The per-artist percent chip (0.5.63): percent of ELIGIBLE tracks on
 * disk — stop-listed ones leave the denominator; 100 % means everything
 * that passes the stop lists is downloaded. The chip renders from the
 * totals payload and refreshes in place via updateArtistPercentChips().
 *
 * Run: node tests/test_artist_percent_ui.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const APP_JS = path.join(__dirname, "..", "static", "app.js");
const src = fs.readFileSync(APP_JS, "utf8");

const sandbox = {
  document: {
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {},
    createElement: () => ({ style: {}, dataset: {}, appendChild() {} }),
    title: "",
  },
  console,
  setTimeout: () => 0,
  setInterval: () => 0,
  clearInterval: () => {},
  fetch: () => Promise.reject(new Error("no fetch")),
  alert: () => {},
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/", reload() {} },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(
  src + "\n;globalThis.__stat = (n) => _artistStat(n);" +
        "globalThis.__chip = (n) => _artistPercentChipHtml(n);" +
        "globalThis.__setLang = (l) => { currentLang = l; };" +
        "globalThis.__setTotals = (t) => { window.__totals = t; };",
  sandbox, { filename: "app.js" });

(async () => {
  sandbox.__setLang("RU");
  sandbox.__setTotals({
    total: 4, downloaded: 3, stoplist: 1, errors: 0, pending: 0,
    by_artist: {
      "Altare": { total: 4, downloaded: 3, stoplist: 1, errors: 0,
                  pending: 0, eligible: 3, percent: 100 },
      "FFH": { total: 2, downloaded: 1, stoplist: 0, errors: 1,
               pending: 0, eligible: 2, percent: 50 },
    },
  });

  // 1. percent math: stop-listed excluded, 100 % honored
  const alt = sandbox.__stat("Altare");
  assert.strictEqual(alt.percent, 100, "3 of 3 eligible = 100 %");
  assert.strictEqual(alt.eligible, 3, "stop-listed track left the pool");
  const ffh = sandbox.__stat("FFH");
  assert.strictEqual(ffh.percent, 50, "1 of 2 eligible = 50 %");

  // 2. the chip HTML carries the percent, the artist key and the tooltip
  const html = sandbox.__chip("FFH");
  assert.ok(html.includes("50%"), "chip shows the percent: " + html);
  assert.ok(html.includes("artist-percent-chip"), "chip class present");
  assert.ok(html.includes("data-artist=\"" +
            encodeURIComponent("FFH") + "\""), "artist key encoded");
  assert.ok(html.includes("Скачано 1 из 2"), "RU tooltip breakdown");
  assert.ok(sandbox.__chip("Altare").includes("100%"), "100 % shown");
  assert.ok(sandbox.__chip("Altare").includes("color:var(--accent)"),
            "100 % is highlighted green");
  assert.ok(!sandbox.__chip("FFH").includes("color:var(--accent)"),
            "50 % is not highlighted");

  // 3. unknown artist (no totals yet) renders an em dash, no crash
  const unknown = sandbox.__chip("Nobody");
  assert.ok(unknown.includes("—"), "missing stats render an em dash");
  assert.ok(!unknown.includes("undefined") && !unknown.includes("NaN"));

  // 4. empty totals -> no stats at all
  sandbox.__setTotals(null);
  assert.strictEqual(sandbox.__stat("Altare"), null);
  assert.ok(sandbox.__chip("Altare").includes("—"));
  console.log("ok  percent chip math, HTML and fallbacks");

  console.log("ALL OK");
})().catch(e => { console.error(e); process.exit(1); });
