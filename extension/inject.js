// Runs in the PAGE's main world (injected by content.js) so it can read the
// site's navigator.mediaSession — which content scripts, in their isolated
// world, cannot see. Reports the current track to the content script via
// window.postMessage. It never talks to the network itself.
//
// Event-driven: it reports when something actually changes — a media element
// plays/pauses/ends, the site sets new Media Session metadata or playback
// state, or the tab is hidden/shown — not on a timer. A slow local re-check
// (no network) catches sites that mutate metadata in place.
(function () {
  const TAG = "pixelpusher-nowplaying";

  function area(sizes) {
    // MediaImage.sizes looks like "512x512" (or "96x96 128x128"); take the first.
    if (!sizes) return 0;
    const m = String(sizes).trim().split(/\s+/)[0].split(/x/i);
    return (parseInt(m[0], 10) || 0) * (parseInt(m[1], 10) || 0);
  }

  function bestArtwork(md) {
    const arts = md && md.artwork ? Array.from(md.artwork) : [];
    if (!arts.length) return "";
    arts.sort((a, b) => area(b.sizes) - area(a.sizes));
    return arts[0].src || "";
  }

  function anyMediaPlaying() {
    const els = document.querySelectorAll("video, audio");
    for (const el of els) {
      if (el.paused || el.ended || el.currentTime <= 0 || el.readyState < 2) continue;
      // Ignore muted / silent media so autoplaying hover-previews and background
      // clips don't count as "now playing" and hijack the panel.
      if (el.muted || el.volume === 0) continue;
      return true;
    }
    return false;
  }

  function read() {
    const ms = navigator.mediaSession;
    const md = ms && ms.metadata;

    // Decide "playing": trust the site's declared playbackState when set,
    // otherwise fall back to whether a media element is actually running.
    let playing = anyMediaPlaying();
    if (ms && ms.playbackState === "playing") playing = true;
    else if (ms && ms.playbackState === "paused") playing = false;

    let title = "";
    let artist = "";
    let album = "";
    let artwork = "";
    if (md) {
      title = md.title || "";
      artist = md.artist || "";
      album = md.album || "";
      artwork = bestArtwork(md);
    }
    // Whether this source published real Media Session metadata (a genuine
    // music/video player) vs. us falling back to the tab title. The background
    // worker uses this to prefer real players over metadata-less <video>s.
    const hasMeta = !!(md && md.title);

    // Jellyfin doesn't publish Media Session artwork for video, but its stream
    // URL carries the item id + an ApiKey — build the cover URL from that.
    if (!artwork) artwork = jellyfinArtwork();

    // Last resort so plain videos without metadata still show *something*.
    if (!title && playing) title = document.title || "";

    return { playing, title, artist, album, artwork, hasMeta, host: location.hostname };
  }

  function jellyfinArtwork() {
    const v = document.querySelector("video");
    const src = v && v.currentSrc;
    if (!src) return "";
    try {
      const u = new URL(src);
      const m = u.pathname.match(/\/Videos\/([0-9a-f]{16,})\//i);
      if (!m) return "";  // not a Jellyfin stream URL
      const key = u.searchParams.get("ApiKey") || u.searchParams.get("api_key");
      if (!key) return "";
      return `${u.origin}/Items/${m[1]}/Images/Primary?maxHeight=400&quality=90&ApiKey=${key}`;
    } catch (e) {
      return "";
    }
  }

  // --- reporting: only when the state actually changed ---
  let last = "";
  function report(force) {
    let state;
    try {
      state = read();
    } catch (e) {
      return;
    }
    const key = JSON.stringify(state);
    if (force || key !== last) {
      window.postMessage({ source: TAG, state }, "*");
    }
    last = key;
  }

  // Events come in bursts (play fires several times, metadata + artwork are
  // set a beat apart); coalesce them into one report.
  let timer = null;
  function schedule(delay) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      report(false);
    }, delay == null ? 300 : delay);
  }

  // 1. Media element events (capture phase catches every player on the page).
  for (const ev of ["play", "playing", "pause", "ended", "emptied", "loadedmetadata"]) {
    document.addEventListener(ev, () => schedule(), true);
  }

  // 2. Media Session changes: sites assign navigator.mediaSession.metadata /
  //    playbackState on every track change — hook the setters so we hear it
  //    the instant it happens (no polling).
  try {
    const proto = Object.getPrototypeOf(navigator.mediaSession);
    for (const prop of ["metadata", "playbackState"]) {
      const desc = Object.getOwnPropertyDescriptor(proto, prop);
      if (!desc || !desc.set) continue;
      Object.defineProperty(proto, prop, {
        configurable: true,
        enumerable: desc.enumerable,
        get: desc.get,
        set(v) {
          desc.set.call(this, v);
          schedule(400); // artwork often lands right after the title
        },
      });
    }
  } catch (e) {
    /* hooks are best-effort; the events + safety check still work */
  }

  // 3. Tab shown/hidden, SPA navigations (YouTube), page unload.
  document.addEventListener("visibilitychange", () => schedule());
  window.addEventListener("yt-navigate-finish", () => schedule(800));
  window.addEventListener("popstate", () => schedule(800));
  window.addEventListener("pagehide", () => {
    // Leaving the page: tell the worker this tab stopped so it can pick
    // another tab (or clear the panel) without waiting for a timeout.
    try {
      window.postMessage({ source: TAG, state: { ...read(), playing: false } }, "*");
    } catch (e) {
      /* ignore */
    }
  });

  // 4. Safety net for players that mutate metadata in place or never fire the
  //    events above: a slow LOCAL re-read. It only posts when something changed,
  //    so it costs no network traffic while a track plays.
  setInterval(() => report(false), 10000);

  report(true);

  // ---- Web notifications → the panel ----
  // Sites like Discord, Google Messages (Android texts), WhatsApp, Slack and
  // Telegram raise desktop notifications through the Notification API. Wrap
  // the constructor (and the service-worker variant pages sometimes call) so
  // we see the title/body the moment one is shown, and hand it to the
  // extension — which decides per site whether it goes to the panel.
  function forwardNotification(title, opts) {
    try {
      const o = opts || {};
      window.postMessage(
        {
          source: TAG,
          notification: {
            title: String(title || ""),
            body: String(o.body || ""),
            icon: String(o.icon || ""),
            tag: String(o.tag || ""),
            host: location.hostname,
          },
        },
        "*"
      );
    } catch (e) {
      /* ignore */
    }
  }
  try {
    const Native = window.Notification;
    if (typeof Native === "function") {
      const Wrapped = function (title, opts) {
        forwardNotification(title, opts);
        return new Native(title, opts);
      };
      Wrapped.prototype = Native.prototype;
      // Keep static members (permission, requestPermission) working.
      for (const k of ["permission", "maxActions"]) {
        Object.defineProperty(Wrapped, k, { get: () => Native[k] });
      }
      Wrapped.requestPermission = (...a) => Native.requestPermission(...a);
      window.Notification = Wrapped;
    }
    if (window.ServiceWorkerRegistration && ServiceWorkerRegistration.prototype.showNotification) {
      const orig = ServiceWorkerRegistration.prototype.showNotification;
      ServiceWorkerRegistration.prototype.showNotification = function (title, opts) {
        forwardNotification(title, opts);
        return orig.call(this, title, opts);
      };
    }
  } catch (e) {
    /* best-effort */
  }
})();
