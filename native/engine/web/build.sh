#!/usr/bin/env bash
# Compiles the drawing code for the web app: frontend/src/engine/draw.wasm. That file is
# kept in git, so that the web app can be built without Rust (on a Pi, in Docker).
#
#   native/engine/web/build.sh           # after a change to draw/ or web/
#   native/engine/web/build.sh --check   # is the one in git made from this source?
#
# Needs rustup. Every computer gets the same file, bit by bit: hence the fixed compiler
# version, and no folder names of this computer in it.
set -euo pipefail

RUST=1.100.1

cd "$(dirname "${BASH_SOURCE[0]}")/.."
OUT=../../frontend/src/engine/draw.wasm

rustup toolchain install "$RUST" --profile minimal --target wasm32-unknown-unknown > /dev/null 2>&1 \
  || rustup run "$RUST" rustc --version > /dev/null  # offline, but it's there
CARGO_HOME="${CARGO_HOME:-$HOME/.cargo}"
export CARGO_HOME RUSTFLAGS="--remap-path-prefix=$CARGO_HOME=cargo --remap-path-prefix=$PWD=engine"
rustup run "$RUST" cargo build --quiet --locked -p pixel-web --profile web \
  --target wasm32-unknown-unknown --target-dir target/web
NEW=target/web/wasm32-unknown-unknown/web/pixel_web.wasm

if [ "${1:-}" = --check ]; then
  cmp "$NEW" "$OUT" || { echo "draw.wasm is out of date: run native/engine/web/build.sh and commit it" >&2; exit 1; }
  echo "draw.wasm matches its source"
else
  mkdir -p "$(dirname "$OUT")"
  cp "$NEW" "$OUT"
  chmod 644 "$OUT"
  echo "$OUT: $(stat -c %s "$OUT") bytes"
fi
