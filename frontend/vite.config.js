import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { gzipSync } from "node:zlib";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, proxy API calls to the FastAPI backend so the browser talks to a
// single origin. Defaults to the local backend (:8000); set VITE_API_TARGET to
// point at a Raspberry Pi instead, e.g.:
//   VITE_API_TARGET=http://raspberrypi.local:8000 npm run dev
// so you get instant frontend HMR while driving the REAL panels on the Pi.
const apiTarget = process.env.VITE_API_TARGET || "http://localhost:8000";

// Leaves a .gz beside each script, style and the engine's drawing code, so the Pi can send a third of the
// bytes without spending any time on compressing (backend/app/precompressed.py).
const precompress = {
  name: "precompress",
  apply: "build",
  writeBundle({ dir }) {
    const assets = join(dir, "assets");
    for (const file of readdirSync(assets).filter((f) => /\.(js|css|svg|wasm)$/.test(f)))
      writeFileSync(join(assets, `${file}.gz`), gzipSync(readFileSync(join(assets, file)), { level: 9 }));
  },
};

export default defineConfig({
  plugins: [react(), precompress],
  server: {
    host: true,
    proxy: {
      // ws: true proxies the WebSockets (/api/stream/ws, /api/display/live) too, so
      // running the dev server on your PC (localhost = a secure context, which
      // screen capture requires) can stream to a real Pi backend.
      "/api": { target: apiTarget, ws: true },
      "/healthz": apiTarget,
    },
  },
  build: {
    outDir: "dist",
  },
});
