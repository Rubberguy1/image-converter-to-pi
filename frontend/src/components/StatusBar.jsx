import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import PanelButtons from "./PanelButtons.jsx";
import RangeInput from "./RangeInput.jsx";

export default function StatusBar({ status, onChanged, onToast }) {
  const [brightness, setBrightness] = useState(status.matrix.brightness);

  useEffect(() => {
    setBrightness(status.matrix.brightness);
  }, [status.matrix.brightness]);

  async function commitBrightness(value) {
    try {
      await api.setBrightness(value);
      onChanged();
    } catch (e) {
      onToast(`Error: ${e.message}`, true);
    }
  }

  const showing = status.now_showing;
  const problem = status.matrix.engine?.problem;

  return (
    <div className="statusbar">
      <div className="status-left">
        <span className={`dot ${problem ? "emulator" : status.matrix.backend}`} />
        <span>
          {status.matrix.width}×{status.matrix.height} ·{" "}
          {status.matrix.backend === "emulator" ? "Emulator" : "Panel"}
        </span>
        {problem && <span className="err" title={problem}>⚠ No panel</span>}
        <span className="now">
          {showing.source === "idle"
            ? "Idle"
            : `${showing.source === "music" ? "🎵 " : ""}${
                showing.source === "live" ? "🖥️ " : ""
              }${showing.label}`}
        </span>
      </div>

      <div className="status-right">
        <label>Brightness</label>
        <RangeInput
          min="0"
          max="100"
          value={brightness}
          onChange={(e) => setBrightness(Number(e.target.value))}
          onMouseUp={(e) => commitBrightness(Number(e.target.value))}
          onTouchEnd={(e) => commitBrightness(Number(e.target.value))}
        />
        <span className="val">{brightness}%</span>
        <PanelButtons status={status} onChanged={onChanged} onToast={onToast} />
      </div>
    </div>
  );
}
