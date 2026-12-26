# How it works

TiinyOS ships only for Windows and macOS. Wine cannot run its Go service,
`pcsvr`. On Linux, Electron runs the official app with a from-scratch
`pcsvr` replacement. The repository and release contain no Tiiny code.
The launcher downloads the official build from Tiiny on first start and at each new version.

## Reaching the box

pcsvr discovers the box via its gadget protocol (UDP 39217, then HTTP 39218
`/device.json`) every 1 s while searching, preferring USB over Wi-Fi. Fresh
replies space probes up to 3 s (per device lifetime); a missed reply restores
1 s. Electron sends every Tiiny host (`api.tiiny`, `kb.api.tiiny`, etc.) to
port 60000, where pcsvr forwards each request (preserving Host) over the
selected device's active connection. USB/Wi-Fi switching needs no restart.
pcsvr answers locally only for firmware 404s on paths it implements, or for
store/upgrade names when no box is present. Sign-in and lock state always come
from the box (including post-power-cycle lock). Streamed chat replies pass
through unbuffered.

Over USB the box is a network gadget with its own DHCP server. pcsvr watches
for its link (USB manufacturer `Tiiny`), including hot-plugs. If it lacks an
address, pcsvr acquires a lease through NetworkManager without a password, or
opens "Connect Tiiny over USB" in the app's style. "Set up USB" runs `pcsvr` once
via `pkexec` to bring up the link, run DHCP, and set the address, so no DHCP
client or network daemon is needed. "Use Wi-Fi instead" or cancel skips USB until
the next plug-in; Wi-Fi needs none of this. With systemd-networkd, install
`linux/tiiny-usb.network` once to avoid prompts.

<p>
<img src="img/setup-usb.png" width="360" alt="Connect Tiiny over USB prompt">
</p>

## API names for other programs

External programs use `http://openai.api.tiiny/v1`,
`http://anthropic.api.tiiny`, and `http://ollama.api.tiiny` (served by the box
on port 80). pcsvr checks `/etc/hosts` first: if all three are already present
(any address), TiinyOS leaves them alone and never prompts. Otherwise, once
connected, it offers setup. "Not now" waits for the next start or the API Key
page; "Don't ask again" is final. One `pkexec` prompt writes a marked block pointing
to the box's current address. pcsvr rechecks every 2 s against discovery; when
the address changes (USB is `172.29.41.121`; Wi-Fi is router-assigned), TiinyOS
offers to update it. Nothing listens on local port 80. To undo the setup, delete
the `tiinyos api names` block from `/etc/hosts`.

Alternatively, on hosts resolving `.local` (avahi + nss-mdns), the box's mDNS
names work without setup: `http://openai.api.tiiny.local/v1`,
`http://anthropic.api.tiiny.local`, `http://ollama.api.tiiny.local`. App
integrations configure bare `openai.api.tiiny`, which requires the `/etc/hosts`
setup above.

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

TiinyOS 1.1.5 launches under Xvfb and connects to Linux pcsvr; 1.1.2 also ran
on KDE Wayland. Earlier hardware checks used 1.0.3 / box OS 0.1.39; see
[box app checks on OS 0.1.61](agent-store.md#box-apps-partial-support).

With 1.0.3 under Xvfb, driven by mouse and keyboard, these worked:

- streamed chat over USB and Wi-Fi, switching within 2 s in the same session
- model store, dashboard (NPU, SoC, RAM), vault, history and agent store, with no
  renderer errors
- the lock state after power-up
- the first-start download and the update check
- USB setup through NetworkManager, the in-app polkit prompt (no daemon), and
  `tiiny-usb.network` (networkd in a namespace)

Chat also worked under headless KWin. 1.0.3 was not tested on physical Wayland.

Box OS 0.1.33 lacks two routes that app 1.0.3 calls: the model update check and
the agent store list, which pcsvr serves from the box's app list. Its OS update
check takes 7 to 14 s against the app's 5 s limit, so pcsvr caches the result for
the next poll. Updating from Settings fixes the two missing routes (checked on
0.1.39). The box asks for the device password once after the update.

OCR uses built-in Tesseract (`tesseract.js`, Linux default; the
`@napi-rs/system-ocr` load warning is harmless). The text selection helpers and
the Windows auto-update installer are not ported; the launcher does the updates.
Image resizing uses sharp's WebAssembly build from npm because the native Linux
addon crashes under Electron. The port is x64 only. Future releases may need new pcsvr routes.
To run an older installed version, point `~/.local/share/tiinyos/app/current`
at it and launch with `TIINY_APP_UPDATE=0`.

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

Install Tailscale, run `tailscale up`, then enable remote access in TiinyOS
Settings using the same account.

pcsvr runs `tailscale status --json` every 10 s, or every 2 s while a Tiiny is
reachable or advertised on Tailscale. It probes same-account peers
on port 39218 (`/device.json`); tagged, shared, or other-user nodes are never
contacted. USB/LAN routes take priority. Tailscale requests bind to this host's
Tailscale address, so they fail when the tunnel is down.

`tailscale` must live in a root-owned system path. Folder sharing requires
USB/LAN. `/etc/hosts` API names follow the active route, so leaving/returning
home may prompt for your password again.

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
| `docs/` | How it works, API reference, [brand](brand.md), provenance ledger |
| `site/` | [Website](https://maci0.github.io/tiinyos-linux/), hero scene, film source |
