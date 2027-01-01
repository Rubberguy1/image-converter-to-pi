// Thin wrapper around the backend JSON API.
// Every request goes through apiUrl() so the frontend works both served BY the
// Pi (same-origin) and run elsewhere pointed AT the Pi (see backend.js).
import { apiUrl } from "./backend.js";

async function jsonOrThrow(resp) {
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const body = await resp.json();
      // FastAPI: a sentence, or (422) a list of {loc: ["body", "fps"], msg}.
      detail = Array.isArray(body.detail)
        ? body.detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ")
        : body.detail || detail;
    } catch {
      /* ignore */
    }
    throw Object.assign(new Error(detail), { status: resp.status });
  }
  return resp.json();
}

const json = (body) => ({
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

const get = (path) => fetch(apiUrl(path)).then(jsonOrThrow);
const send = (path, method, body) =>
  fetch(apiUrl(path), { method, ...(body === undefined ? {} : json(body)) }).then(jsonOrThrow);

// POST/PUT for a binary response, returning an object URL.
async function blobUrl(path, method, body) {
  const resp = await fetch(apiUrl(path), { method, ...(body === undefined ? {} : json(body)) });
  if (!resp.ok) throw new Error("request failed");
  return URL.createObjectURL(await resp.blob());
}

// POST for a message to the engine; null if there's nothing new.
async function message(path, body) {
  const resp = await fetch(apiUrl(path), { method: "POST", ...json(body) });
  if (!resp.ok) await jsonOrThrow(resp);
  return resp.status === 204 ? null : resp.arrayBuffer();
}

export const api = {
  status: () => get("/api/status"),

  listMedia: () => get("/api/media"),

  upload: (file) => {
    const form = new FormData();
    form.append("file", file);
    return fetch(apiUrl("/api/media"), { method: "POST", body: form }).then(jsonOrThrow);
  },

  deleteMedia: (id) => send(`/api/media/${id}`, "DELETE"),

  saveSettings: (id, settings) => send(`/api/media/${id}/settings`, "PUT", settings),

  // Returns an object URL for a panel-sized preview PNG with the given settings.
  previewUrl: (id, settings) => blobUrl(`/api/media/${id}/preview`, "POST", settings),

  display: (id, settings) => send(`/api/display/${id}`, "POST", settings),

  stop: () => send("/api/display/stop", "POST"),
  sleep: () => send("/api/display/sleep", "POST"),
  wake: () => send("/api/display/wake", "POST"),

  setBrightness: (value) => send("/api/brightness", "POST", { value }),

  configureWled: (payload) => send("/api/wled", "POST", payload),

  getSettings: () => get("/api/settings"),

  updateSettings: (payload) => send("/api/settings", "PUT", payload),

  musicStatus: () => get("/api/music"),

  configureMusic: (provider, enabled, spin = null) =>
    send("/api/music", "POST", { provider, enabled, spin }),

  getScene: () => get("/api/scene"),

  // With `revision`: an edit of that version, refused (409) if the Pi has another.
  saveScene: (scene) => send("/api/scene", "PUT", scene),

  enableScene: (enabled) => send("/api/scene/enable", "POST", { enabled }),

  setMusicMode: (enabled) => send("/api/music-mode", "POST", { enabled }),

  pushSceneValue: (name, value) => send("/api/scene/value", "POST", { name, value }),

  scenePreviewUrl: (scene, music = false) =>
    blobUrl(`/api/scene/preview${music ? "?music=1" : ""}`, "POST", scene),

  // Describes a scene, for a preview that the browser plays (engine/preview.js).
  scenePlan: (request) => message("/api/scene/plan", request),

  // Live audio levels (0..1 per band) for the music-mode waveform.
  pushMusicLevels: (bands) => send("/api/music/levels", "POST", { bands }),

  perf: () => get("/api/perf"),

  checkUpdate: () => get("/api/update"),
  runUpdate: () => send("/api/update", "POST"),

  notifications: () => get("/api/notifications"),
  pushNotification: (payload) => send("/api/notifications", "POST", payload),
  testNotification: () => send("/api/notifications/test", "POST"),
  updateNotifSettings: (payload) => send("/api/notifications/settings", "PUT", payload),
  dismissNotification: (id) => send(`/api/notifications/${id}`, "DELETE"),
  clearNotifications: () => send("/api/notifications", "DELETE"),

  discord: () => get("/api/discord"),
  updateDiscord: (payload) => send("/api/discord/settings", "PUT", payload),

  gameServers: () => get("/api/gameservers"),
  addGameServer: (payload) => send("/api/gameservers", "POST", payload),
  updateGameServer: (id, payload) => send(`/api/gameservers/${id}`, "PUT", payload),
  removeGameServer: (id) => send(`/api/gameservers/${id}`, "DELETE"),
  updateGsSettings: (payload) => send("/api/gameservers/settings", "PUT", payload),
  testGameServer: (id) => send(`/api/gameservers/${id}/test`, "POST"),

  identifyPanels: (on) => send("/api/matrix/identify", "POST", { on }),

  listFonts: () => get("/api/fonts"),

  listScenes: () => get("/api/scenes"),
  saveNamedScene: (name) => send("/api/scenes/save", "POST", { name }),
  loadNamedScene: (name) => send("/api/scenes/load", "POST", { name }),
  deleteNamedScene: (name) => send(`/api/scenes/${encodeURIComponent(name)}`, "DELETE"),
  sceneThumbUrl: (name) => apiUrl(`/api/scenes/${encodeURIComponent(name)}/preview`),

  // Preview an image widget's tile at w×h with the given render settings.
  mediaTilePreviewUrl: (id, settings, w, h) =>
    blobUrl(`/api/media/${id}/preview?w=${w}&h=${h}`, "POST", settings),

  originalUrl: (id) => apiUrl(`/api/media/${id}/original`),
  thumbUrl: (id) => apiUrl(`/api/media/${id}/thumb`),

  // Sprite sheets (the assistant's body) + the "say" hook.
  listSprites: () => get("/api/sprites"),
  uploadSprite: (file, name) => {
    const form = new FormData();
    form.append("file", file);
    if (name) form.append("name", name);
    return fetch(apiUrl("/api/sprites"), { method: "POST", body: form }).then(jsonOrThrow);
  },
  getSprite: (id) => get(`/api/sprites/${id}`),
  updateSprite: (id, patch) => send(`/api/sprites/${id}`, "PUT", patch),
  deleteSprite: (id) => send(`/api/sprites/${id}`, "DELETE"),
  spriteSheetUrl: (id, v = 0) => apiUrl(`/api/sprites/${id}/sheet?v=${v}`),
  spriteSheetImageUrl: (id, sheetId) => apiUrl(`/api/sprites/${id}/sheets/${sheetId}`),
  addSpriteSheet: (id, file, name) => {
    const form = new FormData();
    form.append("file", file);
    if (name) form.append("name", name);
    return fetch(apiUrl(`/api/sprites/${id}/sheets`), { method: "POST", body: form }).then(jsonOrThrow);
  },
  deleteSpriteSheet: (id, sheetId) => send(`/api/sprites/${id}/sheets/${sheetId}`, "DELETE"),
  spriteThumbUrl: (id, v = 0) => apiUrl(`/api/sprites/${id}/thumb?v=${v}`),
  spriteClipPreviewUrl: (id, clip, scale = 2, v = 0) =>
    apiUrl(`/api/sprites/${id}/preview?clip=${encodeURIComponent(clip)}&scale=${scale}&v=${v}`),
  spriteSay: (payload) => send("/api/sprite/say", "POST", payload),

  // Worlds: Tiled maps that sprites live on as NPCs (docs/WORLDS.md).
  listWorlds: () => get("/api/worlds"),
  uploadWorld: (file, name) => {
    const form = new FormData();
    form.append("file", file);
    if (name) form.append("name", name);
    return fetch(apiUrl("/api/worlds"), { method: "POST", body: form }).then(jsonOrThrow);
  },
  addSampleWorld: (view) => {
    const form = new FormData();
    form.append("view", view);
    return fetch(apiUrl("/api/worlds/sample"), { method: "POST", body: form }).then(jsonOrThrow);
  },
  // The starter village: a map + people with routines, saved as a scene to load.
  addVillage: () => send("/api/worlds/village", "POST"),
  getWorld: (id) => get(`/api/worlds/${id}`),
  deleteWorld: (id) => send(`/api/worlds/${id}`, "DELETE"),
  worldOverviewUrl: (id, v = 0) => apiUrl(`/api/worlds/${id}/overview?v=${v}`),
};
