import React, { useCallback, useEffect, useMemo, useState } from "react";
import Icon from "../Icon.jsx";
import NumInput from "./NumInput.jsx";
import useCanvasView, { drawSheet, visibleTiles } from "./useCanvasView.js";
import { ZoomControls } from "./SheetCanvas.jsx";
import { cellRect, countOf, fitCount, fitRegion, newId, tileNumber } from "./spriteGeom.js";

// Aseprite-style "Import Sprite Sheet": slice the sheet into a grid of tiles
// from an origin, tile size, column/row counts and padding, numbered by rows or
// by columns. Produces one repeated region (and optionally an idle animation of
// every frame).
//   `only`: opened from one region — change just that one and leave the others.
export default function SliceDialog({ src, sheet, initial, only, hasFrames, idleByDefault, onImport, onClose }) {
  const { w: sheetW, h: sheetH } = sheet;
  const [f, setF] = useState(() => ({
    id: initial?.id || newId(),
    x: initial?.x ?? 0,
    y: initial?.y ?? 0,
    w: initial?.w ?? Math.min(16, sheetW),
    h: initial?.h ?? Math.min(16, sheetH),
    cols: initial?.cols ?? 1,
    rows: initial?.rows ?? 1,
    gap_x: initial?.gap_x ?? 0,
    gap_y: initial?.gap_y ?? 0,
    order: initial?.order === "cols" ? "cols" : "rows",
    name: initial?.name ?? "",
  }));
  const [replace, setReplace] = useState(true);
  const [makeIdle, setMakeIdle] = useState(idleByDefault);
  const set = (k, v) => setF((d) => ({ ...d, [k]: v }));
  const num = (k) => (n) => set(k, n | 0);

  const count = countOf(f);
  const last = cellRect(f, f.cols - 1, f.rows - 1);
  const overflow = last.x + f.w > sheetW || last.y + f.h > sheetH;
  // Tiles that start past the edge are dropped on import.
  const fitted = useMemo(() => fitRegion(f, sheetW, sheetH), [f, sheetW, sheetH]);

  useEffect(() => {
    const key = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);

  const draw = useCallback((ctx, v) => {
    const { zoom: z } = v;
    drawSheet(ctx, v, src, sheetW, sheetH);
    ctx.font = "10px ui-monospace, monospace";
    ctx.textBaseline = "top";
    ctx.lineWidth = 1;
    const charW = ctx.measureText("0").width;
    const labels = f.w * z >= 16 && f.h * z >= 12;
    const [c0, c1, r0, r1] = visibleTiles(f, v);
    // Two passes (inside, over the edge) so each colour is a single stroke.
    for (const bad of f.w * z >= 2 && f.h * z >= 2 ? [false, true] : []) {
      ctx.strokeStyle = bad ? "#ff5d5d" : "#33d6a6";
      ctx.beginPath();
      for (let row = r0; row <= r1; row++) {
        for (let col = c0; col <= c1; col++) {
          const c = cellRect(f, col, row);
          if ((c.x + c.w > sheetW || c.y + c.h > sheetH) !== bad) continue;
          ctx.rect(Math.round((c.x - v.x) * z) + 0.5, Math.round((c.y - v.y) * z) + 0.5, Math.round(c.w * z) - 1, Math.round(c.h * z) - 1);
        }
      }
      ctx.stroke();
    }
    for (let row = r0; labels && row <= r1; row++) {
      for (let col = c0; col <= c1; col++) {
        const c = cellRect(f, col, row);
        const x = Math.round((c.x - v.x) * z);
        const y = Math.round((c.y - v.y) * z);
        const n = String(tileNumber(f, col, row));
        ctx.fillStyle = "rgba(11,13,19,0.75)";
        ctx.fillRect(x + 1, y + 1, Math.min(c.w * z - 2, n.length * charW + 4), 11);
        ctx.fillStyle = "#f3efe4";
        ctx.fillText(n, x + 3, y + 1);
      }
    }
    // Origin cross-hair.
    const ox = Math.round((f.x - v.x) * z) + 0.5;
    const oy = Math.round((f.y - v.y) * z) + 0.5;
    ctx.strokeStyle = "#ffb62e";
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(ox, 0);
    ctx.lineTo(ox, v.h);
    ctx.moveTo(0, oy);
    ctx.lineTo(v.w, oy);
    ctx.stroke();
    ctx.setLineDash([]);
  }, [src, sheetW, sheetH, f]);
  const cv = useCanvasView({ contentW: sheetW, contentH: sheetH, fitKey: sheet.id, margin: 16, draw });

  return (
    <div className="modal-backdrop">
      <div className="modal slice-modal" role="dialog" aria-modal="true" aria-label="Slice sprite sheet">
        <div className="modal-head">
          <h2><Icon name="crop" /> Slice {only ? `region${initial?.name ? ` "${initial.name}"` : ""}` : `"${sheet.name}"`}</h2>
          <button className="modal-x" onClick={onClose} aria-label="Close">×</button>
        </div>
        <p className="modal-sub">
          {sheetW}×{sheetH}px. Set where the tiles start, their size, and how many — like Aseprite's Import Sprite Sheet.
          Frames are numbered in the preview.
        </p>

        <div className="slice-body">
          <div className="slice-stage">
            <div className="sheet-toolbar slice-toolbar" role="toolbar" aria-label="Preview view">
              <ZoomControls cv={cv} />
              <span className="muted small sheet-hint">wheel or pinch zooms · drag pans</span>
            </div>
            <div className="slice-preview" ref={cv.wrapRef}>
              <canvas
                ref={cv.cvRef}
                className="slice-canvas"
                aria-label="Slice preview"
                onPointerDown={(e) => cv.down(e) || cv.startPan(e)}
                onPointerMove={cv.move}
                onPointerUp={cv.up}
                onPointerCancel={cv.up}
                onContextMenu={(e) => e.preventDefault()}
              />
            </div>
          </div>

          <div className="slice-form">
            <div className="control">
              <label>Type</label>
              <select value={f.order} onChange={(e) => set("order", e.target.value)} aria-label="Type">
                <option value="rows">By rows (left → right, then down)</option>
                <option value="cols">By columns (top → bottom, then right)</option>
              </select>
            </div>
            <h4 className="sub">Tiles</h4>
            <div className="control">
              <label>X / Y (origin)</label>
              <div className="row2">
                <NumInput min={0} max={sheetW - 1} value={f.x} onChange={num("x")} aria-label="X" />
                <NumInput min={0} max={sheetH - 1} value={f.y} onChange={num("y")} aria-label="Y" />
              </div>
            </div>
            <div className="control">
              <label>Width / Height (one tile)</label>
              <div className="row2">
                <NumInput min={1} max={sheetW} value={f.w} onChange={num("w")} aria-label="Width" />
                <NumInput min={1} max={sheetH} value={f.h} onChange={num("h")} aria-label="Height" />
              </div>
            </div>
            <div className="control">
              <label>Columns / Rows</label>
              <div className="row2">
                <span className="with-btn">
                  <NumInput min={1} max={256} value={f.cols} onChange={num("cols")} aria-label="Columns" />
                  <button className="linklike" onClick={() => set("cols", Math.min(256, fitCount(f.x, f.w, f.gap_x, sheetW)))} title="As many as the sheet holds">auto</button>
                </span>
                <span className="with-btn">
                  <NumInput min={1} max={256} value={f.rows} onChange={num("rows")} aria-label="Rows" />
                  <button className="linklike" onClick={() => set("rows", Math.min(256, fitCount(f.y, f.h, f.gap_y, sheetH)))} title="As many as the sheet holds">auto</button>
                </span>
              </div>
            </div>
            <div className="control">
              <label>Padding X / Y (between tiles)</label>
              <div className="row2">
                <NumInput min={0} max={1024} value={f.gap_x} onChange={num("gap_x")} aria-label="Padding X" />
                <NumInput min={0} max={1024} value={f.gap_y} onChange={num("gap_y")} aria-label="Padding Y" />
              </div>
            </div>
            <div className="control">
              <label>Region name (optional)</label>
              <input type="text" value={f.name} placeholder="e.g. walk" maxLength={32} onChange={(e) => set("name", e.target.value)} aria-label="Region name" />
            </div>
            <p className={`field-hint ${overflow ? "warn-text" : ""}`}>
              {count} frame{count === 1 ? "" : "s"} of {f.w}×{f.h}
              {!overflow
                ? "."
                : countOf(fitted) < count
                  ? ` — ${count - countOf(fitted)} start past the edge of the sheet and will be left out.`
                  : " — some tiles hang over the edge of the sheet (shown red)."}
            </p>
            {hasFrames && !only && (
              <label className="checkbox">
                <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
                Replace this sheet's regions (unchecked = add as another region)
              </label>
            )}
            <label className="checkbox">
              <input type="checkbox" checked={makeIdle} onChange={(e) => setMakeIdle(e.target.checked)} />
              Set the "idle" animation to all frames
            </label>
          </div>
        </div>

        <div className="modal-actions">
          <button onClick={onClose}>Cancel</button>
          <button className="primary" onClick={() => onImport(fitted, only ? "region" : hasFrames && !replace ? "add" : "sheet", makeIdle)}>
            {only ? "Apply" : "Slice"}
          </button>
        </div>
      </div>
    </div>
  );
}
