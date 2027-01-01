import React, { memo, useMemo, useRef } from "react";
import Icon from "../Icon.jsx";
import Dropzone from "./Dropzone.jsx";
import FrameThumb from "./FrameThumb.jsx";
import { countOf } from "./spriteGeom.js";

function SheetsPanel({ sheets, regions, sheet, srcs, uploading, act }) {
  const json = useRef(null);
  const counts = useMemo(() => {
    const m = {};
    for (const r of regions) m[r.sheet] = (m[r.sheet] || 0) + countOf(r);
    return m;
  }, [regions]);
  return (
    <div className="settings-section studio-sheets">
      <h4>Sheets <span className="muted small">({sheets.length})</span></h4>
      <div className="sheet-rows" role="listbox" aria-label="Sheets of this sprite">
        {sheets.map((sh) => {
          const n = counts[sh.id] || 0;
          const isSel = sh.id === sheet?.id;
          return (
            <div
              key={sh.id}
              role="option"
              aria-selected={isSel}
              tabIndex={0}
              className={`sheet-row ${isSel ? "sel" : ""}`}
              onClick={() => act.selectSheet(sh.id)}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && e.target === e.currentTarget && act.selectSheet(sh.id)}
            >
              <span className="sheet-row-thumb">
                {srcs[sh.id] ? <FrameThumb src={srcs[sh.id]} frame={{ x: 0, y: 0, w: sh.w, h: sh.h }} size={32} /> : null}
              </span>
              <span className="sheet-row-main">
                <input type="text" value={sh.name} maxLength={48} aria-label="Sheet name" onChange={(e) => act.renameSheet(sh.id, e.target.value)} />
                <small className="muted">{sh.w}×{sh.h} · {n} frame{n === 1 ? "" : "s"}</small>
              </span>
              <button
                className="tiny-x"
                aria-label={`Remove sheet ${sh.name}`}
                title={sheets.length <= 1 ? "A sprite needs at least one sheet" : "Remove sheet"}
                disabled={sheets.length <= 1}
                onClick={(e) => {
                  e.stopPropagation();
                  act.removeSheet(sh);
                }}
              >
                ×
              </button>
            </div>
          );
        })}
      </div>
      <Dropzone busy={uploading} onFiles={act.importSheets}>+ Add a sheet to this sprite</Dropzone>
      {sheet && (
        <>
          <button className="primary wide" onClick={() => act.openSlicer(null)}>
            <Icon name="crop" size={14} /> Slice "{sheet.name}"…
          </button>
          <p className="field-hint">
            Exported from Aseprite?{" "}
            <button className="linklike" onClick={() => json.current.click()}>Import its JSON</button>
            {" "}for the frames, tags and timings.
          </p>
          <input
            ref={json}
            type="file"
            accept=".json,application/json"
            hidden
            onChange={(e) => {
              const [file] = e.target.files;
              e.target.value = "";
              if (file) act.importAseprite(file, sheet.id);
            }}
          />
        </>
      )}
    </div>
  );
}
export default memo(SheetsPanel);
