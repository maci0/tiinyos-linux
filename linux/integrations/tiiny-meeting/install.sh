#!/bin/sh
# Install the publisher's shared app with the matching Linux Electron and SQLite ABI.
set -eu
stage=$1
archive=$2
(cd "$stage" && sha256sum -c --status -) < "$(dirname -- "$0")/SHA256SUMS" ||
    { echo 'TiinyMeeting runtime checksum mismatch' >&2; exit 1; }
seven=${TIINY_7ZZ:-"$(dirname -- "$0")/../../7zz"}
extract() {
    dest=$1
    shift
    if [ -x "$seven" ]; then "$seven" x -y -bd -bso0 "-o$dest" "$@"
    else unzip -q "$@" -d "$dest"; fi
}
extract "$stage/runtime" "$stage/electron.zip"
resources=TiinyMeeting.app/Contents/Resources
extract "$stage" "$archive" "$resources/app.asar" "$resources/app.asar.unpacked/*"
mv "$stage/$resources/app.asar" "$stage/$resources/app.asar.unpacked" "$stage/runtime/resources/"
cp "$(dirname -- "$0")/sockets.cjs" "$stage/runtime/resources/meeting-sockets.cjs"
python3 "$(dirname -- "$0")/adapt.py" "$stage/runtime/resources/app.asar"
sqlite="$stage/runtime/resources/app.asar.unpacked/node_modules/better-sqlite3"
tar -xzf "$stage/sqlite.tgz" -C "$sqlite" build/Release/better_sqlite3.node
ELECTRON_RUN_AS_NODE=1 "$stage/runtime/electron" -e '
  const Database = require(process.argv[1]);
  const db = new Database(":memory:");
  if (db.prepare("SELECT 42 AS result").get().result !== 42) process.exit(1);
  db.close();
' "$stage/runtime/resources/app.asar/node_modules/better-sqlite3"
