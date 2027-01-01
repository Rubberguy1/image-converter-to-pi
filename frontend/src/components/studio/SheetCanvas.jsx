import React, { memo, useCallback, useEffect, useMemo, useRef } from "react";
import Icon from "../Icon.jsx";
import useCanvasView, { drawSheet, visibleTiles } from "./useCanvasView.js";
import { cellRect, countOf, fitRegion, newId, regionBounds, tileNumber } from "./spriteGeom.js";

const HANDLE = 7; // px, screen space
const ACCENT = "#ffb62e";
const ACCENT_INK = "#17130a";
const TEXT = "#f3efe4";
const MUTED = "rgba(139,147,166,0.7)";
const GREEN = "#33d6a6";
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

// The sheet. Two tools:
//   Regions — drag on empty sheet to draw a crop region; drag a region to move
//             it; drag its corner handles to resize; arrows nudge; Delete removes.
//   Frames  — click any frame to append it to the selected animation.
// Zoom and pan: see useCanvasView. A drag is painted live from `drag` and
// committed on release, so the rest of the studio doesn't re-render per move.
function SheetCanvas({ src, sheet, table, selRegionId, clipFrames, tool, onTool, hasClip, act }) {
  const drag = useRef(null);
  const hover = useRef(-1); // frame number under the cursor (Frames tool)
  // This sheet's regions with the number of their first frame.
  const regions = useMemo(
    () => table.regions.map((r, i) => ({ r, first: table.starts[i] })).filter(({ r }) => r.sheet === sheet.id),
    [table, sheet.id]
  );
  // Frame number → its positions in the selected animation.
  const marks = useMemo(() => {
    const m = new Map();
    (clipFrames || []).forEach((f, i) => {
      const n = table.indexOf(f.k);
      if (n >= 0) m.set(n, [...(m.get(n) || []), i + 1]);
    });
    return m;
  }, [clipFrames, table]);

  const draw = useCallback((ctx, v) => {
    const { zoom: z } = v;
    const d = drag.current;
    const S = (x, y) => [(x - v.x) * z, (y - v.y) * z];
    drawSheet(ctx, v, src, sheet.w, sheet.h);

    // Pixel grid when zoomed in far enough: only the lines inside the view.
    if (z >= 8) {
      const [x0, y0] = S(Math.max(0, v.x), Math.max(0, v.y));
      const [x1, y1] = S(Math.min(sheet.w, v.x + v.w / z), Math.min(sheet.h, v.y + v.h / z));
      ctx.strokeStyle = "rgba(139,147,166,0.15)";
      ctx.beginPath();
      for (let x = Math.max(0, Math.floor(v.x)); x <= Math.min(sheet.w, v.x + v.w / z); x++) {
        const gx = Math.round(S(x, 0)[0]) + 0.5;
        ctx.moveTo(gx, y0);
        ctx.lineTo(gx, y1);
      }
      for (let y = Math.max(0, Math.floor(v.y)); y <= Math.min(sheet.h, v.y + v.h / z); y++) {
        const gy = Math.round(S(0, y)[1]) + 0.5;
        ctx.moveTo(x0, gy);
        ctx.lineTo(x1, gy);
      }
      ctx.stroke();
    }

    ctx.font = "10px ui-monospace, monospace";
    ctx.textBaseline = "top";
    const charW = ctx.measureText("0").width;
    const label = (text, x, y, w, on) => {
      ctx.fillStyle = on ? ACCENT : "rgba(11,13,19,0.78)";
      ctx.fillRect(x + 1, y + 1, Math.min(w - 2, text.length * charW + 4), 12);
      ctx.fillStyle = on ? ACCENT_INK : TEXT;
      ctx.fillText(text, x + 3, y + 2);
    };
    const outline = ({ x, y, w, h }) => {
      const [x0, y0] = S(x, y);
      return [Math.round(x0) + 0.5, Math.round(y0) + 0.5, Math.round(w * z) - 1, Math.round(h * z) - 1];
    };

    for (const { r: reg, first } of regions) {
      const r = d?.patch && d.id === reg.id ? { ...reg, ...d.patch } : reg;
      const [c0, c1, r0, r1] = visibleTiles(r, v);
      const labels = r.w * z >= 20 && r.h * z >= 14;
      const special = [];
      // Plain frames are one path and one stroke; tiles too small to see are skipped.
      if (r.w * z >= 3 && r.h * z >= 3) {
        ctx.strokeStyle = MUTED;
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (let row = r0; row <= r1; row++) {
          for (let col = c0; col <= c1; col++) {
            const n = first + tileNumber(r, col, row);
            const o = outline(cellRect(r, col, row));
            if (marks.has(n) || n === hover.current) special.push([n, o]);
            else ctx.rect(...o);
          }
        }
        ctx.stroke();
        if (labels) {
          for (let row = r0; row <= r1; row++) {
            for (let col = c0; col <= c1; col++) {
              const n = first + tileNumber(r, col, row);
              if (marks.has(n)) continue;
              const [x, y, w] = outline(cellRect(r, col, row));
              label(String(n), x - 0.5, y - 0.5, w + 1, false);
            }
          }
        }
      }
      ctx.lineWidth = 2;
      for (const [n, [x, y, w, h]] of special) {
        const used = marks.get(n);
        ctx.strokeStyle = used ? ACCENT : GREEN;
        ctx.strokeRect(x, y, w, h);
        if (used && labels) label(`${n} ·${used.length > 3 ? `${used.length}×` : used.join(",")}`, x - 0.5, y - 0.5, w + 1, true);
      }

      // The region's outline, name and (selected) corner handles.
      const b = regionBounds(r);
      const [x0, y0] = S(b.x, b.y);
      const w = b.w * z;
      const h = b.h * z;
      if (x0 + w < -16 || y0 + h < -16 || x0 > v.w + 16 || y0 > v.h + 16) continue;
      const isSel = r.id === selRegionId;
      ctx.strokeStyle = isSel ? ACCENT : "rgba(243,239,228,0.55)";
      ctx.lineWidth = isSel ? 2 : 1;
      ctx.setLineDash(isSel ? [] : [4, 3]);
      ctx.strokeRect(Math.round(x0) + 0.5, Math.round(y0) + 0.5, Math.round(w), Math.round(h));
      ctx.setLineDash([]);
      if (r.name && w >= 40) {
        ctx.fillStyle = isSel ? ACCENT : "rgba(243,239,228,0.85)";
        ctx.fillText(r.name, Math.round(x0) + 3, Math.round(y0) - 12);
      }
      if (isSel && tool === "regions") {
        for (const [hx, hy] of [[x0, y0], [x0 + w, y0], [x0, y0 + h], [x0 + w, y0 + h]]) {
          ctx.fillStyle = ACCENT;
          ctx.fillRect(Math.round(hx) - 3, Math.round(hy) - 3, 7, 7);
          ctx.strokeStyle = ACCENT_INK;
          ctx.lineWidth = 1;
          ctx.strokeRect(Math.round(hx) - 2.5, Math.round(hy) - 2.5, 6, 6);
        }
      }
    }

    // Rubber band for a region being drawn.
    if (d?.kind === "new" && d.rect) {
      const [x0, y0] = S(d.rect.x, d.rect.y);
      ctx.strokeStyle = ACCENT;
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 3]);
      ctx.strokeRect(Math.round(x0) + 0.5, Math.round(y0) + 0.5, Math.round(d.rect.w * z), Math.round(d.rect.h * z));
      ctx.setLineDash([]);
      label(`${d.rect.w}×${d.rect.h}`, x0, y0 - 14, Infinity, false);
    }
  }, [src, sheet, regions, marks, selRegionId, tool]);

  const cv = useCanvasView({ contentW: sheet.w, contentH: sheet.h, fitKey: sheet.id, draw });
  const { requestDraw, view } = cv;
  useEffect(() => {
    if (hover.current >= 0 && tool !== "frames") hover.current = -1;
  }, [tool]);

  // --- hit testing ---
  const handleAt = (sx, sy) => {
    const reg = regions.find(({ r }) => r.id === selRegionId)?.r;
    if (!reg) return null;
    const b = regionBounds(reg);
    const v = view.current;
    const near = (p, q) => Math.abs(p - q) <= HANDLE;
    const [x0, y0] = [(b.x - v.x) * v.zoom, (b.y - v.y) * v.zoom];
    const [x1, y1] = [x0 + b.w * v.zoom, y0 + b.h * v.zoom];
    const ns = near(sy, y0) ? "n" : near(sy, y1) ? "s" : "";
    const we = near(sx, x0) ? "w" : near(sx, x1) ? "e" : "";
    return ns && we ? { reg, handle: ns + we } : null;
  };
  const regionAt = (wx, wy) =>
    [...regions].reverse().find(({ r }) => {
      const b = regionBounds(r);
      return wx >= b.x && wx < b.x + b.w && wy >= b.y && wy < b.y + b.h;
    })?.r;
  const frameAt = (wx, wy) => {
    for (const { r, first } of [...regions].reverse()) {
      const col = Math.floor((wx - r.x) / (r.w + r.gap_x));
      const row = Math.floor((wy - r.y) / (r.h + r.gap_y));
      if (col < 0 || row < 0 || col >= r.cols || row >= r.rows) continue;
      const c = cellRect(r, col, row);
      if (wx < c.x + c.w && wy < c.y + c.h) return first + tileNumber(r, col, row); // not in the padding
    }
    return -1;
  };

  // --- pointer interaction ---
  const onPointerDown = (e) => {
    cv.cvRef.current.focus();
    if (cv.down(e)) {
      drag.current = null; // a second finger turns a drag into a pinch
      requestDraw();
      return;
    }
    if (e.button !== 0) return;
    const [sx, sy] = cv.at(e);
    const [wx, wy] = cv.toSheet(sx, sy);
    if (tool === "frames") {
      drag.current = { kind: "pick", n: frameAt(wx, wy), sx, sy };
      return;
    }
    const hit = handleAt(sx, sy);
    if (hit) {
      drag.current = { kind: "resize", id: hit.reg.id, handle: hit.handle, reg: hit.reg, bounds: regionBounds(hit.reg) };
      return;
    }
    const reg = regionAt(wx, wy);
    act.selectRegion(reg ? reg.id : null);
    drag.current = reg
      ? { kind: "move", id: reg.id, reg, wx, wy }
      : { kind: "new", wx: Math.floor(wx), wy: Math.floor(wy) };
  };

  const onPointerMove = (e) => {
    if (cv.move(e)) return;
    const [wx, wy] = cv.toSheet(...cv.at(e));
    const d = drag.current;
    if (!d) {
      const n = tool === "frames" ? frameAt(wx, wy) : -1;
      if (n !== hover.current) {
        hover.current = n;
        requestDraw();
      }
      return;
    }
    if (d.kind === "move") {
      // Kept on the sheet: a tile pushed over the edge would be cut down on save.
      d.patch = {
        x: clamp(Math.round(d.reg.x + wx - d.wx), 0, Math.max(0, sheet.w - d.reg.w)),
        y: clamp(Math.round(d.reg.y + wy - d.wy), 0, Math.max(0, sheet.h - d.reg.h)),
      };
    } else if (d.kind === "resize") {
      d.patch = resizePatch(d, wx, wy, sheet);
    } else if (d.kind === "new") {
      const x0 = clamp(Math.min(d.wx, Math.floor(wx)), 0, sheet.w);
      const y0 = clamp(Math.min(d.wy, Math.floor(wy)), 0, sheet.h);
      d.rect = {
        x: x0, y: y0,
        w: clamp(Math.max(d.wx, Math.floor(wx)) + 1, 0, sheet.w) - x0,
        h: clamp(Math.max(d.wy, Math.floor(wy)) + 1, 0, sheet.h) - y0,
      };
    }
    requestDraw();
  };

  const onPointerUp = (e) => {
    if (cv.up(e)) return;
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    requestDraw();
    if (e.type === "pointercancel") return;
    if (d.kind === "pick") {
      if (d.n >= 0) act.pickFrame(d.n);
    } else if (d.patch) act.changeRegion(d.id, d.patch);
    else if (d.rect && d.rect.w >= 2 && d.rect.h >= 2) {
      act.addRegion({ id: newId(), sheet: sheet.id, name: "", ...d.rect, cols: 1, rows: 1, gap_x: 0, gap_y: 0, order: "rows" });
    }
  };

  const onKeyDown = (e) => {
    const reg = tool === "regions" && regions.find(({ r }) => r.id === selRegionId)?.r;
    if (!reg || e.ctrlKey || e.metaKey) return;
    const step = e.shiftKey ? 8 : 1;
    const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (dir) {
      act.changeRegion(reg.id, {
        x: clamp(reg.x + dir[0] * step, 0, Math.max(0, sheet.w - reg.w)),
        y: clamp(reg.y + dir[1] * step, 0, Math.max(0, sheet.h - reg.h)),
      });
    } else if (e.key === "Delete" || e.key === "Backspace") act.deleteRegion(reg.id);
    else if (e.key === "Escape") act.selectRegion(null);
    else return;
    e.preventDefault();
  };

  const cursor = cv.panning ? "grabbing" : tool === "frames" ? "pointer" : "crosshair";
  const nFrames = regions.reduce((a, { r }) => a + countOf(r), 0);
  return (
    <div className="sheet-stage">
      <div className="sheet-toolbar" role="toolbar" aria-label="Sheet tools">
        <div className="seg" role="group" aria-label="Tool">
          <button
            className={tool === "regions" ? "active" : ""}
            aria-pressed={tool === "regions"}
            onClick={() => onTool("regions")}
            title="Regions: drag to draw a crop, drag to move, corners to resize (R)"
          >
            <Icon name="crop" size={14} /> Regions
          </button>
          <button
            className={tool === "frames" ? "active" : ""}
            aria-pressed={tool === "frames"}
            onClick={() => onTool("frames")}
            title={hasClip ? "Frames: click frames to add them to the selected animation (F)" : "Add an animation first"}
            disabled={!hasClip}
          >
            <Icon name="film" size={14} /> Frames
          </button>
        </div>
        <ZoomControls cv={cv} />
        <span className="muted small sheet-hint">
          {tool === "regions"
            ? "drag on the sheet to crop a region · corners resize · wheel or pinch zooms · space/middle-drag pans"
            : "click frames in play order to build the animation · wheel or pinch zooms · space/middle-drag pans"}
        </span>
      </div>
      <div className="sheet-wrap" ref={cv.wrapRef}>
        <canvas
          ref={cv.cvRef}
          className="sheet-canvas"
          tabIndex={0}
          style={{ cursor }}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onKeyDown={onKeyDown}
          onContextMenu={(e) => e.preventDefault()}
          aria-label={`Sprite sheet ${sheet.name}, ${nFrames} frames`}
        />
        {!src && <div className="sheet-empty muted">Loading sheet…</div>}
      </div>
    </div>
  );
}
export default memo(SheetCanvas);

// Corner handles sit on the outer bounds of the repeated grid; dragging one
// changes the tile size and the grid follows.
function resizePatch({ reg, bounds: b, handle }, wx, wy, sheet) {
  const left = handle.includes("w") ? clamp(Math.round(wx), 0, b.x + b.w - reg.cols) : b.x;
  const right = handle.includes("e") ? clamp(Math.round(wx), b.x + reg.cols, sheet.w) : b.x + b.w;
  const top = handle.includes("n") ? clamp(Math.round(wy), 0, b.y + b.h - reg.rows) : b.y;
  const bottom = handle.includes("s") ? clamp(Math.round(wy), b.y + reg.rows, sheet.h) : b.y + b.h;
  const w = Math.max(1, Math.round((right - left - (reg.cols - 1) * reg.gap_x) / reg.cols));
  const h = Math.max(1, Math.round((bottom - top - (reg.rows - 1) * reg.gap_y) / reg.rows));
  const size = regionBounds({ ...reg, w, h });
  const x = handle.includes("w") ? Math.max(0, right - size.w) : reg.x;
  const y = handle.includes("n") ? Math.max(0, bottom - size.h) : reg.y;
  const f = fitRegion({ ...reg, x, y, w, h }, sheet.w, sheet.h);
  return { x: f.x, y: f.y, w: f.w, h: f.h };
}

export function ZoomControls({ cv }) {
  return (
    <span className="sheet-zoom">
      <button className="icon-btn" onClick={() => cv.zoomBy(0.8)} title="Zoom out" aria-label="Zoom out"><Icon name="zoomOut" size={14} /></button>
      <span className="mono">{cv.zoomPct}%</span>
      <button className="icon-btn" onClick={() => cv.zoomBy(1.25)} title="Zoom in" aria-label="Zoom in"><Icon name="zoomIn" size={14} /></button>
      <button className="icon-btn" onClick={cv.fit} title="Fit sheet" aria-label="Fit sheet"><Icon name="fit" size={14} /></button>
      <button className="icon-btn" onClick={() => cv.zoomTo(1)} title="100%" aria-label="Zoom 100%"><span className="mono small">1×</span></button>
      <button className="icon-btn" onClick={() => cv.zoomTo(4)} title="400%" aria-label="Zoom 400%"><span className="mono small">4×</span></button>
    </span>
  );
}
