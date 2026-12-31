import React, { useRef, useState } from "react";
import { api } from "../api.js";
import Icon from "./Icon.jsx";

// The scene editor's world picker: maps imported from Tiled (or a built-in
// sample). Click one to place it in the scene, then put sprites "On world".
export default function WorldsPanel({ worlds, onAddWorld, onOpenVillage, onChanged, onToast }) {
  const fileRef = useRef(null);
  const [busy, setBusy] = useState(false);

  const run = async (fn, ok) => {
    setBusy(true);
    try {
      const w = await fn();
      onToast(ok(w));
      onChanged();
    } catch (e) {
      onToast(e.message, true);
    } finally {
      setBusy(false);
    }
  };

  const upload = (file) => run(() => api.uploadWorld(file), (w) => `Imported "${w.name}"`);
  const sample = (view) => run(() => api.addSampleWorld(view), (w) => `Added "${w.name}"`);
  const remove = (w) => {
    if (!window.confirm(`Delete the world "${w.name}"? Scenes using it will show nothing there.`)) return;
    run(() => api.deleteWorld(w.id), () => `Deleted "${w.name}"`);
  };

  return (
    <div className="gallery sprites-panel worlds-panel">
      <p className="field-hint">
        Draw maps in <a href="https://www.mapeditor.org/" target="_blank" rel="noreferrer">Tiled</a>, save as JSON,
        and upload the map, tilesets and images as one <code>.zip</code> (see <code>docs/WORLDS.md</code>).
        Click a world to place it, then set sprites to <b>On world</b>.
      </p>
      <div className="row-wrap">
        <button
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            await onOpenVillage();
            setBusy(false);
          }}
          title="A ready-made town with a helper and neighbours, on your local time and weather"
        >
          <Icon name="sprite" size={14} /> Open the starter village
        </button>
        <button className="primary" disabled={busy} onClick={() => fileRef.current?.click()}>
          <Icon name="plus" size={14} /> Upload Tiled zip
        </button>
        <input
          ref={fileRef}
          type="file"
          accept=".zip,application/zip"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (f) upload(f);
          }}
        />
        <span className="muted small">Sample:</span>
        <button className="linklike" disabled={busy} onClick={() => sample("topdown")}>Top-down</button>
        <button className="linklike" disabled={busy} onClick={() => sample("side")}>Side view</button>
      </div>
      <div className="thumbs">
        {(!worlds || worlds.length === 0) && <p className="empty">No worlds yet — try the starter village.</p>}
        {(worlds || []).map((w) => (
          <div
            key={w.id}
            className="thumb sprite-thumb"
            onClick={() => onAddWorld(w)}
            title={`Add ${w.name} to the scene`}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && e.target === e.currentTarget && onAddWorld(w)}
          >
            <img src={api.worldOverviewUrl(w.id, w.version)} alt={w.name} />
            <span className="thumb-badge">
              {w.w}×{w.h} · {w.view === "side" ? "side" : "top-down"}{w.wrap_x || w.wrap_y ? " · loops" : ""}
            </span>
            <button
              className="thumb-edit"
              title="Delete world"
              aria-label={`Delete ${w.name}`}
              onClick={(e) => {
                e.stopPropagation();
                remove(w);
              }}
            >
              <Icon name="close" size={12} />
            </button>
            <span className="thumb-name">{w.name}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
