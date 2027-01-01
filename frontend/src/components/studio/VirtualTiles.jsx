import React, { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";

// A list of equal tiles that only mounts the ones in view: a sheet can have
// thousands of frames, and a canvas for each made every edit crawl. One row that
// scrolls sideways, or (wrap) rows that scroll down.
const VirtualTiles = forwardRef(function VirtualTiles(
  { count, tileW, tileH, gap = 4, wrap = false, render, className = "", ...rest },
  ref
) {
  const box = useRef(null);
  const [win, setWin] = useState({ cols: 1, a: 0, b: 0 });
  const sx = tileW + gap;
  const sy = tileH + gap;

  const measure = () => {
    const el = box.current;
    const cols = wrap ? Math.max(1, Math.floor((el.clientWidth + gap) / sx)) : count || 1;
    // Two extra lines either side, so scrolling doesn't flash.
    const a = wrap ? Math.floor(el.scrollTop / sy) * cols - 2 * cols : Math.floor(el.scrollLeft / sx) - 4;
    const b = wrap
      ? Math.ceil((el.scrollTop + el.clientHeight) / sy) * cols + 2 * cols
      : Math.ceil((el.scrollLeft + el.clientWidth) / sx) + 4;
    setWin((w) => (w.cols === cols && w.a === a && w.b === b ? w : { cols, a, b }));
  };
  const measureRef = useRef(measure);
  measureRef.current = measure;
  useEffect(() => {
    const ro = new ResizeObserver(() => measureRef.current());
    ro.observe(box.current);
    return () => ro.disconnect();
  }, []);
  useEffect(() => measureRef.current(), [count, wrap, sx, sy]);

  useImperativeHandle(ref, () => ({
    scrollTo(i) {
      const el = box.current;
      const cols = wrap ? win.cols : count;
      const [pos, size, view, prop] = wrap
        ? [Math.floor(i / cols) * sy, tileH, el.clientHeight, "scrollTop"]
        : [i * sx, tileW, el.clientWidth, "scrollLeft"];
      if (pos < el[prop]) el[prop] = pos;
      else if (pos + size > el[prop] + view) el[prop] = pos + size - view;
    },
  }), [count, wrap, win.cols, sx, sy, tileW, tileH]);

  const { cols } = win;
  const rows = wrap ? Math.ceil(count / cols) : 1;
  const tiles = [];
  for (let i = Math.max(0, win.a); i < Math.min(count, win.b); i++) {
    const style = {
      position: "absolute", width: tileW, height: tileH,
      left: (wrap ? i % cols : i) * sx, top: (wrap ? Math.floor(i / cols) : 0) * sy,
    };
    tiles.push(render(i, style));
  }
  return (
    <div ref={box} className={`vtiles ${wrap ? "wrap" : ""} ${className}`} onScroll={measure} {...rest}>
      <div
        className="vtiles-inner"
        style={{ width: wrap ? undefined : Math.max(0, count * sx - gap), height: Math.max(tileH, rows * sy - gap) }}
      >
        {tiles}
      </div>
    </div>
  );
});
export default VirtualTiles;
