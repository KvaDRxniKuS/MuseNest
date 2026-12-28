/* Группировка «скачанных треков» по артистам (0.5.86): заголовок
 * «🎤 Артист» + счётчик треков; группы по свежести последней скачки
 * (активный артист сверху), треки внутри группы по дате (свежие
 * сверху); пустой список — без заголовков; имя экранируется.
 *
 * Run: node tests/test_tracks_grouped_ui.js
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

const tbody = { innerHTML: "" };
const sandbox = {
  document: {
    getElementById: () => null,
    querySelector: (sel) => (sel === "#tracksTable tbody" ? tbody : null),
    querySelectorAll: () => [], addEventListener: () => {},
    createElement: () => ({ style: {} }), title: "",
  },
  console, setTimeout: () => 0, setInterval: () => 0, clearInterval: () => {},
  fetch: () => Promise.reject(new Error("no fetch")), alert: () => {},
  prompt: () => null, navigator: {},
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/", reload() {} },
  loadedTranslations: {},
};
sandbox.window = sandbox; sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src + "\n;globalThis.__poll = pollTracks;" +
  "globalThis.__lang = (l) => { currentLang = l; };",
  sandbox, { filename: "app.js" });
const feed = (data) => {
  sandbox.fetch = () => Promise.resolve({ json: () => Promise.resolve(data) });
};

let passed = 0;
const ok = (m) => { passed++; console.log("ok ", m); };

(async () => {
  sandbox.__lang("RU");

  // 1. interleaved artists → grouped; groups by latest; tracks by date
  feed([
    { artist: "Bullet for My Valentine", track: "The Poison",
      downloaded_at: "2026-12-21T13:38:35" },
    { artist: "Airfox", track: "FUNK MFC",
      downloaded_at: "2026-12-28T13:50:59" },
    { artist: "Bullet for My Valentine", track: "Room 409",
      downloaded_at: "2026-12-21T14:10:50" },
    { artist: "Altare", track: "Impulse II",
      downloaded_at: "2026-12-20T01:43:37" },
  ]);
  await sandbox.__poll();
  const h = tbody.innerHTML;
  const hdr = (name) => h.indexOf("🎤 " + name);
  assert(hdr("Airfox") !== -1 && hdr("Bullet for My Valentine") !== -1 &&
         hdr("Altare") !== -1, "one header per artist");
  assert((h.match(/track-artist-row/g) || []).length === 3,
         "exactly 3 group headers");
  assert(hdr("Airfox") < hdr("Bullet for My Valentine") &&
         hdr("Bullet for My Valentine") < hdr("Altare"),
         "groups ordered by latest download: Airfox (28.12) first, " +
         "Altare (20.12) last");
  assert(h.indexOf("Room 409") < h.indexOf("The Poison"),
         "inside a group: newer track first");
  assert(h.indexOf("FUNK MFC") < hdr("Bullet for My Valentine"),
         "Airfox's track stays inside its group");
  assert(h.includes(">2</span>"), "per-artist track count shown");
  ok("3 headers, groups by freshness, tracks by date, counts");

  // 2. empty list → no headers
  feed([]);
  await sandbox.__poll();
  assert(!tbody.innerHTML.includes("track-artist-row"),
         "no headers without tracks");
  ok("empty list renders no headers");

  // 3. artist names are escaped
  feed([{ artist: "<x & co>", track: "T",
                    downloaded_at: "2026-12-20T00:00:00" }]);
  await sandbox.__poll();
  assert(!tbody.innerHTML.includes("<x & co>"), "artist is escaped");
  assert(tbody.innerHTML.includes("&lt;x &amp; co&gt;"));
  ok("artist name is escaped in the header");

  // 4. missing artist → «—» group, no crash
  feed([{ artist: "", track: "orphan", downloaded_at: null }]);
  await sandbox.__poll();
  assert(tbody.innerHTML.includes("🎤 —"), "missing artist gets a group");
  ok("missing artist grouped as «—»");

  console.log(passed + " passed");
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
