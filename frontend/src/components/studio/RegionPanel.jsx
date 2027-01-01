import React, { memo } from "react";
import NumInput from "./NumInput.jsx";
import { countOf, regionBounds } from "./spriteGeom.js";

function RegionPanel({ regions, sheet, selRegionId, total, act }) {
  const here = regions.filter((r) => r.sheet === sheet?.id);
  const reg = here.find((r) => r.id === selRegionId) || null;
  const set = (k) => (v) => act.changeRegion(reg.id, { [k]: v }, `region:${reg.id}:${k}`);
  const field = (k, label, min, max) => <NumInput min={min} max={max} value={reg[k]} onChange={set(k)} aria-label={label} />;
  const n = reg ? countOf(reg) : 0;
  const b = reg ? regionBounds(reg) : null;
  return (
    <div className="settings-section studio-region">
      <h4>Regions on this sheet <span className="muted small">({here.length} · {total} frames total)</span></h4>
      <div className="region-chips">
        {here.map((r, i) => (
          <button key={r.id} className={`chip ${r.id === selRegionId ? "active" : ""}`} onClick={() => act.editRegion(r.id)}>
            {r.name || `region ${i + 1}`} <small>{countOf(r)}f</small>
          </button>
        ))}
        {here.length === 0 && <p className="field-hint">Use <b>Slice</b> above, or drag on the sheet to crop a region by hand.</p>}
      </div>
      {reg && (
        <>
          <div className="control">
            <label>Name</label>
            <input type="text" value={reg.name || ""} maxLength={32} placeholder="e.g. walk row" aria-label="Region name" onChange={(e) => set("name")(e.target.value)} />
          </div>
          <div className="control">
            <label>X, Y · W, H (one tile)</label>
            <div className="row4">
              {field("x", "x", 0, sheet.w - 1)}
              {field("y", "y", 0, sheet.h - 1)}
              {field("w", "width", 1, sheet.w - reg.x)}
              {field("h", "height", 1, sheet.h - reg.y)}
            </div>
          </div>
          <div className="control">
            <label>Columns, rows · padding x, y</label>
            <div className="row4">
              {field("cols", "columns", 1, 256)}
              {field("rows", "rows", 1, 256)}
              {field("gap_x", "padding x", 0, 1024)}
              {field("gap_y", "padding y", 0, 1024)}
            </div>
          </div>
          <div className="control">
            <label>Numbering</label>
            <select value={reg.order === "cols" ? "cols" : "rows"} aria-label="Numbering" onChange={(e) => set("order")(e.target.value)}>
              <option value="rows">By rows</option>
              <option value="cols">By columns</option>
            </select>
          </div>
          <p className="field-hint">
            {n} frame{n === 1 ? "" : "s"} · covers {b.w}×{b.h}px.
            {b.x + b.w > sheet.w || b.y + b.h > sheet.h ? " Runs off the sheet: tiles that start past the edge are left out when you save." : ""}{" "}
            <button className="linklike" onClick={() => act.openSlicer(reg)}>Open in slicer</button>
          </p>
          <button className="danger" onClick={() => act.deleteRegion(reg.id)}>Remove region</button>
        </>
      )}
    </div>
  );
}
export default memo(RegionPanel);
