import React, { useEffect, useMemo, useRef, useState } from "react";
import Icon from "../Icon.jsx";
import { anchorOffset, frameStart, playAt } from "./spriteGeom.js";
import { play } from "./ticker.js";

// A live player for one animation, drawn into the sprite's widget box. Playing
// paints the canvas (and moves the scrubber) directly: no React work per frame.
// Children render beside the preview; the transport sits below, full width.
export default function ClipPlayer({ srcs, table, clip, box, anchor, size = 96, controls = false, children }) {
  const cvRef = useRef(null);
  const scrubRef = useRef(null);
  const countRef = useRef(null);
  const pos = useRef({ t0: performance.now(), index: 0 });
  const [playing, setPlaying] = useState(true);

  // What to play, resolved once per edit.
  const list = useMemo(() => clip.frames.map((f) => ({ f: table.get(f.k), ms: f.ms })).filter((x) => x.f), [clip.frames, table]);
  const ms = useMemo(() => list.map((x) => x.ms), [list]);
  const k = Math.min(size / box.w, size / box.h);
  const pz = k >= 1 ? Math.floor(k) : k;

  const show = (i) => {
    pos.current.index = i;
    const cv = cvRef.current;
    if (!cv) return;
    const ctx = cv.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, cv.width, cv.height);
    const f = list[i]?.f;
    const img = f && srcs[f.sheet];
    if (img) {
      const { ox, oy } = anchorOffset(anchor, box.w, box.h, f.w, f.h);
      ctx.imageSmoothingEnabled = false;
      const [x, y, w, h] = [ox, oy, f.w, f.h].map((v) => Math.round(v * pz));
      if (clip.flip) ctx.setTransform(-1, 0, 0, 1, 2 * x + w, 0); // mirror the frame in place
      ctx.drawImage(img, f.x, f.y, f.w, f.h, x, y, w, h);
    }
    if (scrubRef.current) scrubRef.current.value = i;
    if (countRef.current) countRef.current.textContent = `${list.length ? i + 1 : 0}/${list.length}`;
  };
  const showRef = useRef(show);
  showRef.current = show;

  const cw = Math.max(1, Math.round(box.w * pz));
  const ch = Math.max(1, Math.round(box.h * pz));
  useEffect(() => {
    showRef.current(Math.min(pos.current.index, Math.max(0, list.length - 1)));
    if (!playing || !list.length) return undefined;
    let shown = -1;
    return play((now) => {
      const p = playAt(ms, clip.fps, clip.loop !== false, Math.max(0, now - pos.current.t0));
      if (p.index !== shown) showRef.current((shown = p.index));
      return p.next;
    });
  }, [srcs, list, ms, cw, ch, anchor, clip.fps, clip.loop, clip.flip, playing, controls]);

  const seek = (i) => {
    setPlaying(false);
    showRef.current(i);
  };
  const toggle = () => {
    // Carry on from the frame on show (from the start if it had finished).
    const i = clip.loop === false && pos.current.index >= list.length - 1 ? 0 : pos.current.index;
    pos.current.t0 = performance.now() - frameStart(ms, i, clip.fps);
    setPlaying((p) => !p);
  };

  return (
    <div className="clip-player-box">
      <div className="clip-player-row">
        <div className="clip-preview-frame" style={{ width: size, height: size }}>
          <canvas ref={cvRef} width={cw} height={ch} className="clip-preview" aria-label={`Preview of ${clip.name}`} />
        </div>
        {children && <div className="clip-player-side">{children}</div>}
      </div>
      {controls && (
        <div className="clip-transport">
          <button className="icon-btn" onClick={toggle} title={playing ? "Pause" : "Play"} aria-label={playing ? "Pause" : "Play"}>
            <Icon name={playing ? "pause" : "play"} size={14} />
          </button>
          <input
            ref={scrubRef}
            type="range"
            min="0"
            max={Math.max(0, list.length - 1)}
            defaultValue={0}
            onChange={(e) => seek(Number(e.target.value))}
            aria-label="Scrub frames"
            disabled={list.length < 2}
          />
          <span ref={countRef} className="mono small nowrap" />
        </div>
      )}
    </div>
  );
}
