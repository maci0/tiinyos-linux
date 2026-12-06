#!/bin/sh
# Stops Goose, puts the user's own Goose configuration back (the bundle's
# rollback.sh), and removes the app and its menu entry.
set -eu
here=$(dirname "$0")
. "$here/goose.sh"
goose_package stop
sh "$here/../rollback.sh"
goose_package remove
