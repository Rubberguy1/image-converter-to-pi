// Background worker. Collects now-playing reports from every tab, picks the tab
// that's actually playing, fetches its album art, and POSTs the result to the
// Pixel Pusher backend the user configured. Works as a Chromium service worker
// or a Firefox background script — no modules, no top-level await.
//
// Event-driven: the Pi is told only when the picked track or its playing state
// CHANGES (or its art arrives). Tabs are dropped when they close, navigate, or
// report paused — not on a silence timeout — so nothing needs a heartbeat. A
// slow keepalive (every KEEPALIVE_MIN minutes, via the alarms API) re-sends
// the current track so the Pi can still clear itself if the browser vanishes.
const ext = globalThis.browser ?? globalThis.chrome;

const KEEPALIVE_MIN = 5; // minutes; the Pi's push provider expires after ~12
const RETRY_MIN = 1;     // retry a failed POST after this long
const QUIET_MS = 4000;   // a "playing" tab silent (not audible) this long is re-checked

// ---- state, persisted across service-worker sleeps (Chromium MV3 unloads the
// worker after ~30 s idle; storage.session survives that, memory doesn't) ----
const mem = { tabs: {}, lastKey: null, artKey: null, artB64: null };
let loaded = null;

function store() {
  return ext.storage && ext.storage.session ? ext.storage.session : null;
}
async function load() {
  if (loaded) return loaded;
  loaded = (async () => {
    const s = store();
    if (!s) return mem;
    try {
      const d = await s.get(["tabs", "lastKey", "artKey", "artB64"]);
      if (d.tabs) mem.tabs = d.tabs;
      if ("lastKey" in d) mem.lastKey = d.lastKey;
      if ("artKey" in d) mem.artKey = d.artKey;
      if ("artB64" in d) mem.artB64 = d.artB64;
    } catch (e) {
      /* fall back to memory */
    }
    return mem;
  })();
  return loaded;
}
async function save(keys) {
  const s = store();
  if (!s) return;
  const out = {};
  for (const k of keys) out[k] = mem[k];
  try {
    await s.set(out);
  } catch (e) {
    /* ignore quota / unavailable */
  }
}

async function getConfig() {
  const d = await ext.storage.local.get(["baseUrl", "enabled", "notifEnabled", "notifHosts"]);
  return {
    baseUrl: (d.baseUrl || "").trim(),
    enabled: d.enabled !== false,
    notifEnabled: d.notifEnabled === true,
    notifHosts: Array.isArray(d.notifHosts) ? d.notifHosts : DEFAULT_NOTIF_HOSTS,
  };
}

// ---- web notifications from allowed sites → the panel ----
// Sites and how they show on the panel (source label + accent colour).
const DEFAULT_NOTIF_HOSTS = [
  "discord.com", "messages.google.com", "web.whatsapp.com", "web.telegram.org",
  "app.slack.com", "teams.microsoft.com", "mail.google.com",
];
const HOST_STYLE = {
  "discord.com": { source: "discord", color: "#5865F2" },
  "messages.google.com": { source: "sms", color: "#1A73E8" },
  "web.whatsapp.com": { source: "whatsapp", color: "#25D366" },
  "web.telegram.org": { source: "telegram", color: "#2AABEE" },
  "app.slack.com": { source: "slack", color: "#E01E5A" },
  "teams.microsoft.com": { source: "teams", color: "#6264A7" },
  "mail.google.com": { source: "gmail", color: "#EA4335" },
};
const recentNotifs = new Map(); // "title|body" -> time, to drop duplicates

function hostAllowed(host, list) {
  host = String(host || "").toLowerCase();
  return list.some((h) => {
    h = String(h || "").trim().toLowerCase();
    return h && (host === h || host.endsWith("." + h));
  });
}

async function forwardNotification(n) {
  const cfg = await getConfig();
  if (!cfg.notifEnabled || !cfg.baseUrl || !n) return;
  if (!hostAllowed(n.host, cfg.notifHosts)) return;
  const title = String(n.title || "").trim();
  const body = String(n.body || "").trim();
  if (!title && !body) return;
  // Sites often fire the same notification twice (page + service worker).
  const key = title + "|" + body;
  const now = Date.now();
  for (const [k, t] of recentNotifs) if (now - t > 10000) recentNotifs.delete(k);
  if (recentNotifs.has(key)) return;
  recentNotifs.set(key, now);
  const base = Object.keys(HOST_STYLE).find((h) => n.host === h || String(n.host).endsWith("." + h));
  const style = HOST_STYLE[base] || { source: String(n.host || "web").replace(/^www\./, "").split(".")[0], color: "#ffb62e" };
  try {
    await fetch(cfg.baseUrl.replace(/\/+$/, "") + "/api/notifications", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: title.slice(0, 80), message: body.slice(0, 240), source: style.source, color: style.color }),
    });
  } catch (e) {
    /* Pi unreachable; notifications are transient, don't queue */
  }
}

function trackKey(s) {
  return s.playing ? `${s.artist}|${s.title}|${s.album}` : "STOPPED";
}

function toBase64(buffer) {
  let binary = "";
  const bytes = new Uint8Array(buffer);
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

async function fetchArt(url) {
  if (!url || url.startsWith("data:")) return null;
  try {
    const r = await fetch(url);
    if (!r.ok) return null;
    const blob = await r.blob();

    // Re-encode to PNG using the browser's decoder. YouTube (and others) serve
    // WebP/AVIF that the Pi's Pillow often can't read; decoding here and
    // shipping PNG guarantees the Pi can render it. Also downscale — the panel
    // is tiny, so full-res art is wasted bytes.
    let bitmap;
    try {
      bitmap = await createImageBitmap(blob);
    } catch (e) {
      return null;
    }
    const MAX = 320;
    const scale = Math.min(1, MAX / Math.max(bitmap.width, bitmap.height));
    const w = Math.max(1, Math.round(bitmap.width * scale));
    const h = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = new OffscreenCanvas(w, h);
    canvas.getContext("2d").drawImage(bitmap, 0, 0, w, h);
    if (bitmap.close) bitmap.close();
    const png = await canvas.convertToBlob({ type: "image/png" });
    if (png.size > 3_000_000) return null;
    return toBase64(await png.arrayBuffer());
  } catch (e) {
    return null;
  }
}

async function postToPi(state, artB64) {
  const { baseUrl, enabled } = await getConfig();
  if (!enabled || !baseUrl) return false;
  const body = {
    playing: state.playing,
    title: state.title,
    artist: state.artist,
    album: state.album,
    source: state.host,
  };
  if (state.playing) {
    if (artB64) body.art_b64 = artB64;
    else if (state.artwork) body.art_url = state.artwork; // let the Pi try the URL
  }
  try {
    const resp = await fetch(baseUrl.replace(/\/+$/, "") + "/api/music/nowplaying", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return resp.ok;
  } catch (e) {
    return false;
  }
}

function pickWinner() {
  const candidates = Object.values(mem.tabs).filter((e) => e.state && e.state.playing);
  if (!candidates.length) return null;
  // Prefer sources that published real Media Session metadata (an actual music
  // player with a title + art) over metadata-less <video>s, so a stray clip
  // can't hijack the panel. Within the chosen group, the most recent wins.
  const withMeta = candidates.filter((e) => e.state.hasMeta);
  const pool = withMeta.length ? withMeta : candidates;
  return pool.reduce((best, e) => (e.at > best.at ? e : best));
}

function currentState() {
  const winner = pickWinner();
  return winner
    ? winner.state
    : { playing: false, title: "", artist: "", album: "", artwork: "", host: "" };
}

let sending = false;
let rerun = false;

// Send to the Pi only when the picked track / playing state changed, or when
// art for the current track has just become fetchable.
async function evaluate(force) {
  await load();
  if (sending) {
    rerun = true; // a report arrived mid-send; re-check when done
    return;
  }
  sending = true;
  try {
    const state = currentState();
    const key = trackKey(state);
    const changed = key !== mem.lastKey;
    const artNow = Boolean(state.playing && state.artwork && mem.artKey !== key);
    if (!changed && !artNow && !force) return;

    let artB64 = null;
    if (state.playing && state.artwork) {
      if (mem.artKey !== key) {
        artB64 = await fetchArt(state.artwork);
        mem.artKey = key;
        mem.artB64 = artB64;
        await save(["artKey", "artB64"]);
      } else {
        artB64 = mem.artB64;
      }
    } else if (!state.playing) {
      mem.artKey = null;
      mem.artB64 = null;
      await save(["artKey", "artB64"]);
    }
    const ok = await postToPi(state, artB64);
    if (ok) {
      mem.lastKey = key;
      await save(["lastKey"]);
      if (ext.alarms) ext.alarms.clear("pixelpusher-retry");
    } else if (ext.alarms) {
      // The Pi was unreachable (asleep, restarting, Wi-Fi blip): don't treat the
      // update as sent — try again shortly so the panel catches up.
      ext.alarms.create("pixelpusher-retry", { delayInMinutes: RETRY_MIN });
    }
  } finally {
    sending = false;
    if (rerun) {
      rerun = false;
      evaluate(false);
    }
  }
}

async function setTab(id, state) {
  await load();
  mem.tabs[id] = { state, at: Date.now() };
  await save(["tabs"]);
  evaluate(false);
}
async function dropTab(id) {
  await load();
  if (id in mem.tabs) {
    delete mem.tabs[id];
    await save(["tabs"]);
    evaluate(false);
  }
}

ext.runtime.onMessage.addListener((msg, sender) => {
  if (!msg) return;
  if (msg.type === "notification" && msg.notification) {
    forwardNotification(msg.notification);
    return;
  }
  if (msg.type !== "nowplaying" || !msg.state) return;
  const id = sender && sender.tab ? String(sender.tab.id) : "popup";
  setTab(id, msg.state);
});

if (ext.tabs) {
  if (ext.tabs.onRemoved) ext.tabs.onRemoved.addListener((tabId) => dropTab(String(tabId)));
  // Navigating a tab to a new page: the old player is gone. The new page's
  // content script reports afresh if it plays anything.
  if (ext.tabs.onUpdated) {
    ext.tabs.onUpdated.addListener((tabId, info) => {
      if (!info) return;
      if (info.status === "loading") dropTab(String(tabId));
      // The browser's own audio indicator is a second opinion that needs no
      // content script: a tab that claims to play but has gone quiet (and
      // isn't just muted) is re-checked after a short grace period, so a
      // player that stopped without firing events can't stick.
      if (info.audible === false) setTimeout(() => recheckQuiet(String(tabId)), QUIET_MS);
    });
  }
}

async function recheckQuiet(id) {
  await load();
  const entry = mem.tabs[id];
  if (!entry || !entry.state.playing) return;
  let tab = null;
  try {
    tab = await ext.tabs.get(Number(id));
  } catch (e) {
    return dropTab(id); // gone
  }
  const muted = Boolean(tab.mutedInfo && tab.mutedInfo.muted);
  if (tab.audible === false && !muted) {
    mem.tabs[id] = { state: { ...entry.state, playing: false }, at: Date.now() };
    await save(["tabs"]);
    evaluate(false);
  }
}

// Validate every remembered tab against the browser: drop closed tabs and
// mark quiet, unmuted ones as stopped. Self-heals stale state.
async function auditTabs() {
  await load();
  let changed = false;
  for (const id of Object.keys(mem.tabs)) {
    if (id === "popup") continue;
    let tab = null;
    try {
      tab = await ext.tabs.get(Number(id));
    } catch (e) {
      delete mem.tabs[id];
      changed = true;
      continue;
    }
    const entry = mem.tabs[id];
    const muted = Boolean(tab.mutedInfo && tab.mutedInfo.muted);
    if (entry.state.playing && tab.audible === false && !muted) {
      mem.tabs[id] = { state: { ...entry.state, playing: false }, at: Date.now() };
      changed = true;
    }
  }
  if (changed) await save(["tabs"]);
  return changed;
}

// Slow keepalive so the Pi can expire a track if the browser disappears
// without a final "stopped" (crash, sleep, network loss).
if (ext.alarms) {
  ext.alarms.create("pixelpusher-keepalive", { periodInMinutes: KEEPALIVE_MIN });
  ext.alarms.onAlarm.addListener(async (alarm) => {
    if (alarm.name === "pixelpusher-retry") return evaluate(true);
    if (alarm.name !== "pixelpusher-keepalive") return;
    await load();
    const changed = await auditTabs();
    if (changed || (mem.lastKey && mem.lastKey !== "STOPPED")) evaluate(true);
  });
}

// Extension installed/updated: the content scripts in already-open tabs are
// orphaned (they don't reconnect until those pages reload), so forget any
// remembered tab state rather than trust it. The audit + fresh reports rebuild it.
if (ext.runtime.onInstalled) {
  ext.runtime.onInstalled.addListener(async () => {
    await load();
    mem.tabs = {};
    mem.lastKey = null;
    await save(["tabs", "lastKey"]);
  });
}
// Browser launch: nothing can be playing yet; start clean and tell the Pi.
if (ext.runtime.onStartup) {
  ext.runtime.onStartup.addListener(async () => {
    await load();
    mem.tabs = {};
    await save(["tabs"]);
    evaluate(true);
  });
}
