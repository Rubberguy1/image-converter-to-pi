// The picture of a scene for the editor. The browser plays it (scenePlayer.js). Where that
// doesn't work, it's drawn by the Pi as before: the music view, an older Pi, a browser
// without WebAssembly.
import { ScenePlayer } from "./scenePlayer.js";

const SETTLE = 150; // ms without an edit before the Pi is asked
const SETTLE_DRAWN = 250; // ...to draw it, which is a lot more work
const POLL = 1; // seconds between pictures from the Pi, when they show something live
const RETRY = 5; // ...and until the next try when the Pi doesn't answer

const newId = () => Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2);

export class Preview {
  #api;
  #load; // () => Promise of the compiled draw.wasm, or null if this browser can't
  #hidden;
  #listeners = new Set();
  #state = { player: null, url: null };
  #wanted = null;
  #player = null;
  #canPlay = true;
  #viewer = newId(); // so that the Pi knows which editor is asking
  #seen = "";
  #again = 0; // what the Pi said last about when to ask again
  #timer = null;
  #busy = false;

  constructor(api, load, hidden = () => document.hidden) {
    [this.#api, this.#load, this.#hidden] = [api, load, hidden];
  }

  get = () => this.#state;

  /** Works for as long as somebody is subscribed. */
  subscribe = (listener) => {
    this.#listeners.add(listener);
    if (this.#listeners.size === 1) this.#after(0);
    return () => {
      this.#listeners.delete(listener);
      if (!this.#listeners.size) clearTimeout(this.#timer);
    };
  };

  /** `selected`: the character that's being edited, if it lives in a world. `music`: show
   *  the music view. `live`: what the Pi draws has to be asked for again and again. */
  show(scene, { selected = null, music = false, live = false } = {}) {
    const first = !this.#wanted;
    this.#wanted = { scene, selected, music, live };
    if (this.#state.player && this.#player) this.#attempt(() => this.#player.move(scene));
    this.#after(first ? 0 : this.#canPlay && !music ? SETTLE : SETTLE_DRAWN);
  }

  /** The player has crashed. */
  broke(error) {
    console.error("preview: the engine failed, so the Pi draws it", error);
    this.#canPlay = false;
    this.#player = null;
    this.#after(0);
  }

  #attempt(work) {
    try {
      return work();
    } catch (error) {
      this.broke(error);
      return undefined;
    }
  }

  #after(ms) {
    clearTimeout(this.#timer);
    if (this.#listeners.size && this.#wanted) this.#timer = setTimeout(() => this.#run(), ms);
  }

  async #run() {
    if (this.#busy) return; // comes back here when it's done
    this.#busy = true;
    const wanted = this.#wanted;
    let again;
    try {
      again = (await this.#play(wanted)) ?? (await this.#drawn(wanted));
    } catch {
      again = RETRY;
    }
    this.#busy = false;
    if (wanted !== this.#wanted) this.#after(0);
    else if (again) this.#wait(again * 1000);
  }

  #wait(ms) {
    clearTimeout(this.#timer);
    if (!this.#listeners.size) return;
    // While nobody's looking, the Pi isn't bothered.
    this.#timer = setTimeout(() => (this.#hidden() ? this.#wait(ms) : this.#run()), ms);
  }

  /** Returns in how many seconds to ask again (0: never), or null if it can't be played. */
  async #play({ scene, selected, music }) {
    if (music || !this.#canPlay) return null;
    const module = await this.#load();
    if (!module) {
      this.#canPlay = false;
      return null;
    }
    const player = (this.#player ??= new ScenePlayer(module));
    let message;
    try {
      message = await this.#api.scenePlan({
        scene,
        selected,
        viewer: this.#viewer,
        has: player.has,
        size: player.width ? [player.width, player.height] : null,
        seen: this.#seen,
      });
    } catch (error) {
      if (error.status === 404 || error.status === 405) this.#canPlay = false; // an older Pi
      if (error.status) return null;
      throw error;
    }
    if (message) {
      const plan = this.#attempt(() => player.update(message));
      if (!plan) return null;
      this.#seen = plan.seen;
      this.#again = plan.again ?? 0;
    }
    if (this.#wanted.scene !== scene) this.#attempt(() => player.move(this.#wanted.scene));
    if (this.#player) this.#set({ player, url: null });
    return this.#again;
  }

  async #drawn({ scene, music, live }) {
    this.#set({ player: null, url: await this.#api.scenePreviewUrl(scene, music) });
    return live ? POLL : 0;
  }

  #set(state) {
    const old = this.#state;
    if (state.player === old.player && state.url === old.url) return;
    this.#state = state;
    this.#listeners.forEach((listener) => listener());
    if (old.url) URL.revokeObjectURL(old.url);
  }
}
