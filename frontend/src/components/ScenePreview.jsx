import React, { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { api } from "../api.js";
import { loadEngine } from "../engine/load.js";
import { Preview } from "../engine/preview.js";

// A preview of `scene` for <ScenePreview>, kept up to date with it.
export function usePreview(scene, { ready = true, selected = null, music = false, live = false } = {}) {
  const [preview] = useState(() => new Preview(api, loadEngine));
  useEffect(() => {
    if (ready) preview.show(scene, { selected, music, live });
  }, [preview, scene, ready, selected, music, live]);
  return preview;
}

function Playing({ preview, player, alt, className }) {
  const ref = useRef(null);
  useEffect(() => {
    const canvas = ref.current;
    const context = canvas.getContext("2d");
    let shown = -1;
    let frame = 0;
    let timer = 0;
    const next = () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      frame = requestAnimationFrame(step);
    };
    const step = (time) => {
      const now = time / 1000;
      try {
        player.play(now);
      } catch (error) {
        preview.broke(error);
        return;
      }
      if (player.drawn !== shown) {
        const { width, height } = player;
        if (canvas.width !== width || canvas.height !== height) Object.assign(canvas, { width, height });
        context.putImageData(new ImageData(player.pixels, width, height), 0, 0);
        shown = player.drawn;
      }
      const wait = (player.due - now) * 1000;
      if (wait < 50) next();
      else if (wait < Infinity) timer = setTimeout(next, wait - 20); // a clock: no need to look 60 times a second
    };
    const unwatch = player.watch(next);
    next();
    return () => {
      unwatch();
      cancelAnimationFrame(frame);
      clearTimeout(timer);
    };
  }, [preview, player]);
  return <canvas ref={ref} className={className} role="img" aria-label={alt} />;
}

export default function ScenePreview({ preview, alt, className, empty = null }) {
  const { player, url } = useSyncExternalStore(preview.subscribe, preview.get);
  if (player) return <Playing preview={preview} player={player} alt={alt} className={className} />;
  return url ? <img src={url} alt={alt} className={className} /> : empty;
}
