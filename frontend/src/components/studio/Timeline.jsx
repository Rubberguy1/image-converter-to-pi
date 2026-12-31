import React, { useEffect, useRef, useState } from "react";
import Icon from "../Icon.jsx";
import FrameThumb from "./FrameThumb.jsx";
import NumInput from "./NumInput.jsx";
import VirtualTiles from "./VirtualTiles.jsx";
import { MAX_FRAME_MS } from "./spriteGeom.js";

// An animation's frames in play order. Select one to move, copy, time or remove
// it: buttons below for touch, drag and keys (←→ select, Alt+←→ move, Delete)
// for speed.
export default function Timeline({ clip, table, srcs, onFrames }) {
  const { frames } = clip;
  const [sel, setSel] = useState(-1);
  const tiles = useRef(null);
  const from = useRef(-1); // tile being dragged
  const i = Math.min(sel, frames.length - 1);
  const cur = frames[i];
  // New frames are appended: keep the end in view while building.
  const len = useRef(frames.length);
  useEffect(() => {
    if (frames.length > len.current) tiles.current?.scrollTo(frames.length - 1);
    len.current = frames.length;
  }, [frames.length]);

  const select = (n) => {
    const k = Math.max(0, Math.min(frames.length - 1, n));
    setSel(k);
    tiles.current?.scrollTo(k);
  };
  const move = (a, b) => {
    if (a === b || a < 0 || b < 0 || b >= frames.length) return;
    const arr = [...frames];
    arr.splice(b, 0, ...arr.splice(a, 1));
    onFrames(arr);
    select(b);
  };
  const remove = () => cur && onFrames(frames.filter((_, k) => k !== i));
  const onKeyDown = (e) => {
    if (e.target !== e.currentTarget && !e.target.dataset?.tile) return;
    const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (d) (e.altKey ? move(i, i + d) : select(i + d));
    else if ((e.key === "Delete" || e.key === "Backspace") && cur) remove();
    else return;
    e.preventDefault();
  };

  if (!frames.length) {
    return (
      <div className="timeline empty">
        <p className="field-hint">Empty — use the <b>Frames</b> tool and click frames on the sheet, or the strip below the sheet.</p>
      </div>
    );
  }
  return (
    <>
      <VirtualTiles
        ref={tiles}
        className="timeline"
        role="listbox"
        tabIndex={0}
        aria-label={`Frames of ${clip.name}, in play order`}
        aria-activedescendant={cur ? `tl-${clip.uid}-${i}` : undefined}
        onKeyDown={onKeyDown}
        wrap
        count={frames.length}
        tileW={44}
        tileH={56}
        render={(n, style) => {
          const f = table.get(frames[n].k);
          return (
            <div
              key={n}
              id={`tl-${clip.uid}-${n}`}
              data-tile={n}
              role="option"
              aria-selected={n === i}
              aria-label={f ? `${n + 1}: frame ${f.index}` : `${n + 1}: missing frame`}
              className={`tl-frame ${n === i ? "sel" : ""}`}
              style={style}
              title={f ? `frame ${f.index}${frames[n].ms ? `, ${frames[n].ms} ms` : ""}` : "This tile no longer exists; it's left out when you save"}
              onClick={() => setSel(n)}
              draggable
              onDragStart={(e) => {
                from.current = n;
                e.dataTransfer.effectAllowed = "move";
                e.dataTransfer.setData("text/plain", String(n)); // Firefox needs data to start a drag
              }}
              onDragOver={(e) => from.current >= 0 && e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                move(from.current, n);
                from.current = -1;
              }}
              onDragEnd={() => { from.current = -1; }}
            >
              {f ? <FrameThumb src={srcs[f.sheet]} frame={f} size={34} flip={clip.flip} /> : <span className="tl-missing">?</span>}
              <span className="tl-idx mono">{f ? f.index : "–"}{frames[n].ms ? "*" : ""}</span>
            </div>
          );
        }}
      />
      <div className="tl-tools" role="toolbar" aria-label="Selected frame">
        <button className="icon-btn" disabled={!cur || i === 0} onClick={() => move(i, i - 1)} title="Move earlier (Alt+←)" aria-label="Move earlier"><Icon name="chevronLeft" size={14} /></button>
        <button className="icon-btn" disabled={!cur || i === frames.length - 1} onClick={() => move(i, i + 1)} title="Move later (Alt+→)" aria-label="Move later"><Icon name="chevronRight" size={14} /></button>
        <button
          className="icon-btn"
          disabled={!cur}
          onClick={() => onFrames([...frames.slice(0, i + 1), { ...cur }, ...frames.slice(i + 1)])}
          title="Duplicate"
          aria-label="Duplicate frame"
        >
          <Icon name="copy" size={14} />
        </button>
        <button className="icon-btn danger" disabled={!cur} onClick={remove} title="Remove (Delete)" aria-label="Remove frame"><Icon name="close" size={14} /></button>
        <label className="inline-field nowrap" title="How long this frame stays up. 0 = the animation's fps.">
          hold{" "}
          <NumInput
            key={i}
            min={0}
            max={MAX_FRAME_MS}
            step="10"
            disabled={!cur}
            value={cur ? cur.ms : 0}
            onChange={(ms) => cur && ms !== cur.ms && onFrames(frames.map((f, k) => (k === i ? { ...f, ms: Math.round(ms) } : f)), `hold:${i}`)}
            aria-label="Frame duration in milliseconds"
          />{" "}
          ms
        </label>
        <span className="muted small nowrap">{cur ? `${i + 1} of ${frames.length}` : "select a frame"}</span>
      </div>
    </>
  );
}
