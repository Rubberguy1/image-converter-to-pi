import { api } from "../../api.js";
import { applyAseprite, parseAseprite } from "./aseprite.js";
import { drafts } from "./draftStore.js";
import { dropSheets } from "./sheetCache.js";
import { applySlice, cleanClipName, countOf, draftFrom, newClip, normalizeDraft, patchFrom } from "./spriteGeom.js";

const isJson = (f) => /\.json$/i.test(f.name) || f.type === "application/json";
const stem = (f) => f.name.replace(/\.[^.]+$/, "").toLowerCase();
// `changes` applied to `obj`, or obj itself when they change nothing (an edit
// that returns the same draft is not an undo step).
const patched = (obj, changes) => (Object.keys(changes).every((k) => obj[k] === changes[k]) ? obj : { ...obj, ...changes });
const patchIn = (list, match, changes) => {
  const i = list.findIndex(match);
  const next = i < 0 ? null : patched(list[i], changes);
  return next && next !== list[i] ? list.map((x, k) => (k === i ? next : x)) : list;
};

// Everything the studio can do. Made once: each action reads what it needs from
// `live.current` (this render's sprite, sheet, clip, table, onToast, onChanged)
// when it runs, so the panels it is passed to don't re-render because of it.
// `ui` holds the selection setters: setSprite, setSheet, setRegion, setClip,
// setTool, setSlice, setSaving, setUploading.
export function makeActions(live, ui) {
  const toast = (msg, isError) => live.current.onToast(msg, isError);
  const edit = (fn, tag) => drafts.edit(live.current.id, fn, tag);
  const fail = (what) => (e) => toast(`${what}: ${e.message}`, true);
  const editRegions = (fn, tag) => edit((d) => patched(d, { regions: fn(d.regions) }), tag);
  const editClips = (fn, tag) => edit((d) => patched(d, { clips: fn(d.clips) }), tag);
  let busy = false; // one upload or save at a time

  async function asepriteInto(id, sheetId, file) {
    const parsed = parseAseprite(JSON.parse(await file.text()));
    const { draft } = drafts.get(id);
    const sh = draft.sheets.find((s) => s.id === sheetId);
    const { size } = parsed;
    if (size && (size.w !== sh.w || size.h !== sh.h)
      && !confirm(`"${file.name}" describes a ${size.w}×${size.h} sheet, but "${sh.name}" is ${sh.w}×${sh.h}. Use it anyway?`)) return;
    const next = applyAseprite(draft, sheetId, parsed);
    drafts.edit(id, () => next);
    ui.setSheet(sheetId);
    ui.setRegion(undefined);
    ui.setClip(next.clips.find((c) => c.name === parsed.clips[0]?.name)?.uid);
    const n = parsed.regions.reduce((a, r) => a + countOf(r), 0);
    toast(
      `Imported ${n} frames and ${parsed.clips.length} animation${parsed.clips.length === 1 ? "" : "s"} from ${file.name}`
      + (parsed.trimmed ? ". It was exported with Trim, so frames may jump about: export again without it" : ""),
      parsed.trimmed
    );
  }
  const asepriteFor = (images, jsons) => (img) =>
    jsons.find((j) => stem(j) === stem(img)) || (images.length === 1 && jsons.length === 1 ? jsons[0] : null);

  // Upload images one by one, then open the last: its Aseprite data if it came
  // with some, else the slicer. `up(file)` uploads one → { id, sheetId }.
  async function importFiles(files, up, { done, idle }) {
    const images = files.filter((f) => !isJson(f));
    const jsons = files.filter(isJson);
    if (!images.length || busy) return;
    const jsonOf = asepriteFor(images, jsons);
    busy = true;
    ui.setUploading(true);
    let last = null;
    try {
      for (const file of images) {
        last = { ...(await up(file)), json: jsonOf(file), file };
        if (last.json) await asepriteInto(last.id, last.sheetId, last.json).catch(fail(`Couldn't read ${last.json.name}`));
      }
      if (!last.json) toast(done(images.length));
    } catch (e) {
      fail("Import failed")(e);
    } finally {
      busy = false;
      ui.setUploading(false);
    }
    await live.current.onChanged();
    if (!last) return;
    ui.setSprite(last.id);
    ui.setSheet(last.sheetId);
    if (!last.json) ui.setSlice({ sheetId: last.sheetId, idle });
  }

  const act = {
    // --- selection ---
    selectSprite: (id) => ui.setSprite(id),
    selectSheet(id) {
      ui.setSheet(id);
      ui.setRegion(undefined);
    },
    selectRegion: (id) => ui.setRegion(id),
    editRegion(id) {
      ui.setRegion(id);
      ui.setTool("regions");
    },
    selectClip(uid) {
      ui.setClip(uid);
      ui.setTool("frames");
    },

    // --- draft edits ---
    set: (key, value) => edit((d) => patched(d, { [key]: value }), `set:${key}`),
    renameSheet: (id, name) => edit((d) => patched(d, { sheets: patchIn(d.sheets, (s) => s.id === id, { name: name.slice(0, 48) }) }), `sheet:${id}`),
    changeRegion: (id, changes, tag) => editRegions((rs) => patchIn(rs, (r) => r.id === id, changes), tag),
    addRegion(r) {
      editRegions((rs) => [...rs, r]);
      ui.setRegion(r.id);
    },
    deleteRegion(id) {
      editRegions((rs) => rs.filter((r) => r.id !== id));
      ui.setRegion(null);
    },
    pickFrame(n) {
      const { clip, table } = live.current;
      const f = table.at(n);
      if (!f) return;
      if (!clip) toast("Add an animation first (right side), then click frames", true);
      else editClips((cs) => patchIn(cs, (c) => c.uid === clip.uid, { frames: [...clip.frames, { k: f.key, ms: 0 }] }));
    },
    changeClip: (uid, changes, tag) => editClips((cs) => patchIn(cs, (c) => c.uid === uid, changes), tag),
    addClip(raw) {
      const name = cleanClipName(raw);
      const { draft } = drafts.get(live.current.id);
      const old = draft.clips.find((c) => c.name === name);
      const clip = old || newClip(name);
      if (!old) editClips((cs) => [...cs, clip]);
      act.selectClip(clip.uid);
    },
    removeClip(uid) {
      edit((d) => {
        const gone = d.clips.find((c) => c.uid === uid);
        const clips = d.clips.filter((c) => c !== gone);
        return {
          ...d, clips,
          triggers: d.triggers.filter((t) => t.clip !== gone.name),
          idle_clip: d.idle_clip === gone.name && clips.length ? clips[0].name : d.idle_clip,
        };
      });
    },
    renameClip(uid, raw) {
      const name = cleanClipName(raw);
      const { clips } = drafts.get(live.current.id).draft;
      if (!name) return;
      if (clips.some((c) => c.name === name && c.uid !== uid)) {
        toast(`There is already an animation called "${name}"`, true);
        return;
      }
      edit((d) => {
        const old = d.clips.find((c) => c.uid === uid);
        if (old.name === name) return d;
        return {
          ...d,
          clips: patchIn(d.clips, (c) => c === old, { name }),
          triggers: d.triggers.map((t) => (t.clip === old.name ? { ...t, clip: name } : t)),
          idle_clip: d.idle_clip === old.name ? name : d.idle_clip,
        };
      });
    },
    openSlicer(region) {
      const { draft } = drafts.get(live.current.id);
      ui.setSlice({ sheetId: live.current.sheet.id, region, idle: !region && !draft.clips.some((c) => c.frames.length) });
    },
    applySlicer(sheetId, region, scope, makeIdle) {
      const res = applySlice(drafts.get(live.current.id).draft, sheetId, region, scope, makeIdle);
      edit(() => res.draft);
      ui.setRegion(res.region.id);
      if (makeIdle) ui.setClip(res.draft.clips.find((c) => c.name === "idle").uid);
      ui.setSlice(null);
      const n = countOf(res.region);
      toast(`Sliced into ${n} frame${n === 1 ? "" : "s"}`);
    },
    undo: () => drafts.undo(live.current.id),
    redo: () => drafts.redo(live.current.id),
    revert() {
      const { saved } = drafts.get(live.current.id);
      edit(() => saved);
    },

    // --- the backend ---
    async save() {
      const { id } = live.current;
      if (busy || !drafts.isDirty(id)) return;
      busy = true;
      ui.setSaving(true);
      try {
        // Store what the backend will: regions fitted to the sheet, no dead frames.
        const sent = normalizeDraft(drafts.get(id).draft);
        drafts.edit(id, () => sent);
        const { version } = await api.updateSprite(id, patchFrom(sent));
        drafts.markSaved(id, sent, version);
        toast(`Saved "${sent.name}"`);
        live.current.onChanged();
      } catch (e) {
        fail("Save failed")(e);
      } finally {
        busy = false;
        ui.setSaving(false);
      }
    },
    importSprites: (files) =>
      importFiles(files, async (file) => {
        const sp = await api.uploadSprite(file);
        drafts.load(sp.id, sp.version, () => draftFrom(sp));
        return { id: sp.id, sheetId: sp.sheets[0].id };
      }, { done: (n) => `Imported ${n} sprite${n === 1 ? "" : "s"} — now slice the sheet into frames`, idle: true }),
    importSheets(files) {
      const { id, sheet } = live.current;
      if (files.length === 1 && isJson(files[0])) return act.importAseprite(files[0], sheet.id);
      return importFiles(files, async (file) => {
        const sp = await api.addSpriteSheet(id, file);
        const { name, w, h } = sp.sheets.find((s) => s.id === sp.added_sheet);
        drafts.rebase(id, sp.version, (d) => ({ ...d, sheets: [...d.sheets, { id: sp.added_sheet, name, w, h }] }));
        return { id, sheetId: sp.added_sheet };
      }, { done: (n) => `Added ${n} sheet${n === 1 ? "" : "s"} — slice it into frames`, idle: false });
    },
    importAseprite: (file, sheetId) => asepriteInto(live.current.id, sheetId, file).catch(fail(`Couldn't read ${file.name}`)),
    async removeSheet(sh) {
      const { id } = live.current;
      const n = drafts.get(id).draft.regions.filter((r) => r.sheet === sh.id).length;
      if (!confirm(`Remove sheet "${sh.name}"${n ? ` and its ${n} region${n === 1 ? "" : "s"}` : ""}? Animations lose the frames that are on it. This can't be undone.`)) return;
      try {
        const { version } = await api.deleteSpriteSheet(id, sh.id);
        drafts.rebase(id, version, (d) => {
          const gone = new Set(d.regions.filter((r) => r.sheet === sh.id).map((r) => r.id));
          return {
            ...d,
            sheets: d.sheets.filter((s) => s.id !== sh.id),
            regions: d.regions.filter((r) => !gone.has(r.id)),
            clips: d.clips.map((c) => ({ ...c, frames: c.frames.filter((f) => !gone.has(f.k.replace(/:\d+:\d+$/, ""))) })),
          };
        });
        toast("Sheet removed");
        live.current.onChanged();
      } catch (e) {
        fail("Couldn't remove the sheet")(e);
      }
    },
    async deleteSprite(sp) {
      if (!confirm(`Delete sprite "${sp.name}"? Scenes using it will show a placeholder.`)) return;
      try {
        await api.deleteSprite(sp.id);
        toast("Deleted");
        await live.current.onChanged();
        drafts.drop(sp.id);
        dropSheets(sp.id);
      } catch (e) {
        fail("Couldn't delete the sprite")(e);
      }
    },
    sheetError: fail("Sheet"),
  };
  return act;
}
