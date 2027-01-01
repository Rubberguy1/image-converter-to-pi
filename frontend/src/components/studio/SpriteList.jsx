import React, { memo } from "react";
import { api } from "../../api.js";
import Dropzone from "./Dropzone.jsx";

function SpriteList({ sprites, selId, dirty, uploading, act }) {
  return (
    <div className="studio-list">
      <Dropzone busy={uploading} onFiles={act.importSprites}>New sprite from a sheet (PNG, plus its Aseprite JSON if you have one) — drop or click</Dropzone>
      <div className="sprite-rows" role="listbox" aria-label="Sprites">
        {sprites.length === 0 && <p className="field-hint">No sprites yet — import a sheet to start.</p>}
        {sprites.map((sp) => (
          <div
            key={sp.id}
            role="option"
            aria-selected={sp.id === selId}
            tabIndex={0}
            className={`sprite-row ${sp.id === selId ? "sel" : ""}`}
            onClick={() => act.selectSprite(sp.id)}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && e.target === e.currentTarget && act.selectSprite(sp.id)}
          >
            <img src={api.spriteThumbUrl(sp.id, sp.version)} alt="" className="sprite-row-thumb" loading="lazy" />
            <span className="sprite-row-name">
              {sp.name}
              <small className="muted">
                {dirty.includes(sp.id)
                  ? <span className="unsaved">unsaved changes</span>
                  : `${(sp.sheets || []).length} sheet${(sp.sheets || []).length === 1 ? "" : "s"} · ${sp.frame_count} frames · ${Object.keys(sp.clips || {}).length} anims`}
              </small>
            </span>
            <button className="tiny-x" aria-label={`Delete ${sp.name}`} onClick={(e) => { e.stopPropagation(); act.deleteSprite(sp); }}>×</button>
          </div>
        ))}
      </div>
    </div>
  );
}
export default memo(SpriteList);
