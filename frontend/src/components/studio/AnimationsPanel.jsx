import React, { memo, useMemo, useState } from "react";
import Icon from "../Icon.jsx";
import ClipPlayer from "./ClipPlayer.jsx";
import NameInput from "./NameInput.jsx";
import NumInput from "./NumInput.jsx";
import Timeline from "./Timeline.jsx";
import { PRESET_CLIPS, allFrames, cleanClipName } from "./spriteGeom.js";

// Animations: one card per clip with its own live preview, timing and frame
// timeline. Which animation plays for which event is chosen per placed sprite
// in the scene editor, not here.
function AnimationsPanel({ clips, selUid, table, srcs, anchor, act }) {
  const [newName, setNewName] = useState("");
  const box = useMemo(() => table.box(), [table]);
  const add = (raw) => {
    if (!cleanClipName(raw)) return;
    act.addClip(raw);
    setNewName("");
  };
  const unused = PRESET_CLIPS.filter((p) => !clips.some((c) => c.name === p));

  return (
    <div className="settings-section studio-anims">
      <h4>Animations</h4>
      <p className="field-hint">
        Select a card, then click frames on the sheet (Frames tool) or the strip below it to add them in play order.
        Which animation plays for which event (idle, music, notifications…) is set on the sprite in the scene editor.
      </p>

      <div className="anim-cards">
        {clips.length === 0 && <p className="field-hint">No animations yet — add one below.</p>}
        {clips.map((c) => (
          <AnimCard key={c.uid} c={c} isSel={c.uid === selUid} table={table} srcs={srcs} box={box} anchor={anchor} act={act} />
        ))}
      </div>

      <div className="control">
        <div className="row2">
          <input
            type="text"
            list="clip-presets"
            placeholder="new animation (idle, talk, dance…)"
            aria-label="New animation name"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && add(newName)}
          />
          <button onClick={() => add(newName)} disabled={!cleanClipName(newName)}><Icon name="plus" size={14} /> Add</button>
        </div>
        <datalist id="clip-presets">
          {unused.map((p) => <option key={p} value={p} />)}
        </datalist>
        {unused.length > 0 && (
          <p className="field-hint">
            Quick add:{" "}
            {unused.map((p) => (
              <button key={p} className="linklike" onClick={() => add(p)}>{p}</button>
            ))}
          </p>
        )}
      </div>
    </div>
  );
}
export default memo(AnimationsPanel);

const AnimCard = memo(function AnimCard({ c, isSel, table, srcs, box, anchor, act }) {
  const frames = (f, tag) => act.changeClip(c.uid, { frames: f }, tag && `${tag}:${c.uid}`);
  const n = c.frames.length;
  return (
    <div
      className={`anim-card ${isSel ? "sel" : ""}`}
      onClick={() => act.selectClip(c.uid)}
      role="button"
      tabIndex={0}
      aria-current={isSel ? "true" : undefined}
      aria-label={`Animation ${c.name}`}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && e.target === e.currentTarget && act.selectClip(c.uid)}
    >
      <div className="anim-card-head">
        <NameInput className="clip-name-input" value={c.name} aria-label="Animation name" onCommit={(v) => act.renameClip(c.uid, v)} />
        <span className="muted small nowrap">{n}f · {Math.round(c.fps * 10) / 10} fps</span>
        <button
          className="tiny-x"
          aria-label={`Delete animation ${c.name}`}
          title="Delete animation"
          onClick={(e) => {
            e.stopPropagation();
            act.removeClip(c.uid);
          }}
        >
          ×
        </button>
      </div>
      <ClipPlayer srcs={srcs} table={table} clip={c} box={box} anchor={anchor} size={isSel ? 96 : 48} controls={isSel}>
        <div className="anim-card-meta">
          <label className="inline-field nowrap">
            fps <NumInput min={0.5} max={60} step="0.5" value={Math.round(c.fps * 100) / 100} onChange={(fps) => act.changeClip(c.uid, { fps }, `fps:${c.uid}`)} />
          </label>
          <label className="checkbox inline nowrap">
            <input type="checkbox" checked={c.loop !== false} onChange={(e) => act.changeClip(c.uid, { loop: e.target.checked })} /> loop
          </label>
          <label className="checkbox inline nowrap" title="Mirror this animation left ↔ right">
            <input type="checkbox" checked={Boolean(c.flip)} onChange={(e) => act.changeClip(c.uid, { flip: e.target.checked })} /> flip
          </label>
        </div>
      </ClipPlayer>

      {isSel && (
        <div className="anim-card-body">
          <h5>Frames</h5>
          <Timeline clip={c} table={table} srcs={srcs} onFrames={frames} />
          <div className="row-wrap">
            <button className="linklike" onClick={() => frames(allFrames(table))}>All frames</button>
            <button className="linklike" onClick={() => frames([...c.frames].reverse())} disabled={n < 2}>Reverse</button>
            <button className="linklike" onClick={() => frames([...c.frames, ...c.frames.slice(1, -1).reverse()])} disabled={n < 3} title="Play forward then back">Ping-pong</button>
            <button className="linklike" onClick={() => frames(c.frames.slice(0, -1))} disabled={!n}>Remove last</button>
            <button className="linklike" onClick={() => frames([])} disabled={!n}>Clear</button>
          </div>
        </div>
      )}
    </div>
  );
});
