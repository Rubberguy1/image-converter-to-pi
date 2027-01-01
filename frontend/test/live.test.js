// The live view: putting the pictures together, asking for them at the right moment, and
// what happens when the Pi goes away. What the Pi sends is checked by
// backend/tests/test_live_view.py.
import test from "node:test";
import assert from "node:assert/strict";
import { nextPicture, watchPanel } from "../src/live.js";

const message = (width, height, ...changes) => new Uint8Array([width, 0, height, 0, ...changes]).buffer;

test("adds what changed to the picture before", () => {
  const first = nextPicture(null, message(2, 1, 10, 20, 30, 250, 0, 255));
  assert.deepEqual([first.width, first.height], [2, 1]);
  assert.deepEqual([...first.pixels], [10, 20, 30, 255, 250, 0, 255, 255]);
  const second = nextPicture(first, message(2, 1, 0, 0, 1, 10, 255, 1)); // around the corner both ways
  assert.deepEqual([...second.pixels], [10, 20, 31, 255, 4, 255, 0, 255]);
  const other = nextPicture(second, message(1, 2, 1, 2, 3, 4, 5, 6)); // the panel has another shape now
  assert.deepEqual([...other.pixels], [1, 2, 3, 255, 4, 5, 6, 255]);
});

test("knows walls wider than 255", () => {
  const bytes = new Uint8Array(4 + 256 * 3).fill(7);
  bytes.set([0, 1, 1, 0]);
  assert.equal(nextPicture(null, bytes.buffer).width, 256);
});

// A browser whose sockets, frames and timers only move when told to.
function browser() {
  const it = { sockets: [], frames: [], timers: [], painted: [], losses: 0 };
  const connect = () => {
    const socket = { asked: 0, closed: false, send: () => socket.asked++, close: () => (socket.closed = true) };
    it.sockets.push(socket);
    return socket;
  };
  it.stop = watchPanel(connect, {
    paint: (picture) => it.painted.push(picture.pixels[0]),
    lost: () => it.losses++,
    nextFrame: (job) => it.frames.push(job),
    later: (job) => it.timers.push(job),
  });
  it.frame = () => it.frames.splice(0).forEach((job) => job());
  it.wait = () => it.timers.splice(0).forEach((job) => job());
  return it;
}

test("asks for the next picture only once one is shown", () => {
  const it = browser();
  const [socket] = it.sockets;
  assert.equal(socket.asked, 0);
  socket.onopen();
  assert.equal(socket.asked, 2);
  socket.onmessage({ data: message(1, 1, 5, 0, 0) });
  assert.deepEqual([socket.asked, it.painted], [2, []]); // a page in the background gets no frames, so it stays at this
  it.frame();
  assert.deepEqual([socket.asked, it.painted], [3, [5]]);
  socket.onmessage({ data: message(1, 1, 1, 0, 0) });
  socket.onmessage({ data: message(1, 1, 1, 0, 0) });
  it.frame();
  assert.deepEqual([socket.asked, it.painted], [5, [5, 7]]); // both are in it
});

test("starts over when the Pi was away", () => {
  const it = browser();
  const [first] = it.sockets;
  first.onopen();
  first.onmessage({ data: message(1, 1, 5, 0, 0) });
  first.onclose();
  it.frame(); // too late for that picture
  assert.deepEqual([it.losses, it.painted, it.sockets.length], [1, [], 1]);
  it.wait();
  const second = it.sockets[1];
  second.onclose(); // not back yet
  it.wait();
  assert.equal(it.losses, 2);
  const third = it.sockets[2];
  third.onopen();
  third.onmessage({ data: message(1, 1, 9, 0, 0) });
  it.frame();
  assert.deepEqual(it.painted, [9]); // on black, as the Pi starts over too
});

test("stops when nobody looks any more", () => {
  const it = browser();
  const [socket] = it.sockets;
  socket.onopen();
  socket.onmessage({ data: message(1, 1, 5, 0, 0) });
  it.stop();
  assert.ok(socket.closed);
  it.frame();
  socket.onclose();
  it.wait();
  assert.deepEqual([it.painted, it.losses, it.sockets.length, socket.asked], [[], 0, 1, 2]);

  const other = browser(); // ...and while it waits for the next try
  other.sockets[0].onclose();
  other.stop();
  other.wait();
  assert.equal(other.sockets.length, 1);
});
