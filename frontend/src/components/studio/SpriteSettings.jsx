import React, { memo } from "react";
import NameInput from "./NameInput.jsx";
import { ANCHORS } from "./spriteGeom.js";

function SpriteSettings({ name, transparent, anchor, boxW, boxH, act }) {
  const custom = transparent !== "auto" && transparent !== "none";
  return (
    <div className="settings-section studio-sheet">
      <h4>Sprite</h4>
      <div className="control">
        <label>Name</label>
        <NameInput value={name} maxLength={48} aria-label="Sprite name" onCommit={(v) => v.trim() && act.set("name", v.trim())} />
      </div>
      <div className="control">
        <label>Transparency (all sheets)</label>
        <div className={custom ? "row2" : ""}>
          <select value={custom ? "custom" : transparent} aria-label="Transparency" onChange={(e) => act.set("transparent", e.target.value === "custom" ? "#ff00ff" : e.target.value)}>
            <option value="auto">Auto (alpha, else top-left colour)</option>
            <option value="none">None (opaque)</option>
            <option value="custom">Key a colour…</option>
          </select>
          {custom && <input type="color" value={transparent} onChange={(e) => act.set("transparent", e.target.value)} aria-label="Key colour" />}
        </div>
      </div>
      <div className="control">
        <label>Anchor <span className="val">box {boxW}×{boxH}</span></label>
        <select value={anchor} aria-label="Anchor" onChange={(e) => act.set("anchor", e.target.value)}>
          {ANCHORS.map((a) => <option key={a} value={a}>{a}</option>)}
        </select>
        <p className="field-hint">Where smaller frames sit inside the widget box (the largest frame across all sheets).</p>
      </div>
    </div>
  );
}
export default memo(SpriteSettings);
