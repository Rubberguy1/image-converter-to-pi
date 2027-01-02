#!/usr/bin/env bash
# Installs the web app that GitHub already built for this exact version, so the Pi
# doesn't need Node or minutes of building. Used by install-pi.sh and update.sh.
#
#   bash deploy/get-ui.sh        # exit code 1: nothing usable, build it instead
#
# It comes from the "ui" release of the repository this checkout was cloned from
# (.github/workflows/ui.yml), named after the contents of frontend/. A version that
# isn't there (a fork without Actions, a branch, a push from a minute ago, local
# edits) just means building it here.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
GIT="git -c safe.directory=$PWD"

# (npm rewrites package-lock.json by itself; that's no edit.)
[ -z "$($GIT status --porcelain -- frontend ':!frontend/package-lock.json' 2>/dev/null)" ] || { echo "   local changes in frontend/, so no ready-made web app"; exit 1; }
VERSION="$($GIT rev-parse HEAD:frontend 2>/dev/null)" || exit 1
REPO="$($GIT remote get-url origin 2>/dev/null \
  | sed -nE 's#^(https://([^/@]*@)?github\.com/|(ssh://)?git@github\.com[:/])([^/]+/[^/]+)/?$#\4#p' | sed 's/\.git$//')"
[ -n "$REPO" ] || exit 1

NEW="$(mktemp -d frontend/.dist-new.XXXXXX)"
trap 'rm -rf "$NEW"' EXIT
URL="https://github.com/$REPO/releases/download/ui/$VERSION.tar.gz"
if ! curl -fsSL --connect-timeout 10 --max-time 180 -o "$NEW/ui.tar.gz" "$URL" 2>/dev/null \
  || ! mkdir "$NEW/dist" || ! tar -xzf "$NEW/ui.tar.gz" -C "$NEW/dist" --no-same-owner \
  || [ ! -s "$NEW/dist/index.html" ]; then
  echo "   no ready-made web app for this version"
  exit 1
fi

echo "$VERSION" > "$NEW/dist/.version"
if [ -e frontend/dist ]; then mv frontend/dist "$NEW/old"; fi
mv "$NEW/dist" frontend/dist
echo "   installed the ready-made web app"
