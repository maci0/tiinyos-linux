#!/bin/sh
# An unpacked app indicates an installed Goose.
set -eu
. "$(dirname "$0")/goose.sh"
test -x "$GOOSE_BINARY"
