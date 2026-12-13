/* Кнопки «Открыть папку артиста / файл» (0.5.73):
 * - у карточки артиста — chip с openArtistFolder(имя);
 * - у скачанного трека — folder-pill с openTrackFolder(id); у нескачанного
 *   трека кнопки НЕТ (файла ещё нет);
 * - обе функции шлют имя/id, а не путь, и показывают ошибку сервера.
 *
 * Run: node tests/test_open_buttons_ui.js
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
  fetch: () => Promise.reject(new Error("no fetch")), alert: () => {},
  localStorage: { getItem: () => null, setItem: () => {} },
  location: { href: "http://localhost/", reload() {} },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(
  src + "\n;globalThis.__openArtist = openArtistFolder;" +
        "globalThis.__openTrack = openTrackFolder;",
  sandbox, { filename: "app.js" });

let passed = 0;
const ok = (msg) => { passed++; console.log("ok ", msg); };

(async () => {
  // 1. artist card carries the folder chip with the NAME (not a path)
  assert(/openArtistFolder\('\$\{esc\(artName\)\}'\)/.test(src),
         "artist chip must pass the artist name");
  ok("artist card has the folder chip (openArtistFolder by name)");

  // 2. track pill exists only for downloaded tracks
  assert(/\$\{isDownloaded \? `<span class="folder-pill" onclick="openTrackFolder\('\$\{esc\(trkId\)\}'\)"/.test(src),
         "track folder-pill must be gated on isDownloaded and pass the id");
  ok("track folder-pill gated on isDownloaded (openTrackFolder by id)");

  // 3. openArtistFolder posts the artist name to /api/open_folder
  let req = null;
  sandbox.fetch = (url, opts) => {
    req = { url, opts };
    return Promise.resolve({ json: () => Promise.resolve({ ok: true, path: "/x" }) });
  };
  await sandbox.__openArtist("Altare");
  assert.strictEqual(req.url, "/api/open_folder");
  assert.deepStrictEqual(JSON.parse(req.opts.body), { artist: "Altare" });
  ok("openArtistFolder posts the artist name");

  // 4. openTrackFolder posts the track id to /api/open_track
  req = null;
  sandbox.fetch = (url, opts) => {
    req = { url, opts };
    return Promise.resolve({ json: () => Promise.resolve({ ok: true, path: "/x/Song.mp3" }) });
  };
  await sandbox.__openTrack("sp-1");
  assert.strictEqual(req.url, "/api/open_track");
  assert.deepStrictEqual(JSON.parse(req.opts.body), { track_id: "sp-1" });
  ok("openTrackFolder posts the track id");

  // 5. a server error message is surfaced to the user
  let alerted = null;
  sandbox.alert = (m) => { alerted = m; };
  sandbox.fetch = () => Promise.resolve({
    json: () => Promise.resolve({ ok: false, message: "Файл трека не найден на диске" }),
  });
  await sandbox.__openTrack("sp-404");
  assert(alerted && alerted.includes("Файл трека не найден на диске"),
         "the 404 message must reach the user, got: " + alerted);
  ok("server error message is surfaced");

  // 6. a network failure does not throw out of the handler
  sandbox.fetch = () => Promise.reject(new Error("boom"));
  await sandbox.__openArtist("X"); // must not throw
  assert(alerted && alerted.includes("boom"));
  ok("network failure is caught and reported");

  console.log(`${passed} passed`);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
