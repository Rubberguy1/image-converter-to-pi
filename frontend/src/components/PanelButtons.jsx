import React, { useState } from "react";
import Icon from "./Icon.jsx";
import { api } from "../api.js";

// Clear blanks the panel for good (the active scene is switched off); Sleep
// only darkens it, and Wake brings back what was showing.
export default function PanelButtons({ status, onChanged, onToast }) {
  const [busy, setBusy] = useState(false);
  const { source } = status.now_showing;
  const asleep = source === "off";

  async function run(call, done) {
    setBusy(true);
    try {
      await call();
      if (done) onToast(done);
    } catch (e) {
      onToast(`Error: ${e.message}`, true);
    } finally {
      await onChanged();
      setBusy(false);
    }
  }

  return (
    <>
      <button
        disabled={busy}
        title="Blank the panel and turn the scene off"
        onClick={() => run(api.stop, source === "live" && "Screen mirroring is still running. Stop it where it was started.")}
      >
        <Icon name="stop" size={14} /> Clear
      </button>
      <button
        disabled={busy}
        title={asleep ? "Show again what was on the panel" : "Darken the panel until you wake it"}
        onClick={() => run(asleep ? api.wake : api.sleep)}
      >
        <Icon name={asleep ? "power" : "moon"} size={14} /> {asleep ? "Wake" : "Sleep"}
      </button>
    </>
  );
}
