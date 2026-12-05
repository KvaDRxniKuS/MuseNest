/* The version badge must survive applyLanguage().
 *
 * The regression: translations contain the key «appTitle» and #appTitle was
 * the H1 that CONTAINS the version badge — applyLanguage's textContent
 * assignment destroyed the h1's children, wiping the badge a moment after
 * the page load (Chrome showed the server-baked version for a split
 * second, then it disappeared).
 *
 * Run: node tests/test_badge_survives_language.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const APP_JS = path.join(__dirname, "..", "static", "app.js");
const src = fs.readFileSync(APP_JS, "utf8");

const elements = {};
function el(id, opts) {
  elements[id] = Object.assign({
    id,
    tagName: "SPAN",
    textContent: "",
    innerHTML: "",
    placeholder: "",
    children: [],
    style: {},
    value: "",
    options: [],
  }, opts || {});
  return elements[id];
}

const h1 = el("appTitle", { tagName: "SPAN" });   // now a leaf span
const badge = el("appVersion");
badge.textContent = "v0.5.44";                    // server-baked
el("artistSearch", { tagName: "INPUT", value: "" });
el("libraryContainer");
el("blackList");
// populateForm's direct targets
for (const id of ["clientId", "clientSecret", "saveFolder", "audioQuality",
                  "interval", "tolerance", "maxAlbums", "threads",
                  "monitorEnabled", "fallback", "musicSource", "downloader",
                  "ytCookieBrowser", "proxyUrl", "ytProxyUrl", "zvukToken",
                  "yandexToken", "sourceHint", "downloaderHint",
                  "sourceHomeBtn", "field_clientId", "field_clientSecret",
                  "field_yandexToken", "field_zvukToken",
                  "field_ytCookieBrowser"]) {
  el(id, { tagName: "INPUT", value: "" });
}

const container = el("someContainer", { children: [{}, {}] });
container.textContent = "container text";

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
  fetch: () => Promise.reject(new Error("no network")),
  alert: () => {},
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/" },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(
  src + "\n;globalThis.__applyLanguage = () => applyLanguage();" +
        "globalThis.__populateForm = () => populateForm();" +
        "globalThis.__setConfig = (c) => { config = c; };",
  sandbox, { filename: "app.js" });

// 1. applyLanguage with a real-shaped dict must keep the badge text.
sandbox.__setLangHook = null;
vm.runInContext(
  "globalThis.__setDict = (d) => { loadedTranslations = d; };", sandbox);
sandbox.__setDict({ appTitle: "MuseNest", appVersion: "", appSubtitle: "x" });
sandbox.__applyLanguage();

assert.strictEqual(badge.textContent, "v0.5.44",
  "applyLanguage must not touch the version badge");
assert.strictEqual(h1.textContent, "MuseNest",
  "the appTitle leaf is still translated");
assert.strictEqual(container.textContent, "container text",
  "containers with children keep their content");

// 2. populateForm without app_version must not blank the baked badge.
sandbox.__setConfig({});
sandbox.__populateForm();
assert.strictEqual(badge.textContent, "v0.5.44",
  "a config without app_version must not clear the badge");

// 3. populateForm WITH app_version updates the badge.
sandbox.__setConfig({ app_version: "9.9.9" });
sandbox.__populateForm();
assert.strictEqual(badge.textContent, "v9.9.9");

console.log("ok  badge survives applyLanguage/populateForm");
