// Two devices editing one Pi's scene. The pretend Pi follows the same rules as
// the backend (backend/tests/test_scene_api.py).
import test from "node:test";
import assert from "node:assert/strict";
import { SceneSync } from "../src/hooks/sceneSync.js";

const EMPTY = { background: { type: "none" }, widgets: [], music: {} };
const scene = (...ids) => ({ ...EMPTY, widgets: ids.map((id) => ({ id })) });
const ids = (s) => s.widgets.map((w) => w.id).join();
const add = (id) => (s) => ({ ...s, widgets: [...s.widgets, { id }] });
const fail = (status) => Object.assign(new Error("no"), { status });

function makePi(first, { old = false } = {}) {
  const pi = { scene: first, enabled: false, music: false, down: false, named: {}, sent: [] };
  const revision = () => JSON.stringify([pi.scene.widgets, pi.scene.background]);
  pi.status = () => ({ enabled: pi.enabled, music_mode: pi.music, ...(old ? {} : { revision: revision() }) });
  const answer = () => structuredClone({ scene: { ...pi.scene, enabled: pi.enabled }, status: pi.status() });
  const on = (name, fn) => async (...args) => {
    pi.sent.push(name);
    await null;
    if (pi.down) throw fail(undefined);
    if (pi.hold) await pi.hold;
    return fn(...args);
  };
  pi.api = {
    getScene: on("get", answer),
    saveScene: on("save", ({ revision: base, ...s }) => {
      if (!old && base !== revision()) throw fail(409);
      if (old) pi.enabled = s.enabled;
      pi.scene = { ...EMPTY, ...s };
      return answer();
    }),
    enableScene: on("enable", (v) => ((pi.enabled = v), pi.status())),
    setMusicMode: on("music", (v) => ((pi.music = v), pi.status())),
    loadNamedScene: on("load", (name) => ((pi.scene = pi.named[name]), answer())),
  };
  // A device that has the app open. look() is its status poll.
  pi.device = () => {
    let t = 0;
    const d = new SceneSync(pi.api, { empty: EMPTY, now: () => (t += 5000) });
    d.look = () => d.see(old ? undefined : pi.status());
    d.save = () => d.write(() => d.push());
    d.show = (v) => d.write(() => d.setEnabled(v));
    return d;
  };
  return pi;
}

test("a Pi that answers late: nothing can be saved over its scene before it is here", async () => {
  const pi = makePi(scene("clock", "text"));
  const d = pi.device();
  pi.down = true;
  await assert.rejects(d.look());
  pi.down = false;
  assert.equal(d.state.loaded, false);
  assert.equal(d.edit(add("new")), false);
  await d.show(true); // no scene is sent
  assert.equal(ids(pi.scene), "clock,text");
  assert.equal(pi.enabled, true);

  assert.equal(await d.look(), "loaded");
  assert.equal(ids(d.state.scene), "clock,text");
  assert.equal(d.state.scene.enabled, true);
  assert.equal(d.state.canUndo, false);
});

test("switching on or off on one device keeps what another saved", async () => {
  const pi = makePi(scene("a"));
  const [desk, phone] = [pi.device(), pi.device()];
  await Promise.all([desk.look(), phone.look()]);
  phone.edit(add("clock"));
  await phone.save();
  await desk.show(true);
  await desk.write(() => desk.setMusicMode(true));
  assert.equal(ids(pi.scene), "a,clock");
  assert.deepEqual([pi.enabled, pi.music], [true, true]);

  // The desktop, without edits of its own, follows.
  assert.equal(await desk.look(), "updated");
  assert.equal(ids(desk.state.scene), "a,clock");
  assert.equal(await desk.look(), null);
  // And the phone sees the switches, without fetching anything.
  pi.sent.length = 0;
  await phone.look();
  assert.deepEqual([phone.state.scene.enabled, phone.state.scene.music.enabled, pi.sent.length], [true, true, 0]);
});

test("both edited: the later save asks, and each answer does what it says", async () => {
  const setup = async () => {
    const pi = makePi(scene("a"));
    const [desk, phone] = [pi.device(), pi.device()];
    await Promise.all([desk.look(), phone.look()]);
    desk.edit(add("desk"));
    phone.edit(add("phone"));
    await phone.save();
    await desk.look();
    assert.equal(ids(desk.state.scene), "a,desk"); // edits are never dropped
    assert.equal(desk.state.changed, true);
    await desk.show(true);
    assert.equal(ids(desk.state.conflict.scene), "a,phone");
    assert.deepEqual([ids(pi.scene), pi.enabled, desk.state.dirty], ["a,phone", false, true]);
    return { pi, desk, phone };
  };

  let { pi, desk, phone } = await setup();
  await desk.keepMine(); // and goes on with what was asked: show it
  assert.deepEqual([ids(pi.scene), pi.enabled, desk.state.dirty, desk.state.conflict], ["a,desk", true, false, null]);

  ({ pi, desk } = await setup());
  desk.takeTheirs();
  assert.deepEqual([ids(desk.state.scene), desk.state.dirty, desk.state.changed], ["a,phone", false, false]);
  desk.undo();
  assert.deepEqual([ids(desk.state.scene), desk.state.dirty], ["a,desk", true]);

  ({ pi, desk } = await setup());
  desk.decideLater();
  assert.deepEqual([ids(desk.state.scene), desk.state.dirty, ids(pi.scene)], ["a,desk", true, "a,phone"]);

  // Changed once more while the question was open: asks again.
  ({ pi, desk, phone } = await setup());
  phone.edit(add("more"));
  await phone.save();
  await desk.keepMine();
  assert.equal(ids(desk.state.conflict.scene), "a,phone,more");
  assert.equal(ids(pi.scene), "a,phone,more");
});

test("edits made while a save runs stay unsaved, and a failed save saves nothing", async () => {
  const pi = makePi(scene("a"));
  const d = pi.device();
  await d.look();
  d.edit(add("b"));
  let go;
  pi.hold = new Promise((r) => (go = r));
  const saving = d.save();
  d.edit(add("c"));
  assert.equal(await d.save(), false); // a second click meanwhile
  go();
  await saving;
  assert.deepEqual([ids(pi.scene), ids(d.state.scene), d.state.dirty], ["a,b", "a,b,c", true]);
  assert.equal(d.state.changed, false);

  pi.hold = null;
  pi.down = true;
  await assert.rejects(d.show(true));
  assert.deepEqual([d.state.dirty, d.state.scene.enabled, d.state.conflict], [true, false, null]);
  pi.down = false;
  await d.show(true);
  assert.deepEqual([ids(pi.scene), d.state.dirty, d.state.scene.enabled], ["a,b,c", false, true]);
});

test("turning off leaves unsaved edits alone", async () => {
  const pi = makePi(scene("a"));
  const d = pi.device();
  await d.look();
  d.edit(add("b"));
  await d.show(false);
  assert.deepEqual([ids(pi.scene), d.state.dirty], ["a", true]);
});

test("undo never touches the switches", async () => {
  const pi = makePi(scene("a"));
  const d = pi.device();
  await d.look();
  d.edit(add("b"));
  await d.show(true);
  await d.write(() => d.setMusicMode(true));
  d.undo();
  assert.deepEqual([ids(d.state.scene), d.state.scene.enabled, d.state.scene.music.enabled], ["a", true, true]);
  d.redo();
  assert.equal(d.state.dirty, false);
});

test("an answer that a save has overtaken is ignored", async () => {
  const pi = makePi(scene("a"));
  const d = pi.device();
  await d.look();
  d.edit(add("b"));
  await d.save();
  // A fetch that left before the next save and arrives after it.
  const late = structuredClone({ scene: scene("x"), status: { ...pi.status(), revision: "x" } });
  let arrive;
  const { getScene } = pi.api;
  pi.api.getScene = () => new Promise((r) => (arrive = () => r(late)));
  const look = d.see(late.status);
  d.edit(add("c"));
  await d.save();
  arrive();
  assert.equal(await look, null);
  assert.equal(ids(d.state.scene), "a,b,c");
  // A late status alone makes it look once more and change nothing.
  pi.api.getScene = getScene;
  assert.equal(await d.see(late.status), null);
  assert.deepEqual([ids(d.state.scene), d.state.canUndo], ["a,b,c", true]);
});

test("loading a saved scene replaces the draft and its history", async () => {
  const pi = makePi(scene("a"));
  pi.named.Night = scene("moon");
  const d = pi.device();
  await d.look();
  d.edit(add("b"));
  await d.write(() => d.loadNamed("Night"));
  assert.deepEqual([ids(d.state.scene), d.state.dirty, d.state.canUndo], ["moon", false, false]);
  assert.equal(await d.look(), null);
});

test("the scene object stays the same while nothing in it changes", async () => {
  const pi = makePi(scene("a"));
  const d = pi.device();
  await d.look();
  const { scene: before } = d.state;
  await d.look();
  assert.equal(d.state.scene, before);
});

test("a Pi with an older version still works", async () => {
  const pi = makePi(scene("a"), { old: true });
  const d = pi.device();
  assert.equal(await d.look(), "loaded");
  await d.show(true);
  d.edit(add("b"));
  await d.save();
  assert.deepEqual([ids(pi.scene), pi.enabled, d.state.dirty, d.state.changed], ["a,b", true, false, false]);
  assert.equal(await d.look(), null);
});
