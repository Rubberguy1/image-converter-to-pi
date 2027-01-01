// Decoded sheet images, shared by everything in the studio. A sheet's file never
// changes once uploaded, so it is downloaded once per session, however often the
// sprite is saved.
import { useEffect, useState } from "react";
import { api } from "../../api.js";
import { keyPixels } from "./spriteGeom.js";

const MAX_PIXELS = 48e6; // about 190 MB decoded; the least recently used go first
const cache = new Map(); // "sprite/sheet" → { promise, px, transparent, canvas }

function load(spriteId, sheetId) {
  const id = `${spriteId}/${sheetId}`;
  let e = cache.get(id);
  if (e) cache.delete(id); // re-added below as the most recent
  else {
    e = { px: 0, transparent: null, canvas: null };
    e.promise = new Promise((resolve, reject) => {
      const im = new Image();
      im.crossOrigin = "anonymous";
      im.onload = () => {
        e.px = im.naturalWidth * im.naturalHeight;
        resolve(im);
      };
      im.onerror = () => {
        cache.delete(id); // let a later visit try again
        reject(new Error("could not load the sheet image"));
      };
      im.src = api.spriteSheetImageUrl(spriteId, sheetId);
    });
  }
  cache.set(id, e);
  let total = [...cache.values()].reduce((a, x) => a + x.px, 0);
  for (const [k, x] of cache) {
    if (total <= MAX_PIXELS || k.startsWith(`${spriteId}/`)) continue; // never the sprite in use
    total -= x.px;
    cache.delete(k);
  }
  return e;
}

export function dropSheets(spriteId) {
  for (const k of [...cache.keys()]) if (k.startsWith(`${spriteId}/`)) cache.delete(k);
}

let scratch = null; // one CPU-side canvas for reading pixels back
function keyed(im, transparent) {
  const w = im.naturalWidth;
  const h = im.naturalHeight;
  const out = document.createElement("canvas");
  out.width = w;
  out.height = h;
  const ctx = out.getContext("2d");
  if (transparent === "none") {
    ctx.drawImage(im, 0, 0);
    return out;
  }
  if (!scratch) scratch = document.createElement("canvas");
  scratch.width = w;
  scratch.height = h;
  const sctx = scratch.getContext("2d", { willReadFrequently: true });
  sctx.drawImage(im, 0, 0);
  try {
    const data = sctx.getImageData(0, 0, w, h);
    keyPixels(data.data, transparent);
    ctx.putImageData(data, 0, 0);
  } catch {
    ctx.drawImage(im, 0, 0); // cross-origin without CORS: can't read pixels, show it raw
  }
  scratch.width = scratch.height = 0; // give the memory back
  return out;
}

// { sheetId: canvas } for a sprite's sheets with its transparency rule applied.
// The previous picture stays up while a new key colour is worked out.
export function useSheets(spriteId, sheets, transparent, onError) {
  const [state, setState] = useState({ spriteId: null, srcs: {} });
  const ids = (sheets || []).map((s) => s.id).join(",");
  useEffect(() => {
    if (!spriteId || !ids) return undefined;
    let alive = true;
    const put = (sid, canvas) =>
      setState((st) => {
        const srcs = st.spriteId === spriteId ? st.srcs : {};
        return srcs[sid] === canvas ? st : { spriteId, srcs: { ...srcs, [sid]: canvas } };
      });
    // One frame's delay, so dragging in a colour picker keys at most once per frame.
    const raf = requestAnimationFrame(() => {
      for (const sid of ids.split(",")) {
        const e = load(spriteId, sid);
        e.promise.then((im) => {
          if (!alive) return;
          if (e.transparent !== transparent) {
            e.canvas = keyed(im, transparent);
            e.transparent = transparent;
          }
          put(sid, e.canvas);
        }).catch((err) => alive && onError && onError(err));
      }
    });
    return () => {
      alive = false;
      cancelAnimationFrame(raf);
    };
  }, [spriteId, ids, transparent, onError]);
  return state.spriteId === spriteId ? state.srcs : NONE;
}
const NONE = {};
