/* The «Всего» card (0.5.62): renderTotals() writes the aggregate into the
 * stat card — the big number is the total track count, the detail line
 * breaks out downloaded / stop-list / errors / pending, and the tooltip
 * lists every error code with its count.
 *
 * Run: node tests/test_totals_ui.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const APP_JS = path.join(__dirname, "..", "static", "app.js");
const src = fs.readFileSync(APP_JS, "utf8");

const elements = {};
for (const id of ["stTotal", "stTotalDetail"]) {
  elements[id] = {
    id, tagName: "DIV", textContent: "", innerHTML: "",
    disabled: false, dataset: {}, children: [], style: {}, title: "",
  };
}
const sandbox = {
  document: {
    getElementById: (id) => elements[id] || null,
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
  fetch: () => Promise.reject(new Error("no fetch in this test")),
  alert: () => {},
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/", reload() {} },
  __els: elements,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(
  src + "\n;globalThis.__renderTotals = (t) => renderTotals(t);",
  sandbox, { filename: "app.js" });

(async () => {
  // 1. the aggregate lands in the card
  sandbox.__renderTotals({
    total: 120, downloaded: 95, stoplist: 12, errors: 7, pending: 6,
    err_by_code: { "ERR-2": 3, "ERR-4": 2, "ERR-6": 2 },
  });
  assert.strictEqual(elements.stTotal.textContent, "120");
  assert.ok(elements.stTotalDetail.innerHTML.includes("📚 95"),
            "downloaded count is shown: " + elements.stTotalDetail.innerHTML);
  assert.ok(elements.stTotalDetail.innerHTML.includes("🚫 12"),
            "stop-list count is shown");
  assert.ok(elements.stTotalDetail.innerHTML.includes("⚠️ 7"),
            "errors count is shown");
  assert.ok(elements.stTotalDetail.innerHTML.includes("⏳ 6"),
            "pending count is shown");
  assert.ok(elements.stTotalDetail.title.includes("ERR-2: 3") &&
            elements.stTotalDetail.title.includes("ERR-4: 2") &&
            elements.stTotalDetail.title.includes("ERR-6: 2"),
            "the tooltip breaks errors down by code: " +
            elements.stTotalDetail.title);
  console.log("ok  aggregate lands in the card with a per-code tooltip");

  // 2. an empty library renders zeros, not NaN/undefined
  sandbox.__renderTotals({ total: 0, downloaded: 0, stoplist: 0,
                           errors: 0, pending: 0, err_by_code: {} });
  assert.strictEqual(elements.stTotal.textContent, "0");
  assert.ok(!elements.stTotalDetail.innerHTML.includes("undefined") &&
            !elements.stTotalDetail.innerHTML.includes("NaN"),
            "no NaN/undefined in the detail line");
  assert.strictEqual(elements.stTotalDetail.title, "—",
                     "no error codes -> a dash, not 'undefined'");
  console.log("ok  empty library renders clean zeros");

  // 3. missing payload (an old server / a hiccup) must not touch the card
  elements.stTotal.textContent = "keep";
  elements.stTotalDetail.innerHTML = "keep";
  sandbox.__renderTotals(undefined);
  assert.strictEqual(elements.stTotal.textContent, "keep");
  assert.strictEqual(elements.stTotalDetail.innerHTML, "keep");
  console.log("ok  missing totals leave the card intact");

  console.log("ALL OK");
})().catch(e => { console.error(e); process.exit(1); });
