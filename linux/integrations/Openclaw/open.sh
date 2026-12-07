#!/bin/sh
# Run the OpenClaw bundle's open.sh (stop the old gateway, configure, migrate, start the
# gateway, open the dashboard) with an xdg-open wrapper named `open` on PATH.
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PATH="$here/bin:$PATH" exec sh "$here/../open.sh"
