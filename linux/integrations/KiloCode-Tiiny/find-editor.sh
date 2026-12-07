#!/bin/sh
# Linux replacement for the macOS editor search: print each VS Code-family CLI on PATH,
# including VSCodium, one per line.
set -eu
for name in code code-insiders cursor codium; do
  command -v "$name" 2>/dev/null || true
done
