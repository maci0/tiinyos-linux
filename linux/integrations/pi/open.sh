#!/bin/sh
# The bundle's runtime.js prepares the managed Pi installation. Run its printed command
# line in a terminal.
set -eu
here=$(dirname "$0")
runtime="$here/../runtime.js"
ELECTRON_RUN_AS_NODE=1 "$TIINY_NODE_EXECUTABLE" "$runtime" migrate
command=$(ELECTRON_RUN_AS_NODE=1 "$TIINY_NODE_EXECUTABLE" "$runtime" command)
. "$here/terminal.sh"
run_in_terminal sh -c "$command"
