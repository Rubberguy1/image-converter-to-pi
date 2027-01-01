// Sprite geometry, timing and the studio's editable draft. Pure functions, no
// DOM: they mirror backend/app/sprites/model.py, and testdata/sprite-golden.json
// holds the cases both (and the native app) must agree on.

export const newId = () =>
  (typeof crypto !== "undefined" && crypto.randomUUID
    ? crypto.randomUUID()
    : `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`.slice(-12) // no randomUUID on plain http
  )
    .replace(/-/g, "")
    .slice(0, 8);

export const PRESET_CLIPS = ["idle", "talk", "dance", "wave", "sleep", "happy", "sad"];
export const TRIGGER_EVENTS = ["say", "notification", "track", "music", "value", "time"];
export const ANCHORS = [
  "top-left", "top-center", "top-right", "center", "bottom-left", "bottom-center", "bottom-right",
];
export const EVENT_LABELS = {
  say: "Told to say something",
  notification: "Notification showing",
  track: "New track starts",
  music: "Music playing",
  value: "Value threshold",
  time: "Time of day",
};
const EVENT_RANK = { say: 0, notification: 1, track: 2, music: 3, value: 4, time: 5 };
export const MAX_FRAME_MS = 60000;

export const cleanClipName = (s) => String(s || "").replace(/[^A-Za-z0-9_-]/g, "").slice(0, 32);

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const colsOf = (r) => Math.max(1, r.cols | 0);
const rowsOf = (r) => Math.max(1, r.rows | 0);
export const countOf = (r) => colsOf(r) * rowsOf(r);

// The rectangle of the tile in column c, row r of a region.
export function cellRect(reg, c, r) {
  return {
    x: reg.x + c * (reg.w + (reg.gap_x | 0)),
    y: reg.y + r * (reg.h + (reg.gap_y | 0)),
    w: reg.w,
    h: reg.h,
  };
}

// Tiles are numbered by rows (left→right, top→bottom) or by columns.
export const tileNumber = (reg, c, r) => (reg.order === "cols" ? c * rowsOf(reg) + r : r * colsOf(reg) + c);
function colRow(reg, i) {
  if (reg.order === "cols") return [Math.floor(i / rowsOf(reg)), i % rowsOf(reg)];
  return [i % colsOf(reg), Math.floor(i / colsOf(reg))];
}

// The frames a region yields: [{x, y, w, h}] in order.
export function regionCells(reg) {
  return Array.from({ length: countOf(reg) }, (_, i) => cellRect(reg, ...colRow(reg, i)));
}

// How many whole cells of w (+gap) fit from x to the sheet edge.
export function fitCount(start, cell, gap, total) {
  return Math.max(1, Math.floor((total - start + gap) / Math.max(1, cell + gap)));
}

// Outer bounds of a repeated region on the sheet.
export function regionBounds(r) {
  const last = cellRect(r, colsOf(r) - 1, rowsOf(r) - 1);
  return { x: r.x, y: r.y, w: last.x + r.w - r.x, h: last.y + r.h - r.y };
}

// A region kept on its sheet: the first tile lies on it and every repeat starts
// on it. Returns the same object when nothing needs to change.
export function fitRegion(r, sheetW, sheetH) {
  const x = clamp(r.x | 0, 0, sheetW - 1);
  const y = clamp(r.y | 0, 0, sheetH - 1);
  const w = clamp(r.w | 0, 1, sheetW - x);
  const h = clamp(r.h | 0, 1, sheetH - y);
  const gap_x = clamp(r.gap_x | 0, 0, 1024);
  const gap_y = clamp(r.gap_y | 0, 0, 1024);
  const cols = clamp(r.cols | 0, 1, Math.min(256, Math.floor((sheetW - x - 1) / (w + gap_x)) + 1));
  const rows = clamp(r.rows | 0, 1, Math.min(256, Math.floor((sheetH - y - 1) / (h + gap_y)) + 1));
  const next = { x, y, w, h, gap_x, gap_y, cols, rows };
  return Object.keys(next).every((k) => r[k] === next[k]) ? r : { ...r, ...next };
}

// Every frame of a sprite, numbered across its regions. Frames are looked up,
// not listed: a tileset can have tens of thousands.
//
// A frame's *key* names its tile ("region:column:row"). Animations in a draft
// hold keys, because numbers shift whenever an earlier region changes.
export class FrameTable {
  constructor(regions) {
    this.regions = regions || [];
    this.starts = [];
    this.byId = new Map();
    this.count = 0;
    for (const r of this.regions) {
      this.byId.set(r.id, this.starts.length);
      this.starts.push(this.count);
      this.count += countOf(r);
    }
  }

  at(i) {
    if (!(i >= 0 && i < this.count)) return null;
    let k = this.starts.length - 1;
    while (this.starts[k] > i) k--;
    const reg = this.regions[k];
    const [c, r] = colRow(reg, i - this.starts[k]);
    return { ...cellRect(reg, c, r), sheet: reg.sheet || "", region: reg.id, index: i, key: `${reg.id}:${c}:${r}` };
  }

  // The number of a frame key now, or -1 if that tile no longer exists.
  indexOf(key) {
    const b = key.lastIndexOf(":");
    const a = key.lastIndexOf(":", b - 1);
    const k = this.byId.get(key.slice(0, a));
    if (k === undefined) return -1;
    const reg = this.regions[k];
    const c = Number(key.slice(a + 1, b));
    const r = Number(key.slice(b + 1));
    if (c >= colsOf(reg) || r >= rowsOf(reg)) return -1;
    return this.starts[k] + tileNumber(reg, c, r);
  }

  get(key) {
    return this.at(this.indexOf(key));
  }

  // The widget box at scale 1 = the largest frame.
  box(fallback = { w: 16, h: 16 }) {
    if (!this.regions.length) return fallback;
    return this.regions.reduce((b, r) => ({ w: Math.max(b.w, r.w), h: Math.max(b.h, r.h) }), { w: 1, h: 1 });
  }
}

export function anchorOffset(anchor, bw, bh, fw, fh) {
  const a = anchor || "bottom-center";
  const ox = a.endsWith("left") ? 0 : a.endsWith("right") ? bw - fw : Math.floor((bw - fw) / 2);
  const oy = a.startsWith("top") ? 0 : a.startsWith("bottom") ? bh - fh : Math.floor((bh - fh) / 2);
  return { ox, oy };
}

// --- animation timing ---------------------------------------------------------
// `ms` is the list of per-frame durations (0 = 1000 / fps), one per frame.
const fpsOf = (fps) => Math.max(0.5, Number(fps) || 6);
export const frameMs = (ms, i, fps) => (ms[i] > 0 ? ms[i] : 1000 / fpsOf(fps));
export function frameStart(ms, i, fps) {
  let t = 0;
  for (let k = 0; k < i; k++) t += frameMs(ms, k, fps);
  return t;
}

// Which frame shows t ms after the start, and in how many ms that changes
// (Infinity: never). A clip that doesn't loop holds its last frame.
export function playAt(ms, fps, loop, t) {
  const n = ms.length;
  if (n <= 1) return { index: 0, next: Infinity };
  if (!ms.some((d) => d > 0)) {
    const f = fpsOf(fps);
    const step = Math.floor((t / 1000) * f);
    if (!loop && step >= n - 1) return { index: n - 1, next: Infinity };
    return { index: step % n, next: ((step + 1) * 1000) / f - t };
  }
  if (loop) t %= frameStart(ms, n, fps);
  for (let i = 0; i < n; i++) {
    t -= frameMs(ms, i, fps);
    if (t < 0) return { index: i, next: !loop && i === n - 1 ? Infinity : -t };
  }
  return { index: n - 1, next: Infinity };
}

// --- transparency -------------------------------------------------------------
// Apply the sprite's transparency rule to RGBA bytes in place, so previews match
// the panel. "auto" keys the top-left colour when nothing is transparent yet; a
// hex colour keys that colour; "none" leaves it alone.
export function keyPixels(bytes, transparent) {
  if (transparent === "none") return;
  // One 32-bit read per pixel (0xAABBGGRR: every browser platform is little-endian).
  const px = new Uint32Array(bytes.buffer, bytes.byteOffset, bytes.length >> 2);
  let key;
  if (transparent === "auto") {
    for (let i = 0; i < px.length; i++) if (px[i] >>> 24 < 255) return;
    key = px[0] & 0xffffff;
  } else {
    const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(transparent);
    if (!m) return;
    key = parseInt(m[3] + m[2] + m[1], 16);
  }
  for (let i = 0; i < px.length; i++) if ((px[i] & 0xffffff) === key) px[i] = key;
}

// --- the draft ----------------------------------------------------------------
export const newClip = (name, frames = [], extra = {}) => ({
  uid: newId(), name, frames, fps: 6, loop: true, flip: false, ...extra,
});
export const allFrames = (table) => Array.from({ length: table.count }, (_, i) => ({ k: table.at(i).key, ms: 0 }));

// Build the studio's editable draft from a sprite as the API returns it. Clips
// become a list with stable ids; their frames become {k: frame key, ms}.
export function draftFrom(sp) {
  const firstSheet = sp.sheets && sp.sheets[0] ? sp.sheets[0].id : "";
  const regions = (sp.regions || []).map((r) => ({ ...r, sheet: r.sheet || firstSheet }));
  const table = new FrameTable(regions);
  return {
    name: sp.name,
    transparent: sp.transparent || "auto",
    anchor: sp.anchor || "bottom-center",
    idle_clip: sp.idle_clip || "idle",
    sheets: (sp.sheets || []).map((s) => ({ id: s.id, name: s.name, w: s.w, h: s.h })),
    regions,
    clips: Object.entries(sp.clips || {}).map(([name, c]) =>
      newClip(
        name,
        (c.frames || [])
          .map((f, i) => ({ k: table.at(f)?.key, ms: (c.durations || [])[i] || 0 }))
          .filter((f) => f.k),
        { fps: c.fps ?? 6, loop: c.loop !== false, flip: Boolean(c.flip) }
      )
    ),
    triggers: (sp.triggers || []).map((t) => ({ ...t, params: { ...(t.params || {}) } })),
  };
}

// The draft as the backend will store it: regions fitted to their sheets and
// frames whose tile is gone removed. The same object if that changes nothing.
export function normalizeDraft(d) {
  let same = true;
  const regions = d.regions.map((r) => {
    const sh = d.sheets.find((s) => s.id === r.sheet) || d.sheets[0];
    const f = sh ? fitRegion(r, sh.w, sh.h) : r;
    same = same && f === r;
    return f;
  });
  const table = new FrameTable(regions);
  const clips = d.clips.map((c) => {
    const frames = c.frames.filter((f) => table.indexOf(f.k) >= 0);
    if (frames.length === c.frames.length) return c;
    same = false;
    return { ...c, frames };
  });
  return same ? d : { ...d, regions, clips };
}

// The PUT body for a (normalized) draft.
export function patchFrom(draft) {
  const table = new FrameTable(draft.regions);
  const clips = {};
  for (const c of draft.clips) {
    const name = cleanClipName(c.name);
    if (!name) continue;
    clips[name] = {
      frames: c.frames.map((f) => table.indexOf(f.k)),
      fps: Number(c.fps) || 6,
      loop: c.loop !== false,
      flip: Boolean(c.flip),
      durations: c.frames.some((f) => f.ms > 0) ? c.frames.map((f) => Math.round(f.ms || 0)) : [],
    };
  }
  return {
    name: draft.name,
    transparent: draft.transparent,
    anchor: draft.anchor,
    idle_clip: draft.idle_clip,
    sheets: draft.sheets.map((s) => ({ id: s.id, name: s.name || "" })),
    regions: draft.regions.map((r) => ({
      id: r.id, sheet: r.sheet || "", name: r.name || "",
      x: r.x, y: r.y, w: r.w, h: r.h, cols: r.cols, rows: r.rows, gap_x: r.gap_x, gap_y: r.gap_y,
      order: r.order === "cols" ? "cols" : "rows",
    })),
    clips,
    // Stored in priority order: by event kind, then by animation order.
    triggers: [...draft.triggers]
      .sort((a, b) => (EVENT_RANK[a.event] ?? 9) - (EVENT_RANK[b.event] ?? 9))
      .map((t) => ({ id: t.id, event: t.event, clip: t.clip || "", params: t.params || {} })),
  };
}

// Apply the slicer's result to a sheet.
//   scope "region": change just that region; "sheet": replace all of the sheet's
//   regions; "add": keep them and append another.
// The result keeps the id of the region it replaces, so animations stay on the
// same tiles of the new grid.
export function applySlice(d, sheetId, region, scope, makeIdle) {
  const onSheet = d.regions.filter((r) => r.sheet === sheetId);
  const target = scope === "add" ? null : onSheet.find((r) => r.id === region.id) || onSheet[0] || null;
  const reg = { ...region, sheet: sheetId, id: target ? target.id : newId() };
  let regions;
  if (!target) regions = [...d.regions, reg];
  else {
    regions = d.regions
      .filter((r) => r.id === target.id || scope === "region" || r.sheet !== sheetId)
      .map((r) => (r.id === target.id ? reg : r));
  }
  if (!makeIdle) return { draft: { ...d, regions }, region: reg };
  const frames = allFrames(new FrameTable(regions));
  const old = d.clips.find((c) => c.name === "idle");
  const clips = old ? d.clips.map((c) => (c === old ? { ...c, frames } : c)) : [newClip("idle", frames), ...d.clips];
  return { draft: { ...d, regions, clips, idle_clip: "idle" }, region: reg };
}
