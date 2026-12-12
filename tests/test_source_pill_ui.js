/* The source-page pill (0.5.66): _trackSourcePillHtml(trk) renders an
 * anchor to the downloader page (YouTube/Zvuk), safe when there is no
 * link, and never leaks unescaped URLs.
 *
 * Run: node tests/test_source_pill_ui.js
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
  src + "\n;globalThis.__pill = (t) => _trackSourcePillHtml(t);" +
        "globalThis.__setLang = (l) => { currentLang = l; };",
  sandbox, { filename: "app.js" });

(async () => {
  sandbox.__setLang("RU");

  // 1. a Zvuk link renders as an anchor with the URL, RU tooltip
  const zvuk = sandbox.__pill({
    source_url: "https://zvuk.com/track/123456", source: "zvuk" });
  assert.ok(zvuk.includes('href="https://zvuk.com/track/123456"'),
            "href present: " + zvuk);
  assert.ok(zvuk.includes('target="_blank"') &&
            zvuk.includes('rel="noopener"'), "opens in a new tab safely");
  assert.ok(zvuk.includes("Открыть страницу загрузчика (Zvuk)"),
            "RU tooltip names the source: " + zvuk);
  assert.ok(zvuk.includes("source-pill"), "pill class present");

  // 2. a YouTube link names YouTube
  const yt = sandbox.__pill({
    source_url: "https://www.youtube.com/watch?v=abc123", source: "youtube" });
  assert.ok(yt.includes("(YouTube)"), "tooltip names YouTube: " + yt);

  // 3. no link -> empty string (nothing rendered)
  assert.strictEqual(sandbox.__pill({}), "");
  assert.strictEqual(sandbox.__pill(null), "");

  // 4. the URL is escaped (quotes can't break out of the attribute)
  const sneaky = sandbox.__pill({
    source_url: 'https://x/?a=1" onmouseover="alert(1)', source: "youtube" });
  assert.ok(!sneaky.includes('" onmouseover="alert'),
            "quotes are escaped: " + sneaky);

  console.log("ok  source pill renders/escapes/falls back");
  console.log("ALL OK");
})().catch(e => { console.error(e); process.exit(1); });
