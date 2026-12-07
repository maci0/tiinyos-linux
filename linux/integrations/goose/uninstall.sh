#!/bin/sh
# Stop Goose, restore the user's configuration with the bundle's rollback.sh, and remove
# the app and menu entry.
set -eu
here=$(dirname "$0")
. "$here/goose.sh"
goose_package stop
sh "$here/../rollback.sh"
goose_package remove
