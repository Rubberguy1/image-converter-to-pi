import React, { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import Icon from "../Icon.jsx";
import Resizer, { clamp } from "../Resizer.jsx";
import AnimationsPanel from "./AnimationsPanel.jsx";
import FrameStrip from "./FrameStrip.jsx";
import RegionPanel from "./RegionPanel.jsx";
import SheetCanvas from "./SheetCanvas.jsx";
import SheetsPanel from "./SheetsPanel.jsx";
import SliceDialog from "./SliceDialog.jsx";
import SpriteList from "./SpriteList.jsx";
import SpriteSettings from "./SpriteSettings.jsx";
import { makeActions } from "./actions.js";
import { drafts } from "./draftStore.js";
import { useSheets } from "./sheetCache.js";
import { FrameTable, draftFrom } from "./spriteGeom.js";

const NONE = [];

// The Sprite Studio: a separate section of the app for turning sprite sheets
// into a character. A sprite owns one or more sheets; each sheet is sliced
// into frames (Aseprite-style grid import, or hand-drawn regions); frames are
// numbered across all sheets so an animation can mix them. Saved sprites are
// placed in scenes from the scene editor's Sprites tab.
//
// Unsaved edits and their undo history live in draftStore, per sprite, so they
// survive switching sprites or leaving the studio.
function SpriteStudio({ sprites, onChanged, selId, onSelect, onToast, mobile = false }) {
  const sprite = sprites.find((s) => s.id === selId) || sprites[0] || null;
  const id = sprite?.id || null;
  const entry = useSyncExternalStore(drafts.subscribe, () => drafts.get(id));
  const dirtyKey = useSyncExternalStore(drafts.subscribe, () => drafts.dirtyIds().join());
  const dirtyIds = useMemo(() => (dirtyKey ? dirtyKey.split(",") : NONE), [dirtyKey]);
  useLayoutEffect(() => {
    if (sprite) drafts.load(sprite.id, sprite.version, () => draftFrom(sprite));
  }, [sprite]);
  const draft = entry?.draft || null;

  // Selection. Each falls back to something sensible when what it names is gone,
  // so undo, saves and switching sprites need no clean-up.
  const [sheetId, setSheet] = useState(null);
  const [regionId, setRegion] = useState(undefined); // undefined: the sheet's first; null: none
  const [clipUid, setClip] = useState(null);
  const [tool, setTool] = useState("regions");
  const [slice, setSlice] = useState(null); // null | { sheetId, region, idle }
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);

  const sheet = draft?.sheets.find((s) => s.id === sheetId) || draft?.sheets[0] || null;
  const regions = draft?.regions || NONE;
  const selRegionId = regionId === undefined ? regions.find((r) => r.sheet === sheet?.id)?.id ?? null : regionId;
  const clip = draft?.clips.find((c) => c.uid === clipUid) || draft?.clips[0] || null;
  const table = useMemo(() => new FrameTable(regions), [regions]);
  const box = useMemo(() => table.box(), [table]);
  const toolNow = clip ? tool : "regions";

  const live = useRef({});
  live.current = { id, sheet, clip, table, onToast, onChanged, onSelect };
  const [act] = useState(() =>
    makeActions(live, {
      setSprite: (next) => {
        if (next !== live.current.id) setRegion(undefined);
        live.current.onSelect(next);
      },
      setSheet, setRegion, setClip, setTool, setSlice, setSaving, setUploading,
    })
  );
  const srcs = useSheets(id, draft?.sheets, draft?.transparent, act.sheetError);

  // Undo, redo and save here act on the sprite. The listener runs before the
  // app's own (capture), which would otherwise undo an edit to the scene.
  useEffect(() => {
    const onKey = (e) => {
      const t = e.target;
      const typing = t.tagName === "TEXTAREA" || (t.tagName === "INPUT" && /^(text|number|time|search)$/.test(t.type));
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (mod && k === "s") {
        e.preventDefault();
        e.stopPropagation();
        if (slice) return;
        if (typing) {
          // A name is applied when its field is left.
          t.blur();
          t.focus();
        }
        act.save();
      } else if (mod && (k === "z" || k === "y") && !typing) {
        e.preventDefault();
        e.stopPropagation();
        if (slice) return;
        if (k === "y" || e.shiftKey) act.redo();
        else act.undo();
      } else if (!mod && !e.altKey && !slice && !typing && t.tagName !== "SELECT") {
        if (k === "r") setTool("regions");
        else if (k === "f") setTool("frames");
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [act, slice]);

  // Resizable side panels (desktop), remembered per browser.
  const bodyRef = useRef(null);
  const [leftW, setLeftW] = useState(() => Number(localStorage.getItem("pp.studio.left")) || 280);
  const [rightW, setRightW] = useState(() => Number(localStorage.getItem("pp.studio.right")) || 400);
  useEffect(() => {
    localStorage.setItem("pp.studio.left", leftW);
    localStorage.setItem("pp.studio.right", rightW);
  }, [leftW, rightW]);
  const dragLeft = (x) => {
    const rect = bodyRef.current?.getBoundingClientRect();
    if (rect) setLeftW(clamp(Math.round(x - rect.left), 220, Math.max(220, rect.width - rightW - 320)));
  };
  const dragRight = (x) => {
    const rect = bodyRef.current?.getBoundingClientRect();
    if (rect) setRightW(clamp(Math.round(rect.right - x), 300, Math.max(300, rect.width - leftW - 320)));
  };

  const list = <SpriteList sprites={sprites} selId={id} dirty={dirtyIds} uploading={uploading} act={act} />;
  if (!draft) {
    return (
      <div className={`studio ${mobile ? "mobile" : ""}`}>
        <div className="studio-head">
          <h2><Icon name="sprite" /> Sprite Studio</h2>
        </div>
        <div className="studio-empty">
          {list}
          <div className="studio-intro">
            <h3>Turn sprite sheets into a panel character</h3>
            <ol>
              <li><b>Import</b> a sheet (PNG with transparency is ideal). A sprite can hold several sheets — add more from its Sheets list.</li>
              <li><b>Slice</b> each sheet: origin, tile width/height, columns, rows, padding — like Aseprite's Import Sprite Sheet. Draw extra regions by hand for odd layouts, or import the JSON that Aseprite exports with a sheet.</li>
              <li>Build <b>animations</b> by clicking frames in play order; frames from every sheet share one numbering, so an animation can mix sheets.</li>
              <li>Save, then place it from the scene editor's <b>Sprites</b> tab — there you choose which animation plays for music, notifications, a new track, and so on.</li>
            </ol>
          </div>
        </div>
      </div>
    );
  }

  const dirty = entry.draft !== entry.saved;
  const sliceSheet = slice && draft.sheets.find((s) => s.id === slice.sheetId);
  return (
    <div className={`studio ${mobile ? "mobile" : ""}`}>
      <div className="studio-head">
        <h2><Icon name="sprite" /> Sprite Studio</h2>
        <span className={`studio-state ${dirty ? "dirty" : ""}`} role="status">{dirty ? "Unsaved changes" : "All changes saved"}</span>
        <span className="studio-actions">
          <button className="icon-btn" onClick={act.undo} disabled={!entry.past.length} title="Undo (Ctrl+Z)" aria-label="Undo"><Icon name="undo" /></button>
          <button className="icon-btn" onClick={act.redo} disabled={!entry.future.length} title="Redo (Ctrl+Shift+Z)" aria-label="Redo"><Icon name="redo" /></button>
          <button onClick={act.revert} disabled={!dirty} title="Back to the saved version (you can undo this)">Revert</button>
          <button className="primary" onClick={act.save} disabled={!dirty || saving} title="Save (Ctrl+S)">{saving ? "Saving…" : "Save sprite"}</button>
        </span>
      </div>

      <div className="studio-body" ref={bodyRef}>
        <aside className="studio-left" style={mobile ? undefined : { width: leftW }}>
          {list}
          <SheetsPanel sheets={draft.sheets} regions={regions} sheet={sheet} srcs={srcs} uploading={uploading} act={act} />
          <SpriteSettings name={draft.name} transparent={draft.transparent} anchor={draft.anchor} boxW={box.w} boxH={box.h} act={act} />
          <RegionPanel regions={regions} sheet={sheet} selRegionId={selRegionId} total={table.count} act={act} />
        </aside>
        {!mobile && <Resizer onDrag={dragLeft} />}

        <section className="studio-center">
          {sheet ? (
            <SheetCanvas
              src={srcs[sheet.id]}
              sheet={sheet}
              table={table}
              selRegionId={selRegionId}
              clipFrames={clip?.frames}
              tool={toolNow}
              onTool={setTool}
              hasClip={Boolean(clip)}
              act={act}
            />
          ) : (
            <div className="sheet-empty muted">This sprite has no sheets.</div>
          )}
          <FrameStrip
            table={table}
            srcs={srcs}
            sheets={draft.sheets}
            sheetId={sheet?.id}
            clipName={clip?.name}
            clipFrames={clip?.frames}
            onPick={act.pickFrame}
          />
        </section>

        {!mobile && <Resizer onDrag={dragRight} />}
        <aside className="studio-right" style={mobile ? undefined : { width: rightW }}>
          <AnimationsPanel clips={draft.clips} selUid={clip?.uid} table={table} srcs={srcs} anchor={draft.anchor} act={act} />
        </aside>
      </div>

      {sliceSheet && (
        <SliceDialog
          key={sliceSheet.id}
          src={srcs[sliceSheet.id]}
          sheet={sliceSheet}
          initial={slice.region || regions.find((r) => r.sheet === sliceSheet.id)}
          only={Boolean(slice.region)}
          hasFrames={regions.some((r) => r.sheet === sliceSheet.id)}
          idleByDefault={slice.idle}
          onImport={(region, scope, makeIdle) => act.applySlicer(sliceSheet.id, region, scope, makeIdle)}
          onClose={() => setSlice(null)}
        />
      )}
    </div>
  );
}
export default memo(SpriteStudio);
