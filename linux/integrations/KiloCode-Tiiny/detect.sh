#!/bin/sh
# Exit 0 if any VS Code-family editor, including VSCodium (~/.vscode-oss), has KiloCode
# installed. Read extension directories directly and exclude extensions pending removal
# in .obsolete.
set -eu
for dir in "$HOME/.vscode/extensions" "$HOME/.vscode-insiders/extensions" \
  "$HOME/.cursor/extensions" "$HOME/.vscode-oss/extensions"; do
  for found in "$dir"/kilocode.kilo-code-*; do
    [ -d "$found" ] || continue
    if [ -f "$dir/.obsolete" ] && grep -Fq "\"$(basename "$found")\"" "$dir/.obsolete"; then
      continue
    fi
    exit 0
  done
done
exit 1
