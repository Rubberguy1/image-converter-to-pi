// Import an Aseprite "Export Sprite Sheet → JSON Data" file: frame rectangles
// become regions, frame tags become animations with their own frame durations.
// Mirrored by native/core/src/aseprite.rs; both run testdata/sprite-golden.json.
import { FrameTable, MAX_FRAME_MS, cleanClipName, newClip, newId } from "./spriteGeom.js";

const int = (v) => (Number.isFinite(Number(v)) ? Math.round(Number(v)) : 0);

// → { regions: [...], clips: [{name, frames: [n], fps, durations}], size: {w, h} | null, trimmed }
export function parseAseprite(json) {
  const raw = json && json.frames;
  const list = Array.isArray(raw) ? raw : raw && typeof raw === "object" ? Object.values(raw) : null;
  if (!list || !list.length || !list.every((f) => f && f.frame)) {
    throw new Error("not an Aseprite sprite sheet JSON (no frames in it)");
  }
  if (list.some((f) => f.rotated)) throw new Error("rotated frames aren't supported — export without rotation");

  // Exports can merge duplicate frames: several frames, one rectangle.
  const rects = [];
  const seen = new Map();
  const rectOf = list.map(({ frame }) => {
    const r = { x: int(frame.x), y: int(frame.y), w: Math.max(1, int(frame.w)), h: Math.max(1, int(frame.h)) };
    const id = `${r.x},${r.y},${r.w},${r.h}`;
    if (!seen.has(id)) seen.set(id, rects.push(r) - 1);
    return seen.get(id);
  });
  const ms = list.map((f) => Math.max(1, Math.min(MAX_FRAME_MS, int(f.duration) || 100)));

  const meta = json.meta || {};
  const tags = Array.isArray(meta.frameTags) && meta.frameTags.length
    ? meta.frameTags
    : [{ name: "idle", from: 0, to: list.length - 1, direction: "forward" }];
  const names = new Set();
  const clips = [];
  for (const tag of tags) {
    const from = Math.max(0, int(tag.from));
    const to = Math.min(list.length - 1, int(tag.to));
    if (to < from) continue;
    let order = Array.from({ length: to - from + 1 }, (_, i) => from + i);
    const dir = tag.direction || "forward";
    if (dir === "reverse" || dir === "pingpong_reverse") order.reverse();
    if (dir.startsWith("pingpong")) order = [...order, ...order.slice(1, -1).reverse()];
    const base = cleanClipName(String(tag.name || "").trim().replace(/\s+/g, "_")).slice(0, 28) || "clip";
    let name = base;
    for (let n = 2; names.has(name); n++) name = `${base}-${n}`;
    names.add(name);
    // The most common duration becomes the clip's speed; only the exceptions are kept.
    const tally = new Map();
    for (const i of order) tally.set(ms[i], (tally.get(ms[i]) || 0) + 1);
    const usual = [...tally].reduce((a, b) => (b[1] > a[1] ? b : a))[0];
    const fps = Math.max(0.5, Math.min(60, 1000 / usual));
    const speed = 1000 / fps === usual ? usual : -1; // out of the fps range → keep every duration
    const durations = order.map((i) => (ms[i] === speed ? 0 : ms[i]));
    clips.push({ name, frames: order.map((i) => rectOf[i]), fps, durations: durations.some((d) => d) ? durations : [] });
  }
  const size = meta.size && meta.size.w && meta.size.h ? { w: int(meta.size.w), h: int(meta.size.h) } : null;
  return { regions: groupRects(rects), clips, size, trimmed: list.some((f) => f.trimmed) };
}

// Fold a run of equal, evenly spaced rectangles into repeated regions: across
// first (columns), then equal rows below each other. Order is preserved, so the
// n-th rectangle is the n-th frame.
export function groupRects(rects) {
  const rows = [];
  for (let i = 0; i < rects.length; ) {
    const a = rects[i];
    let n = 1;
    let dx = 0;
    while (i + n < rects.length && n < 256) {
      const b = rects[i + n];
      const step = b.x - rects[i + n - 1].x;
      if (b.y !== a.y || b.w !== a.w || b.h !== a.h || step < a.w || (dx && step !== dx)) break;
      dx = step;
      n++;
    }
    rows.push({ x: a.x, y: a.y, w: a.w, h: a.h, cols: n, rows: 1, gap_x: dx ? dx - a.w : 0, gap_y: 0 });
    i += n;
  }
  const out = [];
  for (const r of rows) {
    const p = out[out.length - 1];
    const dy = p ? r.y - (p.y + (p.rows - 1) * (p.h + p.gap_y)) : 0;
    const fits = p && p.x === r.x && p.w === r.w && p.h === r.h && p.cols === r.cols && p.gap_x === r.gap_x
      && dy >= p.h && p.rows < 256 && (p.rows === 1 || dy === p.h + p.gap_y);
    if (fits) {
      p.gap_y = dy - p.h;
      p.rows++;
    } else out.push(r);
  }
  return out;
}

// Put a parsed import onto one sheet of a draft: replaces that sheet's regions,
// replaces same-named animations, and removes ones left with no frames.
export function applyAseprite(d, sheetId, parsed) {
  const made = parsed.regions.map((r) => ({ ...r, id: newId(), sheet: sheetId, name: "", order: "rows" }));
  const regions = [...d.regions.filter((r) => r.sheet !== sheetId), ...made];
  const own = new FrameTable(made);
  const clips = parsed.clips.map((c) =>
    newClip(c.name, c.frames.map((f, i) => ({ k: own.at(f).key, ms: c.durations[i] || 0 })), { fps: c.fps })
  );
  const names = new Set(clips.map((c) => c.name));
  const table = new FrameTable(regions);
  const kept = d.clips.filter(
    (c) => !names.has(c.name) && (!c.frames.length || c.frames.some((f) => table.indexOf(f.k) >= 0))
  );
  const all = [...kept, ...clips];
  const idle = all.some((c) => c.name === d.idle_clip) ? d.idle_clip : (all.find((c) => c.name === "idle") || all[0])?.name || "idle";
  return { ...d, regions, clips: all, idle_clip: idle };
}
