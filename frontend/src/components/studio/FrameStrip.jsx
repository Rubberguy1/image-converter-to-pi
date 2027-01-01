import React, { memo, useMemo } from "react";
import FrameThumb from "./FrameThumb.jsx";
import VirtualTiles from "./VirtualTiles.jsx";

// Every frame of the sprite in one scrolling row; click to add to the animation.
function FrameStrip({ table, srcs, sheets, sheetId, clipName, clipFrames, onPick }) {
  const uses = useMemo(() => {
    const m = new Map();
    for (const f of clipFrames || []) m.set(f.k, (m.get(f.k) || 0) + 1);
    return m;
  }, [clipFrames]);
  if (!table.count) return <div className="frame-strip"><span className="muted small">No frames yet — slice a sheet.</span></div>;
  return (
    <VirtualTiles
      className="frame-strip"
      role="group"
      aria-label="All frames"
      count={table.count}
      tileW={44}
      tileH={56}
      render={(i, style) => {
        const f = table.at(i);
        const n = uses.get(f.key) || 0;
        const sh = sheets.find((s) => s.id === f.sheet);
        return (
          <button
            key={i}
            style={style}
            className={`strip-frame ${n ? "in" : ""} ${f.sheet !== sheetId ? "other-sheet" : ""}`}
            onClick={() => onPick(i)}
            title={`frame ${i} (${f.w}×${f.h}${sh ? `, ${sh.name}` : ""}) — click to add to ${clipName || "an animation"}`}
          >
            <FrameThumb src={srcs[f.sheet]} frame={f} size={34} />
            <span className="mono">{i}{n ? ` ·${n}` : ""}</span>
          </button>
        );
      }}
    />
  );
}
export default memo(FrameStrip);
