let config = {};
let allArtists = [];
let allBlack = [];
let searchTimeout = null;
let searchReqId = 0;

let libraryData = { artists: [] };
let expandedNodes = {}; // persistent expanded states: "art_Name", "alb_Name_ID", "genre_Name"
/* Folder that newly added artists are filed into. Chosen from the dropdown
 * next to the "+" button, or by clicking a folder header in the tree; empty
 * means "no folder", i.e. the artist lands at the root of the library.
 * Remembered across reloads so a batch of additions stays in one place. */
let activeFolder = "";
let currentlyCopiedText = "";
let lastLogsHtml = "";
let currentLogsCached = [];
let lastLibraryHtml = "";

// Background jobs we have started on the server. job_id -> {kind, name, state}
let bgTracked = {};

function trackBgJob(jobId, kind, name) {
  if (!jobId) return;
  bgTracked[jobId] = { kind: kind, name: name || "", state: "queued" };
}

let currentLang = localStorage.getItem("tracker_lang") || "RU-Russian";
let loadedTranslations = {}; // holds current loaded language keys with fallback

/* ------------------------------- helpers ------------------------------ */

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

/* Unified inline icon set — one stroke style, one size, colored by the
   current text color (currentColor), so every control looks coherent. */
const _ICON_PATHS = {
  users: '<path d="M17 21v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  folder: '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>',
  globe: '<circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>',
  tv: '<rect x="2" y="7" width="20" height="13" rx="2"/><path d="M17 2l-5 5-5-5"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5"/><path d="M12 15V3"/>',
  headphones: '<path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3v3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3v3z"/>',
  bolt: '<path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>',
  ban: '<circle cx="12" cy="12" r="10"/><path d="M4.93 4.93l14.14 14.14"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
  warn: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  plus: '<path d="M12 5v14"/><path d="M5 12h14"/>',
  x: '<path d="M18 6L6 18"/><path d="M6 6l12 12"/>',
};

function ico(name) {
  return '<svg class="ico" viewBox="0 0 24 24" width="13" height="13" fill="none" ' +
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
    'stroke-linejoin="round" aria-hidden="true">' + (_ICON_PATHS[name] || "") + '</svg>';
}

function fmtBytes(b) {
  if (b === null || b === undefined || isNaN(Number(b))) return "";
  const u = ["B", "KB", "MB", "GB"];
  let i = 0, v = Number(b);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return v.toFixed(v >= 100 || i === 0 ? 0 : 1) + " " + u[i];
}

function fmtSpeed(s) { return s ? fmtBytes(s) + "/s" : ""; }

function fmtEta(sec) {
  if (sec === null || sec === undefined || isNaN(sec)) return "";
  sec = Math.max(0, Math.round(sec));
  const m = Math.floor(sec / 60), s = sec % 60;
  return m + ":" + String(s).padStart(2, "0");
}

function showLibStatus(msg) {
  const el = document.getElementById("libraryStatusMsg");
  if (el) {
    el.innerHTML = `<span style="vertical-align: middle;">${msg}</span>`;
    el.style.display = "flex";
  }
}

function hideLibStatus() {
  const el = document.getElementById("libraryStatusMsg");
  if (el) {
    el.style.display = "none";
  }
}

/* ------------------------- Localization Extensible System ------------------------ */

async function loadAvailableLanguages() {
  try {
    const res = await fetch("/api/translations");
    const list = await res.json();
    const select = document.getElementById("langSelect");
    if (!select) return;
    
    select.innerHTML = "";
    list.forEach(lang => {
      const parts = lang.split("-");
      const label = parts[1] || parts[0];
      const opt = document.createElement("option");
      opt.value = lang;
      opt.textContent = label;
      select.appendChild(opt);
    });
    
    if (!list.includes(currentLang)) {
      currentLang = list[0] || "RU-Russian";
    }
    select.value = currentLang;
  } catch (err) {
    console.error("Failed to load available languages:", err);
  }
}

async function loadLanguage(langName) {
  try {
    const baselineRes = await fetch("/api/translations/EN-English");
    const baseline = await baselineRes.json();
    
    if (langName !== "EN-English") {
      const res = await fetch(`/api/translations/${langName}`);
      const target = await res.json();
      loadedTranslations = Object.assign({}, baseline, target);
    } else {
      loadedTranslations = baseline;
    }
    
    applyLanguage();
    if (loadedTranslations.appTitle) {
      document.title = loadedTranslations.appTitle.replace(/^🎵\s*/, "") || "MuseNest";
    }
  } catch (err) {
    console.error(`Failed to load translation ${langName}:`, err);
  }
}

async function changeLanguage() {
  const select = document.getElementById("langSelect");
  if (!select) return;
  currentLang = select.value;
  localStorage.setItem("tracker_lang", currentLang);
  await loadLanguage(currentLang);
}

function applyLanguage() {
  const dict = loadedTranslations || {};
  // Server-baked values that must never come from a translation dict:
  // the version badge (a dict key «appVersion» would blank it otherwise).
  const nonTranslatable = new Set(["appVersion"]);
  
  for (const id in dict) {
    if (nonTranslatable.has(id)) continue;
    const el = document.getElementById(id);
    if (el) {
      if (el.tagName === "INPUT") {
        el.placeholder = dict[id];
      } else if (el.children && el.children.length > 0) {
        // Containers must keep their children: a textContent assignment
        // would destroy nested elements (the h1 used to swallow the
        // version badge this way).
        continue;
      } else {
        el.textContent = dict[id];
      }
    }
  }

  const searchEl = document.getElementById("artistSearch");
  if (searchEl) searchEl.placeholder = dict.search_placeholder || "Search...";
  
  const artistInputEl = document.getElementById("artistInput");
  if (artistInputEl) artistInputEl.placeholder = dict.artist_input_placeholder || "Artist...";
  
  const blackInputEl = document.getElementById("blackInput");
  if (blackInputEl) blackInputEl.placeholder = dict.black_input_placeholder || "Exclude...";

  const proxyUrlEl = document.getElementById("proxyUrl");
  if (proxyUrlEl) proxyUrlEl.placeholder = dict.proxyUrlPlaceholder || "socks5://127.0.0.1:1080";

  const saveFolderEl = document.getElementById("saveFolder");
  if (saveFolderEl) saveFolderEl.placeholder = dict.saveFolderPlaceholder || "downloads";

  const artsHint = document.querySelector(".add-wrap + .hint");
  if (artsHint) artsHint.textContent = dict.artists_hint || "";

  const blHint = document.querySelector("#blackList + .hint");
  if (blHint) blHint.textContent = dict.blacklist_hint || "";

  renderLibraryTree(document.getElementById("artistSearch").value);
  renderBlack();
}

/* ------------------------- Settings & Controls ------------------------ */

async function loadSettings() {
  try {
    const res = await fetch("/api/settings");
    config = await res.json();
    populateForm();
  } catch (err) {
    console.error("Failed to load settings:", err);
  }
}

/* Which credential fields each metadata source needs, where to get them, and
 * what to warn about. Drives the left settings block: the source is picked
 * first, and only then do its key fields appear. */
const SOURCE_INFO = {
  spotify: {
    fields: ["clientId", "clientSecret"],
    home: "https://developer.spotify.com/dashboard",
    hint: "Нужны Client ID и Client Secret. Без Premium на аккаунте приложения метаданные неполные.",
  },
  deezer: {
    fields: [],
    home: "https://www.deezer.com",
    hint: "Ключи не нужны — каталог доступен без регистрации.",
  },
  yandex: {
    fields: ["yandexToken"],
    home: "https://music.yandex.ru",
    hint: "Нужен OAuth-токен. Без него доступны не все альбомы.",
  },
  zvuk: {
    fields: ["zvukToken"],
    home: "https://zvuk.com",
    hint: "Нужен токен; для качества high/flac — paid-подписка. Без токена каталог может быть пустым.",
  },
  musicbrainz: {
    fields: [],
    home: "https://musicbrainz.org",
    hint: "Ключи не нужны. Метаданные открытые, но без обложек и части альбомов.",
  },
};

const DOWNLOADER_INFO = {
  youtube: {
    fields: ["ytCookieBrowser"],
    hint: "Файл берётся с YouTube через yt-dlp. Нужен ffmpeg для конвертации в mp3.",
  },
  zvuk: {
    fields: ["zvukToken"],
    hint: "Файл берётся напрямую со Zvuk. Требуется токен выше.",
  },
};

/* Show only the credential fields relevant to the selected source/downloader
 * and point the "open source" button at the right site. */
function applySourceVisibility() {
  const srcEl = document.getElementById("musicSource");
  const dlEl = document.getElementById("downloader");
  const src = (srcEl && srcEl.value) || "deezer";
  const dl = (dlEl && dlEl.value) || "youtube";
  const sInfo = SOURCE_INFO[src] || { fields: [], home: "", hint: "" };
  const dInfo = DOWNLOADER_INFO[dl] || { fields: [], hint: "" };

  const wanted = {};
  (sInfo.fields || []).forEach((f) => { wanted[f] = true; });
  (dInfo.fields || []).forEach((f) => { wanted[f] = true; });

  // Every credential field lives in a wrapper with id "field_<inputId>".
  ["clientId", "clientSecret", "yandexToken", "zvukToken", "ytCookieBrowser"].forEach((id) => {
    const wrap = document.getElementById("field_" + id);
    if (wrap) wrap.style.display = wanted[id] ? "" : "none";
  });

  const hintEl = document.getElementById("sourceHint");
  if (hintEl) hintEl.textContent = sInfo.hint || "";

  const dlHintEl = document.getElementById("downloaderHint");
  if (dlHintEl) {
    // A zvuk- track id can only be served by Zvuk, so _downloader_for()
    // overrides this picker: Zvuk is tried first and YouTube becomes the
    // fallback. Say so instead of promising YouTube outright.
    dlHintEl.textContent = (src === "zvuk" && dl === "youtube")
      ? "Треки Zvuk имеют id «zvuk-…», поэтому сначала файл берётся со Zvuk; "
        + "YouTube — запасной путь, если Zvuk не отдаст поток."
      : (dInfo.hint || "");
  }

  const btn = document.getElementById("sourceHomeBtn");
  if (btn) {
    btn.href = sInfo.home || "#";
    btn.style.display = sInfo.home ? "" : "none";
    btn.title = "Открыть " + src;
  }
}

function populateForm() {
  const verEl = document.getElementById("appVersion");
  if (verEl && config.app_version) {
    // Never CLEAR the badge: the server bakes the version into the HTML,
    // a response without app_version must not blank it out.
    verEl.textContent = "v" + config.app_version;
  }
  // The app came back with a NEW version while this page was open (a
  // manual run.bat restart or an auto-update): reload once so the new
  // HTML and ?v= assets arrive — a stale page otherwise pretends that
  // «nothing changes».
  if (window.MUSENEST_BOOT_VERSION && config.app_version
      && config.app_version !== window.MUSENEST_BOOT_VERSION
      && !window._mnReloadGuard) {
    window._mnReloadGuard = true;
    showLibStatus(currentLang.startsWith("RU")
      ? "🔁 Приложение перезапустилось (v" + config.app_version
        + ") — обновляю страницу..."
      : "🔁 The app restarted (v" + config.app_version
        + ") — refreshing the page...");
    setTimeout(() => location.reload(), 900);
    return;
  }
  document.getElementById("clientId").value = config.spotify_client_id || "";
  document.getElementById("clientSecret").value = config.spotify_client_secret || "";
  document.getElementById("saveFolder").value = config.save_folder || "";
  document.getElementById("audioQuality").value = config.audio_quality || "320";
  document.getElementById("interval").value = config.monitor_interval_minutes || 60;
  document.getElementById("tolerance").value = config.duration_tolerance_sec || 15;
  document.getElementById("maxAlbums").value = config.max_albums_per_artist || 99999;
  document.getElementById("threads").value = config.download_threads || 4;
  const dlpEl = document.getElementById("dlParallel");
  if (dlpEl) dlpEl.value = String(config.download_max_parallel || 1);
  const dldEl = document.getElementById("dlDelay");
  if (dldEl) dldEl.value = String(config.download_delay_sec != null ? config.download_delay_sec : 3.5);
  const msEl = document.getElementById("musicSource");
  if (msEl) msEl.value = config.music_source || "deezer";
  const dlEl = document.getElementById("downloader");
  if (dlEl) dlEl.value = config.downloader || "youtube";
  document.getElementById("monitorEnabled").checked = !!config.monitor_enabled;
  document.getElementById("fallback").checked = !!config.fallback_to_closest;
  const ytcEl = document.getElementById("ytCookieBrowser");
  if (ytcEl) ytcEl.value = config.youtube_cookie_browser || "";
  const prxEl = document.getElementById("proxyUrl");
  if (prxEl) prxEl.value = config.proxy || "";
  const ytPrxEl = document.getElementById("ytProxyUrl");
  if (ytPrxEl) ytPrxEl.value = config.youtube_proxy || "";
  const zvukEl = document.getElementById("zvukToken");
  if (zvukEl) zvukEl.value = config.zvuk_token || "";
  const yaTokEl = document.getElementById("yandexToken");
  if (yaTokEl) yaTokEl.value = config.yandex_token || "";

  allArtists = config.artists || [];
  allBlack = config.blacklist || [];
  renderBlack();
  
  const artistCountEl = document.getElementById("artistCount");
  if (artistCountEl) {
    artistCountEl.textContent = `(${allArtists.length})`;
  }
  
  syncTileTexts();
  applySourceVisibility();
}

function syncTileTexts() {
  ['interval', 'tolerance', 'maxAlbums', 'threads', 'dlParallel', 'dlDelay'].forEach(id => {
    const sel = document.getElementById(id);
    const txt = document.getElementById('txt_' + id);
    if (sel && txt) {
      txt.textContent = sel.options[sel.selectedIndex]?.text || '';
    }
  });
}

async function saveSettings() {
  const dldVal = parseFloat((document.getElementById("dlDelay") || {}).value);
  const data = {
    spotify_client_id: document.getElementById("clientId").value.trim(),
    spotify_client_secret: document.getElementById("clientSecret").value.trim(),
    save_folder: document.getElementById("saveFolder").value.trim(),
    audio_quality: document.getElementById("audioQuality").value,
    monitor_interval_minutes: parseInt(document.getElementById("interval").value) || 60,
    duration_tolerance_sec: parseInt(document.getElementById("tolerance").value) || 15,
    max_albums_per_artist: parseInt(document.getElementById("maxAlbums").value) || 99999,
    download_threads: parseInt(document.getElementById("threads").value) || 4,
    download_max_parallel: parseInt((document.getElementById("dlParallel") || {}).value) || 1,
    download_delay_sec: isNaN(dldVal) ? 3.5 : dldVal,
    monitor_enabled: document.getElementById("monitorEnabled").checked,
    fallback_to_closest: document.getElementById("fallback").checked,
    youtube_cookie_browser: (document.getElementById("ytCookieBrowser") || {}).value || "",
    proxy: (document.getElementById("proxyUrl") || {}).value || "",
    youtube_proxy: (document.getElementById("ytProxyUrl") || {}).value || "",
    zvuk_token: (document.getElementById("zvukToken") || {}).value || "",
    yandex_token: (document.getElementById("yandexToken") || {}).value || "",
    music_source: (document.getElementById("musicSource") || {}).value || config.music_source || "deezer",
    downloader: (document.getElementById("downloader") || {}).value || config.downloader || "youtube",
    artists: allArtists,
    folders: config.folders || [],
    blacklist: allBlack,
  };

  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(data),
    });
    config = await res.json();
    populateForm();
    const msg = document.getElementById("saveMsg");
    if (msg) {
      msg.textContent = loadedTranslations.save_ok || "Saved!";
      setTimeout(() => msg.textContent = "", 2500);
    }
  } catch (err) {
    alert((currentLang.startsWith("RU") ? "Ошибка сохранения: " : "Save error: ") + err);
  }
}

async function testSpotify() {
  await saveSettings();
  const btn = document.getElementById("testBtn");
  if (btn) btn.textContent = currentLang.startsWith("RU") ? "Проверка..." : "Testing...";
  try {
    const res = await fetch("/api/test_spotify", {method: "POST"});
    const data = await res.json();
    if (data.ok) {
      alert(loadedTranslations.api_ok || "Spotify connected!");
    } else {
      alert((loadedTranslations.api_err || "Spotify connection failed:") + " " + (data.message || "Invalid keys"));
    }
  } catch (err) {
    alert("Request error: " + err);
  } finally {
    if (btn) btn.textContent = loadedTranslations.testBtn || "Test Spotify API";
  }
}

async function pickFolder() {
  try {
    const res = await fetch("/api/pick_folder", {method: "POST"});
    const data = await res.json();
    if (data.ok && data.path) {
      document.getElementById("saveFolder").value = data.path;
    } else if (!data.canceled && data.message) {
      alert((currentLang.startsWith("RU") ? "Не удалось выбрать папку: " : "Failed to select folder: ") + data.message);
    }
  } catch (err) {
    alert(currentLang.startsWith("RU") ? "Ошибка связи с сервером" : "Server communication error");
  }
}

async function triggerScan() {
  await saveSettings();
  try {
    const res = await fetch("/api/scan", {method: "POST"});
    const data = await res.json();
    if (!data.ok && data.message) {
      alert(data.message);
    }
  } catch (err) {
    alert(currentLang.startsWith("RU") ? "Ошибка запуска сканирования" : "Failed to trigger scan");
  }
}

async function triggerStop() {
  try {
    await fetch("/api/stop", {method: "POST"});
  } catch (err) {
    console.error("Stop error:", err);
  }
}

/* ------------------------- Collapsible Library Tree ------------------------ */

async function loadLibrary() {
  try {
    const res = await fetch(`/api/library?_t=${Date.now()}`);
    libraryData = await res.json();
    renderLibraryTree(document.getElementById("artistSearch").value);
  } catch (err) {
    console.error("Failed to load library:", err);
  }
}

async function checkLibraryFiles() {
  await saveSettings(); // Save any newly typed save folder path first!
  const btn = document.getElementById("libCheckBtn");
  const oldText = btn.textContent;
  btn.textContent = currentLang.startsWith("RU") ? "⏳ Сверка..." : "⏳ Checking...";
  btn.disabled = true;
  btn.dataset.origText = oldText;
  showLibStatus(loadedTranslations.status_checking_files || "Checking files...");
  const data = await submitFilesCheckJob();
  if (!data.ok) {
    alert("Error: " + (data.message || ""));
    if (btn) { btn.textContent = oldText; btn.disabled = false; }
    hideLibStatus();
  }
}

/* ------------------------- Force update (UI) ------------------------
 * Runs the updater immediately: a new version is downloaded, applied and
 * the app restarts (state preserved); the page waits for the server to
 * come back and reloads with the new build. A force re-apply of the same
 * version repairs the app files from the branch. */

function _resetUpdateBtn() {
  const btn = document.getElementById("updateNowBtn");
  if (btn) {
    btn.disabled = false;
    btn.textContent = currentLang.startsWith("RU")
      ? "⬆️ Обновить сейчас" : "⬆️ Update now";
  }
}

function _waitServerBack() {
  // The updater replaced the process: poll until the app answers again,
  // then reload so the new ?v= assets are picked up.
  fetch("/api/status", {cache: "no-store"})
    .then(() => setTimeout(() => location.reload(), 1500))
    .catch(() => setTimeout(_waitServerBack, 2000));
}

function pollUpdateState() {
  fetch("/api/update/state")
    .then(r => r.json())
    .then(st => {
      if (st.running) {
        setTimeout(pollUpdateState, 1500);
        return;
      }
      const res = st.result || {};
      if (res.action === "updated") {
        showLibStatus(currentLang.startsWith("RU")
          ? `✅ Обновление применено (v${res.version}) — перезапуск...`
          : `✅ Update applied (v${res.version}) — restarting...`);
        _waitServerBack();
      } else if (res.action === "up_to_date") {
        _resetUpdateBtn();
        showLibStatus(currentLang.startsWith("RU")
          ? `✅ Версия ${res.message || "актуальна"}`
          : `✅ Already up to date ${res.message || ""}`);
        setTimeout(hideLibStatus, 4000);
      } else {
        _resetUpdateBtn();
        showLibStatus((currentLang.startsWith("RU")
          ? "⚠️ Обновление: " : "⚠️ Update: ") + (res.message || "ошибка"));
        setTimeout(hideLibStatus, 6000);
      }
    })
    .catch(() => {
      // No answer from /api/update/state: the server is already
      // restarting with the new version.
      showLibStatus(currentLang.startsWith("RU")
        ? "🔁 Перезапуск с новой версией..." : "🔁 Restarting with the new version...");
      _waitServerBack();
    });
}

async function forceUpdate() {
  const btn = document.getElementById("updateNowBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = currentLang.startsWith("RU")
      ? "⏳ Проверка..." : "⏳ Checking...";
  }
  showLibStatus(currentLang.startsWith("RU")
    ? "⏳ Проверка обновления..." : "⏳ Checking for updates...");
  try {
    await fetch("/api/update/check", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({force: true}),
    });
  } catch (e) { /* the state poll below handles a dying server */ }
  setTimeout(pollUpdateState, 800);
}

/* ------------------------- Downloader self-test (YouTube) ------------------------ */

function ytCheckShow(msg, ok) {
  const html = msg || "";
  const a = document.getElementById("ytCheckStatus");
  if (a) {
    a.innerHTML = html;
    a.style.color = ok ? "#10b981" : "#ef4444";
  }
  // Same message next to the button, so the user does not have to look at the
  // activity column to see the outcome.
  const b = document.getElementById("ytCheckResult");
  if (b) {
    b.innerHTML = html;
    b.style.color = ok ? "#10b981" : "#ef4444";
  }
}

/* Localized labels for downloader-check stages (backend sends stage_key). */
const YT_CHECK_STAGES = {
  prepare:      { RU: "Подготовка",              EN: "Preparing" },
  extract:      { RU: "Извлечение форматов",     EN: "Extracting formats" },
  download:     { RU: "Скачивание аудио",        EN: "Downloading audio" },
  download_done:{ RU: "Файл получен",            EN: "File downloaded" },
  convert:      { RU: "Конвертация в mp3",       EN: "Converting to mp3" },
  convert_done: { RU: "Конвертация завершена",   EN: "Conversion finished" },
  api:          { RU: "Проверка Zvuk API",       EN: "Checking Zvuk API" },
  token:        { RU: "Проверка токена",         EN: "Validating token" },
  done:         { RU: "Готово",                  EN: "Done" },
  failed:       { RU: "Ошибка проверки",         EN: "Check failed" },
  timeout:      { RU: "Таймаут проверки",        EN: "Check timed out" },
};

function ytCheckStageLabel(key, fallback) {
  const dict = (typeof loadedTranslations === "object" && loadedTranslations) || {};
  const fromDict = dict["ytCheckStage_" + key];
  if (fromDict) return fromDict;
  const pair = YT_CHECK_STAGES[key];
  if (!pair) return fallback || key || "";
  return currentLang && currentLang.startsWith("RU") ? pair.RU : pair.EN;
}

function ytCheckRender(state) {
  const wrap = document.getElementById("ytCheckProgress");
  const bar = document.getElementById("ytCheckBar");
  const stageEl = document.getElementById("ytCheckStageText");
  const pctEl = document.getElementById("ytCheckPct");
  const detailEl = document.getElementById("ytCheckDetail");
  if (!wrap || !bar) return;

  wrap.style.display = "";
  const pct = (state && typeof state.percent === "number") ? state.percent : 0;
  // No measurable progress yet -> indeterminate sliding bar instead of a frozen 0%.
  const indeterminate = state && state.status === "running" && pct <= 0;
  bar.className = "tbar-fill" + (indeterminate ? " ind" : "");
  bar.style.width = (indeterminate ? 40 : Math.max(2, Math.min(100, pct))) + "%";

  if (stageEl) {
    stageEl.textContent = ytCheckStageLabel(state && state.stage_key, state && state.stage);
  }
  if (pctEl) {
    const secs = state && state.elapsed_s ? (" · " + state.elapsed_s + " с") : "";
    pctEl.textContent = (indeterminate ? "" : Math.round(pct) + "%") + secs;
  }
  if (detailEl) detailEl.textContent = (state && state.message) || "";
}

function ytCheckSetButton(busy, oldText) {
  const btn = document.getElementById("ytCheckBtn");
  if (!btn) return;
  if (busy) {
    btn.dataset.oldText = btn.textContent;
    btn.textContent = currentLang && currentLang.startsWith("RU") ? "⏳ Проверка…" : "⏳ Testing…";
    btn.disabled = true;
  } else {
    btn.textContent = oldText || btn.dataset.oldText || "▶️ Проверить загрузчик";
    btn.disabled = false;
  }
}

function ytCheckSummary(r, ok, detail) {
  const ru = !currentLang || currentLang.startsWith("RU");
  const parts = [];
  parts.push(r.ffmpeg ? "✅ ffmpeg" : (ru ? "❌ ffmpeg не найден" : "❌ ffmpeg not found"));
  if ((r.mode || "youtube") === "zvuk") {
    parts.push((ru ? "Zvuk токен: " : "Zvuk token: ") + (r.zvuk_token ? (ru ? "есть" : "yes") : (ru ? "нет" : "no")));
    parts.push((ru ? "качество: " : "quality: ") + (r.quality || "mid"));
    parts.push("Zvuk API: " + (r.api_reachable ? (ru ? "доступно" : "reachable") : (ru ? "недоступно" : "unreachable")));
  } else {
    parts.push("yt-dlp " + (r.yt_dlp_version || "?"));
    parts.push("cookies: " + (r.cookie_source || "none"));
  }
  return (ok ? "✅ " : "⚠️ ") + (detail || "") + "\n" + parts.join(" · ");
}

async function checkDownloader() {
  const ru = !currentLang || currentLang.startsWith("RU");
  ytCheckSetButton(true);
  ytCheckShow("⏳ " + (ru ? "Проверка загрузчика…" : "Testing downloader…"), false);
  ytCheckRender({ status: "running", stage_key: "prepare", percent: 0, elapsed_s: 0,
                  message: ru ? "запуск теста…" : "starting test…" });

  let runId = null;
  try {
    const res = await fetch("/api/downloader/check/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ timeout: 45 }),
    });
    const data = await res.json();
    if (!data || !data.ok || !data.run_id) {
      throw new Error((data && data.message) || ("HTTP " + res.status));
    }
    runId = data.run_id;
  } catch (err) {
    ytCheckShow("⚠️ " + err, false);
    ytCheckSetButton(false);
    const wrap = document.getElementById("ytCheckProgress");
    if (wrap) wrap.style.display = "none";
    return;
  }

  const startedAt = Date.now();
  const hardStop = startedAt + 180000; // safety net if the server never finishes

  const tick = async () => {
    let state = null;
    try {
      const res = await fetch("/api/downloader/check/state/" + runId);
      const data = await res.json();
      state = (data && data.ok) ? data.state : null;
    } catch (err) {
      // transient network hiccup: keep polling until the safety net kicks in
      state = null;
    }

    if (!state) {
      if (Date.now() > hardStop) {
        ytCheckShow("⚠️ " + (ru ? "Нет ответа от сервера" : "No response from server"), false);
        ytCheckSetButton(false);
        return;
      }
      setTimeout(tick, 1000);
      return;
    }

    ytCheckRender(state);

    if (state.status === "running") {
      if (Date.now() > hardStop) {
        ytCheckShow("⚠️ " + (ru ? "Проверка идёт слишком долго" : "Check is taking too long"), false);
        ytCheckSetButton(false);
        return;
      }
      setTimeout(tick, 600);
      return;
    }

    const r = state.result || {};
    const test = r.test || {};
    const ok = !!(r.ok && test.ok);
    ytCheckRender(Object.assign({}, state, { status: "done", percent: 100 }));
    ytCheckShow(ytCheckSummary(r, ok, test.message || state.message || "").replace(/\n/g, " · "), ok);
    console.log("[downloader_check]", r);
    if (!ok) {
      // Keep the details reachable without an alert that blocks the UI.
      const detailEl = document.getElementById("ytCheckDetail");
      if (detailEl) detailEl.textContent = (test.detail || test.message || "");
    }
    ytCheckSetButton(false);
  };

  setTimeout(tick, 400);
}

/* ------------------------- Force download (track / album / artist) ------------------------ */

async function manualDownload() {
  // Ручная загрузка одного трека (0.5.67): вставить ссылку, опционально
  // «артист — название», job покажет результат в статусе и в логе.
  const urlEl = document.getElementById("manualDownloadUrl");
  const nameEl = document.getElementById("manualDownloadName");
  const artEl = document.getElementById("manualDownloadArtist");
  const btn = document.getElementById("manualDownloadBtn");
  const url = urlEl ? urlEl.value.trim() : "";
  if (!url) {
    showLibStatus(currentLang.startsWith("RU")
      ? "⚠️ Вставьте ссылку YouTube или Zvuk"
      : "⚠️ Paste a YouTube or Zvuk link");
    setTimeout(hideLibStatus, 4000);
    return;
  }
  if (btn) { btn.disabled = true; btn.dataset.origText = btn.textContent; }
  try {
    const res = await fetch("/api/manual_download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: url,
        name: nameEl ? nameEl.value.trim() : "",
        artist: artEl ? artEl.value.trim() : "",
      }),
    });
    const data = await res.json();
    if (!data.ok) {
      showLibStatus((currentLang.startsWith("RU")
        ? "⚠️ " : "⚠️ ") + (data.message || "error"));
      setTimeout(hideLibStatus, 6000);
      return;
    }
    trackBgJob(data.job_id, "download",
      nameEl ? (nameEl.value.trim() || url) : url);
    showLibStatus(currentLang.startsWith("RU")
      ? `⏳ Ручная загрузка (${data.kind === "zvuk" ? "Zvuk" : "YouTube"})...`
      : `⏳ Manual download (${data.kind === "zvuk" ? "Zvuk" : "YouTube"})...`);
    urlEl.value = "";
    if (nameEl) nameEl.value = "";
  } catch (e) {
    showLibStatus("⚠️ " + e);
    setTimeout(hideLibStatus, 6000);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = btn.dataset.origText || "⬇️";
    }
  }
}

/* =========================================================================
 * Нативный загрузчик (0.5.75) — вкладка в духе Stacher: настоящий yt-dlp со
 * всеми аргументами в человекочитаемом виде + живой превью команды.
 * ========================================================================= */

let _mainTab = "library";
let _nativeTimer = null;
let _nativeJobId = null;
let _nativePreviewTimer = null;

function showMainTab(tab) {
  _mainTab = tab;
  const lib = document.getElementById("tabPageLibrary");
  const dl = document.getElementById("tabPageDownloader");
  const bLib = document.getElementById("tabBtnLibrary");
  const bDl = document.getElementById("tabBtnDownloader");
  if (!lib || !dl || !bLib || !bDl) return;
  const ru = currentLang.startsWith("RU");
  lib.style.display = tab === "library" ? "" : "none";
  dl.style.display = tab === "downloader" ? "" : "none";
  bLib.className = "btn " + (tab === "library" ? "tab-btn-active" : "btn-secondary");
  bDl.className = "btn " + (tab === "downloader" ? "tab-btn-active" : "btn-secondary");
  bLib.textContent = ru ? "📚 Библиотека" : "📚 Library";
  bDl.textContent = ru ? "⬇️ Загрузчик" : "⬇️ Downloader";
  try { localStorage.setItem("musenest_maintab", tab); } catch (e) {}
  if (tab === "downloader") nativeOptionsChanged();
}

function restoreMainTab() {
  let saved = null;
  try { saved = localStorage.getItem("musenest_maintab"); } catch (e) {}
  showMainTab(saved === "downloader" ? "downloader" : "library");
}

function nativeCollectOptions() {
  const g = (id) => (document.getElementById(id) || {}).value || "";
  const c = (id) => { const el = document.getElementById(id); return !!(el && el.checked); };
  let folder = g("ndFolder");
  if (folder === "custom") folder = g("ndFolderCustom").trim();
  return {
    mode: g("ndMode") || "video",
    quality: g("ndQuality") || "best",
    audio_format: g("ndAudioFormat") || "mp3",
    container: g("ndContainer") || "",
    playlist: g("ndPlaylist") || "single",
    folder: folder,
    cookies_browser: g("ndCookies") || "",
    rate_limit: g("ndRate") || "",
    concurrent_fragments: g("ndFragments") || "1",
    filename_template: g("ndTemplate").trim(),
    embed_metadata: c("ndEmbedMeta"),
    embed_thumbnail: c("ndEmbedThumb"),
    embed_subs: c("ndEmbedSubs"),
    subs_lang: g("ndSubsLangs") || "ru,en",
    subs_auto: c("ndSubsAuto"),
    extra_args: g("ndExtra").trim(),
    trim: c("ndTrim"),
    trim_start: g("ndTrimStart").trim(),
    trim_end: g("ndTrimEnd").trim(),
    trim_keyframes: c("ndTrimKeyframes"),
  };
}

function nativeOptionsChanged() {
  // dependent rows
  const mode = (document.getElementById("ndMode") || {}).value || "video";
  const audioWrap = document.getElementById("ndAudioFormatWrap");
  if (audioWrap) audioWrap.style.display = mode === "audio" ? "" : "none";
  const subsRow = document.getElementById("ndSubsRow");
  if (subsRow) subsRow.style.display =
    (document.getElementById("ndEmbedSubs") || {}).checked ? "flex" : "none";
  const folderSel = document.getElementById("ndFolder") || {};
  const folderCustom = document.getElementById("ndFolderCustom");
  if (folderCustom) folderCustom.style.display =
    folderSel.value === "custom" ? "" : "none";
  if (folderSel.value === "custom" && !folderCustom.dataset.touched) {
    // once: keep whatever the user typed on later toggles
    folderCustom.dataset.touched = "1";
    folderCustom.addEventListener("input", () => {
      folderCustom.dataset.touched = "1";
    });
  }
  const trimRow = document.getElementById("ndTrimRow");
  if (trimRow) trimRow.style.display =
    (document.getElementById("ndTrim") || {}).checked ? "flex" : "none";
  const trimHint = document.getElementById("ndTrimHint");
  if (trimHint) trimHint.style.display =
    (document.getElementById("ndTrim") || {}).checked ? "" : "none";
  const thumb = document.getElementById("ndEmbedThumb") || {};
  if (mode === "video_only" && thumb.checked) thumb.checked = false;
  nativePreviewSoon();
}

function nativeFmtDur(s) {
  s = Number(s) || 0;
  if (!s) return "";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60),
        x = Math.round(s % 60);
  const mm = String(m).padStart(2, "0"), ss = String(x).padStart(2, "0");
  return h ? (h + ":" + mm + ":" + ss) : (m + ":" + ss);
}

let _nativeInfoTimer = null;

function nativeInfoSoon() {
  if (_nativeInfoTimer) clearTimeout(_nativeInfoTimer);
  _nativeInfoTimer = setTimeout(nativeInfo, 600);
}

async function nativeInfo() {
  const url = (document.getElementById("ndUrl") || {}).value || "";
  const card = document.getElementById("ndInfoCard");
  const errBox = document.getElementById("ndInfoError");
  if (!url.trim() || card == null) {
    if (card) card.style.display = "none";
    if (errBox) errBox.style.display = "none";
    return;
  }
  try {
    const res = await fetch("/api/native/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const data = await res.json();
    if (data.ok) {
      const thumb = document.getElementById("ndInfoThumb");
      if (thumb) {
        if (data.thumbnail) { thumb.src = data.thumbnail; thumb.style.display = ""; }
        else { thumb.removeAttribute("src"); thumb.style.display = "none"; }
      }
      const t = document.getElementById("ndInfoTitle");
      if (t) t.textContent = data.title || "";
      const m = document.getElementById("ndInfoMeta");
      if (m) m.textContent = [data.channel, nativeFmtDur(data.duration)]
        .filter(Boolean).join(" · ");
      if (card) card.style.display = "flex";
      if (errBox) errBox.style.display = "none";
    } else {
      if (card) card.style.display = "none";
      if (errBox) {
        errBox.textContent = "⚠ " + (data.message || "Не получить данные видео");
        errBox.style.display = "";
      }
    }
  } catch (err) { /* transient network hiccup — keep the previous state */ }
}

function nativePreviewSoon() {
  if (_nativePreviewTimer) clearTimeout(_nativePreviewTimer);
  _nativePreviewTimer = setTimeout(nativePreview, 300);
}

async function nativePreview() {
  const url = (document.getElementById("ndUrl") || {}).value || "";
  const box = document.getElementById("ndPreview");
  if (!url.trim()) {
    if (box) box.textContent = "—";
    return;
  }
  try {
    const res = await fetch("/api/native/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({ url }, nativeCollectOptions())),
    });
    const data = await res.json();
    if (box) box.textContent = data.command || (data.message ? "⚠ " + data.message : "—");
  } catch (err) {
    if (box) box.textContent = "⚠ " + err;
  }
}

function nativeRenderLog(st) {
  const box = document.getElementById("ndLog");
  if (!box) return;
  const lines = (st.log || []).slice(-80);
  const html = lines.map((l) => {
    const t = esc(l);
    if (l.startsWith("ERROR") || l.includes("ERROR:")) {
      return `<div style="color:#ef4444;">${t}</div>`;
    }
    if (l.startsWith("$")) {
      return `<div style="color:#8b5cf6;">${t}</div>`;
    }
    if (l.startsWith("PROG|")) return "";
    return `<div>${t}</div>`;
  }).join("");
  box.innerHTML = html;
  if (box.scrollTop + box.clientHeight < box.scrollHeight - 40) return;
  box.scrollTop = box.scrollHeight;
}

function nativeRenderState(st) {
  const wrap = document.getElementById("ndProgressWrap");
  const bar = document.getElementById("ndBar");
  const stage = document.getElementById("ndStage");
  const se = document.getElementById("ndSpeedEta");
  const cancelBtn = document.getElementById("ndCancelBtn");
  const startBtn = document.getElementById("ndStartBtn");
  const openBtn = document.getElementById("ndOpenFolderBtn");
  const running = st.state === "running";
  if (wrap) wrap.style.display = running ? "" : "none";
  if (cancelBtn) cancelBtn.style.display = running ? "" : "none";
  if (startBtn) startBtn.disabled = running;
  if (openBtn) openBtn.style.display = st.state === "done" ? "" : "none";
  if (bar) bar.style.width = (st.percent || 0) + "%";
  if (stage) {
    let t = st.stage || "";
    if (st.title) t = t + " — " + st.title;
    if (st.files && st.files.length > 1) t = t + ` [${st.files.length}]`;
    stage.textContent = t;
    stage.style.color = st.state === "error" ? "#ef4444" : "";
  }
  if (se) se.textContent = running ? `${st.speed || ""} ${st.eta ? "· ETA " + st.eta : ""}` : "";
  if (st.state === "error" && stage) stage.textContent = "⚠️ " + (st.error || "Ошибка");
  if (st.state === "cancelled" && stage) stage.textContent = "⏹ " + (st.error || "Остановлено");
  if (st.state === "done" && stage) {
    const ru = currentLang.startsWith("RU");
    stage.textContent = (ru ? "✅ Готово: " : "✅ Done: ") +
      (st.files || []).map((f) => esc(f)).join(", ");
  }
  nativeRenderLog(st);
}

async function nativeStart() {
  const url = (document.getElementById("ndUrl") || {}).value || "";
  if (!url.trim()) {
    alert(currentLang.startsWith("RU") ? "Вставь ссылку" : "Paste a link first");
    return;
  }
  const btn = document.getElementById("ndStartBtn");
  try {
    if (btn) btn.disabled = true;
    const res = await fetch("/api/native/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({ url }, nativeCollectOptions())),
    });
    const data = await res.json();
    if (data.ok && data.job_id) {
      _nativeJobId = data.job_id;
      try { localStorage.setItem("musenest_native_job", data.job_id); } catch (e) {}
      if (_nativeTimer) clearInterval(_nativeTimer);
      _nativeTimer = setInterval(nativePoll, 800);
      await nativePoll();
      showMainTab("downloader");
    } else {
      alert("Error: " + (data.message || "Не удалось запустить загрузку"));
    }
  } catch (err) {
    alert("Error: " + err);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function nativePoll() {
  if (!_nativeJobId) return;
  try {
    const res = await fetch("/api/native/state?job_id=" + encodeURIComponent(_nativeJobId));
    if (res.status === 404) {
      clearInterval(_nativeTimer);
      _nativeTimer = null;
      _nativeJobId = null;
      return;
    }
    const st = await res.json();
    if (!st.ok) return;
    nativeRenderState(st);
    if (st.state !== "running" && _nativeTimer) {
      clearInterval(_nativeTimer);
      _nativeTimer = null;
    }
  } catch (err) { /* transient network hiccup — keep polling */ }
}

async function nativeCancel() {
  if (!_nativeJobId) return;
  try {
    await fetch("/api/native/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: _nativeJobId }),
    });
    await nativePoll();
  } catch (err) {
    alert("Error: " + err);
  }
}

async function nativeOpenFolder() {
  if (!_nativeJobId) return;
  try {
    const res = await fetch("/api/native/open_result", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: _nativeJobId }),
    });
    const data = await res.json();
    if (!data.ok && data.message) alert("Error: " + data.message);
  } catch (err) {
    alert("Error: " + err);
  }
}

async function pinTrack(trkId, current) {
  const ru = currentLang.startsWith("RU");
  const val = prompt(
    ru ? "Ссылка YouTube/Zvuk для этого трека (пусто — вернуть автоматику):"
       : "YouTube/Zvuk link for this track (empty = back to auto):",
    current || "");
  if (val === null) return;   // Cancel — no change
  const url = val.trim();
  try {
    const res = await fetch("/api/track/pin_source", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ track_id: trkId, url: url || null }),
    });
    const data = await res.json();
    if (data.ok) {
      showLibStatus(url
        ? (ru ? "⚓ Источник закреплён за треком — перекачка возьмёт его"
              : "⚓ Source pinned — the next download uses it")
        : (ru ? "⚓ Закрепление снято — обычная автоматика"
              : "⚓ Pin cleared — back to automatic"));
      loadLibrary();
    } else if (data.message) {
      alert("Error: " + data.message);
    }
  } catch (err) {
    alert("Error: " + err);
  }
}

async function openArtistFolder(artName) {
  try {
    const res = await fetch("/api/open_folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ artist: artName }),
    });
    const data = await res.json();
    if (!data.ok && data.message) {
      alert("Error: " + data.message);
    }
  } catch (err) {
    alert("Error: " + err);
  }
}

async function openTrackFolder(trkId) {
  try {
    const res = await fetch("/api/open_track", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ track_id: trkId }),
    });
    const data = await res.json();
    if (!data.ok && data.message) {
      alert("Error: " + data.message);
    }
  } catch (err) {
    alert("Error: " + err);
  }
}

async function forceDownload(payload) {
  try {
    const res = await fetch("/api/force_download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (data.ok && data.job_id) {
      trackBgJob(data.job_id, "download", payload.name || "");
      showLibStatus(currentLang.startsWith("RU")
        ? `⏳ Форс-загрузка (${data.count || "?"} треков)...`
        : `⏳ Force downloading (${data.count || "?"} tracks)...`);
      return data;
    }
    if (!data.ok && data.message) {
      alert("Error: " + data.message);
    }
    return data;
  } catch (err) {
    alert("Error: " + err);
    return { ok: false };
  }
}

async function forceDownloadArtist(artName) {
  await forceDownload({ artist: artName, name: artName });
}

async function forceDownloadAlbum(artId, albId, artName) {
  await forceDownload({ artist_id: artId, album_id: albId, name: artName + " (альбом)" });
}

async function forceDownloadTrack(artId, albId, trkId, artName) {
  await forceDownload({ artist_id: artId, album_id: albId, track_id: trkId, name: artName + " (трек)" });
}

async function importLocalFolders() {
  await saveSettings();
  const btn = document.getElementById("libImportFolderBtn");
  if (!btn) return;
  const oldText = btn.textContent;
  btn.textContent = currentLang.startsWith("RU") ? "⏳ Импорт..." : "⏳ Importing...";
  btn.disabled = true;
  showLibStatus(currentLang.startsWith("RU") ? "🔍 Сканирование папки сохранения и сопоставление артистов..." : "Scanning save folder and resolving artists...");
  try {
    const res = await fetch("/api/library/import_local", { method: "POST" });
    const data = await res.json();
    if (data.ok) {
      if (data.added > 0) {
        libraryData = data.library;
        await loadSettings(); // sync config artists with frontend
        alert(currentLang.startsWith("RU") ? `Успешно импортировано новых артистов: ${data.added}!` : `Successfully imported ${data.added} new artists!`);
      } else {
        alert(data.message || (currentLang.startsWith("RU") ? "Новых артистов не обнаружено на диске." : "No new artists found on disk."));
      }
    } else {
      alert("Error: " + data.message);
    }
  } catch (err) {
    alert("Error: " + err);
  } finally {
    btn.textContent = oldText;
    btn.disabled = false;
    hideLibStatus();
  }
}

async function resetFilterErrors() {
  const btn = document.getElementById("libResetFilterBtn");
  const oldText = btn.textContent;
  btn.textContent = currentLang.startsWith("RU") ? "⏳ Сброс..." : "⏳ Resetting...";
  btn.disabled = true;
  try {
    const res = await fetch("/api/library/reset_filter_errors", { method: "POST" });
    const data = await res.json();
    if (data.ok) {
      libraryData = data.library;
      renderLibraryTree(document.getElementById("artistSearch").value);
    } else {
      alert("Error: " + data.message);
    }
  } catch (err) {
    alert("Error: " + err);
  } finally {
    btn.textContent = oldText;
    btn.disabled = false;
  }
}

async function submitResolveJob(onlyArtist) {
  try {
    const res = await fetch("/api/library/update", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(onlyArtist ? {artist: onlyArtist} : {}),
    });
    const data = await res.json();
    if (data.ok && data.job_id) {
      trackBgJob(data.job_id, "resolve", onlyArtist || "");
    }
    return data;
  } catch (err) {
    return { ok: false, message: String(err) };
  }
}

async function submitFilesCheckJob() {
  try {
    const res = await fetch("/api/library/check", { method: "POST" });
    const data = await res.json();
    if (data.ok && data.job_id) {
      trackBgJob(data.job_id, "files", "");
    }
    return data;
  } catch (err) {
    return { ok: false, message: String(err) };
  }
}

async function updateLibraryMetadata(onlyArtist) {
  await saveSettings();
  const btn = document.getElementById("libUpdateBtn");
  const oldText = btn ? btn.textContent : "";
  if (btn && !onlyArtist) {
    btn.textContent = currentLang.startsWith("RU") ? "⏳ Фон..." : "⏳ Bg...";
    btn.disabled = true;
    btn.dataset.origText = oldText;
  }
  showLibStatus(onlyArtist
    ? (currentLang.startsWith("RU") ? `⏳ Фоновая загрузка: ${onlyArtist}...` : `⏳ Background resolve: ${onlyArtist}...`)
    : (loadedTranslations.status_updating_net || "Updating metadata..."));
  const data = await submitResolveJob(onlyArtist);
  if (!data.ok) {
    alert("Error: " + (data.message || ""));
    if (btn) { btn.textContent = oldText; btn.disabled = false; }
    hideLibStatus();
  }
}

async function toggleIgnore(artistId, albumId, trackId, event) {
  event.stopPropagation();
  try {
    const res = await fetch("/api/library/toggle_ignore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ artist_id: artistId, album_id: albumId, track_id: trackId })
    });
    const data = await res.json();
    if (data.ok) {
      libraryData = data.library;
      renderLibraryTree(document.getElementById("artistSearch").value);
    }
  } catch (err) {
    console.error("Toggle ignore error:", err);
  }
}

function toggleNodeExpand(nodeKey) {
  expandedNodes[nodeKey] = !expandedNodes[nodeKey];
  const children = document.getElementById("children_" + nodeKey);
  const header = children?.previousElementSibling;
  const arrow = header?.querySelector(".tree-node-arrow");
  if (children && arrow) {
    if (expandedNodes[nodeKey]) {
      children.classList.add("expanded");
      arrow.classList.add("expanded");
      children.style.display = "block";
    } else {
      children.classList.remove("expanded");
      arrow.classList.remove("expanded");
      children.style.display = "none";
    }
  }
}

/* ------------------------- HTML5 Drag and Drop Handlers ------------------------ */

function onArtistDragStart(event, artName) {
  event.dataTransfer.setData("text/plain", artName);
  event.dataTransfer.setData("text/type", "artist");
  event.dataTransfer.effectAllowed = "move";
}

function onFolderDragStart(event, catName) {
  event.dataTransfer.setData("text/plain", catName);
  event.dataTransfer.setData("text/type", "folder");
  event.dataTransfer.effectAllowed = "move";
}

function onFolderDragOver(event, element) {
  event.preventDefault();
  element.style.borderColor = "#1db954";
  element.style.backgroundColor = "rgba(29, 185, 84, 0.12)";
}

function onFolderDragLeave(event, element) {
  element.style.borderColor = "rgba(29, 185, 84, 0.15)";
  element.style.backgroundColor = "rgba(29, 185, 84, 0.05)";
}

async function onArtistDrop(event, targetGenre, element) {
  event.preventDefault();
  if (element) {
    element.style.borderColor = "rgba(29, 185, 84, 0.15)";
    element.style.backgroundColor = "rgba(29, 185, 84, 0.05)";
  }
  
  const dragType = event.dataTransfer.getData("text/type");
  const value = event.dataTransfer.getData("text/plain");
  
  if (dragType === "artist") {
    if (value && value.toLowerCase() !== targetGenre.toLowerCase()) {
      await changeArtistGenrePath(value, targetGenre);
    }
  } else if (dragType === "folder") {
    if (value && value.toLowerCase() !== targetGenre.toLowerCase()) {
      await moveFolderCategory(value, targetGenre);
    }
  }
}

async function moveFolderCategory(oldPath, targetParentPath) {
  const oldParts = oldPath.split('/');
  const leafName = oldParts[oldParts.length - 1];
  
  // Calculate new nested path: "Rock" + "Symphonic" -> "Rock/Symphonic"
  const newPath = targetParentPath ? (targetParentPath + "/" + leafName) : leafName;
  
  if (oldPath === newPath) return;
  
  const confirmMsg = currentLang.startsWith("RU")
    ? `Вы действительно хотите переместить папку "${oldPath}" внутрь "${targetParentPath}"? Все артисты и файлы на диске будут перенесены.`
    : `Are you sure you want to move folder "${oldPath}" into "${targetParentPath}"? All artists and files on disk will be migrated.`;
    
  if (confirm(confirmMsg)) {
    showLibStatus(currentLang.startsWith("RU") ? `⏳ Перемещение папки ${oldPath}...` : `⏳ Migrating folder ${oldPath}...`);
    
    // 1. Update genre_path for all artists whose path starts with oldPath or is equal to it
    allArtists.forEach(a => {
      if (typeof a === "object") {
        let ap = (a.genre_path || "").trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
        if (ap === oldPath) {
          a.genre_path = newPath;
        } else if (ap.startsWith(oldPath + "/")) {
          a.genre_path = ap.replace(oldPath + "/", newPath + "/");
        }
      }
    });
    
    // 2. Update empty folders list in config
    if (config.folders) {
      config.folders = config.folders.map(f => {
        let fp = f.trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
        if (fp === oldPath) {
          return newPath;
        } else if (fp.startsWith(oldPath + "/")) {
          return fp.replace(oldPath + "/", newPath + "/");
        }
        return f;
      });
      config.folders = [...new Set(config.folders)];
    }
    
    // Physically relocate the folder on disk BEFORE saving the new config —
    // otherwise the UI categories and the disk layout drift apart and the
    // next scan re-downloads everything into the new place (duplicates).
    try {
      const res = await fetch("/api/folder/move", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({old_path: oldPath, new_path: newPath}),
      });
      const info = await res.json().catch(() => null);
      if (info && info.ok && info.moved > 0) {
        showLibStatus(currentLang.startsWith("RU")
          ? `📦 Перенесено файлов: ${info.moved}`
          : `📦 Files moved: ${info.moved}`);
      }
    } catch (e) { /* the files-check below reconciles the rest */ }
    await saveSettings();
    // Move any remaining files on disk into the new nested folder.
    await submitFilesCheckJob();
  }
}

/* ------------------------- Collapsible Folder Tree render engine ------------------------ */

function _trackSourcePillHtml(trk) {
  // The downloader-page button (0.5.66): YouTube watch page or Zvuk track
  // page — «иначе приходится открывать мп3 блокнотом и вырывать ссылку».
  // 0.5.79: a USER-PINNED source (⚓) wins — blue pill, anchor icon.
  if (!trk || (!trk.source_url && !trk.pinned_url)) return "";
  const isRu = currentLang.startsWith("RU");
  const pinned = !!trk.pinned_url;
  const url = trk.pinned_url || trk.source_url;
  const where = (pinned ? trk.pinned_source : trk.source) === "zvuk"
    ? "Zvuk" : "YouTube";
  const title = pinned
    ? (isRu ? "⚓ Свой источник трека (" + where + ") — задан вручную"
            : "⚓ Pinned track source (" + where + ") — set by hand")
    : (isRu ? "Открыть страницу загрузчика (" + where + ")"
            : "Open the downloader page (" + where + ")");
  const border = pinned ? "rgba(56,189,248,0.45)" : "rgba(139,92,246,0.25)";
  const hover = pinned ? "#38bdf8" : "#8b5cf6";
  const bg = pinned ? "rgba(56,189,248,0.12)" : "rgba(139,92,246,0.08)";
  const icon = pinned ? "⚓" : ico('link');
  return '<a class="source-pill" href="' + esc(url) + '"' +
    ' target="_blank" rel="noopener" onclick="event.stopPropagation()"' +
    ' title="' + esc(title) + '"' +
    ' style="cursor: pointer; padding: 1px 5px; border-radius: 8px;' +
    ' font-size: 0.6rem; display: inline-flex; align-items: center;' +
    ' gap: 2px; transition: all 0.15s ease; background: ' + bg + ';' +
    ' border: 1px solid ' + border + '; color:var(--text-muted);"' +
    ' onmouseover="this.style.borderColor=\'' + hover + '\'; this.style.color=\'' + hover + '\'"' +
    ' onmouseout="this.style.borderColor=\'' + border + '\';' +
    ' this.style.color=\'var(--text-muted)\'">' + icon + '</a>';
}

function renderLibraryTree(filter = "") {
  renderTargetFolder();  // folders may have appeared/vanished with the tree
  const container = document.getElementById("libraryContainer");
  if (!container) return;
  
  const f = filter.toLowerCase().trim();
  const libArtists = libraryData.artists || [];

  // Config artists that have no card in the library (a failed or still
  // pending resolve) must stay visible — otherwise they are invisible yet
  // "already in the list". Synthesize placeholder cards for them.
  const present = new Set(libArtists.map(a => (a.name || "").toLowerCase()));
  const phantoms = [];
  allArtists.forEach(a => {
    const nm = (typeof a === "object" ? a.name : a) || "";
    if (!nm || present.has(nm.toLowerCase())) return;
    present.add(nm.toLowerCase());
    phantoms.push({
      id: (typeof a === "object" && a.id) || null,
      name: nm,
      source: (typeof a === "object" && a.source) || "auto",
      genre_path: (typeof a === "object" && a.genre_path) || "",
      followers: 0,
      ignored: false,
      albums: [],
      loading: false,
      phantom: true,
    });
  });
  const artists = libArtists.concat(phantoms);

  if (artists.length === 0) {
    container.innerHTML = `
      <div style="color:var(--text-muted);font-style:italic;text-align:center;padding:1.5rem 0.5rem;font-size:0.85rem;">
        ${loadedTranslations.empty_list_hint || "List is empty."}
      </div>`;
    return;
  }

  // Collect all unique non-empty category/genre paths currently in use
  const existingGenres = [...new Set([
    ...(config.folders || []),
    ...allArtists.map(a => a.genre_path).filter(Boolean).map(g => g.trim())
  ])].sort();

  // Group artists by genre_path
  const groups = {};
  
  // Initialize folders so they exist in groups even if empty!
  existingGenres.forEach(cat => {
    groups[cat] = [];
  });
  groups[""] = []; // root category

  artists.forEach(art => {
    let gp = (art.genre_path || "").trim();
    gp = gp.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    if (!groups[gp]) groups[gp] = [];
    groups[gp].push(art);
  });

  // Get sorted list of categories (putting "No Category" at the bottom)
  const sortedCategories = Object.keys(groups).sort((a, b) => {
    if (a === "") return 1;
    if (b === "") return -1;
    return a.localeCompare(b);
  });
  
  let html = "";
  
  sortedCategories.forEach(cat => {
    const catArtists = groups[cat] || [];
    
    // Filter artists inside this category by search filter
    const matchedCategoryArtists = [];
    catArtists.forEach(art => {
      const artName = art.name || "";
      const artId = art.id || artName;
      const isArtIgnored = !!art.ignored;
      
      let artMatches = artName.toLowerCase().includes(f);
      let matchedAlbums = [];
      
      const realAlbums = art.albums || [];
      realAlbums.forEach(alb => {
        const albName = alb.name || "";
        const albId = alb.id;
        const isAlbIgnored = !!alb.ignored;
        
        let albMatches = albName.toLowerCase().includes(f);
        let matchedTracks = [];
        
        (alb.tracks || []).forEach(trk => {
          const trkName = trk.name || "";
          const trkMatches = trkName.toLowerCase().includes(f);
          
          if (!f || artMatches || albMatches || trkMatches) {
            matchedTracks.push(trk);
          }
        });
        
        if (!f || artMatches || albMatches || matchedTracks.length > 0) {
          matchedAlbums.push({
            ...alb,
            tracks: matchedTracks,
            forceExpand: f && (albMatches || matchedTracks.length > 0)
          });
        }
      });
      
      if (!f || artMatches || matchedAlbums.length > 0) {
        matchedCategoryArtists.push({
          ...art,
          albums: matchedAlbums,
          forceExpandArt: f && (artMatches || matchedAlbums.length > 0)
        });
      }
    });
    
    // Hide empty folders only if search query is active
    if (matchedCategoryArtists.length === 0 && (f !== "" || cat === "")) return;
    
    // Render the folder wrapper header (if it is a non-empty or empty genre folder)
    const isSpecialCategory = (cat !== "");
    if (isSpecialCategory) {
      // Stable, UNIQUE key per folder name. The old [^a-zA-Z0-9]→_ slug gave
      // identical keys to different Cyrillic names of the same length
      // ("Рок" and "Поп" both became "genre___"), so every header toggled
      // the first folder's children.
      const catKey = "genre_" + encodeURIComponent(cat).replace(/'/g, "%27");
      const isCatExpanded = f || !!expandedNodes[catKey];
      
      html += `
        <div class="genre-folder" style="margin-bottom: 10px;">
          <div onclick="toggleNodeExpand('${catKey}'); setTargetFolder('${esc(cat)}')" draggable="true" ondragstart="onFolderDragStart(event, '${esc(cat)}')" ondragover="onFolderDragOver(event, this)" ondragleave="onFolderDragLeave(event, this)" ondrop="onArtistDrop(event, '${esc(cat)}', this)" class="genre-folder-header" style="display: flex; align-items: center; justify-content: space-between; padding: 6px 10px; background: rgba(29, 185, 84, 0.05); border: 1px solid rgba(29, 185, 84, 0.15); border-radius: 6px; cursor: pointer; transition: all 0.15s ease; width: 100%;" onmouseover="this.style.borderColor='rgba(29,185,84,0.3)'" onmouseout="this.style.borderColor='rgba(29,185,84,0.15)'">
            <span style="font-size: 0.82rem; font-weight: 600; color: #1db954; display: flex; align-items: center; gap: 6px; user-select: none;">
              <span class="tree-node-arrow ${isCatExpanded ? 'expanded' : ''}" style="color: #1db954; font-size: 0.65rem;">▶</span>
              <span>📁 ${esc(cat)}</span>
              <span style="font-size: 0.72rem; font-weight: normal; color: var(--text-muted);">(${matchedCategoryArtists.length})</span>
            </span>
            <span style="display: flex; align-items: center; gap: 2px;">
              <button class="del-btn" onclick="event.stopPropagation(); renameFolderCategory('${esc(cat)}')" style="background: none; border: none; color: rgba(255,255,255,0.4); cursor: pointer; padding: 2px 6px; font-size: 0.75rem; transition: color 0.15s;" onmouseover="this.style.color='#8b5cf6'" onmouseout="this.style.color='rgba(255,255,255,0.4)'" title="${currentLang.startsWith("RU") ? 'Переименовать папку (файлы и артисты переедут)' : 'Rename folder (files and artists move too)'}">✏️</button>
              ${matchedCategoryArtists.length === 0 ? `<button class="del-btn" onclick="event.stopPropagation(); removeEmptyFolder('${esc(cat)}')" style="background: none; border: none; color: rgba(255,255,255,0.4); cursor: pointer; padding: 2px 6px; font-size: 0.75rem; transition: color 0.15s;" onmouseover="this.style.color='#ff4a4a'" onmouseout="this.style.color='rgba(255,255,255,0.4)'">✕</button>` : ""}
            </span>
          </div>
          <div class="tree-node-children ${isCatExpanded ? 'expanded' : ''}" id="children_${catKey}" style="padding: 6px 0 0 10px; border-left: 1px dashed rgba(29, 185, 84, 0.15); margin-left: 15px; margin-top: 4px; display: ${isCatExpanded ? 'block' : 'none'};">
      `;
      
      if (matchedCategoryArtists.length === 0) {
        html += `
          <div style="color:var(--text-muted);font-style:italic;font-size:0.75rem;padding:0.5rem 1rem;">
            ${currentLang.startsWith("RU") ? "Перетащите сюда артиста..." : "Drag an artist here..."}
          </div>
        `;
      }
    }
    
    // Render artists inside this category
    matchedCategoryArtists.forEach(art => {
      const artName = art.name || "";
      const artId = art.id || artName;
      const isArtIgnored = !!art.ignored;
      
      const realAlbums = art.albums || [];
      const isArtCompleted = realAlbums.length > 0 && realAlbums.every(alb => {
        const realTracks = alb.tracks || [];
        return realTracks.length > 0 && realTracks.every(t => t.downloaded);
      });
      
      const forceExpandArt = art.forceExpandArt;
      const artKey = "art_" + artName;
      const isArtExpanded = forceExpandArt || !!expandedNodes[artKey];
      
      let listenUrl = '';
      let listenTitle = 'Open Link';
      let clickHandler = '';
      let linkLabel = 'Catalog';
      const artConfig = (allArtists || []).find(a => a && (typeof a === "object" ? a.name : a) === artName);
      const artChannels = (artConfig && Array.isArray(artConfig.youtube_channels)) ? artConfig.youtube_channels : [];
      const artSource = (art.source || (artConfig && artConfig.source) || config.music_source || "deezer").toLowerCase() || "deezer";
      const knownSources = ["spotify", "deezer", "yandex", "zvuk"];
      // Both reads of config.music_source need the fallback: the condition
      // already had it, the value did not, so a config without music_source
      // threw a TypeError and the whole library tree failed to render.
      const globalSource = (config.music_source || "deezer").toLowerCase();
      const selSource = knownSources.includes(artSource) ? artSource : (knownSources.includes(globalSource) ? globalSource : "deezer");

      // The 🎧 link must lead to the artist's *own* monitoring platform:
      // with source=zvuk it used to always open Spotify, because the link
      // was built from whichever id happened to be saved first.
      const PLATFORM_LINKS = {
        spotify: { idKey: "spotify_id", url: id => 'https://open.spotify.com/artist/' + id,
                   label: 'Spotify', ru: 'Открыть Spotify', en: 'Open Spotify' },
        deezer:  { idKey: "deezer_id",  url: id => 'https://www.deezer.com/artist/' + id,
                   label: 'Deezer', ru: 'Открыть Deezer', en: 'Open Deezer' },
        yandex:  { idKey: "yandex_id",  url: id => 'https://music.yandex.ru/artist/' + id,
                   label: 'Яндекс', ru: 'Открыть Яндекс.Музыку', en: 'Open Yandex Music' },
        zvuk:    { idKey: "zvuk_id",    url: id => 'https://zvuk.com/artist/' + id,
                   label: 'Zvuk', ru: 'Открыть Zvuk', en: 'Open Zvuk' },
      };
      let matchedPlatform = null;
      for (const s of [selSource].concat(knownSources.filter(x => x !== selSource))) {
        const p = PLATFORM_LINKS[s];
        let pid = art[p.idKey] || null;
        if (!pid && art.id) {
          // Legacy heuristic: a 22-char alphanumeric is a Spotify id, digits
          // fit any numeric-platform id (deezer/yandex/zvuk all use digits).
          if (s === "spotify" && !/^\d+$/.test(String(art.id)) && String(art.id).length === 22) pid = art.id;
          else if (s !== "spotify" && /^\d+$/.test(String(art.id))) pid = art.id;
        }
        if (pid) { matchedPlatform = p; listenUrl = p.url(pid); break; }
      }
      if (matchedPlatform) {
        listenTitle = currentLang.startsWith("RU") ? matchedPlatform.ru : matchedPlatform.en;
        linkLabel = matchedPlatform.label;
      } else {
        listenTitle = currentLang.startsWith("RU") ? 'Ссылка не найдена' : 'No artist link';
        linkLabel = '—';
      }
      const artHeaderClass = art.loading ? "not-completed-gray" : (isArtCompleted ? "completed-green" : "not-completed-gray");

      html += `
        <div class="tree-node" draggable="true" ondragstart="onArtistDragStart(event, '${esc(artName)}')" style="margin-left: 0 !important; padding-left: 0 !important; border-left: 1px solid ${isArtCompleted ? 'rgba(16, 185, 129, 0.25)' : 'rgba(255, 255, 255, 0.06)'} !important; border-top: 1px solid ${isArtCompleted ? 'rgba(16, 185, 129, 0.25)' : 'rgba(255, 255, 255, 0.06)'}; border-right: 1px solid ${isArtCompleted ? 'rgba(16, 185, 129, 0.25)' : 'rgba(255, 255, 255, 0.06)'}; border-bottom: 1px solid ${isArtCompleted ? 'rgba(16, 185, 129, 0.25)' : 'rgba(255, 255, 255, 0.06)'}; background: rgba(255, 255, 255, 0.01); border-radius: 8px; margin-bottom: 10px; cursor: grab;">
          <div class="tree-node-header ${artHeaderClass}" onclick="toggleNodeExpand('${artKey}')" style="display: flex; flex-direction: column; align-items: stretch; padding: 10px 12px; gap: 4px; height: auto; border: none !important; border-bottom: 1px solid rgba(255,255,255,0.04) !important; border-radius: 8px 8px 0 0; background: ${isArtCompleted ? 'rgba(16, 185, 129, 0.03)' : 'rgba(255,255,255,0.02)'} !important;">
            
            <!-- TOP ROW: Name + Delete button -->
            <div style="display: flex; justify-content: space-between; align-items: center; width: 100%;">
              <span class="tree-node-title" title="${esc(artName)}" style="font-size: 0.92rem; font-weight: 600; display: flex; align-items: center; gap: 4px;">
                <span class="tree-node-arrow ${isArtExpanded ? 'expanded' : ''}">▶</span>
                <span class="${isArtIgnored ? 'ignored-text' : ''}" style="color: var(--text);">${esc(artName)}</span>
                ${art.loading ? `<span style="font-size:0.75rem; font-weight:normal; color:var(--text-muted); margin-left: 4px;">(${currentLang.startsWith("RU") ? "добавление..." : "adding..."})</span>` : ""}
              </span>
              <button class="del-btn" onclick="event.stopPropagation(); removeArtistByName('${esc(artName)}')" style="background: none; border: none; color: rgba(255,255,255,0.4); cursor: pointer; padding: 4px; font-size: 0.9rem; transition: color 0.15s;">✕</button>
            </div>
            
            <!-- BOTTOM ROW: uniform chip bar — wraps cleanly on narrow
                 columns, nothing is ever clipped -->
            <div class="tree-actions artist-meta" onclick="event.stopPropagation()">
              ${art.fallback_deezer ? `<span class="chip warn-chip" title="${esc(currentLang.startsWith("RU") ? "Каталог: Deezer или MusicBrainz (Spotify недоступен)" : "Catalog from Deezer or MusicBrainz (Spotify unavailable)")}">${ico('warn')}</span>` : ""}

              ${_artistPercentChipHtml(artName)}

              <span class="chip" title="Followers">${ico('users')} <b>${esc(art.followers != null ? art.followers.toLocaleString() : '0')}</b></span>

              <!-- Genre Subfolder Selector (No more text fields!) -->
              <span class="chip" title="${currentLang.startsWith("RU") ? 'Выберите папку или создайте новую' : 'Choose subfolder or create new'}">
                ${ico('folder')} <select class="genre-select" onchange="onGenreSelect('${esc(artName)}', this)" title="${currentLang.startsWith("RU") ? 'Выберите папку или создайте новую' : 'Choose subfolder or create new'}">
                  <option value="" ${!art.genre_path ? 'selected' : ''}>—</option>
                  ${existingGenres.map(g => `<option value="${esc(g)}" ${art.genre_path === g ? 'selected' : ''}>${esc(g)}</option>`).join('')}
                  <option value="__NEW_GENRE__" style="color: #1db954; font-weight: bold;">➕ ${currentLang.startsWith("RU") ? 'Новая...' : 'New...'}</option>
                </select>
              </span>

              <!-- Monitoring platform (source) selector -->
              <span class="chip" title="${esc(currentLang.startsWith("RU") ? "Площадка для мониторинга" : "Monitoring platform")}">
                ${ico('globe')} <select class="platform-select" onchange="onSourceSelect('${esc(artName)}', this)" title="${esc(currentLang.startsWith("RU") ? "Трекер для мониторинга: Spotify / Deezer / Яндекс / Zvuk" : "Monitoring tracker: Spotify / Deezer / Yandex / Zvuk")}">
                  <option value="spotify" ${selSource === "spotify" ? "selected" : ""}>Spotify</option>
                  <option value="deezer" ${selSource === "deezer" ? "selected" : ""}>Deezer</option>
                  <option value="yandex" ${selSource === "yandex" ? "selected" : ""}>Яндекс</option>
                  <option value="zvuk" ${selSource === "zvuk" ? "selected" : ""}>Zvuk</option>
                </select>
              </span>

              <!-- YouTube channel search zone: when set, audio for this artist
                   is searched ONLY inside these channels. Click opens a
                   dropdown with the channel list + add/remove. -->
              <span class="chip-wrap">
                <span class="chip channel-pill${artChannels.length ? ' active' : ''}" onclick="onChannelEdit('${esc(artName)}', event)" title="${esc(artChannels.length
                  ? (currentLang.startsWith("RU") ? 'Зона поиска YouTube: ' + artChannels.join(' | ') : 'YouTube search zone: ' + artChannels.join(' | '))
                  : (currentLang.startsWith("RU") ? 'Каналы не заданы — обычный глобальный поиск. Нажмите, чтобы ограничить поиск каналами артиста.' : 'No channels set — global search. Click to restrict the search to artist channels.'))}">${ico('tv')}${artChannels.length ? ` <span>${artChannels.length}</span>` : ""}</span>
                ${channelPopArtist === artName ? _channel_pop_html(artName, artChannels) : ""}
              </span>

              <!-- Per-artist downloader override -->
              <span class="chip" title="${esc(currentLang.startsWith("RU") ? "Загрузчик для этого артиста (переопределение)" : "Downloader for this artist (override)")}">
                ${ico('download')} <select class="downloader-select" onchange="onDownloaderSelect('${esc(artName)}', this)" title="${esc(currentLang.startsWith("RU") ? "Загрузчик: YouTube / Zvuk" : "Downloader: YouTube / Zvuk")}">
                  <option value="" ${!art.downloader ? "selected" : ""}>auto</option>
                  <option value="youtube" ${art.downloader === "youtube" ? "selected" : ""}>YouTube</option>
                  <option value="zvuk" ${art.downloader === "zvuk" ? "selected" : ""}>Zvuk</option>
                </select>
              </span>

              <!-- Headphone link -->
              <span class="chip listen-chip">
                <a href="${listenUrl ? esc(listenUrl) : '#'}" ${clickHandler ? `onclick="${clickHandler}"` : 'target="_blank"'} title="${esc(listenTitle)}">${ico('headphones')} <span class="lbl">${esc(linkLabel)}</span></a>
              </span>

              <!-- Force download whole artist -->
              <span class="chip force-chip" onclick="forceDownloadArtist('${esc(artName)}')" title="${esc(currentLang.startsWith("RU") ? "Форс-загрузка всех треков артиста" : "Force-download all artist tracks")}">${ico('bolt')}</span>

              <!-- Open artist folder in the file manager (0.5.73) -->
              <span class="chip folder-chip" onclick="openArtistFolder('${esc(artName)}')" title="${esc(currentLang.startsWith("RU") ? "Открыть папку артиста в проводнике" : "Open artist folder in Explorer")}">${ico('folder')}</span>

              <!-- Ignore button -->
              <span class="chip ignore-chip${isArtIgnored ? ' active' : ''}" onclick="toggleIgnore('${esc(artId)}', null, null, event)" title="${esc(loadedTranslations.ignore_label || "Ignore")}">${ico('ban')} <span>${loadedTranslations.ignore_label || "Ignore"}</span></span>
            </div>
          </div>
          <div class="tree-node-children ${isArtExpanded ? 'expanded' : ''}" id="children_${artKey}" style="padding: 6px 10px 10px 10px; background: rgba(8,10,15,0.28); border-radius: 0 0 8px 8px; margin-bottom: 0 !important; padding-bottom: 10px !important;">
      `;

      if (art.loading) {
        html += `
          <div style="color:var(--text-muted);font-style:italic;font-size:0.75rem;padding:0.5rem 1rem; display:flex; align-items:center; gap:0.5rem;">
            <span>⏳</span> ${currentLang.startsWith("RU") ? "Загрузка дискографии..." : "Loading discography..."}
          </div>
        `;
      }
      
      art.albums.forEach(alb => {
        const albName = alb.name || "";
        const albId = alb.id;
        const isAlbIgnored = !!alb.ignored;
        const albKey = "alb_" + artName + "_" + albId;
        const isAlbExpanded = alb.forceExpand || !!expandedNodes[albKey];
        
        const realTracks = alb.tracks || [];
        const isAlbCompleted = realTracks.length > 0 && realTracks.every(t => t.downloaded);
        
        html += `
          <div class="tree-node" style="margin-left: 0; margin-bottom: 6px;">
            <div onclick="toggleNodeExpand('${albKey}')" style="display: flex; align-items: center; justify-content: space-between; padding: 6px 8px; border-left: 3px solid ${isAlbCompleted ? '#10b981' : 'rgba(255,255,255,0.15)'}; background: rgba(255,255,255,0.02); cursor: pointer; transition: background-color 0.15s; border-radius: 0 4px 4px 0;" onmouseover="this.style.backgroundColor='rgba(255,255,255,0.05)'" onmouseout="this.style.backgroundColor='rgba(255,255,255,0.02)'">
              
              <!-- Left: Expand arrow + title -->
              <span class="tree-node-title" title="${esc(albName)}" style="font-size: 0.85rem; font-weight: 500; display: flex; align-items: center; gap: 4px;">
                <span class="tree-node-arrow ${isAlbExpanded ? 'expanded' : ''}" style="font-size: 0.7rem; color: var(--text-muted);">▶</span>
                <span class="${isArtIgnored || isAlbIgnored ? 'ignored-text' : ''}" style="color: ${isAlbCompleted ? '#10b981' : 'var(--text)'};">${esc(albName)}</span>
              </span>
              
              <!-- Right: Force album + Ignore -->
              <div class="tree-actions" onclick="event.stopPropagation()">
                <span class="force-pill" onclick="forceDownloadAlbum('${esc(artId)}', '${esc(albId)}', '${esc(artName)}')" title="${esc(currentLang.startsWith("RU") ? "Форс-загрузка альбома" : "Force-download album")}" style="cursor: pointer; padding: 1px 6px; border-radius: 8px; font-size: 0.6rem; font-weight: 500; display: inline-flex; align-items: center; gap: 2px; transition: all 0.15s ease; background: rgba(56,189,248,0.08); border: 1px solid rgba(56,189,248,0.25); color:var(--text-muted);" onmouseover="this.style.borderColor='#38bdf8'; this.style.color='#38bdf8'" onmouseout="this.style.borderColor='rgba(56,189,248,0.25)'; this.style.color='var(--text-muted)'">
                  ${ico('bolt')}
                </span>
                <span class="ignore-pill ${isAlbIgnored ? 'active' : ''}" onclick="toggleIgnore('${esc(artId)}', '${esc(albId)}', null, event)" style="cursor: pointer; padding: 1px 6px; border-radius: 8px; font-size: 0.6rem; font-weight: 500; display: inline-flex; align-items: center; gap: 2px; transition: all 0.15s ease; ${isAlbIgnored ? 'background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.3); color:#ef4444;' : 'background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); color:var(--text-muted);'}" onmouseover="this.style.borderColor='#ef4444'; this.style.color='#ef4444'" onmouseout="this.style.borderColor='${isAlbIgnored ? 'rgba(239,68,68,0.3)' : 'rgba(255,255,255,0.08)'}'; this.style.color='${isAlbIgnored ? '#ef4444' : 'var(--text-muted)'}'">
                  ${ico('ban')} <span>${loadedTranslations.ignore_label || "Ignore"}</span>
                </span>
              </div>
              
            </div>
            <div class="tree-node-children ${isAlbExpanded ? 'expanded' : ''}" id="children_${albKey}" style="padding-left: 10px; margin-top: 4px; margin-bottom: 6px;">
        `;
        
        alb.tracks.forEach(trk => {
          const trkName = trk.name || "";
          const trkId = trk.id;
          const isTrkIgnored = !!trk.ignored;
          const isDownloaded = !!trk.downloaded;
          const isNoMatch = !!trk.no_match;
          
          const errCode = trk.error_code || "ERR-1";
          const labelKey = `err_${errCode.split("-")[1]}_label`;
          const titleKey = `err_${errCode.split("-")[1]}_title`;
          const badgeLabel = loadedTranslations[labelKey] || errCode;
          const badgeTitle = loadedTranslations[titleKey] || "Error occurred";
          
          const errBadge = (!isDownloaded && isNoMatch) ? `<span class="failed-badge" style="margin-left: 6px; flex: none; font-size: 0.6rem; padding: 1px 4px; border-radius: 3px;" title="${esc(badgeTitle)}">${esc(badgeLabel)}</span>` : "";
          
          html += `
            <div class="tree-track" style="margin-left: 0; padding: 3px 0; border-bottom: 1px solid rgba(255,255,255,0.02);">
              <div style="display: flex; align-items: center; justify-content: space-between; padding: 4px 6px; border-radius: 4px; background: rgba(255,255,255,0.015); transition: background-color 0.15s;" onmouseover="this.style.backgroundColor='rgba(255,255,255,0.04)'" onmouseout="this.style.backgroundColor='rgba(255,255,255,0.015)'">
                
                <!-- Left: Status dot + name -->
                <div style="display: flex; align-items: center; gap: 8px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
                  <span style="display: inline-block; width: 6px; height: 6px; border-radius: 50%; background-color: ${isDownloaded ? '#10b981' : (isNoMatch ? '#ef4444' : '#6c757d')}; box-shadow: 0 0 6px ${isDownloaded ? 'rgba(16, 185, 129, 0.5)' : (isNoMatch ? 'rgba(239, 68, 68, 0.5)' : 'transparent')}; flex-shrink: 0;"></span>
                  <span class="${isArtIgnored || isAlbIgnored || isTrkIgnored ? 'ignored-text' : ''}" style="color: ${isDownloaded ? '#10b981' : (isNoMatch ? '#ef4444' : 'var(--text-muted)')}; font-size: 0.82rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="${esc(trkName)}">${esc(trkName)}</span>
                  ${errBadge}
                </div>
                
                <!-- Right: Force track + Ignore -->
                <div style="display: flex; align-items: center; gap: 8px; flex-shrink: 0;" onclick="event.stopPropagation()">
                  ${_trackSourcePillHtml(trk)}
                  ${isDownloaded ? `<span class="folder-pill" onclick="openTrackFolder('${esc(trkId)}')" title="${esc(currentLang.startsWith("RU") ? "Открыть файл в проводнике" : "Reveal file in Explorer")}" style="cursor: pointer; padding: 1px 5px; border-radius: 8px; font-size: 0.6rem; font-weight: 500; display: inline-flex; align-items: center; gap: 2px; transition: all 0.15s ease; background: rgba(16,185,129,0.08); border: 1px solid rgba(16,185,129,0.25); color:var(--text-muted);" onmouseover="this.style.borderColor='#10b981'; this.style.color='#10b981'" onmouseout="this.style.borderColor='rgba(16,185,129,0.25)'; this.style.color='var(--text-muted)'">${ico('folder')}</span>` : ""}
                  <span class="pin-pill" onclick="pinTrack('${esc(trkId)}', '${esc(trk.pinned_url || "")}')" title="${esc(currentLang.startsWith("RU") ? (trk.pinned_url ? "Изменить/убрать свой источник трека" : "Свой источник для трека (YouTube/Zvuk)") : (trk.pinned_url ? "Edit/clear the pinned track source" : "Pin a source to this track (YouTube/Zvuk)"))}" style="cursor: pointer; padding: 1px 5px; border-radius: 8px; font-size: 0.6rem; font-weight: 500; display: inline-flex; align-items: center; gap: 2px; transition: all 0.15s ease; background: ${(trk.pinned_url) ? "rgba(56,189,248,0.12)" : "rgba(255,255,255,0.03)"}; border: 1px solid ${(trk.pinned_url) ? "rgba(56,189,248,0.45)" : "rgba(255,255,255,0.08)"}; color:var(--text-muted);" onmouseover="this.style.borderColor='#38bdf8'; this.style.color='#38bdf8'" onmouseout="this.style.borderColor='${(trk.pinned_url) ? "rgba(56,189,248,0.45)" : "rgba(255,255,255,0.08)"}'; this.style.color='var(--text-muted)'">⚓</span>
                  <span class="force-pill" onclick="forceDownloadTrack('${esc(artId)}', '${esc(albId)}', '${esc(trkId)}', '${esc(artName)}')" title="${esc(currentLang.startsWith("RU") ? "Форс-загрузка трека" : "Force-download track")}" style="cursor: pointer; padding: 1px 5px; border-radius: 8px; font-size: 0.6rem; font-weight: 500; display: inline-flex; align-items: center; gap: 2px; transition: all 0.15s ease; background: rgba(56,189,248,0.08); border: 1px solid rgba(56,189,248,0.25); color:var(--text-muted);" onmouseover="this.style.borderColor='#38bdf8'; this.style.color='#38bdf8'" onmouseout="this.style.borderColor='rgba(56,189,248,0.25)'; this.style.color='var(--text-muted)'">
                    ${ico('bolt')}
                  </span>
                  <span class="ignore-pill ${isTrkIgnored ? 'active' : ''}" onclick="toggleIgnore('${esc(artId)}', '${esc(albId)}', '${esc(trkId)}', event)" style="cursor: pointer; padding: 1px 6px; border-radius: 8px; font-size: 0.6rem; font-weight: 500; display: inline-flex; align-items: center; gap: 2px; transition: all 0.15s ease; ${isTrkIgnored ? 'background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.3); color:#ef4444;' : 'background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); color:var(--text-muted);'}" onmouseover="this.style.borderColor='#ef4444'; this.style.color='#ef4444'" onmouseout="this.style.borderColor='${isTrkIgnored ? 'rgba(239,68,68,0.3)' : 'rgba(255,255,255,0.08)'}'; this.style.color='${isTrkIgnored ? '#ef4444' : 'var(--text-muted)'}'">
                    ${ico('ban')} <span>${loadedTranslations.ignore_label || "Ignore"}</span>
                  </span>
                </div>
                
              </div>
            </div>
          `;
        });
        
        if (alb.tracks.length === 0) {
          html += `
            <div style="color:var(--text-muted);font-style:italic;font-size:0.75rem;padding:0.3rem 1rem;">
              ${loadedTranslations.no_tracks_hint || "No tracks."}
            </div>`;
        }
        
        html += `
            </div>
          </div>
        `;
      });
      
      if (art.albums.length === 0 && !art.loading) {
        const hint = art.phantom
          ? (currentLang.startsWith("RU")
            ? "Карточка ещё не загружена — нажмите «Обновить» в блоке Артисты"
            : "Card not loaded yet — press \"Update\" in the Artists block")
          : (loadedTranslations.no_albums_hint || "No albums.");
        html += `
          <div style="color:var(--text-muted);font-style:italic;font-size:0.75rem;padding:0.3rem 1rem;">
            ${hint}
          </div>`;
      }
      
      html += `
          </div>
        </div>
      `;
    });
    
    if (isSpecialCategory) {
      html += `
          </div>
        </div>
      `;
    }
  });

  // Render datalist of existing categories for autocomplete in inputs
  html += `
    <datalist id="genrePaths">
      ${existingGenres.map(g => `<option value="${esc(g)}">`).join('')}
    </datalist>
  `;
  
  if (html !== lastLibraryHtml) {
    container.innerHTML = html;
    lastLibraryHtml = html;
  }
}

async function removeArtistByName(artName) {
  if (!confirm((loadedTranslations.confirm_remove_artist || "Are you sure you want to remove ") + `${artName}?`)) return;
  const idx = allArtists.findIndex(a => {
    const name = (typeof a === "object" ? a.name : a) || "";
    return name.toLowerCase() === artName.toLowerCase();
  });
  if (idx !== -1) {
    allArtists.splice(idx, 1);
    await saveSettings();
    showLibStatus(loadedTranslations.status_removing_artist || "Removing...");
    await loadLibrary();
    hideLibStatus();
  }
}

async function changeArtistSource(artName, newSource, event) {
  if (event) event.stopPropagation();
  const idx = allArtists.findIndex(a => {
    const name = (typeof a === "object" ? a.name : a) || "";
    return name.toLowerCase() === artName.toLowerCase();
  });
  if (idx !== -1) {
    if (typeof allArtists[idx] === "string") {
      allArtists[idx] = {
        name: allArtists[idx],
        id: null,
        source: newSource,
        downloader: "",
        spotify_id: null,
        deezer_id: null,
        spotify_name: null,
        genre_path: ""
      };
    } else {
      allArtists[idx].source = newSource;
    }
    
    // Mark as loading locally for visual feedback while updating metadata!
    if (libraryData.artists) {
      const artNode = libraryData.artists.find(a => a.name.toLowerCase() === artName.toLowerCase());
      if (artNode) {
        artNode.source = newSource;
        artNode.loading = true;
        renderLibraryTree(document.getElementById("artistSearch").value);
      }
    }
    
    showLibStatus(currentLang.startsWith("RU")
      ? `⏳ Переключение площадки на ${newSource}: ${artName}...`
      : `⏳ Switching platform to ${newSource}: ${artName}...`);
    await saveSettings();
    await updateLibraryMetadata(artName);
  }
}

async function onSourceSelect(artName, selectElement) {
  const val = selectElement.value;
  await changeArtistSource(artName, val);
}

/* YouTube channel search zone UI.
   The metadata page (zvuk/spotify/...) stays the source of truth for WHAT to
   download; the artist's channel links constrain WHERE YouTube looks. The
   list lives in a dropdown attached to the 📺 chip (not a browser prompt). */
let channelPopArtist = null;

function _channel_pop_html(artName, channels) {
  const isRu = currentLang.startsWith("RU");
  const san = String(artName).replace(/[^A-Za-z0-9]/g, "_");
  const rows = (channels || []).map(ch => `
      <span class="chan-row">
        ${ico('tv')}
        <a href="${esc(ch)}" target="_blank" rel="noopener" title="${esc(ch)}">${esc(ch)}</a>
        <span class="pop-x" onclick="onChannelRemove('${esc(artName)}', '${esc(ch)}', event)" title="${isRu ? 'Убрать канал' : 'Remove channel'}">${ico('x')}</span>
      </span>`).join("");
  return `
    <span class="channel-pop" onclick="event.stopPropagation()">
      <span class="pop-title">${isRu ? 'Зона поиска YouTube' : 'YouTube search zone'}</span>
      ${rows || `<span class="pop-empty">${isRu ? 'Каналов нет — обычный глобальный поиск' : 'No channels — global search'}</span>`}
      <span class="pop-addrow">
        <input id="chanIn_${esc(san)}" class="pop-input" type="text"
               placeholder="${isRu ? 'UC…, /channel/… или @handle' : 'UC…, /channel/… or @handle'}"
               onkeydown="if(event.key==='Enter'){ onChannelAdd('${esc(artName)}', this.value); }">
        <span class="pop-add" id="channelAddBtn" onclick="onChannelAdd('${esc(artName)}', document.getElementById('chanIn_${esc(san)}').value)" title="${isRu ? 'Добавить канал' : 'Add channel'}">${ico('plus')}</span>
      </span>
      <span class="pop-hint">${isRu ? 'Аудио будет искаться только в этих каналах' : 'Audio will be searched only inside these channels'}</span>
    </span>`;
}

async function _set_artist_channels(artName, channels, isRu) {
  const idx = allArtists.findIndex(a => {
    const name = (typeof a === "object" ? a.name : a) || "";
    return name.toLowerCase() === artName.toLowerCase();
  });
  if (idx === -1) return false;
  const entry = allArtists[idx];
  if (typeof entry === "string") {
    allArtists[idx] = {
      name: entry,
      id: null,
      source: config.music_source || "deezer",
      downloader: "",
      spotify_id: null,
      deezer_id: null,
      spotify_name: null,
      youtube_channels: channels,
      genre_path: ""
    };
  } else {
    entry.youtube_channels = channels;
  }
  showLibStatus(channels.length
    ? (isRu ? `📺 Поиск для «${artName}» ограничен каналами (${channels.length} шт.)` : `📺 Search for "${artName}" is limited to ${channels.length} channel(s)`)
    : (isRu ? `📺 Каналы для «${artName}» сброшены — обычный глобальный поиск` : `📺 Channels cleared for "${artName}" — global search again`));
  renderLibraryTree(document.getElementById("artistSearch").value);
  await saveSettings();
  return true;
}

function _looks_like_channel(value) {
  const s = String(value || "").trim();
  if (!s) return false;
  return /^UC[0-9A-Za-z_-]{20,}$/.test(s) ||
         /(?:youtube\.com|youtu\.be)/i.test(s);
}

function onChannelEdit(artName, event) {
  if (event) event.stopPropagation();
  channelPopArtist = (channelPopArtist === artName) ? null : artName;
  renderLibraryTree(document.getElementById("artistSearch").value);
}

async function onChannelAdd(artName, rawValue) {
  const isRu = currentLang.startsWith("RU");
  const value = String(rawValue || "");
  const parts = value.split(/[\r\n]+/).map(s => s.trim()).filter(Boolean);
  if (!parts.length) return;
  const btn = document.getElementById("channelAddBtn");
  if (btn) { btn.disabled = true; btn.dataset.origText = btn.textContent; }
  try {
    // Video links (watch/shorts/youtu.be) are resolved to their CHANNEL
    // before saving — a raw watch URL used to sneak into the search zone
    // and silently emptied it («с какого-то перепугу» — 0.5.68).
    const resolved = [];
    for (const part of parts) {
      try {
        const res = await fetch("/api/youtube/channel_from_video", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: part }),
        });
        const data = await res.json().catch(() => null);
        if (data && data.ok && data.channel) {
          if (!resolved.includes(data.channel)) resolved.push(data.channel);
          continue;
        }
        showLibStatus((currentLang.startsWith("RU")
          ? "⚠️ " : "⚠️ ") + ((data && data.message)
            || "не распознано") + ": " + part);
        setTimeout(hideLibStatus, 6000);
        return;
      } catch (e) {
        showLibStatus((currentLang.startsWith("RU")
          ? "⚠️ Сеть недоступна, канал не сохранён: " : "⚠️ Network error, channel not saved: ") + part);
        setTimeout(hideLibStatus, 6000);
        return;
      }
    }
    const idx = allArtists.findIndex(a => {
      const name = (typeof a === "object" ? a.name : a) || "";
      return name.toLowerCase() === artName.toLowerCase();
    });
    if (idx === -1) return;
    const entry = allArtists[idx];
    const current = (entry && typeof entry === "object" && Array.isArray(entry.youtube_channels))
      ? entry.youtube_channels.slice() : [];
    const merged = current.concat(resolved.filter(p => !current.includes(p)));
    if (!merged.length) return;
    await _set_artist_channels(artName, merged, isRu);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = btn.dataset.origText || "+";
    }
  }
}

async function onChannelRemove(artName, ch, event) {
  if (event) event.stopPropagation();
  const isRu = currentLang.startsWith("RU");
  const idx = allArtists.findIndex(a => {
    const name = (typeof a === "object" ? a.name : a) || "";
    return name.toLowerCase() === artName.toLowerCase();
  });
  if (idx === -1) return;
  const entry = allArtists[idx];
  const current = (entry && typeof entry === "object" && Array.isArray(entry.youtube_channels))
    ? entry.youtube_channels.filter(c => c !== ch) : [];
  await _set_artist_channels(artName, current, isRu);
}

/* Click anywhere outside the open dropdown closes it. */
document.addEventListener("click", (ev) => {
  if (!channelPopArtist) return;
  const t = ev && ev.target;
  if (t && typeof t.closest === "function" && t.closest(".chip-wrap")) return;
  channelPopArtist = null;
  const searchEl = document.getElementById("artistSearch");
  renderLibraryTree((searchEl && searchEl.value) || "");
});

async function changeArtistDownloader(artName, newDownloader) {
  const idx = allArtists.findIndex(a => {
    const name = (typeof a === "object" ? a.name : a) || "";
    return name.toLowerCase() === artName.toLowerCase();
  });
  if (idx !== -1) {
    if (typeof allArtists[idx] === "string") {
      allArtists[idx] = {
        name: allArtists[idx],
        id: null,
        source: config.music_source || "deezer",
        downloader: newDownloader,
        spotify_id: null,
        deezer_id: null,
        spotify_name: null,
        genre_path: ""
      };
    } else {
      allArtists[idx].downloader = newDownloader;
    }
    if (libraryData.artists) {
      const artNode = libraryData.artists.find(a => a.name.toLowerCase() === artName.toLowerCase());
      if (artNode) {
        artNode.downloader = newDownloader;
        renderLibraryTree(document.getElementById("artistSearch").value);
      }
    }
    await saveSettings();
  }
}

async function onDownloaderSelect(artName, selectElement) {
  const val = selectElement.value;
  await changeArtistDownloader(artName, val);
}

async function changeArtistGenrePath(artName, newPath) {
  const idx = allArtists.findIndex(a => {
    const name = (typeof a === "object" ? a.name : a) || "";
    return name.toLowerCase() === artName.toLowerCase();
  });
  if (idx !== -1) {
    const oldGenre = (typeof allArtists[idx] === "object"
      ? allArtists[idx].genre_path : "") || "";
    if (typeof allArtists[idx] === "string") {
      allArtists[idx] = {
        name: allArtists[idx],
        id: null,
        source: config.music_source || "deezer",
        spotify_id: null,
        deezer_id: null,
        spotify_name: null,
        genre_path: newPath.trim()
      };
    } else {
      allArtists[idx].genre_path = newPath.trim();
    }

    // Mark as loading locally for visual feedback
    if (libraryData.artists) {
      const artNode = libraryData.artists.find(a => a.name.toLowerCase() === artName.toLowerCase());
      if (artNode) {
        artNode.genre_path = newPath.trim();
        artNode.loading = true;
        renderLibraryTree(document.getElementById("artistSearch").value);
      }
    }

    showLibStatus(currentLang.startsWith("RU") ? `⏳ Перемещение файлов для ${artName}...` : `⏳ Migrating files for ${artName}...`);
    // Physically relocate the artist's folder BEFORE saving the new config —
    // otherwise the UI category and the disk layout drift apart.
    let movedInfo = null;
    try {
      const res = await fetch("/api/artist/move", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name: artName, old_genre: oldGenre,
                              new_genre: newPath.trim()}),
      });
      movedInfo = await res.json().catch(() => null);
    } catch (e) { /* the re-check below still reconciles the tree */ }
    await saveSettings();
    // Only re-check files on disk (move them into the new folder) — no network call.
    await submitFilesCheckJob();
    if (movedInfo && movedInfo.ok === false) {
      showLibStatus(currentLang.startsWith("RU")
        ? `⚠️ Папку перенести не удалось — файлы поправит фоновая проверка`
        : `⚠️ Folder move failed — the background check will reconcile`);
    } else if (movedInfo && movedInfo.ok && movedInfo.moved > 0) {
      showLibStatus(currentLang.startsWith("RU")
        ? `📦 Перенесено файлов: ${movedInfo.moved}`
        : `📦 Files moved: ${movedInfo.moved}`);
    }
  }
}

/* ------------------------- Artist Inputs & Suggestions ------------------------ */

/* Returning focus to the search box re-runs the search for whatever is
   already typed — otherwise the user had to delete a char and retype to get
   the suggestions back after clicking away. */
function onArtistFocus() {
  const el = document.getElementById("artistInput");
  if (el && el.value.trim().length >= 2) onArtistInput();
}

function onArtistInput() {
  clearTimeout(searchTimeout);
  const q = document.getElementById("artistInput").value.trim();
  const suggest = document.getElementById("artistSuggest");
  if (q.length < 2) {
    suggest.style.display = "none";
    return;
  }
  searchTimeout = setTimeout(async () => {
    const reqId = ++searchReqId;
    suggest.innerHTML = `<div class="suggest-state">${currentLang.startsWith("RU") ? "🔍 Поиск…" : "🔍 Searching..."}</div>`;
    suggest.style.display = "block";
    try {
      const res = await fetch("/api/artist_search", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          query: q,
        }),
      });
      const items = await res.json().catch(() => null);
      if (reqId !== searchReqId) return; // пришёл ответ на устаревший запрос
      if (document.getElementById("artistInput").value.trim() !== q) return;
      if (!res.ok) {
        suggest.innerHTML = `<div class="suggest-state error">⚠️ ${esc((items && items.error) || ("Server error (" + res.status + ")"))}</div>`;
        return;
      }
      if (!Array.isArray(items) || items.length === 0) {
        suggest.innerHTML = `<div class="suggest-state">${currentLang.startsWith("RU") ? "Ничего не найдено — Enter добавит как есть" : "No results found — Enter will add as is"}</div>`;
        return;
      }
      suggest.innerHTML = "";
      items.forEach(item => {
        const div = document.createElement("div");
        div.className = "suggest-item";
        div.style.cssText = "display: flex; justify-content: space-between; align-items: center; padding: 6px 12px; cursor: pointer; gap: 12px;";
        
        const isRu = currentLang.startsWith("RU");
        const followersStr = item.followers ? item.followers.toLocaleString() + (isRu ? " подписчиков" : " followers") : (isRu ? "0 подписчиков" : "0 followers");
        const srcTag = item.via === "spotify" || item.spotify_id
          ? "Spotify"
          : (item.via === "yandex" ? "Яндекс" : (item.via === "musicbrainz" ? "MusicBrainz" : "Deezer"));
        const idLabel = item.spotify_id
          ? srcTag + " · " + item.spotify_id
          : srcTag + " · " + (item.yandex_id || item.deezer_id || item.id || "—");

        div.innerHTML = `
          <span style="font-weight: 500; font-size: 0.88rem; color: var(--text);">${esc(item.name)}</span>
          <div style="display: flex; align-items: center; gap: 8px; margin-left: auto;">
            <small style="color: var(--text-muted); font-size: 0.72rem; text-align: right; display: inline-block;">
              ${esc(followersStr)} · ${esc(idLabel)}
            </small>
            ${item.link ? `<a href="${esc(item.link)}" target="_blank" onmousedown="event.stopPropagation()" style="display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; border-radius: 50%; border: 1px solid rgba(255,255,255,0.15); background: rgba(255,255,255,0.05); color: var(--text); text-decoration: none; font-size: 0.7rem; transition: all 0.15s ease;" onmouseover="this.style.borderColor='#1db954'; this.style.background='rgba(29,185,84,0.1)'" onmouseout="this.style.borderColor='rgba(255,255,255,0.15)'; this.style.background='rgba(255,255,255,0.05)'" title="${isRu ? "Открыть страницу артиста" : "Open artist page"}">🎧</a>` : ""}
          </div>
        `;
        div.onmousedown = () => {
          selectArtist(item);
        };
        suggest.appendChild(div);
      });
      suggest.style.display = "block";
    } catch (err) {
      console.error(err);
      if (reqId === searchReqId) {
        suggest.innerHTML = `<div class="suggest-state error">⚠️ Network error</div>`;
      }
    }
  }, 300);
}

async function selectArtist(item) {
  document.getElementById("artistSuggest").style.display = "none";
  document.getElementById("artistInput").value = "";
  const _linkRaw = (document.getElementById("ytLinkInput") || {}).value || "";
  const yt = _linkRaw.trim() ? await _takeYtLinkForAdd()
                             : {channels: null, warn: null};
  if (allArtists.some(a => (a.id && a.id === item.id) || a.name.toLowerCase() === item.name.toLowerCase())) {
    showLibStatus(currentLang.startsWith("RU")
      ? `ℹ️ «${item.name}» уже есть в списке — если карточка пуста, нажмите «Обновить»`
      : `ℹ️ "${item.name}" is already in the list — press "Update" if its card is empty`);
    return;
  }
  {
    const artName = item.name;
    let source = "auto";
    let zvid = item.zvuk_id || (String(item.id || "").startsWith("zvuk-") ? item.id : null);
    let dbid = item.deezer_id || (String(item.id || "").replace("zvuk-", "").match(/^\d+$/) && !item.spotify_id && !item.zvuk_id ? item.id : null);
    if (item.via === "zvuk" || zvid) source = "zvuk";
    allArtists.push({
      id: item.spotify_id || item.id || null,
      name: artName,
      source: source,
      downloader: "",
      spotify_name: item.spotify_name || (item.spotify_id ? artName : null),
      spotify_id: item.spotify_id || null,
      deezer_id: dbid,
      yandex_id: item.yandex_id || (String(item.id || "").startsWith("ya-") ? item.id : null),
      zvuk_id: zvid,
      genre_path: getTargetFolder(),
      ...(yt.channels ? {youtube_channels: yt.channels} : {})
    });

    // Add placeholder immediately for instant visual feedback
    if (!libraryData.artists) libraryData.artists = [];
    if (!libraryData.artists.some(a => a.name.toLowerCase() === artName.toLowerCase())) {
      libraryData.artists.push({
        id: item.spotify_id || item.id || null,
        name: artName,
        source: source,
        spotify_name: item.spotify_name || (item.spotify_id ? artName : null),
        spotify_id: item.spotify_id || null,
        deezer_id: dbid,
        yandex_id: item.yandex_id || (String(item.id || "").startsWith("ya-") ? item.id : null),
        zvuk_id: zvid,
        followers: item.followers || 0,
        ignored: false,
        albums: [],
        loading: true,
        genre_path: getTargetFolder()
      });
      libraryData.artists.sort((a, b) => a.name.localeCompare(b.name, currentLang.startsWith("RU") ? 'ru' : 'en'));
      renderLibraryTree(document.getElementById("artistSearch").value);
    }
    
    showLibStatus((currentLang.startsWith("RU") ? `⏳ Добавление ${item.name}: получение альбомов и треков (фон)...` : `⏳ Adding ${item.name}: fetching albums and tracks (background)...`));
    await updateLibraryMetadata(artName);
  }
}

/* ---------------- Target folder for new artists ---------------- */

function normaliseFolderPath(value) {
  return String(value || "").trim().replace(/\\/g, "/").replace(/^\/+|\/+$/g, "");
}

function getKnownFolders() {
  const set = new Set();
  (config.folders || []).forEach(f => { const v = normaliseFolderPath(f); if (v) set.add(v); });
  allArtists.forEach(a => { const v = normaliseFolderPath(a.genre_path); if (v) set.add(v); });
  return [...set].sort((a, b) => a.localeCompare(b));
}

function getTargetFolder() {
  // A folder deleted since it was picked must not silently swallow new artists.
  if (activeFolder && !getKnownFolders().includes(activeFolder)) activeFolder = "";
  return activeFolder;
}

function setTargetFolder(path) {
  // Must NOT touch expandedNodes: this also runs from the folder header's
  // onclick, right after toggleNodeExpand() flipped both the state and the DOM.
  // Forcing the state open here left it out of sync with the markup, so the
  // next click "closed" an already closed folder and it would not reopen.
  activeFolder = normaliseFolderPath(path);
  try { localStorage.setItem("musenest.activeFolder", activeFolder); } catch (e) {}
  renderTargetFolder();
  return activeFolder;
}

function restoreTargetFolder() {
  try { activeFolder = normaliseFolderPath(localStorage.getItem("musenest.activeFolder")); }
  catch (e) { activeFolder = ""; }
  renderTargetFolder();
}

function renderTargetFolder() {
  const sel = document.getElementById("targetFolder");
  if (!sel) return;
  const known = getKnownFolders();
  if (activeFolder && !known.includes(activeFolder)) activeFolder = "";
  const rootLabel = loadedTranslations.targetFolderRoot || "без папки";
  const title = loadedTranslations.targetFolderTitle || "Папка для новых артистов";
  sel.innerHTML = [`<option value="">${esc(rootLabel)}</option>`]
    .concat(known.map(f => `<option value="${esc(f)}"${f === activeFolder ? " selected" : ""}>\u{1F4C1} ${esc(f)}</option>`))
    .join("");
  sel.value = activeFolder;
  sel.title = title + (activeFolder ? ": " + activeFolder : "");
}


/* The optional YouTube link next to the artist input: any link (channel or
 * video) is resolved to the CHANNEL URL by the backend and lands in the
 * artist's youtube_channels — the search zone is set at add-time. */
async function _takeYtLinkForAdd() {
  const linkEl = document.getElementById("ytLinkInput");
  const raw = linkEl ? linkEl.value.trim() : "";
  if (!raw) return {channels: null, warn: null};
  try {
    const res = await fetch("/api/youtube/channel_from_video", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({url: raw}),
    });
    const data = await res.json().catch(() => null);
    if (data && data.ok && data.channel) {
      if (linkEl) linkEl.value = "";
      return {channels: [data.channel], warn: null};
    }
    return {channels: null,
            warn: (data && data.message) || "ссылка не распознана"};
  } catch (e) {
    return {channels: null, warn: "ссылка не распознана (сеть)"};
  }
}

async function addArtist() {
  const input = document.getElementById("artistInput");
  const val = input.value.trim();
  if (!val) return;
  document.getElementById("artistSuggest").style.display = "none";
  input.value = "";
  // Await the link resolution ONLY when a link was typed: with an empty
  // field the pushes below must stay synchronous (before the first await).
  const _linkRaw = (document.getElementById("ytLinkInput") || {}).value || "";
  const yt = _linkRaw.trim() ? await _takeYtLinkForAdd()
                             : {channels: null, warn: null};
  if (allArtists.some(a => (typeof a === "object" ? a.name : a).toLowerCase() === val.toLowerCase())) {
    showLibStatus(currentLang.startsWith("RU")
      ? `ℹ️ «${val}» уже есть в списке — если карточка пуста, нажмите «Обновить»`
      : `ℹ️ "${val}" is already in the list — press "Update" if its card is empty`);
    return;
  }
  {
    allArtists.push({
      id: null,
      name: val,
      source: "auto",
      downloader: "",
      spotify_name: null,
      spotify_id: null,
      deezer_id: null,
      genre_path: getTargetFolder(),
      ...(yt.channels ? {youtube_channels: yt.channels} : {})
    });
    
    // Add placeholder immediately for instant visual feedback
    if (!libraryData.artists) libraryData.artists = [];
    if (!libraryData.artists.some(a => a.name.toLowerCase() === val.toLowerCase())) {
      libraryData.artists.push({
        id: null,
        name: val,
        source: "auto",
        spotify_name: null,
        spotify_id: null,
        deezer_id: null,
        followers: 0,
        ignored: false,
        albums: [],
        loading: true,
        genre_path: getTargetFolder()
      });
      libraryData.artists.sort((a, b) => a.name.localeCompare(b.name, currentLang.startsWith("RU") ? 'ru' : 'en'));
      renderLibraryTree(document.getElementById("artistSearch").value);
    }
    
    let ytNote = "";
    if (yt.channels) {
      ytNote = currentLang.startsWith("RU")
        ? `🔗 ${val}: зона поиска ограничена каналом`
        : `🔗 ${val}: search zone set to the channel`;
    } else if (yt.warn) {
      ytNote = currentLang.startsWith("RU")
        ? `⚠️ ${val}: ссылка не распознана (${yt.warn}) — поиск глобальный`
        : `⚠️ ${val}: link unrecognized (${yt.warn}) — global search`;
    }
    showLibStatus((currentLang.startsWith("RU") ? `⏳ Добавление ${val}: загрузка структуры альбомов и треков (фон)...` : `⏳ Adding ${val}: fetching album and track structure (background)...`));
    // Resolve only this artist (not the whole library) in the background.
    await updateLibraryMetadata(val);
    // The resolve status has overwritten ours — show the link outcome now,
    // while the background resolve continues.
    if (ytNote) {
      showLibStatus(ytNote);
      setTimeout(hideLibStatus, 6000);
    }
  }
}

async function addEmptyFolder() {
  const promptMsg = currentLang.startsWith("RU")
    ? "Введите имя новой папки (например: Rock/Metal):"
    : "Enter new folder path (e.g. Rock/Metal):";
  const name = prompt(promptMsg);
  if (name && name.trim()) {
    const cleaned = name.trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    if (!config.folders) config.folders = [];
    if (!config.folders.includes(cleaned)) {
      config.folders.push(cleaned);
      showLibStatus(currentLang.startsWith("RU") ? `⏳ Создание папки ${cleaned}...` : `⏳ Creating folder ${cleaned}...`);
      await saveSettings();
      await loadLibrary();
      hideLibStatus();
    }
  }
}

async function renameFolderCategory(oldPath) {
  /* Rename a category folder in place: the LEAF name changes, the parent
   * stays. The physical folder moves first (move_genre_folder relocates
   * the whole tree and rewrites tracks.db paths), then config.folders and
   * the artists' genre_path are remapped — files and artists stay inside. */
  const parts = oldPath.split("/");
  const parent = parts.slice(0, -1).join("/");
  const leaf = parts[parts.length - 1];
  const promptMsg = currentLang.startsWith("RU")
    ? `Новое имя папки (сейчас: «${leaf}»${parent ? `, внутри «${parent}»` : ""}). ` +
      "Файлы, артисты и база переедут автоматически:"
    : `New folder name (now: "${leaf}"${parent ? `, inside "${parent}"` : ""}). ` +
      "Files, artists and the database move automatically:";
  const raw = prompt(promptMsg, leaf);
  if (!raw || !raw.trim()) return;
  const newLeaf = raw.trim().replace(/\\/g, "/").split("/").filter(Boolean).join(" ");
  if (!newLeaf) return;
  const newPath = parent ? parent + "/" + newLeaf : newLeaf;
  if (newPath === oldPath) return;

  const confirmMsg = currentLang.startsWith("RU")
    ? `Переименовать папку «${oldPath}» в «${newPath}»? Файлы на диске и пути в базе будут перенесены.`
    : `Rename folder "${oldPath}" to "${newPath}"? Files on disk and database paths will be moved.`;
  if (!confirm(confirmMsg)) return;

  showLibStatus(currentLang.startsWith("RU")
    ? `⏳ Переименование папки ${oldPath}...`
    : `⏳ Renaming folder ${oldPath}...`);

  // 1. Physical move BEFORE the config save: the disk and the UI must not
  //    drift apart (see moveFolderCategory).
  try {
    const res = await fetch("/api/folder/move", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({old_path: oldPath, new_path: newPath}),
    });
    const info = await res.json().catch(() => null);
    if (info && info.ok && info.moved > 0) {
      showLibStatus(currentLang.startsWith("RU")
        ? `📦 Перенесено файлов: ${info.moved}`
        : `📦 Files moved: ${info.moved}`);
    }
  } catch (e) { /* the files-check below reconciles the rest */ }

  // 2. Remap the empty-folder list and every artist's genre_path.
  if (config.folders) {
    config.folders = [...new Set(config.folders.map(f => {
      const fp = f.trim().replace(/\\/g, "/").replace(/^\/+|\/+$/g, "");
      if (fp === oldPath) return newPath;
      if (fp.startsWith(oldPath + "/")) return fp.replace(oldPath + "/", newPath + "/");
      return f;
    }))];
  }
  allArtists.forEach(a => {
    if (typeof a === "object") {
      const ap = (a.genre_path || "").trim().replace(/\\/g, "/").replace(/^\/+|\/+$/g, "");
      if (ap === oldPath) {
        a.genre_path = newPath;
      } else if (ap.startsWith(oldPath + "/")) {
        a.genre_path = ap.replace(oldPath + "/", newPath + "/");
      }
    }
  });

  await saveSettings();
  await submitFilesCheckJob();
}

async function removeEmptyFolder(catName) {
  if (config.folders) {
    const idx = config.folders.indexOf(catName);
    if (idx !== -1) {
      config.folders.splice(idx, 1);
      showLibStatus(currentLang.startsWith("RU") ? `⏳ Удаление папки ${catName}...` : `⏳ Removing folder ${catName}...`);
      await saveSettings();
      await loadLibrary();
      hideLibStatus();
    }
  }
}

/* ------------------------- Blacklist ------------------------ */

function renderBlack() {
  const list = document.getElementById("blackList");
  list.innerHTML = "";
  allBlack.forEach((b, idx) => {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="name" title="${esc(b)}">${esc(b)}</span>
      <button class="del-btn" onclick="removeBlack(${idx})">✕</button>
    `;
    list.appendChild(li);
  });
}

function addBlack() {
  const input = document.getElementById("blackInput");
  const val = input.value.trim().toLowerCase();
  if (!val) return;
  input.value = "";
  if (!allBlack.includes(val)) {
    allBlack.push(val);
    saveSettings();
  }
}

function removeBlack(idx) {
  allBlack.splice(idx, 1);
  saveSettings();
}

/* ------------------------- thread activity box ------------------------ */

/* 0.5.87: «любой ввод текста идет с большой задержкой и лагами» — heavy
 * renders must not run per keystroke or on every poll tick. debounce()
 * collapses bursts (typing) into one call; the pollers skip their big
 * innerHTML swaps when the payload did not change (signature compare). */
function debounce(fn, ms) {
  let t = null;
  return function (...args) {
    if (t) clearTimeout(t);
    t = setTimeout(() => { t = null; fn.apply(this, args); }, ms);
  };
}

const THREAD_STATES = {
  idle:        { icon: "💤", cls: "idle" },
  searching:   { icon: "🔍", cls: "searching" },
  downloading: { icon: "⬇️", cls: "downloading" },
  processing:  { icon: "⚙️", cls: "processing" },
  error:       { icon: "❌", cls: "error" },
};

function renderThreadTasks(st) {
  const tasksBox = document.getElementById("threadTasksBox");
  const threads = st.threads_info || st.thread_tasks || {};
  // 0.5.87: innerHTML swap every 2 s even with identical payloads —
  // skipped via signature (lang included: labels localize).
  const sig = currentLang + "|" + JSON.stringify(threads);
  if (sig === renderThreadTasks._sig) return;
  renderThreadTasks._sig = sig;
  const keys = Object.keys(threads).sort((a, b) => Number(a) - Number(b));
  if (keys.length === 0) {
    tasksBox.innerHTML = `<div style="color:var(--text-muted);font-style:italic;">${loadedTranslations.threads_idle || "Threads idling..."}</div>`;
    return;
  }
  tasksBox.innerHTML = keys.map(k => {
    const info = threads[k];
    const isObj = info && typeof info === "object";
    const state = isObj ? (info.state || "idle") : "idle";
    const task  = isObj ? (info.task || "") : String(info);
    const p     = isObj ? info.progress : null;
    const meta  = THREAD_STATES[state] || THREAD_STATES.idle;

    let progressHtml = "";
    if (state === "downloading" && p) {
      const pct = (p.percent !== null && p.percent !== undefined) ? p.percent : null;
      const size = p.total_bytes
        ? fmtBytes(p.downloaded_bytes) + " / " + fmtBytes(p.total_bytes)
        : (p.downloaded_bytes ? fmtBytes(p.downloaded_bytes) : "");
      const parts = [pct !== null ? pct + "%" : "…"];
      if (size) parts.push(size);
      const spd = fmtSpeed(p.speed);
      if (spd) parts.push(spd);
      const eta = fmtEta(p.eta);
      if (eta) parts.push("ETA " + eta);
      progressHtml = `
        <div class="tbar"><div class="tbar-fill${pct === null ? " ind" : ""}" style="width:${pct !== null ? pct : 100}%"></div></div>
        <div class="tmeta">${parts.map(esc).join(" · ")}</div>`;
    }

    // Force slots (ids 100+) show as «💥 Форс N», not «Поток 100»: the
    // 100+ numbering (0.5.70) keeps force labels away from the scan's
    // own threads 1..N so a force job can run DURING a scan without
    // clobbering the scan's states — but the internal slot number is
    // not for users (0.5.81).
    const widNum = parseInt(k, 10);
    const isForce = !isNaN(widNum) && widNum >= 100;
    const threadLabel = isForce
      ? (currentLang.startsWith("RU") ? "💥 Форс" : "💥 Force")
      : (currentLang.startsWith("RU") ? "Поток" : "Thread");
    const slotShown = isForce ? String(widNum - 99) : esc(k);

    return `<div class="thread-row">
      <div class="thread-head"><span class="tstate-dot ${meta.cls}"></span><b>[${threadLabel} ${slotShown}]</b>&nbsp;${esc(task)}</div>
      ${progressHtml}
    </div>`;
  }).join("");
}

let wasRunning = false;

function processBackgroundJobs(jobs) {
  let hadRunning = false;
  (jobs || []).forEach(job => {
    if (!bgTracked[job.id]) return;
    bgTracked[job.id].state = job.state;
    if (job.state === "running") hadRunning = true;
    if (job.state === "done" || job.state === "error") {
      delete bgTracked[job.id];
      // Restore the full-update button once the whole-library job finishes.
      if (job.kind === "resolve" && !job.name) {
        const btn = document.getElementById("libUpdateBtn");
        if (btn) {
          btn.textContent = btn.dataset.origText || (loadedTranslations.libUpdateBtn || "🔄 Обновить из сети");
          btn.disabled = false;
          delete btn.dataset.origText;
        }
      }
      if (job.kind === "files") {
        const btn = document.getElementById("libCheckBtn");
        if (btn) {
          btn.textContent = btn.dataset.origText || (loadedTranslations.libCheckBtn || "🔍 Сверить файлы");
          btn.disabled = false;
          delete btn.dataset.origText;
        }
      }
      if ((job.kind === "download") && !job.resultFetched) {
        job.resultFetched = true;
        loadJobResult(job.id, job.name || "");
        loadLibrary();
      }
      if (job.state === "error" && job.error) {
        console.warn("Background job failed:", job.error);
      }
      // Refresh the library tree once a resolution job completes.
      if (job.kind === "resolve") {
        loadLibrary();
      }
    }
  });
  // Also treat jobs we did not start but are still running as "active" so the
  // UI does not hide the background indicator prematurely.
  (jobs || []).forEach(job => {
    if (job.state === "running" || job.state === "queued") hadRunning = true;
  });
  return hadRunning;
}

async function loadJobResult(jobId, jobName) {
  try {
    const res = await fetch(`/api/jobs/${jobId}`);
    const data = await res.json();
    if (!data.ok || !data.job) return;
    // «Сверить файлы» returns the verifier/repair REPORT (0.5.69) — an
    // object, not an array: show the replacement summary in the status.
    const raw = data.job.result;
    if (raw && !Array.isArray(raw)) {
      const st = raw;
      const isRu = currentLang.startsWith("RU");
      const codes = st.verified_by_code || {};
      const codesRu = Object.keys(codes).length
        ? Object.keys(codes).sort().map(c => `${c}: ${codes[c]}`).join(", ")
        : "—";
      const msg = isRu
        ? `✅ Сверка завершена: замен верификатором ${st.metadata_deleted || 0}` +
          ` (${codesRu}), помечено ранее ${st.already_stamped || 0},` +
          ` проверено ${st.verified_ok || 0};` +
          ` дублей треков ${st.tracks_deduped || 0}, файлов ${st.files_deduped || 0},` +
          ` стоп-лист удалено ${st.blacklist_deleted || 0} — детали в журнале`
        : `✅ Check done: verifier replacements ${st.metadata_deleted || 0}` +
          ` (${codesRu}), stamped before ${st.already_stamped || 0},` +
          ` verified ${st.verified_ok || 0};` +
          ` track dedups ${st.tracks_deduped || 0}, file dedups ${st.files_deduped || 0},` +
          ` stop-list removed ${st.blacklist_deleted || 0} — details in the log`;
      showLibStatus(msg);
      setTimeout(hideLibStatus, 8000);
      return;
    }
    const results = raw || [];
    const okCount = results.filter(r => r && r.ok).length;
    const errCount = results.length - okCount;
    const errs = results.filter(r => r && !r.ok);
    let msg;
    if (results.length) {
      msg = (currentLang.startsWith("RU")
        ? `${currentLang === "RU-Russian" ? "✅" : "✅"} Форс-загрузка: ${okCount}/${results.length} ок, ${errCount} ошибок`
        : `✅ Force download: ${okCount}/${results.length} ok, ${errCount} errors`);
    } else {
      msg = (currentLang.startsWith("RU") ? "Форс-загрузка завершена" : "Force download finished");
    }
    if (errs.length) {
      const first = errs[0];
      const errText = (first.message || first.error_code || "error");
      msg += " — " + (currentLang.startsWith("RU") ? "ошибка: " : "error: ") + errText;
    }
    showLibStatus(msg);
    setTimeout(() => hideLibStatus(), 4000);
  } catch (err) {
    console.error("Failed to load job result:", err);
  }
}

function renderTotals(totals) {
  // The «Всего» card (0.5.62): of every track of every artist — how many
  // are in the library, skipped by the stop lists, died to errors (each
  // code broken out in the tooltip) and how many are still pending.
  const totalEl = document.getElementById("stTotal");
  const detailEl = document.getElementById("stTotalDetail");
  if (!totalEl || !totals) return;
  totalEl.textContent = String(totals.total || 0);
  if (!detailEl) return;
  const codes = totals.err_by_code || {};
  const tooltip = Object.keys(codes).sort()
    .map(c => `ERR-${String(c).replace(/^ERR-/, "")}: ${codes[c]}`)
    .join("\n") || "—";
  detailEl.innerHTML =
    `📚 ${totals.downloaded || 0} · 🚫 ${totals.stoplist || 0}` +
    ` · ⚠️ ${totals.errors || 0} · ⏳ ${totals.pending || 0}`;
  detailEl.title = tooltip;
  window.__totals = totals || null;
  updateArtistPercentChips();
}

function _artistStat(artName) {
  // Per-artist stats from the totals payload (0.5.63): percent of the
  // ELIGIBLE tracks on disk — stop-listed ones leave the denominator, and
  // the classification is live (a blacklist edit recalculates at once).
  const by = (window.__totals && window.__totals.by_artist) || {};
  return by[String(artName || "").trim()] || null;
}

function _artistPercentChipHtml(artName) {
  const st = _artistStat(artName);
  const pct = st ? st.percent : null;
  const isRu = currentLang.startsWith("RU");
  const title = st
    ? (isRu
        ? `Скачано ${st.downloaded} из ${st.eligible} подходящих ` +
          `(стоп-листы: ${st.stoplist}, ошибки: ${st.errors}, ` +
          `ожидают: ${st.pending}) — 100 %, когда всё, что прошло ` +
          `стоп-листы, на диске`
        : `Downloaded ${st.downloaded} of ${st.eligible} eligible ` +
          `(stop-listed: ${st.stoplist}, errors: ${st.errors}, ` +
          `pending: ${st.pending}) — 100 % when everything that passes ` +
          `the stop lists is on disk`)
    : (isRu ? "Процент скачанных (по подходящим трекам)" :
              "Downloaded percent (of eligible tracks)");
  const val = pct == null ? "—" : pct + "%";
  const color = pct != null && pct >= 100 ? "var(--accent)" : "";
  return `<span class="chip artist-percent-chip" ` +
    `data-artist="${encodeURIComponent(artName)}" title="${esc(title)}">` +
    `${ico('disc')} <b class="artist-percent-value" ` +
    `style="${color ? "color:" + color : ""}">${esc(val)}</b></span>`;
}

function updateArtistPercentChips() {
  // Refresh the per-artist percent chips in place — pollStatus (2 s) may
  // deliver new totals while the tree stays rendered.
  document.querySelectorAll(".artist-percent-chip").forEach(chip => {
    const artName = decodeURIComponent(chip.dataset.artist || "");
    const st = _artistStat(artName);
    const valEl = chip.querySelector(".artist-percent-value");
    if (!valEl) return;
    if (!st) {
      valEl.textContent = "—";
      valEl.style.color = "";
      return;
    }
    valEl.textContent = st.percent + "%";
    valEl.style.color = st.percent >= 100 ? "var(--accent)" : "";
    const isRu = currentLang.startsWith("RU");
    chip.title = isRu
      ? `Скачано ${st.downloaded} из ${st.eligible} подходящих ` +
        `(стоп-листы: ${st.stoplist}, ошибки: ${st.errors}, ` +
        `ожидают: ${st.pending})`
      : `Downloaded ${st.downloaded} of ${st.eligible} eligible ` +
        `(stop-listed: ${st.stoplist}, errors: ${st.errors}, ` +
        `pending: ${st.pending})`;
  });
}

async function pollStatus() {
  try {
    const res = await fetch(`/api/status?_t=${Date.now()}`);
    const data = await res.json();
    const st = data.status;
    const jobs = data.jobs || [];
    const bgActive = processBackgroundJobs(jobs);
    renderTotals(data.totals);

    const dot = document.getElementById("runDot");
    const txt = document.getElementById("runText");
    if (st.running) {
      dot.className = "dot running";
      txt.textContent = st.current_artist ? (currentLang.startsWith("RU") ? `Сканирование: ${st.current_artist}` : `Scanning: ${st.current_artist}`) : (currentLang.startsWith("RU") ? "Проверка..." : "Checking...");
      
      loadLibrary();
      wasRunning = true;
    } else {
      dot.className = "dot idle";
      txt.textContent = loadedTranslations.stage_idle || "Idling";
      if (wasRunning) {
        loadLibrary();
        wasRunning = false;
      }
    }

    let currentStage = st.current_stage || "Ожидание";
    
    if (currentStage === "Ожидание") {
      currentStage = loadedTranslations.stage_idle || "Idling";
    } else if (currentStage === "✅ Завершено") {
      currentStage = loadedTranslations.stage_completed || "✅ Completed";
    } else if (currentStage === "⏹ Остановлено") {
      currentStage = loadedTranslations.stage_stopped || "⏹ Stopped";
    } else if (currentStage === "Ошибка авторизации") {
      currentStage = loadedTranslations.stage_auth_error || "Auth Error";
    } else if (currentStage === "Инициализация источника") {
      currentStage = currentLang.startsWith("RU") ? "Инициализация источника" : "Инициализация источника...";
    } else {
      if (!currentLang.startsWith("RU")) {
        currentStage = currentStage
          .replace("Сеть: разрешение артиста", "Net: resolving artist")
          .replace("Сеть: получение альбомов", "Net: fetching albums")
          .replace("Сеть: сбор треков", "Net: gathering tracks")
          .replace("Сеть: локальная сверка файлов...", "Net: checking local files...")
          .replace("Сеть: сбор", "Net: gathered")
          .replace("альбомов", "albums")
          .replace("Сбор треков: ", "Gathering tracks: ")
          .replace("Скачивание: ", "Downloading: ")
          .replace("подготовка...", "preparing...")
          .replace("Авто-сортировка: перенесён трек", "Auto-sort: migrated track")
          .replace("Авто-копирование: продублирован трек", "Auto-copy: duplicated track")
          .replace("из альбома", "from album")
          .replace("в альбом", "to album")
          .replace("без скачивания", "without download")
          .replace("Удалена опустевшая папка", "Deleted empty folder");
      }
    }

    const currentStageEl = document.getElementById("currentStage");
    if (currentStageEl) currentStageEl.textContent = currentStage;
    
    const libMsgEl = document.getElementById("libraryStatusMsg");
    if (libMsgEl) {
      if (bgActive) {
        const runningJob = (jobs || []).find(j => j.state === "running") || (jobs || []).find(j => j.state === "queued");
        const jobName = runningJob && runningJob.name
          ? (currentLang.startsWith("RU") ? ` — ${runningJob.name}` : ` — ${runningJob.name}`)
          : "";
        const bgText = currentLang.startsWith("RU")
          ? `⏳ Фоновая задача${jobName}...`
          : `⏳ Background task${jobName}...`;
        libMsgEl.innerHTML = `<span style="vertical-align: middle;">${esc(bgText)}</span>`;
        libMsgEl.style.display = "flex";
      } else if (st.running || (st.current_stage && st.current_stage !== "Ожидание" && st.current_stage !== "✅ Завершено" && st.current_stage !== "⏹ Остановлено" && st.current_stage !== "Ошибка авторизации")) {
        libMsgEl.innerHTML = `<span style="vertical-align: middle;">${esc(currentStage)}</span>`;
        libMsgEl.style.display = "flex";
      } else {
        libMsgEl.style.display = "none";
      }
    }

    const lastScanEl = document.getElementById("lastScan");
    if (lastScanEl) lastScanEl.textContent = st.last_scan ? new Date(st.last_scan).toLocaleTimeString() : "—";
    
    const nextScanEl = document.getElementById("nextScan");
    if (nextScanEl) nextScanEl.textContent = st.next_scan ? new Date(st.next_scan).toLocaleTimeString() : "—";

    const stProcessedEl = document.getElementById("stProcessed");
    if (stProcessedEl) stProcessedEl.textContent = st.processed || 0;
    
    const stFoundEl = document.getElementById("stFound");
    if (stFoundEl) stFoundEl.textContent = st.found || 0;
    
    const stDownloadedEl = document.getElementById("stDownloaded");
    if (stDownloadedEl) stDownloadedEl.textContent = st.downloaded || 0;
    
    const stSkippedEl = document.getElementById("stSkipped");
    if (stSkippedEl) stSkippedEl.textContent = st.skipped || 0;
    
    const stFailedEl = document.getElementById("stFailed");
    if (stFailedEl) stFailedEl.textContent = st.failed || 0;

    const currentArtistEl = document.getElementById("currentArtist");
    if (currentArtistEl) currentArtistEl.textContent = st.current_artist ? (currentLang.startsWith("RU") ? `Артист: ${st.current_artist}` : `Artist: ${st.current_artist}`) : "";
    
    const ffmpegWarnEl = document.getElementById("ffmpegWarn");
    if (ffmpegWarnEl) {
      ffmpegWarnEl.style.display = st.ffmpeg ? "none" : "inline";
      if (!st.ffmpeg) {
        ffmpegWarnEl.textContent = loadedTranslations.ffmpeg_warn || "⚠ ffmpeg not found";
      }
    }

    renderThreadTasks(st);

    currentLogsCached = data.logs || [];
    renderLogs();
  } catch (err) {
    console.error("Poll status error:", err);
  }
}

let _lastTracksSig = null;
async function pollTracks() {
  try {
    const res = await fetch("/api/tracks");
    const tracks = await res.json();
    const tbody = document.querySelector("#tracksTable tbody");
    // 0.5.87: the whole grouped table (700+ rows) was rebuilt every 5 s
    // even when nothing changed — a periodic main-thread freeze that
    // showed up as typing lag in ANY input. Signature compare skips it.
    const sig = currentLang + "|" + JSON.stringify(tracks);
    if (sig === _lastTracksSig) return;
    if (tbody) {
      _lastTracksSig = sig;
      // 0.5.86: group by artist. The flat date-ordered list interleaved
      // artists («скачанные треки все ещё выглядят как Airfox … l33p …
      // Vacation …»). Groups are ordered by the artist's LATEST download
      // (recently active first), tracks inside a group by date desc.
      const t0 = (s) => { const v = Date.parse(s || ""); return isNaN(v) ? 0 : v; };
      const groups = new Map();
      for (const t of tracks) {
        const name = (t.artist || "").trim() || "—";
        const key = name.toLowerCase();
        if (!groups.has(key)) groups.set(key, { name, items: [] });
        groups.get(key).items.push(t);
      }
      const ordered = [...groups.values()].map(g => ({
        name: g.name,
        items: g.items.sort((a, b) => t0(b.downloaded_at) - t0(a.downloaded_at)),
        latest: Math.max(0, ...g.items.map(t => t0(t.downloaded_at))),
      })).sort((a, b) => b.latest - a.latest);
      const ru = currentLang.startsWith("RU");
      let html = "";
      for (const g of ordered) {
        html += `<tr class="track-artist-row"><td colspan="3" style="background:rgba(29,185,84,0.08);border-left:2px solid #1db954;padding:4px 8px;"><div style="display:flex;justify-content:space-between;align-items:center;"><span style="color:#1db954;font-weight:700;font-size:0.72rem;letter-spacing:0.4px;">🎤 ${esc(g.name)}</span><span style="color:var(--text-muted);font-size:0.62rem;background:rgba(29,185,84,0.15);padding:1px 7px;border-radius:8px;font-weight:700;">${g.items.length}</span></div></td></tr>`;
        for (const t of g.items) {
          html += `<tr>
            <td title="${esc(t.artist || '')}">${esc(t.artist || '')}</td>
            <td title="${esc(t.track || '')}">${esc(t.track || '')}</td>
            <td>${t.downloaded_at ? new Date(t.downloaded_at).toLocaleString(ru ? "ru-RU" : "en-US") : ''}</td>
          </tr>`;
        }
      }
      tbody.innerHTML = html;
    }
  } catch (err) {
    console.error("Poll tracks error:", err);
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  // The credential fields ship hidden; reveal the ones the current selects
  // imply *before* the async config load, so a failed /api/settings cannot
  // leave every field hidden with no way to enter a key.
  applySourceVisibility();
  restoreTargetFolder();
  restoreMainTab();
  loadSettings();
  
  await loadAvailableLanguages();
  await loadLanguage(currentLang);
  
  loadLibrary();
  
  pollStatus();
  pollTracks();
  setInterval(pollStatus, 2000);
  setInterval(pollTracks, 5000);

  const artistSearchEl = document.getElementById("artistSearch");
  if (artistSearchEl) {
    // 0.5.87: the full-tree rebuild ran PER KEYSTROKE — with a large
    // library that is the typing lag. One debounced filter instead.
    const filterSoon = debounce((e) => renderLibraryTree(e.target.value), 150);
    artistSearchEl.addEventListener("input", filterSoon);
  }

  document.addEventListener("click", (e) => {
    const suggest = document.getElementById("artistSuggest");
    const input = document.getElementById("artistInput");
    if (suggest && !suggest.contains(e.target) && e.target !== input) {
      suggest.style.display = "none";
    }
  });
});

function renderLogs() {
  const logBox = document.getElementById("log");
  if (!logBox) return;
  // 0.5.87: building a 500-line html twice a second for nothing — the
  // buffer only appends, so length + first/last ts + lang is a
  // sufficient change signal; the full build happens below only when
  // it differs.
  const _sig = currentLang + "|" + currentLogsCached.length + "|" +
    ((currentLogsCached[0] || {}).ts || "") + "|" +
    ((currentLogsCached[currentLogsCached.length - 1] || {}).ts || "");
  if (_sig === renderLogs._sig) return;
  renderLogs._sig = _sig;
  
  // 0.5.82: lines carry the artist whose processing produced them —
  // consecutive lines of the same artist render under one 🎤 header;
  // a line without a tag (boot history, scan summaries) closes the group.
  let lastArtist = ""; // fresh render → the first artist always gets a header
  const logsHtml = currentLogsCached.map(l => {
    let msg = l.message || "";
    if (!currentLang.startsWith("RU")) {
      msg = msg
        .replace("Resolved artist by ID:", "Resolved artist by ID:")
        .replace("Found", "Found")
        .replace("albums/singles", "albums/singles")
        .replace("Total unique tracks:", "Total unique tracks:")
        .replace("Downloaded:", "Downloaded:")
        .replace("Nothing new for", "Nothing new for")
        .replace("Scan finished. Downloaded:", "Scan finished. Downloaded:")
        .replace("Failed:", "Failed:")
        .replace("Авто-сортировка: перенесён трек", "Auto-sort: migrated track")
        .replace("из корня в альбом", "from root to album")
        .replace("из папки", "from folder")
        .replace("в главный альбом", "to main album")
        .replace("Удалена опустевшая папка сингла/дубликата:", "Deleted empty single/duplicate folder:")
        .replace("Удалена опустевшая папка сингла:", "Deleted empty single folder:")
        .replace("Удалена опустевшая папка:", "Deleted empty folder:")
        .replace("Авто-копирование: продублирован трек", "Auto-copy: duplicated track")
        .replace("в альбом", "to album")
        .replace("без скачивания", "without download")
        .replace("Инициализация источника", "Initializing source...")
        .replace("Скачивание:", "Downloading:")
        .replace("Ожидание", "Idling");
    }
    
    const plainText = `[${l.ts}] ${l.level}: ${msg}`;
    const isCopied = (currentlyCopiedText && currentlyCopiedText.trim().replace(/\s+/g, ' ') === plainText.trim().replace(/\s+/g, ' '));
    
    const line = `<div class="log-line ${esc(l.level)}" onclick="copyLogLine(this, this.innerText)" style="cursor: pointer; position: relative; padding-right: 70px; ${isCopied ? 'background-color: rgba(29, 185, 84, 0.25) !important;' : ''}" title="${currentLang.startsWith("RU") ? "Нажмите для копирования" : "Click to copy"}">[${esc(l.ts)}] ${esc(l.level)}: ${esc(msg)}${isCopied ? `<span class="copied-pill" style="position: absolute; right: 10px; top: 50%; transform: translateY(-50%); font-size: 0.62rem; background: #1db954; color: white; padding: 2px 6px; border-radius: 4px; font-weight: bold; z-index: 10; pointer-events: none; animation: fade-out 1.2s forwards; display: inline-block;">Copied!</span>` : ''}</div>`;
    
    const art = (l.artist || "").trim();
    const header = (art && art !== lastArtist)
      ? `<div class="log-artist" style="color:#1db954;font-weight:700;font-size:0.72rem;letter-spacing:0.4px;margin-top:6px;padding:2px 8px;border-left:2px solid #1db954;background:rgba(29,185,84,0.08);">🎤 ${esc(art)}</div>`
      : "";
    lastArtist = art;
    return header + line;
  }).join("");
  
  if (logsHtml !== lastLogsHtml) {
    const oldScrollTop = logBox.scrollTop;
    const isAtBottom = logBox.scrollHeight - logBox.clientHeight <= logBox.scrollTop + 40;
    
    logBox.innerHTML = logsHtml;
    lastLogsHtml = logsHtml;
    
    if (isAtBottom) {
      logBox.scrollTop = logBox.scrollHeight;
    } else {
      logBox.scrollTop = oldScrollTop;
    }
  }
}

function copyLogLine(element, text) {
  if (text.endsWith("Copied!")) {
    text = text.substring(0, text.length - 7).trim();
  }
  currentlyCopiedText = text;
  navigator.clipboard.writeText(text).then(() => {
    renderLogs();
    setTimeout(() => {
      currentlyCopiedText = "";
      renderLogs();
    }, 1200);
  }).catch(err => {
    console.error('Failed to copy: ', err);
  });
}

async function onGenreSelect(artName, selectElement) {
  const val = selectElement.value;
  if (val === "__NEW_GENRE__") {
    const promptMsg = currentLang.startsWith("RU") 
      ? "Введите имя новой папки/жанра (подпапки разделяйте косой чертой, например: Rock/Symphonic):" 
      : "Enter new subfolder/genre path (separate levels with slashes, e.g., Rock/Symphonic):";
    const newPath = prompt(promptMsg);
    if (newPath && newPath.trim()) {
      await changeArtistGenrePath(artName, newPath.trim());
    } else {
      loadLibrary();
    }
  } else {
    await changeArtistGenrePath(artName, val);
  }
}
