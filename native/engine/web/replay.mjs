#!/usr/bin/env node
// Does what draw/examples/replay.rs does, with the web app's copy of the drawing code. So
// backend/tests/test_engine_scenes.py can hold the browser's pictures against the app's:
//
//   PIXEL_REPLAY=$PWD/native/engine/web/replay.mjs python -m pytest tests/test_engine_scenes.py
import { readFileSync, readSync, writeSync } from "node:fs";
import { ScenePlayer } from "../../../frontend/src/engine/scenePlayer.js";

const wasm = new URL("../../../frontend/src/engine/draw.wasm", import.meta.url);
const player = new ScenePlayer(new WebAssembly.Module(readFileSync(wasm)));
let size;
let unread = Buffer.alloc(0);

function more() {
  const chunk = Buffer.alloc(1 << 16);
  const n = readSync(0, chunk);
  unread = Buffer.concat([unread, chunk.subarray(0, n)]);
  return n > 0;
}

function take(n) {
  while (unread.length < n && more());
  const taken = unread.subarray(0, n);
  unread = unread.subarray(n);
  return taken;
}

function write(bytes) {
  for (let at = 0; at < bytes.length; ) at += writeSync(1, bytes, at);
}

for (;;) {
  let end;
  while ((end = unread.indexOf(10)) < 0) if (!more()) process.exit(0);
  const line = JSON.parse(take(end + 1).toString());
  if (line.size) {
    size = line.size;
  } else if (line.update) {
    const header = Buffer.from(JSON.stringify({ ...line.update, size, has: [] }) + "\n");
    player.update(Buffer.concat([header, take(line.bytes)]));
  } else {
    const { hour, minute, second, day_of_year: day, utc_offset: offset } = line.local;
    const time = new Date(Date.UTC(2024, 0, day, hour, minute, second));
    const next = player.draw(line.now, time, offset);
    const rgb = Buffer.from(player.pixels.filter((_, i) => i % 4 < 3));
    write(rgb);
    write(Buffer.from(JSON.stringify({ next: next < 0 ? null : next }) + "\n"));
  }
}
