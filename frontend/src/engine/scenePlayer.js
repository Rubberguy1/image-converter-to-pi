// Plays a scene in the browser, with the engine's own drawing code (draw.wasm, made from
// native/engine/web). So a preview looks and moves like the panel, and the Pi only has to
// describe the scene, which it does in backend/app/scene/plan.py.

const LINE_END = 10;
// A screen's pictures don't come exactly on time. Better a little early than one late.
const EARLY = 0.004;
const fromText = new TextEncoder();
const toText = new TextDecoder();

export class ScenePlayer {
  #engine;
  #plan = null;
  #moved = ""; // what's been moved since the plan, as JSON
  #watchers = new Set();
  #ahead = 0; // how far the Pi's clock on the wall is ahead of our UTC, in ms

  width = 0;
  height = 0;
  /** The parts (pictures, characters, maps, fonts) that don't have to be sent again. */
  has = [];
  /** Counts the pictures drawn. */
  drawn = 0;
  /** When the picture changes, on the clock that draw() is given. */
  due = 0;

  constructor(module) {
    this.#engine = new WebAssembly.Instance(module).exports;
  }

  /** Calls `watcher` when the picture changes before it's `due`. Returns how to stop that. */
  watch(watcher) {
    this.#watchers.add(watcher);
    return () => this.#watchers.delete(watcher);
  }

  /** Changes the scene. Whoever is still in it carries on where they were.
   *  `message`: a line of JSON, then the pixels of the parts in it. */
  update(message) {
    const bytes = new Uint8Array(message);
    const end = bytes.indexOf(LINE_END);
    const plan = JSON.parse(toText.decode(bytes.subarray(0, end)));
    const [width, height] = plan.size;
    if (width !== this.width || height !== this.height) {
      this.#engine.start(width, height);
      [this.width, this.height] = [width, height];
    }
    this.#send(bytes.subarray(0, end), bytes.subarray(end + 1));
    this.#plan = plan;
    this.#moved = "";
    this.has = plan.has;
    if (plan.clock) this.#ahead = (plan.clock[0] + plan.clock[1]) * 1000 - Date.now();
    return plan;
  }

  /** Puts everything where it is in `scene`, until the next update. Exact for pictures,
   *  characters and worlds; a text that hangs over the edge is only whole after that. */
  move(scene) {
    if (!this.#plan?.at) return;
    const now = new Map(scene.widgets.map((w) => [w.id, w]));
    let moved = false;
    const layers = this.#plan.layers.map((layer, i) => {
      const was = this.#plan.at[i];
      const is = was && now.get(was.id);
      const dx = is ? is.x - was.x : 0;
      const dy = is ? is.y - was.y : 0;
      if (!Number.isInteger(dx) || !Number.isInteger(dy) || !(dx || dy)) return layer;
      moved = true;
      return { ...layer, x: layer.x + dx, y: layer.y + dy };
    });
    const text = moved ? JSON.stringify({ layers }) : "";
    if (text === this.#moved) return;
    this.#moved = text;
    this.#send(fromText.encode(text || JSON.stringify({ layers: this.#plan.layers })), new Uint8Array());
  }

  /** Draws the moment `now` if the picture has changed by then. Returns whether it did. */
  play(now) {
    if (now < this.due - EARLY) return false;
    this.draw(now, new Date(Date.now() + this.#ahead), this.#plan?.clock?.[1]);
    return true;
  }

  /** Draws the moment `now` (seconds, on a clock that only goes forward), when it's `time`
   *  on the wall: a Date whose UTC fields say what a clock next to the panel says. */
  draw(now, time, utcOffset = 0) {
    const newYear = Date.UTC(time.getUTCFullYear(), 0);
    const next = this.#engine.draw(
      now,
      time.getUTCHours(),
      time.getUTCMinutes(),
      time.getUTCSeconds(),
      Math.floor((time - newYear) / 86_400_000) + 1,
      utcOffset
    );
    this.drawn++;
    this.due = next < 0 ? Infinity : now + next;
    return next;
  }

  /** The last picture, for `new ImageData(pixels, width, height)`. Gone after the next call. */
  get pixels() {
    const size = this.width * this.height * 4;
    return new Uint8ClampedArray(this.#engine.memory.buffer, this.#engine.pixels(), size);
  }

  #send(header, parts) {
    const to = this.#engine.input(header.length + parts.length);
    const memory = new Uint8Array(this.#engine.memory.buffer); // after input(): it may have grown
    memory.set(header, to);
    memory.set(parts, to + header.length);
    const length = this.#engine.update(header.length);
    if (length) {
      const problem = new Uint8Array(this.#engine.memory.buffer, this.#engine.answer(), length);
      throw new Error(toText.decode(problem));
    }
    this.due = 0;
    this.#watchers.forEach((watcher) => watcher());
  }
}
