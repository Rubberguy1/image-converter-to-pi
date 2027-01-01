import wasm from "./draw.wasm?url";

let module = null;

/** The engine's drawing code, downloaded once and only when a preview needs it. Null if
 *  this browser can't run it. */
export function loadEngine() {
  if (typeof WebAssembly !== "object") return Promise.resolve(null);
  module ??= fetch(wasm)
    .then((answer) => {
      if (!answer.ok) throw new Error(`draw.wasm: ${answer.status}`);
      return answer.arrayBuffer();
    })
    .then((bytes) => WebAssembly.compile(bytes))
    .catch((error) => {
      if (error instanceof WebAssembly.CompileError) return null;
      module = null; // the next preview tries again
      throw error;
    });
  return module;
}
