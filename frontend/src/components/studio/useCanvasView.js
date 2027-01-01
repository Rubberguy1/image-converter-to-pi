import { useCallback, useEffect, useRef, useState } from "react";

const MIN_ZOOM = 0.05;
const MAX_ZOOM = 32;

// A zoomable, pannable canvas over `contentW × contentH` sheet pixels: wheel and
// trackpad zoom, two-finger pinch/pan, middle-, right- or Space-drag to pan.
//
// Zoom and pan live in a ref and are painted straight to the canvas, at most
// once per display frame; React only hears about the zoom label. `draw(ctx,
// view)` gets view = {zoom, x, y, w, h}: x/y is the sheet point at the top-left,
// w/h the canvas size in CSS pixels.
export default function useCanvasView({ contentW, contentH, fitKey, margin = 24, draw }) {
  const wrapRef = useRef(null);
  const cvRef = useRef(null);
  const view = useRef({ zoom: 1, x: 0, y: 0, w: 0, h: 0 });
  const [zoomPct, setZoomPct] = useState(100);
  const [panning, setPanning] = useState(false); // Space held or a pan under way: cursor only
  const touched = useRef(false); // the user zoomed/panned: stop refitting on resize
  const space = useRef(false);
  const pointers = useRef(new Map());
  const gesture = useRef(null); // null | {kind: "pan", sx, sy, x, y} | {kind: "pinch", ...}
  const drawRef = useRef(draw);
  drawRef.current = draw;
  const dims = useRef({});
  dims.current = { contentW, contentH, margin };

  const raf = useRef(0);
  const requestDraw = useCallback(() => {
    if (raf.current) return;
    raf.current = requestAnimationFrame(() => {
      raf.current = 0;
      const cv = cvRef.current;
      const v = view.current;
      if (!cv || !v.w || !v.h) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.round(v.w * dpr);
      const h = Math.round(v.h * dpr);
      // Assigning a canvas size reallocates it, even to the same value.
      if (cv.width !== w) cv.width = w;
      if (cv.height !== h) cv.height = h;
      const ctx = cv.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, v.w, v.h);
      drawRef.current(ctx, v);
    });
  }, []);
  useEffect(() => () => {
    cancelAnimationFrame(raf.current);
    raf.current = 0; // StrictMode remounts: a stale id would block every later draw
  }, []);
  // Anything the caller's draw depends on changed.
  useEffect(requestDraw, [draw, requestDraw]);

  const setView = useCallback((v) => {
    Object.assign(view.current, v);
    if (v.zoom) setZoomPct(Math.round(v.zoom * 100));
    requestDraw();
  }, [requestDraw]);

  const fit = useCallback(() => {
    const { w, h } = view.current;
    const { contentW: cw, contentH: ch, margin: m } = dims.current;
    if (!w || !h || !cw || !ch) return;
    touched.current = false;
    const k = Math.min((w - m) / cw, (h - m) / ch);
    const zoom = k >= 1 ? Math.min(MAX_ZOOM, Math.floor(k)) : Math.max(MIN_ZOOM, k);
    setView({ zoom, x: (cw - w / zoom) / 2, y: (ch - h / zoom) / 2 });
  }, [setView]);

  // Zoom keeping the sheet point under (sx, sy) where it is (default: the centre).
  const zoomTo = useCallback((zoom, sx, sy) => {
    const v = view.current;
    const nz = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, zoom));
    if (nz === v.zoom) return;
    const cx = sx ?? v.w / 2;
    const cy = sy ?? v.h / 2;
    touched.current = true;
    setView({ zoom: nz, x: v.x + cx / v.zoom - cx / nz, y: v.y + cy / v.zoom - cy / nz });
  }, [setView]);
  const zoomBy = useCallback((f, sx, sy) => zoomTo(view.current.zoom * f, sx, sy), [zoomTo]);

  useEffect(() => {
    const el = wrapRef.current;
    const measure = () => {
      Object.assign(view.current, { w: el.clientWidth, h: el.clientHeight });
      if (touched.current) requestDraw();
      else fit();
    };
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    measure();
    return () => ro.disconnect();
  }, [fit, requestDraw]);
  // Fit when a different sheet is shown — not when the same one is redrawn.
  useEffect(fit, [fitKey, contentW, contentH, fit]);

  const at = useCallback((e) => {
    const r = cvRef.current.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  }, []);
  const toSheet = useCallback((sx, sy) => {
    const v = view.current;
    return [sx / v.zoom + v.x, sy / v.zoom + v.y];
  }, []);

  useEffect(() => {
    const cv = cvRef.current;
    // Non-passive, to stop the page from scrolling or zooming.
    const onWheel = (e) => {
      e.preventDefault();
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
      const d = Math.max(-240, Math.min(240, e.deltaY * unit));
      // Proportional, so a trackpad's many small events don't race to the limit.
      // A pinch arrives as ctrl+wheel with much smaller steps.
      zoomBy(Math.exp(-d * (e.ctrlKey ? 0.01 : 0.002)), ...at(e));
    };
    const key = (e) => {
      if (e.code !== "Space") return;
      if (e.type === "keydown") {
        if (document.activeElement !== cv) return;
        e.preventDefault();
      }
      space.current = e.type === "keydown";
      setPanning(space.current);
    };
    const blur = () => {
      space.current = false;
      setPanning(false);
    };
    cv.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("keydown", key);
    window.addEventListener("keyup", key);
    window.addEventListener("blur", blur);
    return () => {
      cv.removeEventListener("wheel", onWheel);
      window.removeEventListener("keydown", key);
      window.removeEventListener("keyup", key);
      window.removeEventListener("blur", blur);
    };
  }, [at, zoomBy]);

  const startPan = useCallback((e) => {
    const [sx, sy] = at(e);
    gesture.current = { kind: "pan", sx, sy, x: view.current.x, y: view.current.y };
    setPanning(true);
  }, [at]);
  const pinchState = () => {
    const [[ax, ay], [bx, by]] = [...pointers.current.values()];
    return { d: Math.max(1, Math.hypot(ax - bx, ay - by)), mx: (ax + bx) / 2, my: (ay + by) / 2 };
  };

  // Each returns true when the view handled the event, false when it's the tool's.
  const down = useCallback((e) => {
    cvRef.current.setPointerCapture(e.pointerId);
    pointers.current.set(e.pointerId, at(e));
    if (pointers.current.size === 2) {
      gesture.current = { kind: "pinch", ...pinchState() };
      return true;
    }
    if (e.button === 1 || e.button === 2 || space.current) {
      e.preventDefault();
      startPan(e);
      return true;
    }
    return false;
  }, [at, startPan]);
  const move = useCallback((e) => {
    if (pointers.current.has(e.pointerId)) pointers.current.set(e.pointerId, at(e));
    const g = gesture.current;
    if (!g) return false;
    const v = view.current;
    touched.current = true;
    if (g.kind === "pan") {
      const [sx, sy] = at(e);
      setView({ x: g.x - (sx - g.sx) / v.zoom, y: g.y - (sy - g.sy) / v.zoom });
    } else if (pointers.current.size >= 2) {
      const p = pinchState();
      zoomTo(v.zoom * (p.d / g.d), g.mx, g.my);
      setView({ x: v.x - (p.mx - g.mx) / v.zoom, y: v.y - (p.my - g.my) / v.zoom });
      Object.assign(g, p);
    }
    return true;
  }, [at, setView, zoomTo]);
  const up = useCallback((e) => {
    pointers.current.delete(e.pointerId);
    if (!gesture.current) return false;
    // After a pinch, wait for every finger to lift before a tool can start.
    if (!pointers.current.size) {
      gesture.current = null;
      setPanning(space.current);
    }
    return true;
  }, []);

  return { wrapRef, cvRef, view, zoomPct, panning, requestDraw, fit, zoomBy, zoomTo, at, toSheet, down, move, up, startPan };
}

// Transparency checker behind a sheet, as one pattern fill clipped to the view.
let checkerTile = null;
export function fillChecker(ctx, x, y, w, h, viewW, viewH) {
  const x0 = Math.max(0, x);
  const y0 = Math.max(0, y);
  const x1 = Math.min(viewW, x + w);
  const y1 = Math.min(viewH, y + h);
  if (x1 <= x0 || y1 <= y0) return;
  if (!checkerTile) {
    checkerTile = document.createElement("canvas");
    checkerTile.width = checkerTile.height = 16;
    const g = checkerTile.getContext("2d");
    g.fillStyle = "#141824";
    g.fillRect(0, 0, 16, 16);
    g.fillStyle = "#1e2432";
    g.fillRect(8, 0, 8, 8);
    g.fillRect(0, 8, 8, 8);
  }
  ctx.fillStyle = ctx.createPattern(checkerTile, "repeat");
  ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
}

// The sheet itself: checker, image, outline.
export function drawSheet(ctx, v, src, sheetW, sheetH) {
  const ox = -v.x * v.zoom;
  const oy = -v.y * v.zoom;
  const w = sheetW * v.zoom;
  const h = sheetH * v.zoom;
  fillChecker(ctx, ox, oy, w, h, v.w, v.h);
  if (src) {
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(src, ox, oy, w, h);
  }
  ctx.strokeStyle = "#2b3242";
  ctx.lineWidth = 1;
  ctx.strokeRect(Math.round(ox) + 0.5, Math.round(oy) + 0.5, Math.round(w), Math.round(h));
}

// The columns and rows of a region that are inside the view: [c0, c1, r0, r1].
export function visibleTiles(reg, v) {
  const range = (start, cell, gap, count, from, size) => {
    const step = cell + (gap | 0);
    return [
      Math.max(0, Math.floor((from - start - cell) / step) + 1),
      Math.min(count - 1, Math.floor((from + size / v.zoom - start) / step)),
    ];
  };
  return [
    ...range(reg.x, reg.w, reg.gap_x, Math.max(1, reg.cols | 0), v.x, v.w),
    ...range(reg.y, reg.h, reg.gap_y, Math.max(1, reg.rows | 0), v.y, v.h),
  ];
}
