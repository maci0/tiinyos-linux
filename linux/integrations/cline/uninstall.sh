#!/bin/sh
# Stop Cline, restore the user's provider and UI settings, and remove the app and menu
# entry.
set -eu
. "$(dirname "$0")/cline.sh"
stop_cline
node_action restore
frontend_action restore
cline_package remove
