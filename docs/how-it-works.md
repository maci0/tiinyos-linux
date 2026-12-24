# How it works

TiinyOS ships only for Windows and macOS. Wine cannot run its Go service,
`pcsvr`. On Linux, Electron runs the official app with a from-scratch
`pcsvr` replacement. The repository and release contain no Tiiny code.
The launcher downloads the official build from Tiiny on first start and at each new version.

## Reaching the box

pcsvr discovers the box by its gadget protocol (UDP 39217, then HTTP 39218
`/device.json`) once a second while searching, preferring USB over Wi-Fi. A fresh
reply from the selected box spaces probes up to three seconds apart, depending
on the configured device lifetime. A missed reply restores the one-second cadence.
Electron sends every Tiiny name (`api.tiiny`, `kb.api.tiiny`, and the rest) to the
same loopback listener as the desktop API on port 60000. pcsvr forwards each
request, under its own host name, over the selected device's effective connection.
Plugging in a box or moving it to Wi-Fi takes effect without restarting. pcsvr
answers locally only where this firmware has no route (a 404 for a path it
implements) or, for the store and upgrade names, when no box is present. The box
always supplies sign-in and lock state, including a lock after a power cycle.
Streamed chat replies pass through unbuffered.

Over USB the box is a network gadget with its own DHCP server. pcsvr detects its
link (USB manufacturer `Tiiny`), including hot-plugs. When the link lacks an address,
pcsvr acquires the box's lease. With NetworkManager running, it uses a profile
without a password. Otherwise the app's “Connect Tiiny over USB” screen uses its
usual style and explains why setup requires the administrator password. “Set up USB” runs pcsvr once through `pkexec`. Its system prompt takes the password, then
pcsvr brings up the link, completes DHCP and sets the address. No DHCP client or
network daemon is needed. "Use Wi-Fi instead" or a cancelled prompt leaves USB
unused until the next plug-in; Wi-Fi needs none of this. Hosts that run
systemd-networkd can instead install `linux/tiiny-usb.network` once and never see
the prompt.

<p>
<img src="img/setup-usb.png" width="360" alt="Connect Tiiny over USB prompt">
</p>

## API names for other programs

Other programs reach the box's model APIs at the names the app's API Key page and
its agent integrations give out: `http://openai.api.tiiny/v1`,
`http://anthropic.api.tiiny` and `http://ollama.api.tiiny`. The box serves those
names on port 80. Linux needs name resolution. pcsvr reads `/etc/hosts` first: if
it already lists all three names (your own entries, any address), TiinyOS leaves
them alone and never asks. Otherwise, once a box is connected, it offers to set
them up ("Not now" waits for the next start or a visit to the API Key page; "Don't
ask again" is final). One `pkexec` prompt writes a marked block pointing the names
at the box's current address. pcsvr checks the block against discovery every 2 s;
when the box changes address (USB is always 172.29.41.121, the router assigns
Wi-Fi), TiinyOS offers to update the block. Nothing listens on port 80 on this
computer. To undo: delete the `tiinyos api names` block from `/etc/hosts`.

Without that setup, the box's own mDNS names work on hosts that resolve
`.local` (avahi with nss-mdns): `http://openai.api.tiiny.local/v1`,
`http://anthropic.api.tiiny.local`, `http://ollama.api.tiiny.local`.
App integrations (OpenCode, Goose, KiloCode and others) configure bare
`openai.api.tiiny`, which requires the setup above.


<p>
<img src="img/setup-api.png" width="360" alt="Use Tiiny's API in other apps prompt">
</p>

## Ports

The app hardcodes ports 60000, 60022 and 60053 in Linux's default ephemeral range.
An outgoing connection can hold one briefly and retain it for 60 s in TIME_WAIT
after closing. pcsvr retries for 65 s and the launcher starts the app only once
60000 answers. To reserve them:

```sh
echo 'net.ipv4.ip_local_reserved_ports = 60000,60022,60053' | sudo tee /etc/sysctl.d/60-tiiny.conf
sudo sysctl --system
```

## Status

TiinyOS 1.1.5 launches under Xvfb and connects to the Linux PC service. Version
1.1.2 also ran on KDE Wayland. Earlier hardware checks used TiinyOS 1.0.3 and box OS 0.1.39. See the
[box app checks on OS 0.1.61](agent-store.md#box-apps-partial-support).

Hardware checks with TiinyOS 1.0.3 under Xvfb used mouse and keyboard input: chat
with streamed replies over USB and over Wi-Fi, switching between them in the same
session within 2 s; model store, dashboard (live NPU, SoC and RAM), vault, history
and agent store with no renderer errors; the box's locked state after power-up
reaching the app; first-start download and update check; USB set up by the
NetworkManager profile, by the in-app "Connect Tiiny over USB" screen and polkit
prompt with no network daemon, and by the systemd-networkd file (real networkd in
a namespace). Chat worked under headless KWin. Physical Wayland was untested.

Box software 0.1.33 lacks two routes app 1.0.3 calls (the model update
check and the agent store list; pcsvr answers the second with the box's
own app list) and its OS update check takes 7 to 14 s against the app's
5 s limit (pcsvr finishes it and serves the answer to the next poll).
Updating the box from Settings, TiinyOS fixes the first two: checked on
0.1.39. After a box OS update the box asks for the device password once.

OCR uses the app's built-in Tesseract (tesseract.js), its default on
Linux; the macOS and Windows system engine (`@napi-rs/system-ocr`) is
not registered there, and its load warning is harmless. Not ported: text
selection helpers and the Windows auto-update installer (the launcher
updates the app instead). Image resizing uses sharp's WebAssembly
build, fetched from npm, because the native Linux addon crashes
under Electron. x64 only.  Future releases may need unimplemented pcsvr routes. To use the previous
version retained by the launcher, point `~/.local/share/tiinyos/app/current`
at the older directory and start with `TIINY_APP_UPDATE=0`, which
skips the update check.


## References

Tiiny's developer portal: <https://docs.dev.tiiny.ai/>. A public write-up
of the device API:
<https://github.com/thezolon/tiiny-studio/blob/main/docs/DEVICE-API.md>.

## Agent integrations

Desktop integrations from the Agent Store arrive as script bundles in
`~/.tiinyai/desktop-agents/<app>/bundle`; the app runs each script with
`/bin/sh`, picking it by `process.platform` when the manifest names one
per platform. The store metadata comes from the box
(`agent-services /api/services/apps/metadata`) and lists macOS and
Windows platforms only.

- pcsvr (`pcsvr/linuxstore.go`) adds a `linux-x86-64` platform for each
  tool with an official Linux build: Tiiny's macOS script bundle, with
  the tool download pointed at the pinned upstream release (OpenCode
  `opencode-linux-x64.tar.gz`, Pi `pi-linux-x64.tar.gz`, Goose
  `goose_<v>_amd64.deb`, all with size and sha256) or, for OpenClaw,
  its platform-neutral installer as is. An entry is added only while
  Tiiny's bundle is for the version the Linux build is pinned to.
- `linux/main.js` copies `linux/integrations/common/` and
  `linux/integrations/<app>/` into the bundle as `linux/` and points the
  manifest at those scripts where the macOS ones cannot run (terminal
  and browser launch, `.app` bundles); the rest of Tiiny's scripts and
  their `runtime.js` and `configure.js` run unchanged from the bundle,
  which every user downloads from Tiiny. Goose's `.deb` is unpacked
  with the bundled 7-Zip (`TIINY_7ZZ`) into the integration directory.
- Scripts and the tools they start get the user's own `XDG_*`
  directories (`TIINY_USER_XDG_*` from `tiinyos.sh`), not TiinyOS's
  private ones.

Cline (`desktop-v0.0.48` `.deb`, needs the system's WebKitGTK 4.1) uses
Tiiny's `runtime.cjs` for the provider settings
(`~/.cline/data/settings/providers.json`, provider `tiinyos`); the
macOS script that sets the app's chosen model writes WebKit storage under
`~/Library`, so `linux/integrations/cline/frontend.js` does the same in
WebKitGTK's `~/.local/share/bot.cline.app/localstorage/tauri_localhost_0.localstorage`
(`node:sqlite`; previous values kept and restored on uninstall). Hermes
uses its publisher's Linux source installer. On Open, the Linux launcher passes
a model-only credential to the configuration driver packaged with Tiiny's
Hermes integration. The driver records field ownership in the Hermes profile
so changing profiles or uninstalling restores the earlier settings and keeps
subsequent user edits.

## Remote access with Tailscale

Install Tailscale from your distribution, run `tailscale up`, then turn on
remote access for the Tiiny in TiinyOS Settings with the same Tailscale account.

The PC service runs `tailscale status --json` every two seconds and asks your
other computers on that account for `device.json` on port 39218. One that
identifies itself as a Tiiny appears in the device list. Computers that are
tagged, shared with you or owned by another user are never contacted. USB and
local network routes are used first. Requests over Tailscale leave only from
this computer's Tailscale address, so they fail if the tunnel is down.

The service uses `tailscale` only from a system location, with a file owned by
root. Folder sharing with the Tiiny needs USB or the local network. The API names
in `/etc/hosts` follow the current route, so TiinyOS can ask for your password
again when you leave home or return.

## Uninstalling integrations

Removing `~/.tiinyai` (README, Uninstall) deletes each integration's
bundle and app. These files remain:

| Integration | Files |
|---|---|
| KiloCode (from TiinyOS 1.1.2 or earlier) | the extension in your editor; `~/.config/kilo`, `~/.local/share/kilo`; `kilo-code.new.model.providerID`/`modelID` in the editor's `settings.json` |
| OpenCode | `~/.opencode`; the `hardware-box` provider in `~/.config/opencode/opencode.json` |
| Pi | the `hardware-box` provider in `~/.pi/agent` |
| OpenClaw | `~/.openclaw` |
| Goose | `~/.local/share/applications/tiiny-goose.desktop`; settings in `~/.config/goose` |
| Cline | `~/.local/share/applications/tiiny-cline.desktop`; `~/.cline`; `~/.local/share/bot.cline.app` |

The `tiinyai://` link handler is registered with `xdg-mime`; if
`xdg-mime query default x-scheme-handler/tiinyai` prints
`tiinyos.desktop`, remove that line from `~/.config/mimeapps.list`.

## Repository layout

| Path | Contents |
|---|---|
| `pcsvr/` | Linux PC service |
| `fetch/` | Downloads and unpacks the official app and Electron |
| `linux/` | Launcher, Electron entry, setup prompt, integration scripts |
| `pack/` | Build script; API path tracker |
| `repackage/` | Self-extractor that is `dist/tiinyos` |
| `docs/` | How it works, API reference, provenance ledger |
