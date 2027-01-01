#!/usr/bin/env bash
# Puts the engine (native/engine) for this exact version in native/engine/dist: the one
# GitHub built, or else one built here if Rust is installed. Used by use-engine.sh and
# update.sh.
#
#   bash deploy/get-engine.sh    # exit code 1: couldn't get it, whatever was there stays
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
GIT="git -c safe.directory=$PWD"
DIST=native/engine/dist

case "$(dpkg --print-architecture 2>/dev/null || true)-$(uname -m)" in
  arm64-*) ARCH=arm64 ;;
  armhf-armv6l) echo "   the engine needs a Pi 2 or newer" >&2; exit 1 ;;
  armhf-*) ARCH=armhf ;;
  *) echo "   the engine only comes ready-made for a Raspberry Pi" >&2; exit 1 ;;
esac

VERSION="$($GIT rev-parse HEAD:native/engine)" || exit 1
EDITED="$($GIT status --porcelain -- native/engine)"
if [ -z "$EDITED" ] && [ "$(cat $DIST/.version 2>/dev/null)" = "$VERSION" ]; then
  exit 0
fi

NEW="$(mktemp -d native/engine/.dist-new.XXXXXX)"
trap 'rm -rf "$NEW"' EXIT
mkdir "$NEW/dist"

download() {
  local repo
  [ -z "$EDITED" ] || return 1
  repo="$($GIT remote get-url origin 2>/dev/null \
    | sed -nE 's#^(https://([^/@]*@)?github\.com/|(ssh://)?git@github\.com[:/])([^/]+/[^/]+)/?$#\4#p' | sed 's/\.git$//')"
  [ -n "$repo" ] || return 1
  curl -fsSL --connect-timeout 10 --max-time 180 -o "$NEW/engine.tar.gz" \
    "https://github.com/$repo/releases/download/engine/$VERSION-$ARCH.tar.gz" 2>/dev/null || return 1
  tar -xzf "$NEW/engine.tar.gz" -C "$NEW/dist" --no-same-owner 2>/dev/null
}

build() {
  command -v cargo >/dev/null 2>&1 || return 1
  echo "   building the engine here; this takes a while on a Pi"
  bash native/engine/fetch-library.sh || return 1
  (cd native/engine && cargo build --release --locked -p pixel-engine --features hardware) || return 1
  cp native/engine/target/release/pixel-engine "$NEW/dist/"
}

if ! download; then
  echo "   no ready-made engine for this version"
  if ! build; then
    echo "   and it can't be built here (that needs Rust: https://rustup.rs)"
    exit 1
  fi
fi
# The wrong kind of program, or half of one, must not replace one that works.
if ! chmod 755 "$NEW/dist/pixel-engine" || ! "$NEW/dist/pixel-engine" --version > "$NEW/says" 2>&1; then
  echo "   the new engine doesn't run on this Pi: $(head -c 200 "$NEW/says" 2>/dev/null)"
  exit 1
fi

echo "$VERSION${EDITED:+-edited}" > "$NEW/dist/.version"
if [ -e "$DIST" ]; then mv "$DIST" "$NEW/old"; fi
mv "$NEW/dist" "$DIST"
echo "   installed $(cat "$NEW/says")"
