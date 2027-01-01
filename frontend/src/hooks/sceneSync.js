// The scene being edited here, and the scene the Pi has. Other devices edit it
// too, so neither may replace the other unseen:
//   - a save names the version it started from (`revision`); the Pi refuses it
//     when its scene has changed since, and the person chooses (`conflict`);
//   - on/off and music mode are switches on the Pi, never part of an edit;
//   - the Pi's status (every few seconds) tells when to fetch its scene again.
// No React in here, see test/scene.test.js.
import { DraftStore } from "../components/studio/draftStore.js";

const ID = "scene";

export class SceneSync {
  // `empty`: shown until the Pi's scene is here. `prepare`: applied to every
  // scene that comes from the Pi.
  constructor(api, { empty, prepare = (s) => s, now } = {}) {
    Object.assign(this, { api, empty, prepare });
    this.drafts = new DraftStore(now);
    this.pi = {}; // what the Pi last said: { enabled, music_mode, revision }
    this.conflict = null; // { scene, pi, retry }
    this.writing = false;
    this.loading = false;
    this.writes = 0; // tells an answer that a write has overtaken
    this.listeners = new Set();
    this.subscribe = (fn) => {
      this.listeners.add(fn);
      return () => this.listeners.delete(fn);
    };
    this.get = () => this.state;
    this.drafts.subscribe(() => this.update());
    this.update();
  }

  get entry() {
    return this.drafts.get(ID);
  }

  // The scene as the editor shows it: the draft, with the Pi's switches.
  // (The same object as before when nothing in it changed.)
  view(draft) {
    const { enabled = false, music_mode: music = false } = this.pi;
    const v = this.last;
    if (v && v.draft === draft && v.enabled === enabled && v.music === music) return v.scene;
    const scene = { ...draft, enabled, music: { ...draft.music, enabled: music } };
    this.last = { draft, enabled, music, scene };
    return scene;
  }

  update() {
    const e = this.entry;
    const dirty = this.drafts.isDirty(ID);
    this.state = {
      scene: this.view(e ? e.draft : this.empty),
      loaded: Boolean(e),
      dirty,
      changed: dirty && this.pi.revision !== e.version, // on the Pi, meanwhile
      canUndo: Boolean(e?.past.length),
      canRedo: Boolean(e?.future.length),
      conflict: this.conflict,
    };
    this.listeners.forEach((fn) => fn());
  }

  heard({ enabled, music_mode, revision }) {
    this.pi = { enabled, music_mode, revision };
    this.update();
  }

  // --- from the Pi ---
  // Its status arrived. Fetches its scene if that isn't the one here, unless
  // there are edits to keep. Says what happened: "loaded", "updated" or null.
  // (`status` is undefined when the Pi runs an older version.)
  async see(status) {
    if (this.writing || this.loading) return null; // what they bring is newer
    if (status) this.heard(status);
    const same = (rev) => this.entry && (this.entry.version === rev || this.state.dirty);
    if (same(status ? status.revision : this.entry?.version)) return null;
    this.loading = true;
    const { writes } = this;
    try {
      const r = await this.api.getScene();
      if (writes !== this.writes) return null;
      this.heard(r.status);
      if (same(r.status.revision)) return null;
      const first = !this.entry;
      this.drafts.reset(ID, r.status.revision, this.prepare(r.scene));
      return first ? "loaded" : "updated";
    } finally {
      this.loading = false;
    }
  }

  // --- edits ---
  // Returns false while there is nothing to edit yet.
  edit(fn, tag = null) {
    this.drafts.edit(ID, fn, tag);
    return Boolean(this.entry);
  }
  undo() {
    this.drafts.undo(ID);
  }
  redo() {
    this.drafts.redo(ID);
  }

  // --- to the Pi ---
  // Runs `fn`, which writes to the Pi: one at a time, so this returns false while
  // another one is running. If the Pi refuses because its scene has changed, `conflict` is set
  // and keepMine() runs `fn` again.
  async write(fn) {
    if (this.writing) return false;
    this.writing = true;
    this.writes++;
    try {
      await fn();
    } catch (e) {
      if (e.status !== 409) throw e;
      const r = await this.api.getScene();
      this.conflict = { scene: this.prepare(r.scene), pi: r.status, retry: fn };
      this.heard(r.status);
    } finally {
      this.writing = false;
      this.writes++;
    }
    return true;
  }

  // The steps for `fn`:
  async push() {
    if (!this.entry) throw new Error("the scene hasn't loaded from the Pi yet");
    const { draft, version } = this.entry;
    const r = await this.api.saveScene({ ...this.view(draft), revision: version });
    this.pi = r.status;
    this.drafts.markSaved(ID, draft, r.status.revision); // edits made meanwhile stay unsaved
  }
  async setEnabled(on) {
    if (on && this.state.dirty) await this.push();
    this.heard(await this.api.enableScene(on));
  }
  async setMusicMode(on) {
    this.heard(await this.api.setMusicMode(on));
  }
  async loadNamed(name) {
    const r = await this.api.loadNamedScene(name);
    this.pi = r.status;
    this.drafts.reset(ID, r.status.revision, this.prepare(r.scene));
  }

  // --- the three answers to a conflict ---
  // Replaces exactly the version that was shown; if that changed too, asks again.
  keepMine() {
    const { pi, retry } = this.conflict;
    this.conflict = null;
    this.drafts.rebase(ID, pi.revision, (d) => d);
    return this.write(retry);
  }
  // Undo brings the edits back.
  takeTheirs() {
    const { scene, pi } = this.conflict;
    this.conflict = null;
    this.edit(() => scene);
    this.drafts.markSaved(ID, scene, pi.revision);
  }
  decideLater() {
    this.conflict = null;
    this.update();
  }
}
