// Previews in the browser: the engine's own drawing code (draw.wasm), and when the Pi has
// to draw them instead. That the pictures are the right ones is checked by
// backend/tests/test_engine_scenes.py.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { ScenePlayer } from "../src/engine/scenePlayer.js";
import { Preview } from "../src/engine/preview.js";

const module = new WebAssembly.Module(readFileSync(new URL("../src/engine/draw.wasm", import.meta.url)));
const NOON = new Date(Date.UTC(2027, 0, 1, 12));

// What the Pi answers for a 4×2 panel: black, and a dot where the widget is.
function plan(scene, { has = [], ...more } = {}) {
  const key = scene.key ?? "dot";
  const header = {
    size: [4, 2],
    layers: [
      { kind: "fill", color: [0, 0, 0] },
      ...scene.widgets.map((w) => ({ kind: "picture", picture: key, x: w.x, y: w.y })),
    ],
    at: [null, ...scene.widgets],
    parts: has.includes(key) ? [] : [{ key, kind: "picture", width: 1, height: 1, ms: [0] }],
    has: [key],
    seen: JSON.stringify(scene),
    again: null,
    clock: [Date.now() / 1000, 3600],
    ...more,
  };
  const pixels = header.parts.length ? [255, 200, 100, 255] : [];
  return new Uint8Array([...new TextEncoder().encode(JSON.stringify(header)), 10, ...pixels]).buffer;
}
const dot = (x, y = 0) => ({ widgets: [{ id: "a", x, y }] });
const lit = (player) => {
  const at = [];
  player.pixels.forEach((v, i) => i % 4 === 0 && v && at.push([(i / 4) % player.width, Math.floor(i / 4 / player.width)]));
  return at;
};

test("plays what the Pi describes", () => {
  const player = new ScenePlayer(module);
  player.update(plan(dot(1)));
  assert.equal(player.draw(1, NOON), -1);
  assert.deepEqual(lit(player), [[1, 0]]);
  assert.deepEqual([...player.pixels.slice(4, 8)], [255, 200, 100, 255]);
  player.update(plan(dot(2), player)); // the picture isn't sent again
  player.draw(2, NOON);
  assert.deepEqual(lit(player), [[2, 0]]);
});

test("moves things without the Pi", () => {
  const player = new ScenePlayer(module);
  let changes = 0;
  const unwatch = player.watch(() => changes++);
  player.watch(() => changes++);
  player.update(plan(dot(1)));
  player.play(1);
  assert.equal(player.play(2), false); // nothing moves
  for (const [x, y] of [[3, 1], [0, 1], [1, 0]]) {
    player.move(dot(x, y));
    assert.equal(player.play(3), true);
    assert.deepEqual(lit(player), [[x, y]]);
  }
  assert.equal(changes, 8);
  player.move(dot(1)); // is there already
  player.move({ widgets: [] }); // the Pi will say
  assert.equal(changes, 8);
  unwatch();
  player.move(dot(2));
  assert.equal(changes, 9);
});

test("plays a blinking light on time, by the clock next to the panel", () => {
  const player = new ScenePlayer(module);
  const blink = { key: "b", kind: "picture", width: 1, height: 1, ms: [100, 100] };
  const header = { size: [1, 1], layers: [{ kind: "picture", picture: "b" }], parts: [blink], has: ["b"] };
  const bytes = [...new TextEncoder().encode(JSON.stringify(header)), 10, 9, 9, 9, 255, 7, 7, 7, 255];
  player.update(new Uint8Array(bytes).buffer);
  const seen = [];
  for (let frame = 0; frame < 60; frame++) if (player.play(10 + frame / 60)) seen.push(player.pixels[0]);
  assert.ok(seen.length >= 10 && seen.length <= 12, `${seen.length}`);
  assert.deepEqual(seen.slice(0, 4), [9, 7, 9, 7]);
});

test("says what's wrong, and keeps what it had", () => {
  const player = new ScenePlayer(module);
  player.update(plan(dot(1)));
  assert.throws(() => player.update(plan({ key: "other", widgets: [] }, { parts: [{ key: "x", kind: "song" }] })));
  player.draw(1, NOON);
  assert.deepEqual(lit(player), [[1, 0]]);
});

// --- when to play, and when to ask the Pi ---
const fail = (status) => Object.assign(new Error("no"), { status });

function makePi() {
  const pi = { asked: [], plan: null, drawn: 0, hidden: false };
  pi.api = {
    async scenePlan(request) {
      pi.asked.push(request);
      await pi.hold;
      if (pi.plan instanceof Error) throw pi.plan;
      if (request.seen === JSON.stringify(request.scene)) return null;
      return plan(request.scene, { has: request.has, ...pi.plan });
    },
    async scenePreviewUrl(scene, music) {
      if (pi.down) throw fail(undefined);
      return `blob:${++pi.drawn}${music ? " music" : ""}`;
    },
  };
  return pi;
}

// A browser with somebody in front of it. `pass` lets time go by.
function open(t, pi, load = async () => module) {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1e12 });
  t.mock.method(URL, "revokeObjectURL", () => {});
  t.mock.method(console, "error", () => {});
  const preview = new Preview(pi.api, load, () => pi.hidden);
  const pass = async (ms) => {
    for (let i = 0; i <= ms; i += 50) {
      t.mock.timers.tick(i ? 50 : 0);
      for (let j = 0; j < 10; j++) await new Promise(setImmediate);
    }
  };
  return { preview, pass, close: preview.subscribe(() => {}) };
}

test("asks once the editing pauses, and moves things meanwhile", async (t) => {
  const pi = makePi();
  const { preview, pass } = open(t, pi);
  preview.show(dot(1));
  await pass(0);
  const { player } = preview.get();
  assert.ok(player);
  for (const x of [2, 3]) {
    preview.show(dot(x));
    player.play(1);
    assert.deepEqual(lit(player), [[x, 0]]);
    await pass(50);
  }
  assert.equal(pi.asked.length, 1);
  await pass(200);
  assert.equal(pi.asked.length, 2);
  assert.deepEqual(pi.asked[1].has, ["dot"]);
  assert.equal(pi.asked[1].scene.widgets[0].x, 3);
  await pass(60_000);
  assert.equal(pi.asked.length, 2); // nothing live in it
  assert.equal(pi.drawn, 0);
});

test("an answer that comes late doesn't take back what was moved since", async (t) => {
  const pi = makePi();
  const { preview, pass } = open(t, pi);
  preview.show(dot(0));
  await pass(0);
  let answer;
  pi.hold = new Promise((done) => (answer = done));
  preview.show(dot(1));
  await pass(200);
  preview.show(dot(3));
  answer();
  await pass(0);
  preview.get().player.play(1);
  assert.deepEqual(lit(preview.get().player), [[3, 0]]);
  await pass(200);
  assert.equal(pi.asked.at(-1).scene.widgets[0].x, 3);
});

test("asks again for what only the Pi knows, but not when nobody looks", async (t) => {
  const pi = makePi();
  pi.plan = { again: 1 };
  const { preview, pass, close } = open(t, pi);
  preview.show(dot(1));
  await pass(3100);
  assert.equal(pi.asked.length, 4);
  pi.hidden = true;
  await pass(1000); // the one that was on its way
  const before = pi.asked.length;
  await pass(5000);
  assert.ok(pi.asked.length - before <= 1);
  pi.hidden = false;
  await pass(2100);
  assert.ok(pi.asked.length > before + 1);
  close();
  const closed = pi.asked.length;
  preview.show(dot(2));
  await pass(5000);
  assert.equal(pi.asked.length, closed);
  preview.subscribe(() => {}); // back from another tab
  await pass(0);
  assert.equal(pi.asked.length, closed + 1);
});

test("an older Pi draws the preview itself", async (t) => {
  for (const status of [404, 405]) {
    const pi = makePi();
    pi.plan = fail(status);
    const { preview, pass } = open(t, pi);
    preview.show(dot(1), { live: true });
    await pass(2100);
    assert.deepEqual(preview.get(), { player: null, url: "blob:3" });
    assert.equal(pi.asked.length, 1); // it won't learn
    t.mock.timers.reset();
  }
});

test("plays the music view, there from the start", () => {
  const player = new ScenePlayer(module);
  const colors = [[250, 0, 0], [0, 0, 250]];
  const music = { kind: "music", up: true, seconds: 0, light: 1, levels: null, made_up: true, wave: null, title: null, colors };
  player.update(plan(dot(1), { layers: [{ kind: "fill", color: [0, 200, 0] }, music] }));
  player.draw(1, NOON);
  const before = [...player.pixels];
  assert.ok(before.every((level, i) => i % 4 !== 1 || level === 0), "the scene shines through");
  assert.ok(before.some((level, i) => i % 4 === 0 && level > 50));
  assert.ok(player.play(3));
  assert.notDeepEqual([...player.pixels], before);
});

test("asks for the music view, and the Pi draws what can't be played", async (t) => {
  const pi = makePi();
  const { preview, pass } = open(t, pi);
  preview.show(dot(1));
  await pass(0);
  preview.show(dot(1), { music: true });
  await pass(300);
  assert.deepEqual(pi.asked.map((request) => request.music), [false, true]);
  assert.ok(preview.get().player && !preview.get().url);

  pi.plan = fail(422);
  preview.show(dot(2), { music: true });
  await pass(300);
  assert.deepEqual(preview.get(), { player: null, url: "blob:1 music" });
  pi.plan = null;
  preview.show(dot(3));
  await pass(300);
  assert.ok(preview.get().player);
});

test("the Pi draws it when this browser can't", async (t) => {
  const pi = makePi();
  const { preview, pass } = open(t, pi, async () => null);
  preview.show(dot(1));
  await pass(0);
  assert.equal(preview.get().url, "blob:1");
  assert.equal(pi.asked.length, 0);
});

test("the Pi draws it after the engine failed", async (t) => {
  const pi = makePi();
  const { preview, pass } = open(t, pi);
  preview.show(dot(1));
  await pass(0);
  preview.broke(new Error("unreachable"));
  preview.show(dot(2));
  await pass(300);
  assert.deepEqual(preview.get(), { player: null, url: "blob:1" });

  const other = makePi();
  other.plan = { layers: [{ kind: "surprise" }] }; // a newer Pi
  t.mock.timers.reset();
  const b = open(t, other);
  b.preview.show(dot(1));
  await b.pass(0);
  assert.equal(b.preview.get().url, "blob:1");
});

test("tries again when the Pi doesn't answer", async (t) => {
  const pi = makePi();
  pi.plan = fail(undefined);
  const { preview, pass } = open(t, pi);
  preview.show(dot(1));
  await pass(0);
  assert.deepEqual(preview.get(), { player: null, url: null });
  pi.plan = null;
  await pass(5100);
  assert.ok(preview.get().player);
});
