import React from "react";
import Icon from "./Icon.jsx";

const DOINGS = [
  ["wander", "Wander"],
  ["stand", "Stand"],
  ["inside", "Go inside"],
];

// An NPC's day: at each time it walks to a named spot on the map and does
// something there until the next stop (mirrors backend world/routine.py).
export default function RoutineEditor({ stops, places, clips, onChange }) {
  const list = stops || [];
  const set = (i, patch) => onChange(list.map((s, k) => (k === i ? { ...s, ...patch } : s)));
  const add = () => {
    const last = list[list.length - 1];
    const hour = last ? (Number(String(last.at).split(":")[0]) + 2) % 24 : 8;
    onChange([...list, { at: `${String(hour).padStart(2, "0")}:00`, spot: places[0], do: "wander" }]);
  };

  return (
    <div className="control">
      <label>Daily routine</label>
      {!places.length ? (
        <p className="field-hint">This map has no named spots. Add named points in Tiled to give people places to go.</p>
      ) : (
        <>
          <div className="trigger-list">
            {list.map((s, i) => (
              <div className="trigger-row" key={i}>
                <div className="trigger-main">
                  <div className="row2">
                    <input type="time" value={s.at || ""} onChange={(e) => e.target.value && set(i, { at: e.target.value })} aria-label={`Stop ${i + 1} time`} />
                    <select value={s.spot || ""} onChange={(e) => set(i, { spot: e.target.value })} aria-label={`Stop ${i + 1} place`}>
                      {!places.includes(s.spot) && <option value={s.spot || ""}>{s.spot ? `${s.spot} (not on this map)` : "— pick —"}</option>}
                      {places.map((n) => <option key={n} value={n}>{n}</option>)}
                    </select>
                  </div>
                  <div className="row2">
                    <select value={s.do || "wander"} onChange={(e) => set(i, { do: e.target.value })} aria-label={`Stop ${i + 1} activity`}>
                      {DOINGS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                    </select>
                    {s.do !== "inside" && (
                      <select value={s.clip || ""} onChange={(e) => set(i, { clip: e.target.value })} aria-label={`Stop ${i + 1} animation`}>
                        <option value="">Usual idle</option>
                        {(clips || []).map((n) => <option key={n} value={n}>{n}</option>)}
                      </select>
                    )}
                  </div>
                </div>
                <button className="tiny-x" onClick={() => onChange(list.filter((_, k) => k !== i))} aria-label={`Remove stop ${i + 1}`}>×</button>
              </div>
            ))}
          </div>
          <button className="linklike" onClick={add}><Icon name="plus" size={12} /> Add a stop</button>
          <p className="field-hint">
            {list.length
              ? "Each stop lasts until the next one, past midnight too. Someone indoors is hidden, but the star steps out to tell you things."
              : "With no stops it stays around its start point. Add some and it follows a day, on your local time."}
          </p>
        </>
      )}
    </div>
  );
}
