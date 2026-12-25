/* Группировка лога по артистам (0.5.82): строки с тегом артиста
 * рендерятся под заголовком «🎤 Артист», подряд идущие строки одного
 * артиста — один заголовок; строка без тега (история старта, итоги
 * скана) закрывает группу; артист экранируется.
 *
 * Run: node tests/test_log_artist_groups_ui.js
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

const box = { innerHTML: "", scrollTop: 0, scrollHeight: 0, clientHeight: 0 };
const sandbox = {
  document: {
    getElementById: (id) => (id === "log" ? box : null),
    querySelector: () => null, querySelectorAll: () => [],
    addEventListener: () => {}, createElement: () => ({ style: {} }),
    title: "",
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
vm.runInContext(src + "\n;globalThis.__render = renderLogs;" +
  "globalThis.__setLogs = (a) => { currentLogsCached = a; };",
  sandbox, { filename: "app.js" });

let passed = 0;
const ok = (m) => { passed++; console.log("ok ", m); };
const render = (logs) => {
  sandbox.__setLogs(logs);
  sandbox.__render();
  return box.innerHTML;
};

sandbox.currentLang = "RU";

// 1. groups: Altare x2 (1 header), contextless summary, Sickick x1
//    (1 header) → 2 headers total
let html = render([
  { ts: "27.11 10:00:00", level: "INFO", message: "Resolved artist by ID: Altare (22516)", artist: "Altare" },
  { ts: "27.11 10:00:01", level: "INFO", message: "⬇️ Zvuk: Impulse", artist: "Altare" },
  { ts: "27.11 10:02:00", level: "INFO", message: "Scan finished. Downloaded: 1, Failed: 0", artist: "" },
  { ts: "27.11 10:03:00", level: "INFO", message: "Downloading: hello", artist: "Sickick" },
]);
assert((html.match(/log-artist/g) || []).length === 2,
       "one header per artist block (untagged line closes the group)");
assert(html.includes("🎤 Altare") && html.includes("🎤 Sickick"));
assert(html.indexOf("🎤 Altare") < html.indexOf("Resolved artist by ID"),
       "header precedes the group");
assert(html.indexOf("🎤 Sickick") > html.indexOf("Scan finished"),
       "summary line closed the Altare group");
assert(!html.includes("🎤 Scan"), "summary lines never become headers");
ok("2 headers for 2 artist blocks; no header on untagged lines");

// 2. no artists at all → zero headers (boot history from tracker.log)
html = render([
  { ts: "26.11 09:00:00", level: "INFO", message: "MuseNest v0.5.81 запущен", artist: "" },
  { ts: "26.11 09:01:00", level: "WARNING", message: "Zvuk failed", artist: "" },
]);
assert(!html.includes("log-artist"), "history without tags renders flat");
ok("prefilled history renders without headers");

// 3. artist names are escaped
render([{ ts: "27.11 10:00:00", level: "INFO", message: "x",
          artist: "<b>Art & Co" }]);
assert(!box.innerHTML.includes("<b>Art"), "artist is escaped");
assert(box.innerHTML.includes("&lt;b&gt;Art &amp; Co"));
ok("artist name is escaped in the header");

console.log(passed + " passed");
