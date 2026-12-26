# Agent Store on Linux

The Store refreshes its offline copy from the public catalog, which had 34
publisher listings on Dec 26, 2026, including the Pocket web apps EdgeEver and
Game-Anything. Cards and detail pages show published likes. Packages are pinned and verified before install;
supported agents also offer a Tiiny model provider in their own settings.

## Install from the terminal

Use these commands for publisher builds that need an installer separate from the
built-in Store:

```sh
tiinyos agents list
tiinyos agents install oh-my-pi
tiinyos agents run oh-my-pi
tiinyos agents uninstall oh-my-pi
```

## Install on the Tiiny Pocket

Select the device and enable SSH with `tiiny ssh enable`. From the Linux
desktop, run either command through the running TiinyOS SSH proxy.

```sh
tiinyos agents device install microagent
tiinyos agents device install gauntlet
```

The box downloads and verifies the ARM64 binary. Connect with
`ssh -p 60022 tiiny@127.0.0.1` and run the printed path. Configure providers
and install any review tools on the box. Desktop **Open** uses the local
installation. To remove a device binary, replace `install` with `uninstall`.

## Downloads and recovery

| Action | Behavior |
|---|---|
| Pause / resume | Use the progress ring (detail page or **Recent downloads**). After quit, crash, or network drop, choose **Resume** in **Recent downloads** to continue from saved bytes. |
| Retry | A failed download with no saved bytes offers **Retry**. If the server cannot serve the remaining range, the launcher downloads the full file again and verifies its SHA-256 before installing. |
| Cancel | Available during the catalog check, the wait for an install of the same release, and the download. Cancelling discards partial files. Once verification starts, the install runs to completion or error. |
| Completed installs | Unread installs reappear for the same device while the executable matches. Opening **Recent downloads** marks them read. |

After a forced interruption installing OpenCode, Pi, or TiinyMeeting, the next
install/uninstall of that release clears partial extraction. **Uninstall** on
the detail page removes launcher-managed binaries/AppImages and keeps user data.

## Terminal, editor and browser agents

### Microagent

**Open** starts a terminal session with the connected Tiiny's
default model (tools use system `rg`, `ast-grep`, `git`). Run
`tiinyos agents run microagent` with Microagent args for your usual CLI
provider settings.

### Gauntlet

Install Gauntlet and OpenCode. Click **Open** on Gauntlet, enter a Git
repository path, and select only OpenCode to review with the connected Tiiny's
default model. The Store connection applies to that launch. Use
`tiinyos agents run gauntlet` for your usual CLI config.

### Decepticon

Use it only against authorized targets. **Get** installs the checksum-verified
Linux binary. **Open** writes `~/.decepticon/.env`, which sets a Custom
OpenAI-compatible provider for the connected workspace, and starts the CLI.

Decepticon requires Docker and Docker Compose with the `docker0` bridge; Docker
Desktop and rootless Docker are untested. While connected, containers reach the
Tiiny model endpoint on `docker0:60000`, which the host firewall must allow.
Reopen after 24 h to renew access.

The launcher manages only the `.env` files it generated, marked
`.tiiny-managed`. It leaves `decepticon onboard` files untouched, and direct CLI
runs use them.

### OpenCode, Pi, Oh My Pi, and OpenClaw

OpenCode, Pi, and OpenClaw open in a terminal or browser. TiinyOS 1.1.5 hides
editor extensions such as KiloCode on Linux.

For OpenCode, Pi, and Oh My Pi, **Get** installs the checksum-verified Linux
release. **Open** launches the terminal agent with a workspace model grant;
direct CLI runs use normal settings. The Store offers **Update** for Pi v0.84.4 and
Oh My Pi 19.4.4 while allowing **Open** on the installed version. From catalog
Pi v1.1.0, `tiinyos agents run pi update --self` (Node.js/npm) installs an
upstream Pi release; later launches open it.

## Desktop agents

### LearnHarness, Craft Anything, and GenOffice

**Open** configures the selected Tiiny model via the publisher's driver
(bundled for offline repair of existing installs). **Uninstall** restores
driver-owned settings.

### Goose and Cline

Cline requires WebKitGTK 4.1. Store uninstall is available for Linux packages
installed through the launcher.

- **Get** installs the publisher's Linux desktop package.
  **Open** connects it to the selected Tiiny. Cline selects the TiinyOS provider,
  default model and local execution, preserving other providers. If an open
  window uses another connection, quit and select **Open** again. Cline may
  also ask you to stop its hub.
- On **Uninstall**, the launcher removes its app and menu entry and keeps settings.
- After a version directory changes, installing or opening the app
  updates its menu shortcut. Both installers preserve custom shortcuts and keep
  the previous executable if replacement fails.
- If TiinyOS also tracks an installation, **Open** uses
  the desktop controller to configure the model connection. **Uninstall launcher
  copy** removes the separate Linux installation.
- If a listing changes or disappears, **My Agents** keeps the
  installed version's details, **Open** and **Uninstall**. If the desktop installer
  recognizes another Linux release in the live catalog, the Store shows that
  release's details and **Get**. **Open launcher copy** and **Uninstall launcher copy**
  act on the existing installation.

### Tiiny Studio

The Store installs the community media studio from its Linux AppImage. On first
launch, enter the Tiiny address and API key. [Publisher release](https://github.com/thezolon/tiiny-studio/releases/tag/v0.7.4)

### TiinyMeeting (partial support)

The download is about 286 MB, including the runtime. Importing audio or video
needs the system's FFmpeg. A Store launch passes the connected workspace's companion handoff (written
atomically with `fsync`, symlink checks on the config directories, and a
validated `tiinyOsVersion` field, matching Tiiny's 1.1.3 integration bundle).
The SQLite library persists after uninstall.

On a physical Tiiny with app 1.1.2, Whisper-large-v3-turbo transcribed synthetic
mic audio and Qwen3.8-27B generated minutes from a saved transcript. Both
survived a restart. Synthetic mic and system playback capture passed on KDE Wayland.

### Hermes Agent (partial support)

Version 0.23.6 completed a chat on a physical Tiiny through the TiinyOS provider.
Version 1.0.8 installed, chatted with a simulated endpoint, and uninstalled in a
sandbox. **Open**
selects the connected Tiiny as provider. For launcher installs, **Uninstall**
restores prior provider settings and runs the publisher's data-preserving
removal. Use `hermes uninstall` for earlier or separate installs.

### Memmy

For fresh Store installs, **Uninstall** stops both user services and removes the
release and launchers. It keeps the memory database, config, and workspaces.
Remove earlier or separate copies by hand. Installing needs Node.js and npm; later
checks and **Uninstall** run with bundled Electron even if Node.js is removed.

## Box apps (partial support)

TiinyMusic, n8n, Open WebUI, EdgeEver and Game-Anything are among the box apps. On box OS 0.1.61:

- TiinyMusic v1.1.6 generated and played a three-minute song with SongGeneration-v2-large and Qwen3.8-27B.
- TiinyImage v1.1.2 generated a 512 × 512 PNG with Z-Image-Turbo.
