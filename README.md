# TiinyOS on Linux

Run Tiiny's official TiinyOS desktop app on Linux, with a Tiiny box on
USB or Wi-Fi. Unofficial; not affiliated with or endorsed by Tiiny AI.

TiinyOS ships for Windows and macOS only: an Electron app plus a Go
service, `pcsvr`, that Wine cannot run. This project runs the official
app under Electron and replaces `pcsvr` with a Linux service written
from scratch. No Tiiny code is in this repository or the release: the
launcher downloads the official build from Tiiny on first start and on
every new version.

## Install

```sh
curl -fLo tiinyos https://github.com/maci0/tiinyos-linux/releases/latest/download/tiinyos
chmod +x tiinyos && ./tiinyos
```

One 18 MB x86-64 executable, nothing else to install. It adds TiinyOS
to the app menu and downloads TiinyOS (140 MB, from Tiiny) and Electron
(110 MB) to `~/.local/share/tiinyos`. Build it yourself with
`pack/build.sh` (Go 1.27, python3, curl, tar).

## What works

| Feature | Linux | Notes |
|---|:-:|---|
| Chat, Model Store, Dashboard, Vault, History, Settings | ✅ | |
| Box over USB | ✅ | without NetworkManager: one password prompt |
| Box over Wi-Fi | ✅ | |
| Switching USB ↔ Wi-Fi while running | ✅ | |
| VPN and manual proxy notices | ✅ | Detects active NetworkManager VPNs, active WireGuard interfaces, and manual proxy settings on KDE Plasma and GNOME. |
| Box OS update from Settings | ✅ | |
| Agent Store catalog | ✅ | The December 6 catalog has 23 publisher listings. Linux refreshes its offline copy from the public catalog and displays published like counts on the cards and details. |
| Box apps (TiinyMusic, n8n, Open WebUI, …) | Partial | On box OS 0.1.61, TiinyMusic v1.1.6 generated and played a three-minute song with SongGeneration-v2-large and Qwen3.8-27B. TiinyImage v1.1.2 generated a 512 × 512 PNG with Z-Image-Turbo. |
| OCR | ✅ | the app's built-in Tesseract |
| API names for other programs | ✅ | `openai.api.tiiny` etc. via `/etc/hosts`, one password prompt |
| Agent Store: KiloCode | ✅ | VS Code, Cursor or VSCodium |
| Agent Store: OpenCode, Pi, OpenClaw | ✅ | open in your terminal or browser |
| Agent Store: Goose, Cline | ✅ | desktop apps; Cline needs WebKitGTK 4.1 |
| Agent Store: Hermes Agent | Partial | The Linux Store configures the TiinyOS provider. Hermes 0.23.6 completed a chat request on a physical Tiiny. |
| Agent Store: TiinyMeeting | Partial | The 1.1.2 app transcribed a synthetic microphone recording on a physical Tiiny with Whisper-large-v3-turbo. The timestamped transcript survived a restart. Synthetic microphone and system playback capture also passed on KDE Wayland. Qwen3.8-27B generated minutes from a saved transcript, and the minutes survived a restart. |
| Agent Store: Tiiny Studio | ✅ | Installs the community media studio from its Linux AppImage. On first launch, Studio asks for the Tiiny address and API key. [Publisher release](https://github.com/thezolon/tiiny-studio/releases/tag/v0.7.3) |
| Uninstall Goose and Cline from the Store | ✅ | available for Linux packages installed through the 1.1.2 launcher |
| Desktop app updates | ✅ | The Linux launcher checks for TiinyOS updates at startup. |
| ARM64 | ❌ | x86-64 only |

TiinyOS 1.1.2 launches on KDE Wayland and Xvfb and connects to the
Linux PC service. The TiinyMusic and TiinyImage generation checks used
box OS 0.1.61. Earlier hardware checks used TiinyOS 1.0.3 and box OS 0.1.39.

The Linux launcher also supports publisher builds that need a separate
installation path from the built-in TiinyOS Store:

```sh
./tiinyos agents list
./tiinyos agents install oh-my-pi
./tiinyos agents run oh-my-pi
./tiinyos agents uninstall oh-my-pi
```

For launcher-managed binaries and AppImages, **Uninstall** on the agent's
detail page removes the executable and keeps the agent's local data.
The progress ring on the detail page and in **Recent downloads** lets
you pause a transfer and resume it after reopening TiinyOS. An unread
completed install also reappears for the same device while its installed
executable still matches. Opening Recent downloads marks it as read.
**Cancel** is available during the catalog check, while waiting for another
installation of the same release, and during the download. Cancelling a
download removes its partial file. Once verification starts, installation
continues to completion or an error. If TiinyOS quits or crashes during a
package download, reopen **Recent downloads** and select **Resume**.
If a network interruption leaves part of a package on disk, **Resume**
continues from the saved bytes, including after a desktop restart.
**Cancel** discards those bytes. A failed download with no saved bytes offers **Retry**.
If the publisher cannot serve the remaining range, the launcher downloads
the complete file and checks its SHA-256 before installation.
If an OpenCode, Pi or TiinyMeeting installation is forcibly interrupted, the
next install or uninstall of that release cleans up its partial extraction.
For OpenCode, Pi and Oh My Pi, **Get** installs the checksum-verified Linux
release. **Open** starts the terminal agent with a model grant for the selected
Tiiny workspace. Launching the CLI directly uses its normal settings.
The Store offers **Update** for launcher installations of Pi v0.84.4 and
Oh My Pi 19.4.4. **Open** still launches the installed version while you
defer the update. Starting with the catalog’s Pi v1.1.0, you can also run
`tiinyos agents run pi update --self` to install an upstream Pi release. This
uses Node.js and npm. Subsequent launches open the version Pi selected.
For LearnHarness, Craft Anything and GenOffice, **Open** configures the selected
Tiiny model through the publisher's provider driver. The Linux launcher includes
the driver, so it can repair an existing installation offline. **Uninstall**
restores settings the driver owns.
TiinyMeeting downloads approximately 258 MB including its runtime. Opening it
from the Store supplies the connected workspace's companion handoff. Its SQLite
meeting library stays in the user's profile after uninstall.
For Goose and Cline, **Get** installs the publisher's Linux desktop package.
Store **Open** connects both apps to the selected Tiiny. Cline selects
the TiinyOS provider, the default model and local execution while keeping
other providers in its settings. If an existing window uses another connection,
quit the app and select **Open** again. Cline may also ask you to stop its hub.
**Uninstall** keeps those settings and removes
the launcher's copy of the app and its menu entry.
When a launcher update moves Goose or Cline to a new version directory,
installing or opening it updates its applications menu shortcut. Both
installers preserve custom shortcuts. A failed package replacement
keeps the previous executable available.
If TiinyOS also tracks an installed copy, **Open** uses the desktop controller
so it can configure the Tiiny model connection. **Uninstall launcher copy**
removes the separate Linux installation.
When the live catalog changes or removes either package, **My Agents** keeps
the installed version's details and its **Open** and **Uninstall** actions.
If the desktop installer recognizes a different Linux release in the
current catalog, the Store shows that release's details and **Get**.
**Open launcher copy** and **Uninstall launcher copy** act on the existing
installation.
For Hermes, **Open** selects the connected Tiiny as its model provider.
For copies installed through this launcher, **Uninstall** restores the prior
provider settings and runs the publisher's data-preserving removal command. Earlier or separately
installed copies can be removed with `hermes uninstall`.
For a fresh Memmy installation made through the Store, **Uninstall** stops
its two user services and removes that release and its launchers. Its memory
database, configuration and workspaces are kept. Earlier or separately
installed copies require manual removal.
Memmy's 1.2.8 installer requires Node.js and npm. Once Memmy is installed,
TiinyOS can check its installation and run **Uninstall** using its bundled
Electron runtime, even if Node.js has since been removed from the system.
Packages are pinned and verified before installation. Choose a Tiiny model
provider in the agent's own settings where supported.

<p>
<img src="docs/img/setup-usb.png" width="360" alt="Connect Tiiny over USB prompt">
<img src="docs/img/setup-api.png" width="360" alt="Use Tiiny's API in other apps prompt">
</p>

How it works, and what each part does:
[docs/how-it-works.md](docs/how-it-works.md).

## Uninstall

Quit TiinyOS from its tray icon, then:

```sh
rm -rf ~/.local/share/tiinyos ~/.tiinyai
rm -f ~/.local/share/applications/tiinyos.desktop ~/.config/autostart/tiiny-ai.desktop
```

Also remove the `tiinyos api names` block from `/etc/hosts` if you set
it up, and the `tiiny-usb-<mac>` NetworkManager profile if there is
one. What each Agent Store integration leaves behind is listed in
[docs/how-it-works.md](docs/how-it-works.md#uninstalling-integrations).

## Development

```sh
pack/build.sh                                                  # dist/tiinyos
for m in pcsvr fetch repackage; do (cd $m && go test ./...); done
```

| Path | What it is |
|---|---|
| `pcsvr/` | Linux PC service |
| `fetch/` | Downloads and unpacks the official app and Electron |
| `linux/` | Launcher, Electron entry, setup prompt, integration scripts |
| `pack/` | Build script; API path tracker |
| `repackage/` | Self-extractor that is `dist/tiinyos` |
| `docs/` | How it works, API reference, provenance ledger |

## License

MIT (`LICENSE`) for this repository; TiinyOS stays under Tiiny's terms.
The executable includes 7-Zip 26.05 (`7zz`, LGPL-2.1 with BSD parts;
license in `7zz-License.txt`, source at
<https://github.com/ip7z/7zip/releases/tag/26.05>).
