import React, { useEffect, useRef } from "react";

// A small pixel-perfect thumbnail of one sheet frame.
export default function FrameThumb({ src, frame, size = 40, flip = false, className = "" }) {
  const ref = useRef(null);
  const { x, y, w, h } = frame || {};
  useEffect(() => {
    const cv = ref.current;
    if (!cv || !src || !w) return;
    // Integer upscale for small frames; shrink (fractionally) big ones so a
    // frame larger than the thumbnail never renders at full size.
    const k = Math.min(size / w, size / h);
    const scale = k >= 1 ? Math.floor(k) : k;
    cv.width = Math.max(1, Math.round(w * scale));
    cv.height = Math.max(1, Math.round(h * scale));
    const ctx = cv.getContext("2d");
    ctx.imageSmoothingEnabled = false;
    if (flip) ctx.setTransform(-1, 0, 0, 1, cv.width, 0);
    ctx.drawImage(src, x, y, w, h, 0, 0, cv.width, cv.height);
  }, [src, x, y, w, h, size, flip]);
  return <canvas ref={ref} className={`frame-thumb ${className}`} aria-hidden="true" />;
}
