import React, { useEffect, useRef, useState } from "react";
import Icon from "../Icon.jsx";
import FrameThumb from "./FrameThumb.jsx";
import NumInput from "./NumInput.jsx";
import { PRESET_CLIPS, anchorOffset, cleanClipName } from "./spriteGeom.js";

// A live player for one animation, drawn into the sprite's widget box. Any
// children render beside the preview; the transport (play/scrub) sits below,
// full width, so the slider never squeezes the column next to the canvas.
function ClipPlayer({ srcs, frames, clip, box, anchor, size = 96, controls = false, children }) {
  const ref = useRef(null);
  const [playing, setPlaying] = useState(true);
  const [scrub, setScrub] = useState(0);
  const list = clip.frames.length ? clip.frames : [];
  useEffect(() => {
    const cv = ref.current;
    if (!cv || !srcs || !box) return undefined;
    const k = Math.min(size / box.w, size / box.h);
    const pz = k >= 1 ? Math.max(1, Math.floor(k)) : k;
    cv.width = Math.max(1, Math.round(box.w * pz));
    cv.height = Math.max(1, Math.round(box.h * pz));
    const ctx = cv.getContext("2d");
    ctx.imageSmoothingEnabled = false;
    const drawFrame = (i) => {
      ctx.clearRect(0, 0, cv.width, cv.height);
      const f = frames[list[i]];
      const img = f && srcs[f.sheet];
      if (!f || !img) return;
      const { ox, oy } = anchorOffset(anchor, box.w, box.h, f.w, f.h);
      ctx.drawImage(img, f.x, f.y, f.w, f.h, Math.round(ox * pz), Math.round(oy * pz), Math.round(f.w * pz), Math.round(f.h * pz));
    };
    if (!list.length) {
      ctx.clearRect(0, 0, cv.width, cv.height);
      return undefined;
    }
    if (!playing) {
      drawFrame(Math.min(list.length - 1, scrub));
      return undefined;
    }
    const fps = Math.max(0.5, Number(clip.fps) || 6);
    const loop = clip.loop !== false;
    const t0 = performance.now();
    let raf;
    let last = -1;
    const tick = (now) => {
      const step = Math.floor(((now - t0) / 1000) * fps);
      const i = loop ? step % list.length : Math.min(list.length - 1, step);
      // Only on a frame change: re-rendering every card 60×/s starved the sheet canvas.
      if (i !== last) {
        last = i;
        if (controls) setScrub(i);
        drawFrame(i);
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [srcs, frames, box, anchor, size, controls, clip.fps, clip.loop, list.join(","), playing, playing ? 0 : scrub]);

  return (
    <div className="clip-player-box">
      <div className="clip-player-row">
        <div className="clip-preview-frame" style={{ width: size, height: size }}>
          <canvas ref={ref} className="clip-preview" aria-label="Animation preview" />
        </div>
        {children && <div className="clip-player-side">{children}</div>}
      </div>
      {controls && (
        <div className="clip-transport">
          <button className="icon-btn" onClick={() => setPlaying((p) => !p)} title={playing ? "Pause" : "Play"} aria-label={playing ? "Pause" : "Play"}>
            <Icon name={playing ? "pause" : "play"} size={14} />
          </button>
          <input
            type="range"
            min="0"
            max={Math.max(0, list.length - 1)}
            value={Math.min(scrub, Math.max(0, list.length - 1))}
            onChange={(e) => {
              setPlaying(false);
              setScrub(Number(e.target.value));
            }}
            aria-label="Scrub frames"
            disabled={list.length < 2}
          />
          <span className="mono small nowrap">{list.length ? Math.min(scrub, list.length - 1) + 1 : 0}/{list.length}</span>
        </div>
      )}
    </div>
  );
}

// Animations: one card per clip with its own live preview, timing and frame
// timeline. Which animation plays for which event is chosen per placed sprite
// in the scene editor, not here.
export default function AnimationsPanel({
  clips,
  selClip,
  onSelectClip,
  onChangeClips,
  onRenameClip,
  frames,
  srcs,
  box,
  anchor,
}) {
  const [newName, setNewName] = useState("");
  const patch = (name, p) => onChangeClips(clips.map((c) => (c.name === name ? { ...c, ...p } : c)));
  const addClip = (raw) => {
    const name = cleanClipName(raw);
    if (!name) return;
    if (!clips.some((c) => c.name === name)) onChangeClips([...clips, { name, frames: [], fps: 6, loop: true }]);
    onSelectClip(name);
    setNewName("");
  };
  const removeClip = (name) => {
    onChangeClips(clips.filter((c) => c.name !== name));
    if (selClip === name) onSelectClip(null);
  };
  const moveFrame = (c, i, dir) => {
    const arr = [...c.frames];
    const j = i + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
    patch(c.name, { frames: arr });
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
        {clips.map((c) => {
          const isSel = c.name === selClip;
          return (
            <div
              key={c.name}
              className={`anim-card ${isSel ? "sel" : ""}`}
              onClick={() => !isSel && onSelectClip(c.name)}
              role="button"
              tabIndex={0}
              aria-current={isSel ? "true" : undefined}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && e.target === e.currentTarget && onSelectClip(c.name)}
            >
              <div className="anim-card-head" onClick={(e) => isSel && e.stopPropagation()}>
                <input
                  type="text"
                  className="clip-name-input"
                  value={c.name}
                  aria-label="Animation name"
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => onRenameClip(c.name, e.target.value)}
                />
                <span className="muted small nowrap">{c.frames.length}f · {c.fps} fps</span>
                <button
                  className="tiny-x"
                  aria-label={`Delete animation ${c.name}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    if (confirm(`Delete animation "${c.name}"?`)) removeClip(c.name);
                  }}
                >
                  ×
                </button>
              </div>
              <ClipPlayer srcs={srcs} frames={frames} clip={c} box={box} anchor={anchor} size={isSel ? 96 : 48} controls={isSel}>
                <div className="anim-card-meta" onClick={(e) => e.stopPropagation()}>
                  <label className="inline-field nowrap">
                    fps <NumInput min={0.5} max={60} step="0.5" value={c.fps} onChange={(n) => patch(c.name, { fps: n })} />
                  </label>
                  <label className="checkbox inline nowrap">
                    <input type="checkbox" checked={c.loop !== false} onChange={(e) => patch(c.name, { loop: e.target.checked })} /> loop
                  </label>
                </div>
              </ClipPlayer>

              {isSel && (
                <div className="anim-card-body" onClick={(e) => e.stopPropagation()}>
                  <h5>Frames</h5>
                  <div className="timeline" role="list" aria-label={`Frames of ${c.name}`}>
                    {c.frames.length === 0 && (
                      <p className="field-hint">Empty — use the <b>Frames</b> tool and click frames on the sheet, or the strip below the sheet.</p>
                    )}
                    {c.frames.map((fi, i) => (
                      <div key={`${i}-${fi}`} className="tl-frame" role="listitem">
                        <FrameThumb src={srcs[frames[fi]?.sheet]} frame={frames[fi]} size={36} title={`frame ${fi}`} />
                        <span className="tl-idx mono">{fi}</span>
                        <span className="tl-actions">
                          <button className="icon-btn" onClick={() => moveFrame(c, i, -1)} disabled={i === 0} title="Earlier" aria-label="Move earlier"><Icon name="chevronLeft" size={12} /></button>
                          <button className="icon-btn" onClick={() => moveFrame(c, i, 1)} disabled={i === c.frames.length - 1} title="Later" aria-label="Move later"><Icon name="chevronRight" size={12} /></button>
                          <button className="icon-btn danger" onClick={() => patch(c.name, { frames: c.frames.filter((_, k) => k !== i) })} title="Remove" aria-label="Remove frame"><Icon name="close" size={12} /></button>
                        </span>
                      </div>
                    ))}
                  </div>
                  <div className="row-wrap">
                    <button className="linklike" onClick={() => patch(c.name, { frames: frames.map((f) => f.index) })}>All frames</button>
                    <button className="linklike" onClick={() => patch(c.name, { frames: [...c.frames].reverse() })} disabled={c.frames.length < 2}>Reverse</button>
                    <button className="linklike" onClick={() => patch(c.name, { frames: [...c.frames, ...[...c.frames].reverse().slice(1, -1)] })} disabled={c.frames.length < 3} title="Play forward then back">Ping-pong</button>
                    <button className="linklike" onClick={() => patch(c.name, { frames: c.frames.slice(0, -1) })} disabled={!c.frames.length}>Remove last</button>
                    <button className="linklike" onClick={() => patch(c.name, { frames: [] })} disabled={!c.frames.length}>Clear</button>
                  </div>

                </div>
              )}
            </div>
          );
        })}
      </div>

      <div className="control">
        <div className="row2">
          <input
            type="text"
            list="clip-presets"
            placeholder="new animation (idle, talk, dance…)"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && addClip(newName)}
          />
          <button onClick={() => addClip(newName)} disabled={!cleanClipName(newName)}><Icon name="plus" size={14} /> Add</button>
        </div>
        <datalist id="clip-presets">
          {unused.map((p) => <option key={p} value={p} />)}
        </datalist>
        {unused.length > 0 && (
          <p className="field-hint">
            Quick add:{" "}
            {unused.map((p) => (
              <button key={p} className="linklike" onClick={() => addClip(p)}>{p}</button>
            ))}
          </p>
        )}
      </div>
      <p className="field-hint">Values come from <code>POST /api/scene/value</code> (the web app pushes <code>battery</code>).</p>
    </div>
  );
}
