// Unsaved edits, with undo: of sprites (`drafts`) and of the scene
// (hooks/sceneSync.js). Lives outside React so a draft survives leaving the
// studio, switching sprites, and saves that are still in flight.
const LIMIT = 200;       // undo steps kept per sprite
const COALESCE_MS = 700; // edits with the same tag this close together are one step

export class DraftStore {
  constructor(now = () => Date.now()) {
    this.now = now;
    this.entries = new Map(); // id → { draft, saved, past, future, version, tag, at }
    this.listeners = new Set();
    this.subscribe = (fn) => {
      this.listeners.add(fn);
      return () => this.listeners.delete(fn);
    };
  }

  get(id) {
    return this.entries.get(id) || null;
  }
  isDirty(id) {
    const e = this.entries.get(id);
    return Boolean(e && e.draft !== e.saved);
  }
  dirtyIds() {
    return [...this.entries.keys()].filter((id) => this.isDirty(id));
  }
  put(id, entry) {
    if (entry) this.entries.set(id, entry);
    else this.entries.delete(id);
    this.listeners.forEach((fn) => fn());
  }

  // The server's copy arrived. Ignored when we already have that version, or
  // when there are local edits to keep.
  load(id, version, makeDraft) {
    const e = this.get(id);
    if (e && (e.version >= version || e.draft !== e.saved)) return;
    this.reset(id, version, makeDraft());
  }
  // Start over from the server's copy, whatever was here.
  reset(id, version, draft) {
    this.put(id, { draft, saved: draft, past: [], future: [], version, tag: null, at: 0 });
  }

  // Apply fn to the draft as one undo step. Returning the same object is a no-op.
  edit(id, fn, tag = null) {
    const e = this.get(id);
    if (!e) return;
    const draft = fn(e.draft);
    if (!draft || draft === e.draft) return;
    const t = this.now();
    const merge = tag && tag === e.tag && t - e.at < COALESCE_MS && e.past.length && e.draft !== e.saved;
    const past = merge ? e.past : [...e.past, e.draft].slice(-LIMIT);
    this.put(id, { ...e, draft, past, future: [], tag, at: t });
  }

  undo(id) {
    const e = this.get(id);
    if (!e || !e.past.length) return;
    this.put(id, { ...e, draft: e.past[e.past.length - 1], past: e.past.slice(0, -1), future: [e.draft, ...e.future], tag: null });
  }
  redo(id) {
    const e = this.get(id);
    if (!e || !e.future.length) return;
    this.put(id, { ...e, draft: e.future[0], past: [...e.past, e.draft], future: e.future.slice(1), tag: null });
  }

  // `draft` is what was sent; edits made since then stay unsaved.
  markSaved(id, draft, version) {
    const e = this.get(id);
    if (e) this.put(id, { ...e, saved: draft, version, tag: null });
  }

  // A change made on the server right away (a sheet added or removed): applied
  // to every state in the history so none of them contradicts it.
  rebase(id, version, fn) {
    const e = this.get(id);
    if (!e) return;
    const done = new Map(); // keeps "draft is the saved one" true
    const f = (d) => done.get(d) || (done.set(d, fn(d)), done.get(d));
    this.put(id, { ...e, version, draft: f(e.draft), saved: f(e.saved), past: e.past.map(f), future: e.future.map(f), tag: null });
  }

  drop(id) {
    if (this.entries.has(id)) this.put(id, null);
  }
}

export const drafts = new DraftStore();

if (typeof window !== "undefined") {
  window.addEventListener("beforeunload", (e) => {
    if (drafts.dirtyIds().length) e.preventDefault();
  });
}
