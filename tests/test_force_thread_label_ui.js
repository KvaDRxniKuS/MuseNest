/* Форс-слоты (ids 100+) в блоке активности показываются как
 * «💥 Форс N», а не «Поток 100» (0.5.81). Внутренняя нумерация 100+
 * (0.5.70) нужна, чтобы форс во время скана не затирал статусы
 * потоков скана 1..N, но пользователю виден человеческий ярлык.
 *
 * Run: node tests/test_force_thread_label_ui.js
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

const box = { innerHTML: "" };
const sandbox = {
  document: {
    getElementById: (id) => (id === "threadTasksBox" ? box : null),
    querySelector: () => null, querySelectorAll: () => [],
    addEventListener: () => {}, createElement: () => ({ style: {} }),
    title: "",
  },
  console, setTimeout: () => 0, setInterval: () => 0, clearInterval: () => {},
  fetch: () => Promise.reject(new Error("no fetch")), alert: () => {},
  prompt: () => null,
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/", reload() {} },
  loadedTranslations: {},
};
sandbox.window = sandbox; sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src + "\n;globalThis.__render = renderThreadTasks;" +
  "globalThis.__lang = (l) => { currentLang = l; };",
  sandbox, { filename: "app.js" });

let passed = 0;
const ok = (m) => { passed++; console.log("ok ", m); };

// RU: scan thread 2 + force slot 100 side by side (force DURING scan)
sandbox.__lang("RU");
sandbox.__render({ threads_info: {
  "2": { state: "downloading", task: "⬇️ Скачивание: Song" },
  "100": { state: "downloading", task: "⬇️ Форс (Zvuk): Impulse" },
}});
assert(box.innerHTML.includes("[Поток 2]"), "scan thread keeps its label");
assert(box.innerHTML.includes("[💥 Форс 1]"),
       "force slot 100 shows as «Форс 1»");
assert(!box.innerHTML.includes("Поток 100"),
       "the internal 100+ number never reaches the user");
ok("RU: [Поток 2] + [💥 Форс 1], no «Поток 100»");

// several parallel force slots stay numbered
sandbox.__render({ threads_info: {
  "100": { state: "downloading", task: "⬇️ Форс: A" },
  "101": { state: "downloading", task: "⬇️ Форс: B" },
}});
assert(box.innerHTML.includes("[💥 Форс 1]") &&
       box.innerHTML.includes("[💥 Форс 2]"), "slots 100/101 → Форс 1/2");
ok("parallel force slots number 1..N");

// EN rendering
sandbox.__lang("EN");
sandbox.__render({ threads_info: {
  "2": { state: "downloading", task: "⬇️ Downloading: Song" },
  "100": { state: "downloading", task: "⬇️ Force (Zvuk): Impulse" },
}});
assert(box.innerHTML.includes("[Thread 2]") &&
       box.innerHTML.includes("[💥 Force 1]"), "EN: Thread 2 + Force 1");
ok("EN: [Thread 2] + [💥 Force 1]");

console.log(passed + " passed");
