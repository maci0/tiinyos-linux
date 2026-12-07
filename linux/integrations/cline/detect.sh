#!/bin/sh
# Detect Cline only when both the unpacked app and CLI exist.
set -eu
. "$(dirname "$0")/cline.sh"
test -x "$CLINE_APP" && test -x "$CLINE_CLI"
