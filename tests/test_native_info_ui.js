/* Предпросмотр и обрезка in/out (0.5.77): карточка видео из /api/native/info,
 * сбор trim-полей в payload, переключение ряда обрезки, форматирование
 * длительности, ошибка извлечения доходит до пользователя.
 *
 * Run: node tests/test_native_info_ui.js
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const APP_JS = path.join(__dirname, "..", "static", "app.js");
const src = fs.readFileSync(APP_JS, "utf8");

function el(id) {
  return {
    id, value: "", checked: false, disabled: false, style: {}, dataset: {},
    className: "", textContent: "", innerHTML: "", src: "",
    scrollTop: 0, clientHeight: 100, scrollHeight: 0,
    addEventListener() {}, contains() { return false; },
    removeAttribute() { this.src = ""; },
  };
}
const ids = ["tabPageLibrary", "tabPageDownloader", "tabBtnLibrary",
  "tabBtnDownloader", "ndUrl", "ndStartBtn", "ndCancelBtn", "ndMode",
  "ndQuality", "ndAudioFormat", "ndAudioFormatWrap", "ndContainer",
  "ndPlaylist", "ndFolder", "ndFolderCustom", "ndCookies", "ndRate",
  "ndFragments", "ndTemplate", "ndEmbedMeta", "ndEmbedThumb", "ndEmbedSubs",
  "ndSubsRow", "ndSubsLangs", "ndSubsAuto", "ndExtra", "ndPreview",
  "ndProgressWrap", "ndBar", "ndStage", "ndSpeedEta", "ndLog",
  "ndOpenFolderBtn", "ndInfoCard", "ndInfoThumb", "ndInfoTitle",
  "ndInfoMeta", "ndInfoError", "ndTrim", "ndTrimRow", "ndTrimStart",
  "ndTrimEnd", "ndTrimKeyframes", "ndTrimHint"];
const elements = {};
ids.forEach((id) => { elements[id] = el(id); });
const store = {};
const sandbox = {
  document: {
    getElementById: (id) => elements[id] || null,
    querySelector: () => null, querySelectorAll: () => [],
    addEventListener: () => {}, createElement: () => ({ style: {}, dataset: {}, appendChild() {} }),
    title: "",
  },
  console, setTimeout, clearTimeout, setInterval: () => 0, clearInterval: () => {},
  fetch: () => Promise.reject(new Error("no fetch")), alert: () => {},
  localStorage: { getItem: (k) => (k in store ? store[k] : null),
                  setItem: (k, v) => { store[k] = v; } },
  location: { href: "http://localhost/", reload() {} },
};
sandbox.window = sandbox; sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src + "\n;globalThis.__changed = nativeOptionsChanged;" +
  "globalThis.__collect = nativeCollectOptions;" +
  "globalThis.__info = nativeInfo;" +
  "globalThis.__fmt = nativeFmtDur;", sandbox, { filename: "app.js" });

let passed = 0;
const ok = (m) => { passed++; console.log("ok ", m); };
const D = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  sandbox.currentLang = "RU";

  // 1. fmt duration
  assert.strictEqual(sandbox.__fmt(217), "3:37");
  assert.strictEqual(sandbox.__fmt(3600), "1:00:00");
  assert.strictEqual(sandbox.__fmt(0), "");
  ok("duration formatting (3:37 / 1:00:00 / empty)");

  // 2. trim row hidden by default, follows the checkbox
  await sandbox.__changed();
  assert.strictEqual(elements.ndTrimRow.style.display, "none");
  assert.strictEqual(elements.ndTrimHint.style.display, "none");
  elements.ndTrim.checked = true;
  await sandbox.__changed();
  assert.strictEqual(elements.ndTrimRow.style.display, "flex");
  assert.strictEqual(elements.ndTrimHint.style.display, "");
  ok("trim row and hint follow the checkbox");

  // 3. collect carries trim fields
  elements.ndTrim.checked = true;
  elements.ndTrimStart.value = " 1:30 ";
  elements.ndTrimEnd.value = "4:00";
  elements.ndTrimKeyframes.checked = true;
  const o = sandbox.__collect();
  assert.strictEqual(o.trim, true);
  assert.strictEqual(o.trim_start, "1:30", "trim start is trimmed");
  assert.strictEqual(o.trim_end, "4:00");
  assert.strictEqual(o.trim_keyframes, true);
  ok("trim fields collected into the payload");

  // 4. preview payload includes trim values
  elements.ndUrl.value = "https://www.youtube.com/watch?v=abc";
  let seen = null;
  sandbox.fetch = (url, opts) => {
    if (url.startsWith("/api/native/preview")) seen = JSON.parse(opts.body);
    return Promise.resolve({ json: () => Promise.resolve({ ok: true, command: "yt-dlp …" }) });
  };
  await sandbox.__changed(); // fires debounced preview
  await D(400);
  assert.deepStrictEqual([seen.trim, seen.trim_start, seen.trim_end],
                         [true, "1:30", "4:00"]);
  ok("preview payload includes the trim values");

  // 5. info card renders thumbnail + title + channel + duration
  sandbox.fetch = () => Promise.resolve({ json: () => Promise.resolve({
    ok: true, title: "Zombified", channel: "Falling In Reverse",
    duration: 217, thumbnail: "https://i.ytimg.com/vi/abc/hq.jpg" }) });
  sandbox.__info && await new Promise((r) => setTimeout(r, 0));
  // nativeInfo is called via nativeInfoSoon debounce — call it directly:
  sandbox.fetch = () => Promise.resolve({ json: () => Promise.resolve({
    ok: true, title: "Zombified", channel: "Falling In Reverse",
    duration: 217, thumbnail: "https://i.ytimg.com/vi/abc/hq.jpg" }) });
  // grab nativeInfo from the context (exported implicitly by re-run)
  vm.runInContext("globalThis.__info = nativeInfo;", sandbox);
  await sandbox.__info();
  assert.strictEqual(elements.ndInfoCard.style.display, "flex");
  assert.strictEqual(elements.ndInfoThumb.src, "https://i.ytimg.com/vi/abc/hq.jpg");
  assert.strictEqual(elements.ndInfoTitle.textContent, "Zombified");
  assert.strictEqual(elements.ndInfoMeta.textContent, "Falling In Reverse · 3:37");
  ok("info card: thumbnail, title, channel · duration");

  // 6. extraction error → inline message, card hidden
  sandbox.fetch = () => Promise.resolve({ json: () => Promise.resolve({
    ok: false, message: "Не получить данные видео: бот-чек" }) });
  await sandbox.__info();
  assert.strictEqual(elements.ndInfoCard.style.display, "none");
  assert.strictEqual(elements.ndInfoError.style.display, "");
  assert.ok(elements.ndInfoError.textContent.includes("бот-чек"));
  ok("extraction error surfaces inline");

  // 7. empty URL clears the card
  elements.ndUrl.value = "";
  await sandbox.__info();
  assert.strictEqual(elements.ndInfoCard.style.display, "none");
  ok("empty url hides the card");

  console.log(passed + " passed");
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
