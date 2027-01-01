// `npm test` (node's own runner, no dependencies). The golden cases are shared
// with the backend and the native app.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import {
  FrameTable, anchorOffset, applySlice, draftFrom, fitRegion, keyPixels, normalizeDraft, patchFrom, playAt, regionBounds, regionCells,
} from "../src/components/studio/spriteGeom.js";
import { applyAseprite, parseAseprite } from "../src/components/studio/aseprite.js";
import { DraftStore } from "../src/components/studio/draftStore.js";

const golden = JSON.parse(fs.readFileSync(new URL("../../testdata/sprite-golden.json", import.meta.url), "utf8"));
const FIELDS = ["x", "y", "w", "h", "cols", "rows", "gap_x", "gap_y"];
const region = (v, extra) => ({ ...Object.fromEntries(FIELDS.map((k, i) => [k, v[i]])), ...extra });
const values = (r) => FIELDS.map((k) => r[k]);

test("golden: cells", () => {
  for (const c of golden.cells) assert.deepEqual(regionCells(c.region).map((r) => [r.x, r.y, r.w, r.h]), c.rects);
});
test("golden: fitted", () => {
  for (const c of golden.fitted) assert.deepEqual(values(fitRegion(region(c.region), ...c.sheet)), c.want, c.why);
});
test("golden: anchor", () => {
  for (const c of golden.anchor) {
    const { ox, oy } = anchorOffset(c.anchor, ...c.box, ...c.frame);
    assert.deepEqual([ox, oy], c.want);
  }
});
test("golden: timing", () => {
  for (const c of golden.timing) {
    const ms = Array.from({ length: c.frames }, (_, i) => c.durations[i] || 0);
    for (const [t, want] of c.at) {
      const p = playAt(ms, c.fps, c.loop, t);
      assert.equal(p.index, want, `${c.why} at ${t}`);
      // `next` really is when the picture changes.
      if (p.next < Infinity) assert.notEqual(playAt(ms, c.fps, c.loop, t + p.next + 1e-6).index, want, `${c.why} next at ${t}`);
    }
  }
});
test("golden: key", () => {
  for (const c of golden.key) {
    const px = Uint8ClampedArray.from(c.in.flatMap((p) => [...Buffer.from(p, "hex")]));
    keyPixels(px, c.transparent);
    assert.deepEqual(c.in.map((_, i) => Buffer.from(px.slice(i * 4, i * 4 + 4)).toString("hex")), c.want, c.why);
  }
});
test("golden: aseprite", () => {
  for (const c of golden.aseprite) {
    const p = parseAseprite(c.json);
    assert.deepEqual(p.regions.map(values), c.regions, c.why);
    assert.deepEqual(p.clips, c.clips, c.why);
  }
});
test("aseprite: junk and rotated files are refused", () => {
  for (const bad of [null, {}, { frames: [] }, { frames: [1] }]) assert.throws(() => parseAseprite(bad), /Aseprite/);
  assert.throws(() => parseAseprite({ frames: [{ rotated: true, frame: { x: 0, y: 0, w: 1, h: 1 } }] }), /rotat/);
});

const sprite = () => ({
  name: "s", sheets: [{ id: "A", name: "a", w: 64, h: 16 }, { id: "B", name: "b", w: 32, h: 16 }],
  regions: [region([0, 0, 16, 16, 4, 1, 0, 0], { id: "ra", sheet: "A" }), region([0, 0, 16, 16, 2, 1, 0, 0], { id: "rb", sheet: "B" })],
  clips: { attack: { frames: [4, 5, 4], fps: 8, durations: [0, 90, 0], flip: true }, walk: { frames: [0, 3] } },
});
const framesIn = (d, name) => patchFrom(normalizeDraft(d)).clips[name].frames;

test("frame table: numbers and keys agree in both orders", () => {
  for (const order of ["rows", "cols"]) {
    const t = new FrameTable([region([0, 0, 4, 4, 3, 2, 0, 0], { id: "p" }), region([0, 0, 4, 4, 2, 5, 1, 1], { id: "q:1", order })]);
    assert.equal(t.count, 16);
    for (let i = 0; i < 16; i++) assert.equal(t.indexOf(t.at(i).key), i);
    assert.equal(t.at(16), null);
    assert.equal(t.at(-1), null);
    assert.equal(t.indexOf("p:3:0"), -1);
    assert.equal(t.indexOf("gone:0:0"), -1);
  }
});
test("a huge tileset is described without listing it", () => {
  const r = (id) => region([0, 0, 1, 1, 256, 256, 0, 0], { id });
  const t = new FrameTable([r("a"), r("b"), r("c")]);
  assert.equal(t.count, 196608);
  assert.deepEqual(t.box(), { w: 1, h: 1 });
});
test("draft round-trips through the API format", () => {
  const p = patchFrom(normalizeDraft(draftFrom(sprite())));
  assert.deepEqual(p.clips.attack, { frames: [4, 5, 4], fps: 8, loop: true, flip: true, durations: [0, 90, 0] });
  assert.deepEqual(p.clips.walk.durations, []);
});
test("animations follow their tiles when an earlier region changes", () => {
  const d = draftFrom(sprite());
  assert.deepEqual(framesIn({ ...d, regions: d.regions.slice(1) }, "attack"), [0, 1, 0]);
  assert.deepEqual(framesIn({ ...d, regions: d.regions.slice(1) }, "walk"), []);
});
test("shrinking a grid and growing it back loses nothing", () => {
  const d = draftFrom(sprite());
  const cols = (n) => ({ ...d, regions: d.regions.map((r) => (r.id === "ra" ? { ...r, cols: n } : r)) });
  assert.deepEqual(framesIn(cols(1), "walk"), [0]);
  assert.deepEqual(framesIn(cols(4), "walk"), [0, 3]);
});
test("normalizeDraft returns the same object when there is nothing to do", () => {
  const d = draftFrom(sprite());
  assert.equal(normalizeDraft(d), d);
});
test("slicer: add never reuses an id; region scope leaves the others alone", () => {
  let d = draftFrom(sprite());
  const extra = region([0, 0, 8, 8, 1, 1, 0, 0], { id: "ra" });
  const added = applySlice(d, "A", extra, "add", false);
  assert.equal(new Set(added.draft.regions.map((r) => r.id)).size, 3);
  d = added.draft;
  const one = applySlice(d, "A", { ...extra, cols: 2 }, "region", false).draft;
  assert.equal(one.regions.length, 3);
  assert.equal(one.regions[0].cols, 2);
  const all = applySlice(d, "A", { ...extra, cols: 3 }, "sheet", true);
  assert.deepEqual(all.draft.regions.map((r) => r.id), ["ra", "rb"]);
  assert.deepEqual(framesIn(all.draft, "idle"), [0, 1, 2, 3, 4]);
});
test("aseprite onto one sheet keeps the other sheet's animations", () => {
  const d = applyAseprite(draftFrom(sprite()), "A", parseAseprite(golden.aseprite[0].json));
  const p = patchFrom(normalizeDraft(d));
  assert.deepEqual(p.clips.attack.frames, [0, 1, 0]);      // sheet B, now first
  assert.equal(p.clips.walk, undefined);                   // only used the replaced tiles
  assert.deepEqual(p.clips.back.frames, [5, 4, 3]);
});
test("region bounds include gaps", () => {
  assert.deepEqual(regionBounds(region([2, 3, 10, 10, 3, 2, 1, 5])), { x: 2, y: 3, w: 32, h: 25 });
});

test("draft store: undo, redo, coalescing, saved state", () => {
  let now = 0;
  const s = new DraftStore(() => now);
  s.load("x", 1, () => ({ n: 0 }));
  const set = (n, tag) => s.edit("x", (d) => (d.n === n ? d : { ...d, n }), tag);
  assert.equal(s.isDirty("x"), false);
  set(1, "t"); now += 100; set(2, "t"); now += 100; set(3, "t");
  assert.equal(s.get("x").past.length, 1);
  now += 5000; set(4, "t"); set(4, "t");
  assert.equal(s.get("x").past.length, 2);
  s.undo("x"); assert.equal(s.get("x").draft.n, 3);
  s.undo("x"); assert.equal(s.get("x").draft.n, 0);
  assert.equal(s.isDirty("x"), false);
  s.undo("x"); s.redo("x"); s.redo("x"); s.redo("x");
  assert.equal(s.get("x").draft.n, 4);
});
test("draft store: edits made during a save stay, and a reload can't drop them", () => {
  const s = new DraftStore();
  s.load("x", 1, () => ({ n: 0 }));
  s.edit("x", () => ({ n: 1 }));
  const sent = s.get("x").draft;
  s.edit("x", () => ({ n: 2 }));
  s.markSaved("x", sent, 2);
  assert.equal(s.isDirty("x"), true);
  s.load("x", 2, () => ({ n: 1 }));
  s.load("x", 3, () => ({ n: 9 }));
  assert.equal(s.get("x").draft.n, 2);
  s.undo("x");
  assert.equal(s.isDirty("x"), false);
  s.load("x", 3, () => ({ n: 9 }));
  assert.equal(s.get("x").draft.n, 9);
});
test("draft store: typing right after a save starts a new undo step", () => {
  const s = new DraftStore(() => 0);
  s.load("x", 1, () => ({ n: 0 }));
  s.edit("x", () => ({ n: 1 }), "t");
  s.markSaved("x", s.get("x").draft, 2);
  s.edit("x", () => ({ n: 2 }), "t");
  s.undo("x");
  assert.deepEqual(s.get("x").draft, { n: 1 });
  assert.equal(s.isDirty("x"), false);
});
test("draft store: a sheet change reaches every undo state", () => {
  const s = new DraftStore();
  s.load("x", 1, () => ({ n: 0, sheets: 1 }));
  s.rebase("x", 2, (d) => ({ ...d, sheets: 2 }));
  assert.equal(s.isDirty("x"), false);
  s.edit("x", (d) => ({ ...d, n: 1 }));
  s.rebase("x", 3, (d) => ({ ...d, sheets: 3 }));
  assert.equal(s.isDirty("x"), true);
  s.undo("x");
  assert.deepEqual(s.get("x").draft, { n: 0, sheets: 3 });
  assert.equal(s.isDirty("x"), false);
});
