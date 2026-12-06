#!/bin/sh
# Configure the provider and WebKit preferences while Cline is stopped.
set -eu
. "$(dirname "$0")/cline.sh"
stop_cline
node_action configure
frontend_action configure
cline_env "$CLINE_CLI" hub ensure --json --cwd "$HOME" >/dev/null
