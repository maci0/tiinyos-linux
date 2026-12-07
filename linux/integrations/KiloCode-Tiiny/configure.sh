#!/bin/sh
# The bundle's configure.js writes the Tiiny provider to Kilo's config.
# editor-settings.js selects its default model in each editor. Kilo Code 7
# starts chats on its own gateway unless kilo-code.new.model.* overrides it.
set -eu
here=$(dirname "$0")
ELECTRON_RUN_AS_NODE=1 "$TIINY_NODE_EXECUTABLE" "$here/../extension/configure.js"
ELECTRON_RUN_AS_NODE=1 "$TIINY_NODE_EXECUTABLE" "$here/editor-settings.js"
