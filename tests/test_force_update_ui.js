/* The «⬆️ Обновить сейчас» button: forceUpdate() → POST /api/update/check
 * → poll /api/update/state → message or wait-for-restart + reload.
 *
 * Run: node tests/test_force_update_ui.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const APP_JS = path.join(__dirname, "..", "static", "app.js");
const src = fs.readFileSync(APP_JS, "utf8");

function makeSandbox(fetchScript) {
  const elements = {};
  for (const id of ["updateNowBtn", "libraryStatusMsg", "libCheckBtn",
                    "libUpdateBtn", "libImportFolderBtn", "libResetFilterBtn",
                    "libraryContainer", "artistSearch", "blackList"]) {
    elements[id] = {
      id, tagName: "BUTTON", textContent: "", innerHTML: "",
      disabled: false, dataset: {}, children: [], style: {},
    };
  }
  const timeouts = [];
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
    setTimeout: (fn, ms) => { timeouts.push({fn, ms}); return timeouts.length; },
    setInterval: () => 0,
    clearInterval: () => {},
    fetch: fetchScript,
    alert: () => {},
    localStorage: { getItem: () => null, setItem: () => {} },
    location: { href: "http://localhost/", reloaded: false,
                reload() { this.reloaded = true; } },
    __els: elements,
    __timeouts: timeouts,
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(
    src + "\n;globalThis.__forceUpdate = () => forceUpdate();" +
          "globalThis.__poll = () => pollUpdateState();" +
          "globalThis.__setLang = (l) => { currentLang = l; };",
    sandbox, { filename: "app.js" });
  return sandbox;
}

async function drain(sandbox, n) {
  for (let i = 0; i < (n || 5); i++) {
    // Let the fetch promise chains flush BEFORE and AFTER each step.
    await new Promise(r => setTimeout(r, 10));
    const t = sandbox.__timeouts.shift();
    if (!t) continue;
    try { await t.fn(); } catch (e) { /* hideLibStatus et al */ }
  }
}

(async () => {
  // 1. up_to_date: the button is re-enabled, the status explains.
  {
    const sb = makeSandbox((url, opts) => {
      if (url === "/api/update/check" && opts && opts.method === "POST") {
        assert.strictEqual(JSON.parse(opts.body).force, true,
          "the UI always asks for a force check");
        return Promise.resolve({json: async () => ({ok: true})});
      }
      if (url === "/api/update/state") {
        return Promise.resolve({json: async () => ({
          ok: true, running: false,
          result: {ok: true, action: "up_to_date", message: "актуальна (1.2.3)"},
        })});
      }
      return Promise.reject(new Error("unexpected " + url));
    });
    sb.__setLang("RU");
    await sb.__forceUpdate();
    await drain(sb, 3);
    assert.strictEqual(sb.__els.updateNowBtn.disabled, false,
      "the button is re-enabled after up_to_date");
    assert.ok(sb.__els.libraryStatusMsg.innerHTML.includes("1.2.3"),
      "the status shows the current version");
    assert.ok(!sb.location.reloaded, "no reload when up to date");
    console.log("ok  up_to_date keeps the page intact");
  }

  // 2. updated: poll reports the applied version, the page waits and reloads.
  {
    let statusCalled = false;
    const sb = makeSandbox((url) => {
      if (url === "/api/update/state") {
        return Promise.resolve({json: async () => ({
          ok: true, running: false,
          result: {ok: true, action: "updated", version: "9.9.9", files: 3},
        })});
      }
      if (url === "/api/status") {
        statusCalled = true;
        return Promise.resolve({json: async () => ({})});
      }
      return Promise.reject(new Error("unexpected " + url));
    });
    sb.__setLang("RU");
    await sb.__poll();
    await drain(sb, 3);
    assert.ok(sb.__els.libraryStatusMsg.innerHTML.includes("9.9.9"),
      "the status names the applied version");
    assert.ok(statusCalled, "the page waits for the server to come back");
    assert.ok(sb.location.reloaded, "the page reloads after the restart");
    console.log("ok  updated -> wait for the server back + reload");
  }

  // 3. The server died mid-check (execv): the state poll fails, the UI
  //    switches to wait-and-reload; after a couple of failed /api/status
  //    probes the NEW server answers and the page reloads.
  {
    let statusTries = 0;
    const sb = makeSandbox((url) => {
      if (url === "/api/status") {
        statusTries += 1;
        if (statusTries < 3) return Promise.reject(new Error("ECONNREFUSED"));
        return Promise.resolve({json: async () => ({})});
      }
      return Promise.reject(new Error("ECONNREFUSED"));
    });
    sb.__setLang("RU");
    await sb.__poll();
    await drain(sb, 6);
    assert.ok(sb.__els.libraryStatusMsg.innerHTML.includes("Перезапуск"),
      "the status explains the restart");
    assert.ok(statusTries >= 3, "the page retried until the server returned");
    assert.ok(sb.location.reloaded, "reload after the server is back");
    console.log("ok  dead server -> wait-and-reload");
  }

  console.log("passed");
})().catch(e => { console.error("FAIL\n   " + e.message); process.exit(1); });
