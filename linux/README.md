# Launcher

`tiinyos.sh` installs or updates official TiinyOS and Electron with `fetch` (Go,
in `../fetch/`), which unpacks Tiiny's installer with the adjacent `7zz`. It
starts Linux `pcsvr` on port 60000 for the desktop API and catalog, runs Electron
with `main.js`, and writes `~/.local/share/applications/tiinyos.desktop` (app
menu, icon, and the `tiinyai://` link handler) and runs from the profile
directory, whose `.env` is empty: the app loads `.env` from the working directory.
`pack/build.sh` stages this directory with the built `pcsvr`, `fetch` and `7zz`;
`dist/tiinyos` unpacks it to `~/.local/share/tiinyos/launcher` and runs it.

Concurrent launches share one installer download. Failed cache validation triggers
a fresh download. The update check times out after 10 seconds, including the
response body. If the latest update fails, existing installs open their current
version. First installs can fall back to the release pinned by SHA-256.

Before activating an unpinned update, the launcher uses Electron in Node mode
to apply the Linux patches and parse the staged scripts. Missing or ambiguous
chunks, changed patch targets, syntax errors or a 30-second timeout reject
the candidate. The installer stays cached. For a confirmed patch mismatch,
the launcher skips repeat extraction for 24 hours or until the installer,
runtime or launcher changes. Download failures and timeouts can retry on
the next launch. Runtime behavior still
needs the [browser tests](../README.md#check-an-upstream-release).

One launcher owns each profile’s services (`flock` on `launcher.lock`).
Subsequent launches run only Electron, which hands off to the open window.
pcsvr has its own session. The launcher forwards Ctrl+C and terminal closure
to Electron, so pcsvr survives while the window stays in the tray. Services
stop when the last Electron releases the profile's `SingletonLock`, even if
a new window opened while the previous one was quitting.

| Variable | Default (`dist/tiinyos`) | Meaning |
|---|---|---|
| `TIINY_DATA_DIR` | `~/.local/share/tiinyos/data` | Electron profile, `pcsvr.log`, `catalog.port`, `pcsvr.pids` |
| `TIINY_APP_DIR` | `~/.local/share/tiinyos/app` | Downloaded TiinyOS versions, `current` link, Electron |
| `TIINY_ELECTRON` | downloaded 45.2.2 | Electron binary to use instead |
| `TIINY_APP_UPDATE` | unset | `0` skips the update check when a version is installed |
| `TIINY_SHM_DIR` | `$TIINY_DATA_DIR/shm` | Chromium temporary directory. Long socket paths use the system `/tmp`. |
| `TIINY_LAUNCH` | the executable | Command the desktop entry runs |

The window uses Wayland when `XDG_SESSION_TYPE` is `wayland` or
`WAYLAND_DISPLAY` is set, otherwise X11.

## Files

| File | What it does |
|---|---|
| `main.js` | Electron entry. Maps every Tiiny name to the catalog port: `--host-rules` for Chromium, `dns.lookup` plus a `net.connect` port rewrite for every main-process client (fetch, WebSocket, the bundled undici, `ws`, `http`). Merges repeated `enable-features`/`disable-features` (the bundle's second call dropped `GlobalShortcutsPortal` on Wayland), turns off `WaylandWpColorManagerV1`, takes the app version from the asar, answers `app.getPath("exe")` with `TIINY_LAUNCH` (the Linux "Auto start" entry then starts the launcher), marks the app packaged, and loads the bundle entry from `package.json`. |
| `desktop-bin/xdg-open` | Opens browser agents and external links with the desktop user’s browser, profile and download preferences. |
| `local-log-files.js` | Linux implementation of the desktop state and log addon, loaded only for the matching module in the vendor bundle. |
| `setup.html` | Two setup prompts. `usb`: `main.js` polls `GET 127.0.0.1:60000/pcsvr/usb-link` and opens it once per attempt for a link in `needs_admin` (a new attempt starts when a link appears or loses its address); "Set up USB" calls `POST /pcsvr/usb-link/setup?name=<link>`. `api`: with a box connected and `GET /pcsvr/api-names` in `needs_admin` (mode `api`) or `needs_update` (mode `api-update`: the hosts block points at an address the box no longer has), it opens once per run; "Not now" skips that run (the API Key page offers it again), "Don't ask again" is remembered in `api-names-dismissed` in the profile (delete the file to be asked again). "Set up API names" calls `POST /pcsvr/api-names/setup`. Both request the administrator password through polkit (pkexec). |
| `integrations/` | Linux scripts for Agent Store integrations that `main.js` puts into their bundles: `common/terminal.sh` (start a CLI in a terminal), `KiloCode-Tiiny/` (editor search with VSCodium, default model), `opencode/`, `pi/`, `Openclaw/` (`open` via `xdg-open`), `goose/` and `cline/` (unpack the `.deb`, menu entry; Cline also `frontend.js` for its WebKitGTK settings). |
| `preload.js` | Uses the bundle’s existing failure handling for Windows-only calls (powershell, reg, schtasks and others). |
| `pcsvr-api.yaml` | PC service: API 60000, Control Center 60001, DNS 60053, discovery, SSH forward 60022, `USBLink` (gives the box's USB link its DHCP address: NetworkManager profile, else `pkexec pcsvr -usb-dhcp <link>`) and `APINames` (keeps the `/etc/hosts` block for the API names pointed at the box: `pkexec pcsvr -api-names <address>`). |
| `compat.yaml` | Standalone catalog configuration: port 0 (free port), discovery on, no DNS or SSH. |
| `tiiny-usb.network` | systemd-networkd DHCP config for that link (`Property=ID_VENDOR=Tiiny`), for hosts without NetworkManager. |

## Control Center

Open the [PC Service Control Center](http://127.0.0.1:60001/) to inspect devices,
network status and logs. It listens on loopback while the desktop app runs. The
API port also serves the [control center](http://127.0.0.1:60000/webui).

## API documentation

Open [the local API browser](http://127.0.0.1:60000/docs) with TiinyOS
1.1.2 running. Select the PC service or device contract. Fresh installs include both. On
existing installs the first visit downloads the recorded desktop package once,
verifies its SHA-256 and caches the contracts.

## Testing without the box

Run the app under Xvfb with DevTools on, then probe from the renderer:

```sh
Xvfb :99 -screen 0 1600x1000x24 -nolisten tcp &
env -u WAYLAND_DISPLAY XDG_SESSION_TYPE=x11 DISPLAY=:99 dist/tiinyos --remote-debugging-port=9222
```

With no box, `fetch("http://api.tiiny/v1/models")` in the renderer
returns pcsvr’s 502 `no device`, confirming the name reached the service.

## Log lines that remain

- `StartTransientUnit ... UnitExists`: Chromium asks systemd for the
  same scope twice; the first call succeeds (the journal shows
  `Started app-org.chromium.Chromium-<pid>.scope`).
- `LoggerService not yet initialized`, `Activated startup remained
  hidden`, `Temp window is still loading`: the app's own startup
  messages. The last appears while a hidden window parses the renderer
  bundle and stops once it has loaded.
- `/connect probe failed`, `502`, `no device`: no box is reachable;
  pcsvr answers device names with 502 until discovery finds one. With
  the box present, one `/connect probe failed` (`not_auth`) at start is
  followed by a normal connection.
- `PC timezone update confirmation was not received`: the box's NPU
  socket (`p8800.api.tiiny/api/v1/npu/status`) streams status but does
  not acknowledge `pc_timezone_update`, also when spoken to directly.
