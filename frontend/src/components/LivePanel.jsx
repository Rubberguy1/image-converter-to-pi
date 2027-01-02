import React, { useEffect, useRef, useState } from "react";
import { apiUrl, wsUrl } from "../backend.js";
import { watchPanel } from "../live.js";

const connect = () => new WebSocket(wsUrl("/api/display/live"));

// What's on the panel, as it happens, for as long as it can be seen here. `children` are
// shown until the first picture is there. By default that's nothing, or what an older Pi (or
// a proxy that doesn't let WebSockets through) can do: a picture every few seconds.
export default function LivePanel({ className = "panel-preview", alt = "what's on the panel", children }) {
  const box = useRef(null);
  const canvas = useRef(null);
  const [live, setLive] = useState(null); // null: not yet
  const [tries, setTries] = useState(0);

  useEffect(() => {
    let inView = false;
    let stop = null;
    const paint = ({ width, height, pixels }) => {
      const to = canvas.current;
      if (to.width !== width || to.height !== height) {
        Object.assign(to, { width, height });
        box.current.style.setProperty("--panel-aspect", width / height);
      }
      to.getContext("2d").putImageData(new ImageData(pixels, width, height), 0, 0);
      setLive(true);
    };
    const lost = () => {
      setLive((was) => was && false);
      setTries((n) => n + 1);
    };
    const check = () => {
      if (inView && !document.hidden) stop ??= watchPanel(connect, { paint, lost });
      else stop = stop?.() ?? null;
    };
    const observer = new IntersectionObserver((seen) => {
      inView = seen.at(-1).isIntersecting;
      check();
    });
    observer.observe(box.current);
    document.addEventListener("visibilitychange", check);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", check);
      stop?.();
    };
  }, []);

  const older = tries > 0 && <img className={className} src={apiUrl(`/api/display/current?n=${tries}`)} alt={alt} />;
  return (
    <div ref={box} className="live-panel">
      <canvas
        ref={canvas}
        className={`${className} ${live ? "" : "stale"}`}
        hidden={live === null && Boolean(children || older)}
        role="img"
        aria-label={live === false ? `${alt} (connection lost)` : alt}
      />
      {live === null && (children ?? older)}
    </div>
  );
}
