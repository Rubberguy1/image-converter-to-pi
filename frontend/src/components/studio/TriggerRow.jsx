import React from "react";
import { EVENT_LABELS, TRIGGER_EVENTS } from "./spriteGeom.js";

const OPS = ["<", "<=", ">", ">=", "==", "!="];

// One trigger rule: which event, which animation, and the event's parameters.
export default function TriggerRow({ t, clips, onChange, onRemove }) {
  const setParam = (p) => onChange({ params: { ...(t.params || {}), ...p } });
  const none = t.event === "track" ? "— same as music —" : t.event === "say" ? "— same as notification —" : "— keep idle —";
  return (
    <div className="trigger-row">
      <div className="trigger-main">
        <div className="row2">
          <select value={t.event} onChange={(e) => onChange({ event: e.target.value })} aria-label="Event">
            {TRIGGER_EVENTS.map((ev) => (
              <option key={ev} value={ev}>{EVENT_LABELS[ev]}</option>
            ))}
          </select>
          <select value={t.clip || ""} onChange={(e) => onChange({ clip: e.target.value })} aria-label="Animation">
            <option value="">{none}</option>
            {(clips || []).map((n) => (
              <option key={n} value={n}>{n}</option>
            ))}
          </select>
        </div>
        {t.event === "track" && (
          <label className="inline-field">
            for <input type="number" min="1" max="60" value={t.params?.seconds ?? 6} onChange={(e) => setParam({ seconds: Number(e.target.value) || 6 })} /> s after a track starts
          </label>
        )}
        {t.event === "value" && (
          <div className="row3">
            <input type="text" placeholder="value name" value={t.params?.name ?? ""} onChange={(e) => setParam({ name: e.target.value })} aria-label="Value name" />
            <select value={t.params?.op ?? "<"} onChange={(e) => setParam({ op: e.target.value })} aria-label="Comparison">
              {OPS.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
            <input type="text" placeholder="threshold" value={t.params?.value ?? ""} onChange={(e) => setParam({ value: e.target.value })} aria-label="Threshold" />
          </div>
        )}
        {t.event === "time" && (
          <div className="row2">
            <label className="inline-field">from <input type="time" value={t.params?.from ?? "23:00"} onChange={(e) => setParam({ from: e.target.value })} /></label>
            <label className="inline-field">to <input type="time" value={t.params?.to ?? "07:00"} onChange={(e) => setParam({ to: e.target.value })} /></label>
          </div>
        )}
      </div>
      <button className="tiny-x" onClick={onRemove} aria-label="Remove trigger">×</button>
    </div>
  );
}

export function defaultParams(event) {
  if (event === "track") return { seconds: 6 };
  if (event === "value") return { name: "battery", op: "<", value: 20 };
  if (event === "time") return { from: "23:00", to: "07:00" };
  return {};
}
