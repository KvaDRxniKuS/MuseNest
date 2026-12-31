/* Анти-лаг ввода (0.5.87): «любой ввод текста идет с большой задержкой
 * и лагами». Три механизма:
 *  1. debounce() — серия быстрых вызовов = один прогон;
 *  2. pollTracks/renderThreadTasks/renderLogs не перестраивают DOM,
 *     если данные не изменились (сигнатура);
 *  3. поиск по библиотеке — дебаунс-фильтр дерева, мёртвый inline
 *     renderArtists убран из index.html.
 *
 * Run: node tests/test_input_lag_ui.js
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");
const idx = fs.readFileSync(path.join(__dirname, "..", "templates", "index.html"), "utf8");

const tbody = { innerHTML: "" };
const tasksBox = { innerHTML: "" };
const logBox = { innerHTML: "", scrollTop: 0, scrollHeight: 0, clientHeight: 0 };
let timers = [];
const sandbox = {
  document: {
    getElementById: (id) => ({
      threadTasksBox: tasksBox, log: logBox,
    }[id] || null),
    querySelector: (s) => (s === "#tracksTable tbody" ? tbody : null),
    querySelectorAll: () => [], addEventListener: () => {},
    createElement: () => ({ style: {} }), title: "",
  },
  console,
  setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
  clearTimeout: (id) => { timers[id - 1] = null; },
  setInterval: () => 0, clearInterval: () => {},
  fetch: () => Promise.reject(new Error("no fetch")), alert: () => {},
  prompt: () => null, navigator: {},
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/", reload() {} },
  loadedTranslations: {},
};
sandbox.window = sandbox; sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src + "\n;globalThis.__deb = debounce;" +
  "globalThis.__pollTracks = pollTracks;" +
  "globalThis.__threads = renderThreadTasks;" +
  "globalThis.__logs = renderLogs;" +
  "globalThis.__lang = (l) => { currentLang = l; };" +
  "globalThis.__setLogs = (a) => { currentLogsCached = a; };",
  sandbox, { filename: "app.js" });

const runTimers = () => { const t = timers; timers = []; t.forEach(x => x && x.fn()); };

let passed = 0;
const ok = (m) => { passed++; console.log("ok ", m); };

(async () => {
  sandbox.__lang("RU");

  // 1. debounce collapses a burst into ONE call
  let runs = 0;
  const d = sandbox.__deb(() => { runs++; }, 150);
  d(); d(); d(); d(); d();
  runTimers();
  assert.strictEqual(runs, 1, "five keystrokes = one render");
  ok("debounce: 5 calls → 1 run");

  // 2. pollTracks skips an unchanged payload
  const data = [
    { artist: "AVICN", track: "Ocean", downloaded_at: "2026-12-17T01:41:04" },
    { artist: "AVICN", track: "Fire", downloaded_at: "2026-12-17T01:36:05" },
  ];
  sandbox.fetch = () => Promise.resolve({ json: () => Promise.resolve(data) });
  await sandbox.__pollTracks();
  const first = tbody.innerHTML;
  assert(first.includes("track-artist-row"), "grouped render happened");
  tbody.innerHTML = "<tr><td>SENTINEL</td></tr>"; // external marker
  await sandbox.__pollTracks();                  // same payload → skip
  assert(tbody.innerHTML.includes("SENTINEL"),
         "unchanged data must NOT re-render the table");
  ok("pollTracks skips unchanged payload");

  // 3. changed payload re-renders
  sandbox.fetch = () => Promise.resolve({ json: () => Promise.resolve(
    [...data, { artist: "Airfox", track: "FUNK MFC",
                downloaded_at: "2026-12-28T13:50:59" }]) });
  await sandbox.__pollTracks();
  assert(tbody.innerHTML.includes("Airfox") &&
         !tbody.innerHTML.includes("SENTINEL"),
         "new track → real re-render");
  ok("pollTracks re-renders on change");

  // 4. renderThreadTasks skips unchanged threads
  sandbox.__threads({ threads_info: { "1": { state: "idle", task: "✅ Готово" } } });
  const t1 = tasksBox.innerHTML;
  tasksBox.innerHTML = "MARK";
  sandbox.__threads({ threads_info: { "1": { state: "idle", task: "✅ Готово" } } });
  assert.strictEqual(tasksBox.innerHTML, "MARK", "no swap for identical threads");
  sandbox.__threads({ threads_info: { "1": { state: "downloading", task: "⬇️ …" } } });
  assert(!tasksBox.innerHTML.includes("MARK"), "changed state → swap");
  assert(t1.length > 0);
  ok("renderThreadTasks skips unchanged payload");

  // 5. renderLogs skips unchanged buffer
  sandbox.__setLogs([{ ts: "27.11 10:00:00", level: "INFO",
                       message: "hello", artist: "" }]);
  sandbox.__logs();
  const l1 = logBox.innerHTML;
  logBox.innerHTML = "MARK";
  sandbox.__logs();
  assert.strictEqual(logBox.innerHTML, "MARK", "no rebuild for the same buffer");
  sandbox.__setLogs([{ ts: "27.11 10:00:00", level: "INFO",
                       message: "hello", artist: "" },
                     { ts: "27.11 10:00:01", level: "INFO",
                       message: "world", artist: "" }]);
  sandbox.__logs();
  assert(!logBox.innerHTML.includes("MARK") && logBox.innerHTML.includes("world"),
         "appended line → rebuild");
  ok("renderLogs skips unchanged buffer");

  // 6. the dead inline renderArtists is gone; the listener is debounced
  assert(!idx.includes("renderArtists"),
         "index.html no longer calls the non-existent renderArtists");
  assert(src.includes("debounce((e) => renderLibraryTree(e.target.value), 150)"),
         "the library filter is debounced");
  ok("artist search: dead inline handler removed, filter debounced");

  console.log(passed + " passed");
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
