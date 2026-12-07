/* The ✏️ rename button on a category folder: renameFolderCategory(oldPath)
 * → physical move (/api/folder/move) FIRST, then config.folders and the
 * artists' genre_path remap, then save + files-check.
 *
 * Run: node tests/test_folder_rename_ui.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const APP_JS = path.join(__dirname, "..", "static", "app.js");
const src = fs.readFileSync(APP_JS, "utf8");

function makeSandbox(handlers) {
  const ids = ["updateNowBtn", "libraryStatusMsg", "libraryContainer",
               "artistSearch", "blackList",
               // populateForm()'s direct targets (saveSettings repopulates)
               "clientId", "clientSecret", "saveFolder", "audioQuality",
               "interval", "tolerance", "maxAlbums", "threads",
               "monitorEnabled", "fallback", "musicSource", "downloader",
               "ytCookieBrowser", "proxyUrl", "ytProxyUrl", "zvukToken",
               "yandexToken", "sourceHint", "downloaderHint",
               "sourceHomeBtn", "field_clientId", "field_clientSecret",
               "field_yandexToken", "field_zvukToken",
               "field_ytCookieBrowser", "appVersion"];
  const elements = {};
  for (const id of ids) {
    elements[id] = {id, tagName: "BUTTON", textContent: "", innerHTML: "",
                    disabled: false, dataset: {}, children: [], style: {},
                    value: "", options: []};
  }
  const sandbox = {
    document: {
      getElementById: (id) => elements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener: () => {},
      createElement: () => ({style: {}, dataset: {}, appendChild() {}}),
      title: "",
    },
    console,
    prompt: handlers.prompt,
    confirm: handlers.confirm || (() => true),
    setTimeout: () => 0,
    setInterval: () => 0,
    clearInterval: () => {},
    fetch: handlers.fetch,
    alert: () => {},
    localStorage: {getItem: () => null, setItem: () => {}},
    location: {href: "http://localhost/", reloaded: false,
               reload() { this.reloaded = true; }},
    __els: elements,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(
    src + "\n;globalThis.__rename = (p) => renameFolderCategory(p);" +
          "globalThis.__setLang = (l) => { currentLang = l; };" +
          "globalThis.__setConfig = (c) => { config = c; };" +
          "globalThis.__setArtists = (a) => { allArtists = a; };",
    sandbox, {filename: "app.js"});
  return sandbox;
}

(async () => {
  // Artists: one inside the renamed folder, one nested deeper, one elsewhere.
  const artists = [
    {name: "A", genre_path: "Рок"},
    {name: "B", genre_path: "Рок/Метал"},
    {name: "C", genre_path: "Поп"},
  ];
  const calls = [];
  const sb = makeSandbox({
    prompt: () => "Рок-музыка",
    fetch: (url, opts) => {
      calls.push({url, method: opts && opts.method,
                  body: opts && opts.body ? JSON.parse(opts.body) : null});
      if (url === "/api/folder/move") {
        return Promise.resolve({json: async () =>
          ({ok: true, moved: 7, db_updated: 7, dirs_removed: 1})});
      }
      return Promise.resolve({json: async () => ({ok: true})});
    },
  });
  sb.__setLang("RU");
  sb.__setConfig({folders: ["Рок", "Рок/Метал", "Поп"]});
  sb.__setArtists(artists);

  await sb.__rename("Рок");

  const move = calls.find(c => c.url === "/api/folder/move");
  assert.ok(move, "the physical move is requested");
  assert.strictEqual(move.body.old_path, "Рок");
  assert.strictEqual(move.body.new_path, "Рок-музыка");
  assert.deepStrictEqual(sb.__els.libraryStatusMsg.innerHTML.includes("7"),
                         true, "the moved-files status shows the count");

  assert.deepStrictEqual(
    sb.__els ? calls.filter(c => c.url === "/api/folder/move").length : 0, 1);

  // The save must happen AFTER the physical move (no disk/UI drift window).
  const saveIdx = calls.findIndex(c => c.url === "/api/settings");
  const moveIdx = calls.findIndex(c => c.url === "/api/folder/move");
  assert.ok(moveIdx < saveIdx,
    "the physical move goes BEFORE the config save");

  assert.deepStrictEqual(artists.map(a => a.genre_path),
    ["Рок-музыка", "Рок-музыка/Метал", "Поп"],
    "the artists' genre_path is remapped, nested levels too");
  assert.deepStrictEqual(
    calls.filter(c => c.url === "/api/library/check").length >= 1, true,
    "the files check runs after the rename");

  // 2. Cancelled prompt changes nothing.
  calls.length = 0;
  const sb2 = makeSandbox({
    prompt: () => null,
    fetch: (url, opts) => { calls.push(url); return Promise.resolve(
      {json: async () => ({ok: true})}); },
  });
  sb2.__setLang("RU");
  sb2.__setConfig({folders: ["Рок"]});
  sb2.__setArtists([{name: "A", genre_path: "Рок"}]);
  await sb2.__rename("Рок");
  assert.deepStrictEqual(calls, [], "a cancelled prompt does nothing");

  console.log("ok  folder rename: move first, config remap, save, check");
})().catch(e => { console.error("FAIL\n   " + e.message); process.exit(1); });
