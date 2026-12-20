/* Вкладка «Загрузчик» (0.5.75): Stacher-подобный нативный загрузчик.
 * - переключение вкладок Библиотека/Загрузчик (+ persistence);
 * - сбор человекочитаемых опций в payload;
 * - живой превью команды через /api/native/preview;
 * - старт/поллинг/рендер прогресса; ошибка показывается пользователю.
 *
 * Run: node tests/test_native_tab_ui.js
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
    id, value: "", checked: false, disabled: false,
    style: {}, dataset: {}, className: "", textContent: "",
    innerHTML: "", scrollTop: 0, clientHeight: 100, scrollHeight: 0,
    addEventListener() {}, contains() { return false; },
  };
}

const elements = {};
["tabPageLibrary", "tabPageDownloader", "tabBtnLibrary", "tabBtnDownloader",
  "ndUrl", "ndStartBtn", "ndCancelBtn", "ndMode", "ndQuality",
  "ndAudioFormat", "ndAudioFormatWrap", "ndContainer", "ndPlaylist",
  "ndFolder", "ndFolderCustom", "ndCookies", "ndRate", "ndFragments",
  "ndTemplate", "ndEmbedMeta", "ndEmbedThumb", "ndEmbedSubs", "ndSubsRow",
  "ndSubsLangs", "ndSubsAuto", "ndExtra", "ndPreview", "ndProgressWrap",
  "ndBar", "ndStage", "ndSpeedEta", "ndLog", "ndOpenFolderBtn",
].forEach((id) => { elements[id] = el(id); });

const store = {};
const sandbox = {
  document: {
    getElementById: (id) => elements[id] || null,
    querySelector: () => null, querySelectorAll: () => [],
    addEventListener: () => {}, createElement: () => ({ style: {}, dataset: {}, appendChild() {} }),
    title: "",
  },
  console, setTimeout, clearTimeout, setInterval: () => 0,
  clearInterval: () => {},
  fetch: () => Promise.reject(new Error("no fetch")), alert: (m) => { sandbox._alert = m; },
  localStorage: {
    getItem: (k) => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = v; },
  },
  location: { href: "http://localhost/", reload() {} },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src + "\n;globalThis.__tab = showMainTab;" +
                "globalThis.__collect = nativeCollectOptions;" +
                "globalThis.__changed = nativeOptionsChanged;" +
                "globalThis.__preview = nativePreview;" +
                "globalThis.__start = nativeStart;" +
                "globalThis.__poll = nativePoll;" +
                "globalThis.__render = nativeRenderState;" +
                "globalThis.__cancel = nativeCancel;",
                sandbox, { filename: "app.js" });

let passed = 0;
const ok = (m) => { passed++; console.log("ok ", m); };

(async () => {
  sandbox.currentLang = "RU";

  // 1. default tab is the library; switch persists and toggles classes
  sandbox.__tab("downloader");
  assert.strictEqual(elements.tabPageDownloader.style.display, "");
  assert.strictEqual(elements.tabPageLibrary.style.display, "none");
  assert.ok(elements.tabBtnDownloader.className.includes("tab-btn-active"));
  assert.strictEqual(store.musenest_maintab, "downloader");
  sandbox.__tab("library");
  assert.strictEqual(elements.tabPageLibrary.style.display, "");
  ok("tab switch toggles pages, classes and persistence");

  // 2. collect: values + checkboxes land in the payload
  elements.ndMode.value = "audio";
  elements.ndQuality.value = "1080";
  elements.ndAudioFormat.value = "opus";
  elements.ndPlaylist.value = "last:5";
  elements.ndFolder.value = "custom";
  elements.ndFolderCustom.value = "/mnt/media/ytdl";
  elements.ndRate.value = "5M";
  elements.ndFragments.value = "8";
  elements.ndEmbedMeta.checked = true;
  elements.ndEmbedSubs.checked = true;
  elements.ndSubsLangs.value = "ru,en";
  elements.ndExtra.value = " --write-description ";
  const o = sandbox.__collect();
  assert.deepStrictEqual(
    [o.mode, o.quality, o.audio_format, o.playlist],
    ["audio", "1080", "opus", "last:5"]);
  assert.strictEqual(o.folder, "/mnt/media/ytdl",
                     "custom folder overrides the select value");
  assert.strictEqual(o.rate_limit, "5M");
  assert.strictEqual(o.embed_metadata, true);
  assert.strictEqual(o.subs_lang, "ru,en");
  assert.strictEqual(o.extra_args, "--write-description",
                     "trimmed free-form args");
  ok("options payload collected from the form");

  // 3. live preview via /api/native/preview
  elements.ndUrl.value = "https://www.youtube.com/watch?v=abc";
  let seen = null;
  sandbox.fetch = (url, opts) => {
    seen = { url, body: JSON.parse(opts.body) };
    return Promise.resolve({ json: () => Promise.resolve({
      ok: true, command: "yt-dlp -x --audio-format opus 'https://…'" }) });
  };
  await sandbox.__preview();
  assert.strictEqual(seen.url, "/api/native/preview");
  assert.strictEqual(seen.body.url, "https://www.youtube.com/watch?v=abc");
  assert.strictEqual(seen.body.mode, "audio");
  assert.ok(elements.ndPreview.textContent.startsWith("yt-dlp"));
  ok("preview posts url+options and renders the command");

  // 4. dependent rows: audio format visible in audio mode, hidden in video
  elements.ndMode.value = "video";
  await sandbox.__changed();
  assert.strictEqual(elements.ndAudioFormatWrap.style.display, "none");
  elements.ndMode.value = "audio";
  await sandbox.__changed();
  assert.strictEqual(elements.ndAudioFormatWrap.style.display, "");
  ok("dependent rows follow the mode");

  // 5. start → poll running → poll done: buttons and bar follow the state
  elements.ndUrl.value = "https://www.youtube.com/watch?v=abc";
  const states = [
    { ok: true, state: "running", percent: 42.5, speed: "3MiB/s",
      eta: "00:12", stage: "⬇️ Скачивание", title: "Song", files: [],
      log: ["[download] Destination: /tmp/Song.f137.mp4",
            "PROG|1|2| 42.5%|3MiB/s|00:12"] },
    { ok: true, state: "done", percent: 100, stage: "✅ Готово",
      title: "Song", files: ["/tmp/Song.mp4"], log: [] },
  ];
  sandbox.fetch = (url) => {
    if (url.startsWith("/api/native/download")) {
      return Promise.resolve({ json: () => Promise.resolve({
        ok: true, job_id: "nd1", command: "yt-dlp …" }) });
    }
    return Promise.resolve({ status: 200,
      json: () => Promise.resolve(states.shift()) });
  };
  sandbox.__start(); // fire and forget — the poll resolves the states
  await new Promise((r) => setTimeout(r, 20));
  // first poll is awaited inside __start via await nativePoll() — give it a beat
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(elements.ndBar.style.width, "42.5%");
  assert.strictEqual(elements.ndProgressWrap.style.display, "");
  assert.strictEqual(elements.ndCancelBtn.style.display, "");
  ok("running state renders the progress bar and the stop button");

  // 6. done state: folder button appears, cancel hides, files listed
  await sandbox.__poll();
  assert.strictEqual(elements.ndBar.style.width, "100%");
  assert.strictEqual(elements.ndCancelBtn.style.display, "none");
  assert.strictEqual(elements.ndOpenFolderBtn.style.display, "");
  assert.ok(elements.ndStage.textContent.includes("Song.mp4"));
  ok("done state lists the file and shows the open-folder button");

  // 7. error state is surfaced in the stage line
  sandbox.__render({ ok: true, state: "error", percent: 10,
    error: "yt-dlp завершился с кодом 1: video unavailable",
    files: [], log: ["ERROR: video unavailable"] });
  assert.ok(elements.ndStage.textContent.includes("video unavailable"));
  assert.ok(elements.ndLog.innerHTML.includes("ERROR"));
  ok("error state and log reach the user");

  // 8. cancel posts the job id
  let cancelBody = null;
  sandbox.fetch = (url, opts) => {
    if (url.startsWith("/api/native/cancel")) {
      cancelBody = JSON.parse(opts.body);
    }
    return Promise.resolve({ status: 200, json: () => Promise.resolve({
      ok: true, state: "cancelled", percent: 10, error: "Остановлено пользователем",
      files: [], log: [] }) });
  };
  await sandbox.__cancel();
  assert.deepStrictEqual(cancelBody, { job_id: "nd1" });
  ok("cancel posts the job id");

  console.log(`${passed} passed`);
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
