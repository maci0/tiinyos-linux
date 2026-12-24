# Agent Store on Linux

The Store refreshes its offline copy from the public catalog (23 publisher
listings on December 6). Cards and detail pages show published likes. Packages
are pinned and verified before installation. Where supported, you can also choose
a Tiiny model provider in the agent's own settings.

## Install from the terminal

Use the launcher for publisher builds that need a separate installer from the
built-in Store.

```sh
./tiinyos agents list
./tiinyos agents install oh-my-pi
./tiinyos agents run oh-my-pi
./tiinyos agents uninstall oh-my-pi
```

## Install on the Tiiny Pocket

Select the device and enable SSH with `tiiny ssh enable`. From the Linux
desktop, run either command through the running TiinyOS SSH proxy.

```sh
./tiinyos agents device install microagent
./tiinyos agents device install gauntlet
```

The box downloads and verifies the ARM64 binary. Connect with
`ssh -p 60022 tiiny@127.0.0.1` and run the printed path. Configure providers
and install any review tools on the box. Desktop **Open** uses the local
installation. To remove a device binary, replace `install` with `uninstall`.

## Downloads and recovery

| Action | Behavior |
|---|---|
| Pause or resume | Use the progress ring on the detail page or in **Recent downloads**. After a quit, crash, or network interruption, reopen **Recent downloads** and select **Resume** to continue from saved bytes. |
| Retry | A failed download with no saved bytes offers **Retry**. If the publisher cannot serve the remaining range, the launcher downloads the entire file and verifies its SHA-256 before installation. |
| Cancel | Available during the catalog check, while waiting for another install of the same release, and during download. Cancelling discards partial files. Once verification starts, installation continues until completion or error. |
| Review completed installs | Unread installs reappear for the same device while the executable matches. Opening **Recent downloads** marks them read. |

After a forced interruption installing OpenCode, Pi or TiinyMeeting, the next
install or uninstall of that release removes its partial extraction. For
launcher-managed binaries and AppImages, **Uninstall** on the detail page
removes the executable and keeps local agent data.

## Terminal, editor and browser agents

**Microagent.** **Open** starts a terminal session with the connected Tiiny's
default model. Its search, syntax-tree and Git tools use `rg`, `ast-grep`
and `git` from your system. Run `tiinyos agents run microagent` with
Microagent's own arguments to use your usual CLI provider settings.

**Gauntlet.** Install Gauntlet and OpenCode from the Store. Select **Open**
on Gauntlet, enter a Git repository path, then select only OpenCode to run
reviews with the connected Tiiny's default model. The Store connection
applies to that launch. For your usual CLI configuration, run
`tiinyos agents run gauntlet` with Gauntlet's own arguments.

**Decepticon.** **Get** installs the checksum-verified Linux binary. **Open**
writes `~/.decepticon/.env` with the connected Tiiny workspace as Decepticon's
Custom OpenAI-compatible provider, then starts the terminal CLI. It needs Docker
and Docker Compose on the host to bring up its local services. While Decepticon
is connected, containers can reach the Tiiny model endpoint on Docker's default
bridge address, port 60000. This needs Docker Engine with its `docker0` bridge.
Docker Desktop and rootless Docker are untested. A host firewall must allow
containers to reach that port. Open Decepticon again after 24 hours to renew its
model access. Each engagement
starts from an operator-approved target and rules of engagement; use it only
against systems you are authorized to test. The launcher owns only the `.env` it
generates (marked with `.tiiny-managed`): if you run `decepticon onboard`
yourself, that file is left untouched, and launching the CLI directly uses it.

OpenCode, Pi and OpenClaw open in your terminal or browser. TiinyOS 1.1.5 hides
editor extensions such as KiloCode on Linux.

**OpenCode, Pi and Oh My Pi.** **Get** installs the checksum-verified Linux
release. **Open** starts the terminal agent with a model grant for the selected
Tiiny workspace. Launching the CLI directly uses its normal settings.
The Store offers **Update** for launcher installations of Pi v0.84.4 and
Oh My Pi 19.4.4. **Open** still launches the installed version while you
defer the update. From catalog Pi v1.1.0, run
`tiinyos agents run pi update --self` to install an upstream Pi release. This
uses Node.js and npm. Subsequent launches open the version Pi selected.

## Desktop agents

### LearnHarness, Craft Anything and GenOffice

**Open** configures the selected
Tiiny model through the publisher's provider driver. The launcher bundles the
driver for offline repair of existing installations. **Uninstall** restores
settings the driver owns.

### Goose and Cline

Cline requires WebKitGTK 4.1. Store uninstall is available for Linux packages
installed through the launcher.

- **Install and open.** **Get** installs the publisher’s Linux desktop package.
  **Open** connects it to the selected Tiiny. Cline selects the TiinyOS provider,
  default model and local execution, preserving other providers. If an open
  window uses another connection, quit and select **Open** again. Cline may
  also ask you to stop its hub.
- **Uninstall.** The launcher removes its app and menu entry and keeps settings.
- **Update.** After a version directory changes, installing or opening the app
  updates its menu shortcut. Both installers preserve custom shortcuts and keep
  the previous executable if replacement fails.
- **Two installed copies.** If TiinyOS also tracks an installation, **Open** uses
  the desktop controller to configure the model connection. **Uninstall launcher
  copy** removes the separate Linux installation.
- **Catalog changes.** If a listing changes or disappears, **My Agents** keeps the
  installed version’s details, **Open** and **Uninstall**. If the desktop installer
  recognizes another Linux release in the live catalog, the Store shows that
  release’s details and **Get**. **Open launcher copy** and **Uninstall launcher copy**
  act on the existing installation.

### Tiiny Studio

The Store installs the community media studio from its Linux AppImage. On first
launch, enter the Tiiny address and API key. [Publisher release](https://github.com/thezolon/tiiny-studio/releases/tag/v0.7.4)

### TiinyMeeting (partial support)

TiinyMeeting downloads about 286 MB including its runtime. Importing audio and
video needs FFmpeg from your distribution. Opening it
from the Store supplies the connected workspace's companion handoff. Its SQLite
meeting library stays in the user's profile after uninstall.

On a physical Tiiny, app 1.1.2 transcribed a synthetic microphone recording with
Whisper-large-v3-turbo. Qwen3.8-27B generated minutes from a saved transcript.
Both the timestamped transcript and minutes survived a restart. Synthetic
microphone and system playback capture also passed on KDE Wayland.

### Hermes Agent (partial support)

Hermes 0.23.6 completed a chat on a physical Tiiny using the TiinyOS provider.
Hermes 1.0.8 installed, chatted with a simulated endpoint and uninstalled in a
sandbox.
**Open** selects the connected Tiiny as its model provider. For launcher installs,
**Uninstall** restores prior provider settings and runs the publisher’s
data-preserving removal command. Use `hermes uninstall` for earlier or separate installs.

### Memmy

For fresh Store installs of Memmy, **Uninstall** stops both user services and
removes the release and launchers. It preserves the memory database, configuration
and workspaces. Earlier or separately installed copies require manual removal.
Memmy's installer requires Node.js and npm. After install, TiinyOS can check
Memmy and run **Uninstall** with bundled Electron, even if Node.js has since been
removed.

## Box apps (partial support)

TiinyMusic, n8n and Open WebUI are among the box apps. On box OS 0.1.61:

- TiinyMusic v1.1.6 generated and played a three-minute song with SongGeneration-v2-large and Qwen3.8-27B.
- TiinyImage v1.1.2 generated a 512 × 512 PNG with Z-Image-Turbo.
