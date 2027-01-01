import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { layerLabel } from "./SceneSidebar.jsx";

const look = (w) => w && JSON.stringify([w.type, w.x, w.y, w.color, w.size, w.align, Boolean(w.hidden), w.config]);

// What is in one version, and which of it the other doesn't have like this.
function Contents({ of: { widgets }, other, label }) {
  const own = widgets.filter((w) => look(w) !== look(other.widgets.find((o) => o.id === w.id)));
  return (
    <>
      {widgets.length === 1 ? "1 item" : `${widgets.length} items`}
      {own.length > 0 && <span className="conflict-own">Different: {own.map(label).join(", ")}</span>}
    </>
  );
}

// Asked when a save finds that another device has changed the scene on the Pi
// since it was fetched here: which of the two stays?
export default function SceneConflict({ sc, media, sprites }) {
  const label = (w) => layerLabel(w, media, sprites);
  const theirs = sc.conflict.scene;
  const [theirUrl, setTheirUrl] = useState(null);

  useEffect(() => {
    let url;
    let gone = false;
    api.scenePreviewUrl(theirs).then(
      (u) => {
        url = u;
        gone ? URL.revokeObjectURL(u) : setTheirUrl(u);
      },
      () => {}
    );
    return () => {
      gone = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [theirs]);

  useEffect(() => {
    const key = (e) => e.key === "Escape" && sc.decideLater();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [sc.decideLater]);

  return (
    <div className="modal-backdrop">
      <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby="conflict-title" aria-describedby="conflict-text">
        <div className="modal-head">
          <h2 id="conflict-title">Changed on another device</h2>
        </div>
        <p className="modal-sub" id="conflict-text">
          Another device saved this scene while you were editing it. Nothing of yours is on the Pi yet.
        </p>
        <div className="conflict-versions">
          <figure>
            {theirUrl ? <img src={theirUrl} alt="The scene on the Pi" /> : <div className="placeholder">…</div>}
            <figcaption><b>On the Pi</b> <Contents of={theirs} other={sc.scene} label={label} /></figcaption>
          </figure>
          <figure>
            {sc.previewUrl ? <img src={sc.previewUrl} alt="Your version of the scene" /> : <div className="placeholder">…</div>}
            <figcaption><b>Yours</b> <Contents of={sc.scene} other={theirs} label={label} /></figcaption>
          </figure>
        </div>
        <p className="field-hint">
          Replacing the Pi's version can't be undone. If you use the Pi's version, Undo brings yours back.
        </p>
        <div className="modal-actions conflict-actions">
          <button onClick={sc.decideLater}>Keep editing</button>
          <button onClick={sc.takeTheirs} autoFocus>Use the Pi's</button>
          <button className="primary" onClick={sc.keepMine}>Replace with mine</button>
        </div>
      </div>
    </div>
  );
}
