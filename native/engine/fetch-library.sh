#!/usr/bin/env bash
# Gets the source of the matrix library that the "hardware" build needs, always the
# same version. It isn't kept in this repository because it's under another license
# (GPL-2.0-or-later).
set -euo pipefail

VERSION=5bc51c38522523927aa09264ca21fe67c809b9f3
cd "$(dirname "${BASH_SOURCE[0]}")"
DIR=vendor/rpi-rgb-led-matrix

if [ "$(git -C "$DIR" rev-parse HEAD 2>/dev/null)" = "$VERSION" ] && [ -f "$DIR/lib/led-matrix.cc" ]; then
  exit 0
fi
rm -rf "$DIR"
git init -q "$DIR"
git -C "$DIR" fetch -q --depth 1 https://github.com/hzeller/rpi-rgb-led-matrix.git "$VERSION"
git -C "$DIR" checkout -q --detach FETCH_HEAD
echo "matrix library $VERSION is in native/engine/$DIR"
