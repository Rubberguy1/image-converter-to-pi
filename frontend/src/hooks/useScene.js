import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";

// Widgets whose content changes over time (independently of edits), so the
// preview must re-render on a timer, not just when the scene object changes.
const LIVE_TYPES = new Set(["music", "nowplaying", "clock", "weather", "value", "sprite", "world"]);

// A newly placed world runs on your local time and weather. Worlds saved before
// these options existed have none of them, which the backend reads as "off".
const WORLD_LIVE_DEFAULTS = { clock: "real", day_minutes: 4, weather: "real", camera: "star" };

// A sprite placed on a world: how it behaves there (mirrors backend world/sim.py).
export const NPC_BRAIN_DEFAULTS = { base: "wander", wander: { radius: 6, pause: [2, 6] }, speed: 16 };

// Defaults for a sprite widget's speech bubble (mirrors the backend). Which
// animation plays for which event is per widget (config.triggers / idle_clip).
export const SPRITE_BUBBLE_DEFAULTS = {
  enabled: true,
  notifications: true,
  track: true,
  track_seconds: 6,
  side: "auto", // auto | left | right | above | below | custom (drag the box on the canvas)
  box: null, // custom placement: { dx, dy, w, h } relative to the sprite's top-left
  style: "light",
  cps: 18, // typewriter speed, characters per second
  hold: 1.5, // seconds the finished bubble lingers
  radius: 2, // corner rounding in px (0 = square)
  tail: "auto", // auto (faces the sprite) | left | right | top | bottom | none
  tail_at: null, // 0..1 along that edge; null = aim at the sprite
  sample: "Hi!",
};
// Presence: stay on the panel, or leave when idle and return for events.
export const SPRITE_PRESENCE_DEFAULTS = {
  mode: "always", // always | on_events
  idle_seconds: 10,
  direction: "left", // left | right | up | down
  exit_clip: "",
  enter_clip: "",
  exit_seconds: 1,
  enter_seconds: 1,
  wake_on: ["say", "notification", "track"],
  music: "events", // in music mode: hide | events (hidden, pops over for events) | always (stays on top)
};
// Text widgets that carry an explicit text box (w×h) the text wraps/clips within.
const TEXT_TYPES = new Set(["clock", "text", "weather", "value", "nowplaying"]);

// Give text widgets a sensible box if they don't have one yet (older scenes).
function withBoxes(scene) {
  return {
    ...scene,
    music: { ...MUSIC_MODE_DEFAULTS, ...(scene.music || {}) },
    widgets: (scene.widgets || []).map((w) => {
      if (!TEXT_TYPES.has(w.type) || (w.config && w.config.w)) return w;
      const size = w.size || 8;
      const h = w.type === "nowplaying" ? size * 2 + 6 : size + 4;
      return { ...w, config: { ...(w.config || {}), w: 60, h } };
    }),
  };
}

// Music mode (per scene): when a track plays, crossfade into fullscreen album
// art with the title and an optional waveform. Mirrors backend default_music().
export const MUSIC_MODE_DEFAULTS = {
  enabled: false,
  style: "cover", // cover | disc | visualizer
  viz: "gradient", // visualizer flavour
  title: true,
  waveform: "auto", // off | auto | live
  wave_color: "#FFFFFF",
  wave_height: 0.35,
  transition_ms: 800,
  fps: 12, // music-view frame rate (waveform / marquee / visualizer)
  dim: 0,
};

const DEFAULT_SCENE = {
  enabled: false,
  background: { type: "none", color: "#000000", media_id: null, fit: "cover" },
  widgets: [],
  music: { ...MUSIC_MODE_DEFAULTS },
};

export function newWidget(type, cols, rows) {
  const id =
    (typeof crypto !== "undefined" && crypto.randomUUID && crypto.randomUUID()) ||
    `w${Math.round(performance.now())}`;
  const base = {
    id,
    type,
    x: 2,
    y: 2,
    color: "#FFFFFF",
    size: Math.max(6, Math.round((rows || 64) / 8)),
    align: "left",
    config: {},
  };
  if (type === "clock") base.config = { format: "%H:%M" };
  if (type === "text") base.config = { text: "TEXT" };
  if (type === "value") base.config = { name: "battery", label: "", suffix: "%" };
  if (type === "image") base.config = { media_id: null, w: cols || 64, h: rows || 64, fit: "cover" };
  if (type === "music") {
    const s = Math.max(8, Math.round(Math.min(cols || 64, rows || 64) / 2));
    base.config = { w: s, h: s, fit: "cover", disc: false };
  }
  if (type === "nowplaying") base.config = { show_artist: true };
  if (type === "world") base.config = { world_id: null, w: cols || 64, h: rows || 64, star: "", smoothing: 0.15, ...WORLD_LIVE_DEFAULTS };
  if (type === "sprite") {
    base.config = {
      sprite_id: null,
      scale: 1,
      w: 16,
      h: 16,
      flip: false,
      bubble: { ...SPRITE_BUBBLE_DEFAULTS },
      presence: { ...SPRITE_PRESENCE_DEFAULTS },
    };
  }
  if (TEXT_TYPES.has(type)) {
    const bw = Math.max(24, Math.round((cols || 64) * 0.5));
    const bh = type === "nowplaying" ? base.size * 2 + 6 : base.size + 4;
    base.config = { ...base.config, w: bw, h: bh };
  }
  return base;
}

// A fresh sprite widget starts with sensible event → animation rules based on
// the animations the sprite actually has (say/notification → talk, music → dance,
// idle → idle). Editable per widget afterwards.
export function seedTriggers(sprite) {
  const clips = Object.keys((sprite && sprite.clips) || {});
  const has = (n) => (clips.includes(n) ? n : "");
  const id = () => Math.random().toString(36).slice(2, 10);
  const triggers = [
    { id: id(), event: "say", clip: has("talk"), params: {} },
    { id: id(), event: "notification", clip: has("talk"), params: {} },
    { id: id(), event: "track", clip: "", params: { seconds: 6 } },
    { id: id(), event: "music", clip: has("dance"), params: {} },
  ];
  return { triggers, idle_clip: has("idle") || clips[0] || "idle" };
}

// Shared scene state so the canvas (center) and controls (left pane) stay in sync.
export function useScene(onToast, onChanged, media = []) {
  const [scene, setScene] = useState(DEFAULT_SCENE);
  const [selId, setSelId] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [saved, setSaved] = useState([]);
  const [musicPreview, setMusicPreview] = useState(false); // editor: force the music-mode view
  const musicPreviewRef = useRef(false);
  musicPreviewRef.current = musicPreview;
  const [dirty, setDirty] = useState(false); // edits not yet saved to the Pi
  const savedRef = useRef(scene);             // the scene as last saved/loaded
  const timer = useRef(null);
  const sceneRef = useRef(scene);
  sceneRef.current = scene;

  // A save/load is the clean baseline; edits after it make the scene dirty.
  const markSaved = () => {
    savedRef.current = sceneRef.current;
    setDirty(false);
  };
  useEffect(() => {
    setDirty(scene !== savedRef.current);
  }, [scene]);

  // --- undo / redo history ---
  // Rapid edits (a drag, typing) coalesce into ONE step: we record the previous
  // scene into `past` only after edits settle (debounced), so undo reverts a
  // whole gesture, not every pixel.
  const past = useRef([]);
  const future = useRef([]);
  const lastCommitted = useRef(scene);
  const applying = useRef(false); // true = the next setScene is an undo/redo/load, don't record it
  const histTimer = useRef(null);
  const [canUndo, setCanUndo] = useState(false);
  const [canRedo, setCanRedo] = useState(false);
  const syncFlags = () => {
    setCanUndo(past.current.length > 0);
    setCanRedo(future.current.length > 0);
  };
  const resetHistory = (s) => {
    past.current = [];
    future.current = [];
    lastCommitted.current = s;
    applying.current = true;
    syncFlags();
  };
  // Commit any pending (debounced) edit as one history step right now.
  const flushHistory = () => {
    if (histTimer.current) {
      clearTimeout(histTimer.current);
      histTimer.current = null;
    }
    if (sceneRef.current !== lastCommitted.current) {
      past.current.push(lastCommitted.current);
      if (past.current.length > 60) past.current.shift();
      future.current = [];
      lastCommitted.current = sceneRef.current;
    }
  };
  const undo = useCallback(() => {
    flushHistory();
    if (!past.current.length) {
      syncFlags();
      return;
    }
    const prev = past.current.pop();
    future.current.push(lastCommitted.current);
    applying.current = true;
    lastCommitted.current = prev;
    setScene(prev);
    setSelId(null);
    syncFlags();
  }, []);
  const redo = useCallback(() => {
    if (!future.current.length) return;
    const next = future.current.pop();
    past.current.push(lastCommitted.current);
    applying.current = true;
    lastCommitted.current = next;
    setScene(next);
    setSelId(null);
    syncFlags();
  }, []);

  const refreshSaved = () =>
    api.listScenes().then((r) => setSaved(r.scenes || [])).catch(() => {});

  useEffect(() => {
    api.getScene()
      .then((r) => {
        if (r.scene) {
          const s = withBoxes(r.scene);
          resetHistory(s);
          setScene(s);
          savedRef.current = s;
          setDirty(false);
        }
      })
      .catch(() => {});
    refreshSaved();
  }, []);

  // Record edits into history, coalescing rapid changes into a single undo step.
  useEffect(() => {
    if (applying.current) {
      applying.current = false;
      return;
    }
    if (histTimer.current) clearTimeout(histTimer.current);
    histTimer.current = setTimeout(() => {
      if (sceneRef.current !== lastCommitted.current) {
        past.current.push(lastCommitted.current);
        if (past.current.length > 60) past.current.shift();
        future.current = [];
        lastCommitted.current = sceneRef.current;
        syncFlags();
      }
    }, 450);
    return () => clearTimeout(histTimer.current);
  }, [scene]);

  const fetchPreview = useCallback(async () => {
    try {
      const url = await api.scenePreviewUrl(sceneRef.current, musicPreviewRef.current);
      setPreviewUrl((old) => {
        if (old) URL.revokeObjectURL(old);
        return url;
      });
    } catch {
      /* ignore */
    }
  }, []);

  // Debounced server-rendered preview whenever the scene is edited.
  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(fetchPreview, 250);
    return () => clearTimeout(timer.current);
  }, [scene, musicPreview, fetchPreview]);

  // When the scene contains animated media (a GIF, or a spinning disc), the
  // preview is an animated GIF that plays itself — polling would restart it every
  // second, so don't. Only poll for non-animated live widgets (a ticking clock).
  const animatedIds = new Set((media || []).filter((m) => m.animated).map((m) => m.id));
  const usesAnimated =
    (scene.background?.type === "media" && animatedIds.has(scene.background.media_id)) ||
    scene.widgets.some((w) => w.type === "image" && animatedIds.has(w.config?.media_id)) ||
    scene.widgets.some((w) => w.type === "music" && w.config?.disc) ||
    scene.widgets.some((w) => w.type === "sprite" && w.config?.sprite_id);
  const hasLive = scene.widgets.some((w) => LIVE_TYPES.has(w.type));
  useEffect(() => {
    if (!hasLive || usesAnimated) return undefined;
    const id = setInterval(() => !document.hidden && fetchPreview(), 1000);
    return () => clearInterval(id);
  }, [hasLive, usesAnimated, fetchPreview]);

  return {
    scene,
    selId,
    setSelId,
    previewUrl,
    saved,
    refreshSaved,
    saveAs: async (name) => {
      try {
        await api.saveScene(scene); // persist current as active first
        await api.saveNamedScene(name);
        await refreshSaved();
        markSaved();
        onToast(`Saved scene "${name}"`);
      } catch (e) {
        onToast(`Error: ${e.message}`, true);
      }
    },
    loadNamed: async (name) => {
      try {
        const r = await api.loadNamedScene(name);
        const s = withBoxes(r.scene);
        resetHistory(s);
        setScene(s);
        savedRef.current = s;
        setDirty(false);
        setSelId(null);
        onToast(`Loaded "${name}"`);
        onChanged && onChanged();
      } catch (e) {
        onToast(`Error: ${e.message}`, true);
      }
    },
    deleteNamed: async (name) => {
      try {
        await api.deleteNamedScene(name);
        await refreshSaved();
        onToast(`Deleted "${name}"`);
      } catch (e) {
        onToast(`Error: ${e.message}`, true);
      }
    },
    setBackground: (patch) =>
      setScene((s) => ({ ...s, background: { ...s.background, ...patch } })),
    addWidget: (type, cols, rows) => {
      const w = newWidget(type, cols, rows);
      setScene((s) => ({ ...s, widgets: [...s.widgets, w] }));
      setSelId(w.id);
    },
    // Place a library image into the scene as an image widget, scaled to fit
    // fully within the panel while preserving its aspect ratio (so a tall image
    // on a square panel isn't cropped), then centered.
    addImage: (item, cols, rows) => {
      const iw = item.width || cols;
      const ih = item.height || rows;
      const scale = Math.min(cols / iw, rows / ih);
      const tw = Math.max(1, Math.min(cols, Math.round(iw * scale)));
      const th = Math.max(1, Math.min(rows, Math.round(ih * scale)));
      const w = newWidget("image", cols, rows);
      w.config = { media_id: item.id, w: tw, h: th, fit: "cover" };
      w.x = Math.round((cols - tw) / 2);
      w.y = Math.round((rows - th) / 2);
      setScene((s) => ({ ...s, widgets: [...s.widgets, w] }));
      setSelId(w.id);
    },
    // Place a sprite sheet character in the scene: the largest integer scale
    // that keeps it within a third of the panel, parked bottom-left.
    addSprite: (sprite, cols, rows) => {
      const fw = sprite.box?.w || 16;
      const fh = sprite.box?.h || 16;
      const scale = Math.max(1, Math.floor(Math.min(cols / 3 / fw, rows / 2 / fh)));
      const w = newWidget("sprite", cols, rows);
      w.config = {
        ...w.config,
        sprite_id: sprite.id,
        scale,
        w: fw * scale,
        h: fh * scale,
        ...seedTriggers(sprite),
      };
      w.x = 2;
      w.y = Math.max(0, rows - fh * scale - 2);
      setScene((s) => ({ ...s, widgets: [...s.widgets, w] }));
      setSelId(w.id);
    },
    // Place a world (tilemap) filling the panel, underneath everything else.
    // One world per scene: if there already is one, switch its map instead
    // (keeps its NPCs, star and viewport).
    addWorld: (world, cols, rows) => {
      const existing = scene.widgets.find((x) => x.type === "world");
      if (existing) {
        setScene((s) => ({
          ...s,
          widgets: s.widgets.map((x) => (x.id === existing.id ? { ...x, config: { ...x.config, world_id: world.id } } : x)),
        }));
        setSelId(existing.id);
        return;
      }
      const w = newWidget("world", cols, rows);
      w.config = { ...w.config, world_id: world.id };
      w.x = 0;
      w.y = 0;
      setScene((s) => ({ ...s, widgets: [w, ...s.widgets] }));
      setSelId(w.id);
    },
    updateWidget: (id, patch) =>
      setScene((s) => ({
        ...s,
        widgets: s.widgets.map((w) => (w.id === id ? { ...w, ...patch } : w)),
      })),
    updateConfig: (id, patch) =>
      setScene((s) => ({
        ...s,
        widgets: s.widgets.map((w) =>
          w.id === id ? { ...w, config: { ...w.config, ...patch } } : w
        ),
      })),
    // Draw order = array order (index 0 = bottom). Reordering changes layering.
    moveWidget: (id, dir) =>
      setScene((s) => {
        const arr = [...s.widgets];
        const i = arr.findIndex((w) => w.id === id);
        if (i < 0) return s;
        const [item] = arr.splice(i, 1);
        const j =
          dir === "front"
            ? arr.length
            : dir === "back"
            ? 0
            : dir === "forward"
            ? Math.min(arr.length, i + 1)
            : Math.max(0, i - 1);
        arr.splice(j, 0, item);
        return { ...s, widgets: arr };
      }),
    toggleHidden: (id) =>
      setScene((s) => ({
        ...s,
        widgets: s.widgets.map((w) => (w.id === id ? { ...w, hidden: !w.hidden } : w)),
      })),
    removeWidget: (id) => {
      const removed = sceneRef.current.widgets.find((w) => w.id === id);
      setScene((s) => ({ ...s, widgets: s.widgets.filter((w) => w.id !== id) }));
      setSelId((p) => (p === id ? null : p));
      onToast(removed ? `Removed ${removed.type}` : "Widget removed", false, {
        label: "Undo",
        onClick: undo,
      });
    },
    undo,
    redo,
    canUndo,
    canRedo,
    dirty,
    toast: onToast,
    // Music mode is part of the scene; the header/mobile toggle persists it
    // immediately (like Show on panel), other music settings save with the scene.
    musicMode: Boolean(scene.music?.enabled),
    musicPreview,
    setMusicPreview,
    updateMusic: (patch) => setScene((s) => ({ ...s, music: { ...MUSIC_MODE_DEFAULTS, ...(s.music || {}), ...patch } })),
    setMusicMode: async (on) => {
      const next = { ...sceneRef.current, music: { ...MUSIC_MODE_DEFAULTS, ...(sceneRef.current.music || {}), enabled: on } };
      setScene(next);
      savedRef.current = { ...savedRef.current, music: next.music };
      try {
        await api.setMusicMode(on);
        onToast(on ? "Music mode on — plays fullscreen art when a track starts" : "Music mode off");
        onChanged && onChanged();
      } catch (e) {
        onToast(`Error: ${e.message}`, true);
      }
    },
    save: async (weather) => {
      try {
        await api.saveScene(scene);
        if (weather) await api.updateSettings(weather);
        markSaved();
        onToast("Scene saved");
        onChanged && onChanged();
      } catch (e) {
        onToast(`Error: ${e.message}`, true);
      }
    },
    toggle: async () => {
      const enabled = !scene.enabled;
      const next = { ...sceneRef.current, enabled };
      setScene(next);
      savedRef.current = next; // toggling on/off persists immediately, not a dirty edit
      setDirty(false);
      try {
        await api.saveScene(next);
        onToast(enabled ? "Scene showing on panel" : "Scene off");
        onChanged && onChanged();
      } catch (e) {
        onToast(`Error: ${e.message}`, true);
      }
    },
  };
}
