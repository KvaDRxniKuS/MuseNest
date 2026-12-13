/* The «Сверить файлы» report (0.5.69): loadJobResult recognizes the
 * object-shaped repair/verification stats and shows the replacement
 * summary; the download-array path stays untouched.
 *
 * Run: node tests/test_files_report_ui.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const APP_JS = path.join(__dirname, "..", "static", "app.js");
const src = fs.readFileSync(APP_JS, "utf8");

const elements = {};
for (const id of ["libraryStatusMsg", "libCheckBtn"]) {
  elements[id] = {
    id, tagName: id === "libCheckBtn" ? "BUTTON" : "DIV",
    textContent: "", innerHTML: "", disabled: false, dataset: {},
    children: [], style: {},
  };
}
const sandbox = {
  document: {
    getElementById: (id) => elements[id] || null,
    querySelector: () => null, querySelectorAll: () => [],
    addEventListener: () => {},
    createElement: () => ({ style: {}, dataset: {}, appendChild() {} }),
    title: "",
  },
  console, setTimeout: (fn) => { try { fn(); } catch (e) {} return 0; },
  setInterval: () => 0, clearInterval: () => {},
  fetch: () => {
    const j = sandbox.__fetchJson || {};
    return Promise.resolve({ json: () => Promise.resolve(j) });
  },
  alert: () => {},
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/", reload() {} },
  __els: elements,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(
  src + "\n;globalThis.__load = (id) => loadJobResult(id, '');" +
        "globalThis.__setLang = (l) => { currentLang = l; };",
  sandbox, { filename: "app.js" });

(async () => {
  sandbox.__setLang("RU");

  // 1. the report lands in the status
  sandbox.__fetchJson = {
    ok: true,
    job: { result: {
      metadata_deleted: 3, verified_by_code: { "duration": 2, "tags": 1 },
      already_stamped: 40, verified_ok: 45, verified_bad: 3,
      tracks_deduped: 1, files_deduped: 2, db_updated: 2,
      blacklist_deleted: 0,
    } },
  };
  await sandbox.__load("j1");
  const shown = elements.libraryStatusMsg.innerHTML;
  assert.ok(shown.includes("Сверка завершена"), "summary shown: " + shown);
  assert.ok(shown.includes("замен верификатором 3"), "replacement count");
  assert.ok(shown.includes("duration: 2, tags: 1"), "per-reason counters");
  assert.ok(shown.includes("помечено ранее 40"), "stamped-before count");
  assert.ok(shown.includes("проверено 45"), "verified count");
  assert.ok(shown.includes("детали в журнале"), "log pointer");
  console.log("ok  verifier report lands in the status");

  // 2. an all-stamped run (no replacements) shows zeros
  sandbox.__fetchJson = {
    ok: true, job: { result: {
      metadata_deleted: 0, verified_by_code: {}, already_stamped: 42,
      verified_ok: 42, verified_bad: 0, tracks_deduped: 0, files_deduped: 0,
      db_updated: 0, blacklist_deleted: 0,
    } },
  };
  await sandbox.__load("j2");
  assert.ok(elements.libraryStatusMsg.innerHTML.includes(
    "замен верификатором 0"), "zero replacements still reported");
  console.log("ok  zero-replacement run reported too");

  // 3. the download-array path (force download) is untouched
  sandbox.__fetchJson = {
    ok: true, job: { result: [{ ok: true }, { ok: true }, { ok: false }] } };
  await sandbox.__load("j3");
  assert.ok(elements.libraryStatusMsg.innerHTML.includes("Форс-загрузка"),
            "download jobs keep their summary");
  console.log("ok  force-download summary unchanged");

  console.log("ALL OK");
})().catch(e => { console.error(e); process.exit(1); });
