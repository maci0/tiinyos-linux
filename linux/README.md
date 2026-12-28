# Launcher

`tiinyos.sh` installs and updates official TiinyOS and Electron via `fetch` (Go,
`../fetch/`), unpacking Tiiny's installer with the adjacent `7zz`. It starts
`pcsvr` on port 60000, runs Electron with `main.js`, writes
`~/.local/share/applications/tiinyos.desktop` (app menu, icon, `tiinyai://`
handler), and runs from the profile directory (whose `.env` is empty; the app
loads `.env` from cwd). `pack/build.sh` stages this directory with `pcsvr`,
`fetch`, and `7zz`; `dist/tiinyos` unpacks it to
`~/.local/share/tiinyos/launcher` and runs it.

Concurrent launches share one download. Failed cache validation triggers a
redownload. Update checks time out after 10 s (including body). If an update
fails, existing installs launch their current version; first installs can fall
back to the SHA-256-pinned release.

Before activating an unpinned update, the launcher uses Electron (Node mode)
to apply Linux patches and parse staged scripts. Missing or ambiguous chunks,
changed targets, syntax errors, or a 30 s timeout reject the candidate
(installer stays cached). On confirmed patch mismatch, repeat extraction is
skipped for 24 h or until the installer, runtime, or launcher changes; download
failures and timeouts retry on next launch. Runtime behavior still requires the
[browser tests](../README.md#check-an-upstream-release).

One launcher owns each profile's services (`flock` on `launcher.lock`); later
launches run only Electron (handoff to the open window). `pcsvr` runs in its
own session, and the launcher forwards Ctrl+C/HUP to Electron so `pcsvr`
survives tray-minimize. Services stop when the last Electron releases
`SingletonLock`, even if a new window opened during quit.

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
| `main.js` | Electron entry. Maps every Tiiny host to the catalog port (`--host-rules` for Chromium; `dns.lookup` + `net.connect` port rewrite for fetch, WebSocket, bundled undici, `ws`, `http`). Merges repeated `enable-features`/`disable-features` (second call dropped `GlobalShortcutsPortal` on Wayland), disables `WaylandWpColorManagerV1`, reads app version from asar, returns `TIINY_LAUNCH` for `app.getPath("exe")` (so Linux Auto start runs the launcher), marks packaged, and loads the `package.json` entry. |
| `desktop-bin/xdg-open` | Opens browser agents and external links using the user's browser, profile, and download preferences. |
| `local-log-files.js` | Linux desktop state/log addon, loaded only for the matching vendor module. |
| `plugins.html` | Plugin Store window (sidebar row, Ctrl+Shift+P). Names an action in its URL fragment; `main.js` accepts only the five actions of `plugins/pocket` and runs them in a terminal. The connection line comes from `GET /devices_list`, plugin states (`on`, `idle`, `stuck`, `off`, `missing`) only from the output of the last **Check status**. A plugin nobody has checked is `unknown`: its mark is an outline and it offers every action. |
| `setup.html` | Two polkit (`pkexec`) prompts. `usb`: polls `GET 127.0.0.1:60000/pcsvr/usb-link`, opens once per attempt for `needs_admin` (new attempt on link appear or address loss); calls `POST /pcsvr/usb-link/setup?name=<link>`. `api`: with a box connected and `GET /pcsvr/api-names` in `needs_admin` (`api`) or `needs_update` (`api-update`: stale hosts block), opens once per run; "Not now" skips that run (API Key page still offers it); "Don't ask again" writes `api-names-dismissed` in the profile (delete to re-enable); calls `POST /pcsvr/api-names/setup`. |
| `integrations/` | Agent Store Linux scripts injected by `main.js`: `common/terminal.sh` (CLI in terminal), `KiloCode-Tiiny/` (VSCodium search, default model), `opencode/`, `pi/`, `Openclaw/` (`open` via `xdg-open`), `goose/`, and `cline/` (unpack `.deb`, menu entry; Cline `frontend.js` sets WebKitGTK storage). |
| `preload.js` | Uses the bundle's existing failure path for Windows-only calls (`powershell`, `reg`, `schtasks`, etc.). |
| `pcsvr-api.yaml` | PC service: API 60000, Control Center 60001, DNS 60053, discovery, SSH forward 60022, `USBLink` (NetworkManager DHCP profile or `pkexec pcsvr -usb-dhcp <link>`), `APINames` (`/etc/hosts` block via `pkexec pcsvr -api-names <address>`). |
| `compat.yaml` | Standalone catalog config: port 0, discovery on, no DNS/SSH. |
| `tiiny-usb.network` | systemd-networkd DHCP config (`Property=ID_VENDOR=Tiiny`) for hosts without NetworkManager. |

## Control Center

[PC Service Control Center](http://127.0.0.1:60001/) (loopback, while running)
inspects devices, network status, and logs. The same page is at
[60000/webui](http://127.0.0.1:60000/webui). TiinyOS 1.0.x ships none, so
`pcsvr` serves a small status page of its own (`../pcsvr/webui.html`).

## API documentation

[Local API browser](http://127.0.0.1:60000/docs) (TiinyOS 1.1.2+ running): PC
service and device contracts. Fresh installs include both; existing installs
download the recorded package once on first visit, verify SHA-256, and cache
the contracts.

## Testing without the box

Run the app under Xvfb with DevTools on, then probe from the renderer:

```sh
Xvfb :99 -screen 0 1600x1000x24 -nolisten tcp &
env -u WAYLAND_DISPLAY XDG_SESSION_TYPE=x11 DISPLAY=:99 dist/tiinyos --remote-debugging-port=9222
```

With no box, `fetch("http://api.tiiny/v1/models")` in the renderer
returns pcsvr's 502 `no device`, confirming the name reached the service.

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
