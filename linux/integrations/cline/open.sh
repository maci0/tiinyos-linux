#!/bin/sh
# Apply Tiiny settings, then launch Cline detached from TiinyOS.
set -eu
. "$(dirname "$0")/cline.sh"
sh "$HERE/configure.sh"
start_cline
