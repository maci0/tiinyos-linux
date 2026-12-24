"""Adapt the pinned Meeting app archive for the Linux runtime."""
import hashlib
import json
from pathlib import Path
import os
import struct
import sys
import tempfile

archive = Path(sys.argv[1])
upgrade_installed = sys.argv[2:] in (["--upgrade-installed"], ["--window-frames"])
raw = archive.read_bytes()
header = json.loads(raw[16:16 + struct.unpack_from("<I", raw, 12)[0]])
payload = raw[8 + struct.unpack_from("<I", raw, 4)[0]:]
def patch(member, changes, occurrences=1):
    global payload
    entry = header
    for name in member.split("/"):
        entry = entry["files"][name]
    offset = int(entry["offset"])
    source = payload[offset:offset + entry["size"]].decode()
    for original, replacement in changes:
        if upgrade_installed and original not in source and source.count(replacement) == occurrences:
            continue
        if source.count(original) != occurrences:
            sys.exit(f"Unsupported TiinyMeeting integration in {member}.")
        source = source.replace(original, replacement)
    updated = source.encode()
    if payload[offset:offset + entry["size"]] == updated:
        return
    entry.update(offset=str(len(payload)), size=len(updated))
    integrity = entry["integrity"]
    if integrity["algorithm"] != "SHA256":
        sys.exit("Unsupported TiinyMeeting integrity format.")
    block = integrity["blockSize"]
    integrity.update(hash=hashlib.sha256(updated).hexdigest(),
                     blocks=[hashlib.sha256(updated[i:i + block]).hexdigest() for i in range(0, len(updated), block)])
    payload += updated


if not upgrade_installed:
    patch("out/main/index.js", [
        ('const BOOTSTRAP_VERSION = 1;', 'const linuxSockets = require(require("node:path").join(process.resourcesPath, "meeting-sockets.cjs"));\nconst BOOTSTRAP_VERSION = 1;'),
        ('apiKey,\n    ...pcId ?', 'apiKey,\n    deviceId: candidate.deviceId,\n    ...pcId ?'),
        ('apiKey: payload.apiKey,', 'apiKey: payload.apiKey, deviceId: payload.deviceId,'),
        ('saved = {\n          pcId: normalizePcId(stored.pcId),',
         'saved = {\n          deviceId: stored.deviceId,\n          keyDigest: stored.keyDigest,\n          pcId: normalizePcId(stored.pcId),'),
        ('if (!pending) return { pending, state: saved };',
         'if (!pending) {\n      linuxSockets.bind(saved?.deviceId, saved?.keyDigest);\n      return { pending, state: saved };\n    }\n    const keyDigest = linuxSockets.digest(pending.apiKey);\n    linuxSockets.bind(pending.deviceId, keyDigest);'),
        ('const state = {\n      pcId: pending.pcId,', 'const state = {\n      deviceId: pending.deviceId,\n      keyDigest,\n      pcId: pending.pcId,'),
        # The publisher bundles FFmpeg for macOS and Windows only.
        ('const directory = electron.app.isPackaged ?',
         'const directory = process.platform === "linux" ? (process.env.PATH || "").split(path.delimiter).find((dir) => path.isAbsolute(dir) && fs$1.existsSync(path.join(dir, filename))) || path.join(process.resourcesPath, "media-tools") : electron.app.isPackaged ?'),
        ('Audio import tools are unavailable. Please reinstall or update tiiny Meeting.',
         'Install FFmpeg from your distribution to import audio and video.'),
        ('electron.session.defaultSession.webRequest.onBeforeSendHeaders(',
         'linuxSockets.register(packagedRendererUrl, getMainWindow);\n    electron.session.defaultSession.webRequest.onBeforeSendHeaders('),
        ('({ webContents, requestHeaders }, callback) => {', '(details, callback) => {\n        const { webContents, requestHeaders } = details;'),
        ('if (originHeader && requestHeaders[originHeader] === "file://") requestHeaders[originHeader] = "null";',
         'linuxSockets.admit(details, originHeader);'),
    ])
    patch("out/preload/index.js", [('platform: process.platform,',
          'platform: process.platform, prepareModelSocket: (url, key) => electron.ipcRenderer.sendSync("tiiny-meeting:model-socket", url, key),')])
    sockets = [
        ("app-store-DvRxj5BB.js", "return new WebSocket(routeTiinyBoxUrl(url), [WS_AUTH_PROTOCOL, authKey]", "routeTiinyBoxUrl(url), authKey"),
        ("app-store-DvRxj5BB.js", "return new WebSocket(url, [ASR_WS_PROTOCOL, authKey]", "url, authKey"),
        ("index-DHViiPSj.js", 'ws = new WebSocket(url, ["bearer", token]', "url, token"),
    ]
    for member, start, arguments in sockets:
        patch("out/renderer/assets/" + member, [(start, f"window.electronAPI.prepareModelSocket({arguments});\n  {start}")])

# Both windows need window-manager decorations on Linux as on Windows.
patch("out/main/index.js", [("} : isWindows ? {\n      frame: true", "} : (isWindows || process.platform === \"linux\") ? {\n      frame: true")], occurrences=2)
patch("out/renderer/assets/App-CCreQ9x8.js", [
    ('standalone && platform === "win32"', 'standalone && (platform === "win32" || platform === "linux")'),
])

patch("out/renderer/assets/app-store-DvRxj5BB.js", [
    ('const summary = exportSession.summary?.trim();',
     'const notes = exportSession.notesMarkdown;\n  if (notes?.trim()) zip.file("notes.md", notes);\n  const summary = exportSession.summary?.trim() ?? "";'),
    ('} else if (!summary && !transcript) {', '} else if (!Object.keys(zip.files).length) {'),
])

manifest = json.dumps(header, separators=(",", ":")).encode()
padded = (len(manifest) + 3) & ~3
# A launch-time upgrade must leave a usable archive if writing is interrupted.
with tempfile.NamedTemporaryFile(dir=archive.parent, prefix=".meeting-", delete=False) as out:
    temporary = Path(out.name)
    try:
        out.write(struct.pack("<IIII", 4, padded + 8, padded + 4, len(manifest)))
        out.write(manifest.ljust(padded, b"\0"))
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
archive.with_suffix(".export-notes").touch(mode=0o600)
