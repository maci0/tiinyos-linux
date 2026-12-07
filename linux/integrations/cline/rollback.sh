#!/bin/sh
# Revert settings changed by a failed install or update.
set -eu
. "$(dirname "$0")/cline.sh"
stop_cline
node_action rollback
frontend_action rollback
