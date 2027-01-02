#!/usr/bin/env bash
# Builds the pretend panel for tests (x86-64 Linux only) as target/virtual-panel.so.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mkdir -p target
${CC:-cc} -O2 -Wall -Wextra -shared -fPIC -o target/virtual-panel.so virtual-panel/virtual-panel.c -ldl -lpthread
