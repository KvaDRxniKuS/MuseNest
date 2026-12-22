/* ⚓ Свой источник для трека (0.5.79): pin-пилюля в строке трека,
 * ⚓-вариант 🔗-пилюли для закреплённого источника, pinTrack(): prompt →
 * POST /api/track/pin_source, Cancel без действия, пусто = снять,
 * ошибка сервера доходит до пользователя.
 *
 * Run: node tests/test_track_pin_ui.js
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
    getElementById: () => null, querySelector: () => null,
    querySelectorAll: () => [], addEventListener: () => {},
    createElement: () => ({ style: {}, dataset: {}, appendChild() {} }),
    title: "",
  },
  console, setTimeout: () => 0, setInterval: () => 0, clearInterval: () => {},
  fetch: () => Promise.reject(new Error("no fetch")), alert: (m) => { sandbox._alert = m; },
  prompt: () => null,
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/", reload() {} },
};
sandbox.window = sandbox; sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src + "\n;globalThis.__pill = (t) => _trackSourcePillHtml(t);" +
  "globalThis.__setLang = (l) => { currentLang = l; };" +
  "globalThis.__pin = pinTrack;", sandbox, { filename: "app.js" });

let passed = 0;
const ok = (m) => { passed++; console.log("ok ", m); };

(async () => {
  sandbox.__setLang("RU");

  // 1. pinned track → blue ⚓ pill pointing at the pinned url
  sandbox.__setLang("RU");
  const pinned = sandbox.__pill({
    pinned_url: "https://www.youtube.com/watch?v=EXACTVID001",
    pinned_source: "youtube", source_url: "https://www.youtube.com/watch?v=EXACTVID001",
    source: "youtube" });
  assert(pinned.includes("⚓"), "anchor icon for a pinned source");
  assert(pinned.includes("https://www.youtube.com/watch?v=EXACTVID001"));
  assert(pinned.includes("rgba(56,189,248"), "blue styling when pinned");
  assert(pinned.includes("Свой источник"), "RU title mentions the pin");
  ok("pinned source pill: anchor + pinned url + blue");

  // 2. non-pinned pill is unchanged (link icon, purple)
  const plain = sandbox.__pill({ source_url: "https://zvuk.com/track/555",
                                 source: "zvuk" });
  assert(!plain.includes("⚓"), "no anchor for the regular pill");
  assert(plain.includes("rgba(139,92,246"), "purple for the regular pill");
  assert(plain.includes("zvuk.com/track/555"));
  ok("non-pinned pill unchanged");

  // 3. no links at all → empty (never a dead pill)
  assert.strictEqual(sandbox.__pill({}), "");
  ok("no source/pin → no pill");

  // 4. pin pill exists in the track row markup
  assert(/class="pin-pill" onclick="pinTrack\('\$\{esc\(trkId\)\}'/.test(src),
         "the track row carries the pin pill with the track id");
  assert(src.includes("async function pinTrack("), "pinTrack defined");
  ok("pin pill wired into the track row");

  // 5. Cancel (null) does nothing
  let seen = null;
  sandbox.prompt = () => null;
  sandbox.fetch = (url, opts) => { seen = { url, body: JSON.parse(opts.body) };
    return Promise.resolve({ json: () => Promise.resolve({ ok: true }) }); };
  await sandbox.__pin("sp-1", "");
  assert.strictEqual(seen, null, "Cancel must not touch the server");
  ok("prompt Cancel is a no-op");

  // 6. a pasted link posts track_id + url and refreshes the tree
  sandbox.prompt = () => " https://youtu.be/dQw4w9WgXcQ ";
  let libReloaded = false;
  sandbox.loadLibrary = () => { libReloaded = true; };
  sandbox.showLibStatus = () => {};
  await sandbox.__pin("zvuk-555", "");
  assert.strictEqual(seen.url, "/api/track/pin_source");
  assert.deepStrictEqual(seen.body,
    { track_id: "zvuk-555", url: "https://youtu.be/dQw4w9WgXcQ" });
  assert(libReloaded, "the tree reloads after pinning");
  ok("pin posts the normalized link and reloads");

  // 7. empty input clears (url: null) with a status message
  sandbox.prompt = () => "   ";
  seen = null;
  await sandbox.__pin("zvuk-555", "https://old");
  assert.deepStrictEqual(seen.body, { track_id: "zvuk-555", url: null });
  ok("empty input clears the pin (url null)");

  // 8. a server error is surfaced
  sandbox.prompt = () => "hello";
  sandbox.fetch = () => Promise.resolve({ json: () => Promise.resolve({
    ok: false, message: "Не распознал ссылку — нужна YouTube или Zvuk" }) });
  await sandbox.__pin("sp-1", "");
  assert(sandbox._alert && sandbox._alert.includes("Не распознал"));
  ok("server refusal reaches the user");

  console.log(passed + " passed");
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
