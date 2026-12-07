/* Adding an artist with a YouTube link: the link input resolves to the
 * channel via /api/youtube/channel_from_video and lands in the artist's
 * youtube_channels (the search zone) at add-time.
 *
 * Run: node tests/test_add_artist_with_link_ui.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const APP_JS = path.join(__dirname, "..", "static", "app.js");
const src = fs.readFileSync(APP_JS, "utf8");

function makeSandbox(fetchFn) {
  const ids = ["artistInput", "ytLinkInput", "artistSuggest", "addArtistBtn",
               "addFolderBtn", "targetFolder", "libraryStatusMsg",
               "libraryContainer", "artistSearch", "blackList",
               "clientId", "clientSecret", "saveFolder", "audioQuality",
               "interval", "tolerance", "maxAlbums", "threads",
               "monitorEnabled", "fallback", "musicSource", "downloader",
               "ytCookieBrowser", "proxyUrl", "ytProxyUrl", "zvukToken",
               "yandexToken", "sourceHint", "downloaderHint", "sourceHomeBtn",
               "field_clientId", "field_clientSecret", "field_yandexToken",
               "field_zvukToken", "field_ytCookieBrowser", "appVersion",
               "libUpdateBtn", "artistCount"];
  const elements = {};
  for (const id of ids) {
    elements[id] = {id, tagName: id === "artistInput" || id === "ytLinkInput"
      ? "INPUT" : "BUTTON", textContent: "", innerHTML: "", disabled: false,
      dataset: {}, children: [], style: {}, value: "", options: []};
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
    setTimeout: () => 0,
    setInterval: () => 0,
    clearInterval: () => {},
    fetch: fetchFn,
    alert: () => {},
    localStorage: {getItem: () => null, setItem: () => {}},
    location: {href: "http://localhost/"},
    __els: elements,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(
    src + "\n;globalThis.__addArtist = () => addArtist();" +
          "globalThis.__setLang = (l) => { currentLang = l; };" +
          "globalThis.__setConfig = (c) => { config = c; };" +
          "globalThis.__setLibrary = (l) => { libraryData = l; };" +
          "globalThis.__getArtists = () => allArtists;",
    sandbox, {filename: "app.js"});
  return sandbox;
}

async function flush() {
  await new Promise(r => setTimeout(r, 20));
}

(async () => {
  // 1. A channel link is stored in youtube_channels at add-time.
  {
    const posts = [];
    const sb = makeSandbox((url, opts) => {
      posts.push({url, body: opts && opts.body ? JSON.parse(opts.body) : null});
      if (url === "/api/youtube/channel_from_video") {
        return Promise.resolve({json: async () =>
          ({ok: true, channel: "https://www.youtube.com/@MaskedWolf"})});
      }
      if (url === "/api/settings") {
        // Echo the saved artists back like the real backend does —
        // populateForm() rebuilds allArtists from this response.
        return Promise.resolve({json: async () => ({
          ok: true,
          artists: (opts && opts.body ? JSON.parse(opts.body).artists : []),
        })});
      }
      if (url === "/api/library/update") {
        return Promise.resolve({json: async () => ({ok: true})});
      }
      if (url === "/api/library") {
        return Promise.resolve({json: async () => ({artists: []})});
      }
      return Promise.resolve({json: async () => ({ok: true})});
    });
    sb.__setLang("RU");
    sb.__setConfig({});
    sb.__setLibrary({artists: []});
    sb.__els.artistInput.value = "Masked Wolf";
    sb.__els.ytLinkInput.value = "https://www.youtube.com/@MaskedWolf/videos";

    await sb.__addArtist();
    await flush();

    const res = posts.find(p => p.url === "/api/youtube/channel_from_video");
    assert.ok(res, "the link is resolved via the backend");
    assert.strictEqual(res.body.url,
      "https://www.youtube.com/@MaskedWolf/videos");

    const added = sb.__getArtists().find(a => a.name === "Masked Wolf");
    assert.ok(added, "the artist is added");
    assert.deepStrictEqual(added.youtube_channels,
      ["https://www.youtube.com/@MaskedWolf"],
      "the search zone is set at add-time");
    assert.strictEqual(sb.__els.ytLinkInput.value, "",
      "the link input is cleared after a successful add");
    console.log("ok  channel link -> youtube_channels at add-time");
  }

  // 2. An unrecognized link does NOT block the add: no channels, a warning.
  {
    const sb = makeSandbox((url, opts) => {
      if (url === "/api/youtube/channel_from_video") {
        return Promise.resolve({json: async () =>
          ({ok: false, message: "Не похоже на ссылку YouTube"})});
      }
      if (url === "/api/settings") {
        return Promise.resolve({json: async () => ({
          ok: true,
          artists: (opts && opts.body ? JSON.parse(opts.body).artists : []),
        })});
      }
      return Promise.resolve({json: async () => ({ok: true, artists: []})});
    });
    sb.__setLang("RU");
    sb.__setConfig({});
    sb.__setLibrary({artists: []});
    sb.__els.artistInput.value = "Кто-то";
    sb.__els.ytLinkInput.value = "https://vk.com/something";

    await sb.__addArtist();
    await flush();

    const added = sb.__getArtists().find(a => a.name === "Кто-то");
    assert.ok(added, "a bad link does not block the add");
    assert.ok(!added.youtube_channels,
      "no zone is set from an unrecognized link");
    assert.ok(sb.__els.libraryStatusMsg.innerHTML.includes("не распознана"),
      "the user is warned that the search stays global");
    console.log("ok  bad link -> add continues without a zone + warning");
  }

  // 3. No link -> the artist is added exactly as before.
  {
    const posts = [];
    const sb = makeSandbox((url, opts) => {
      posts.push(url);
      if (url === "/api/settings") {
        return Promise.resolve({json: async () => ({
          ok: true,
          artists: (opts && opts.body ? JSON.parse(opts.body).artists : []),
        })});
      }
      return Promise.resolve({json: async () => ({ok: true, artists: []})});
    });
    sb.__setLang("RU");
    sb.__setConfig({});
    sb.__setLibrary({artists: []});
    sb.__els.artistInput.value = "Обычный";
    sb.__els.ytLinkInput.value = "";

    await sb.__addArtist();
    await flush();

    assert.ok(!posts.includes("/api/youtube/channel_from_video"),
      "no resolution call without a link");
    const added = sb.__getArtists().find(a => a.name === "Обычный");
    assert.ok(added && !added.youtube_channels);
    console.log("ok  no link -> the old behavior");
  }

  console.log("passed");
})().catch(e => { console.error("FAIL\n   " + e.message); process.exit(1); });
