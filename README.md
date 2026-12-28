<h1>
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/hero-still.webp">
    <img src="docs/img/hero.webp" alt="TiinyOS on Linux. Plug your Tiiny into Linux." width="1280">
  </picture>
</h1>

Run Tiiny's official desktop app on x86-64 Linux with a Tiiny box over USB or
Wi-Fi. Unofficial port. Not affiliated with or endorsed by Tiiny AI.

[Website](https://maci0.github.io/tiinyos-linux/) · [Watch the 70-second film](docs/tiinyos-linux.mp4) · [USB setup](docs/img/setup-usb.png) · [API setup](docs/img/setup-api.png) · [Plugin Store](docs/img/plugin-store.png)

<table>
  <tr>
    <td width="50%">
      <a href="docs/img/agent-store.png"><picture>
        <source media="(prefers-color-scheme: dark)" srcset="docs/img/agent-store-dark.png">
        <img src="docs/img/agent-store.png" alt="Browse desktop and terminal apps in the Agent Store">
      </picture></a>
    </td>
    <td width="50%">
      <a href="docs/img/microagent.png"><img src="docs/img/microagent.png" alt="Microagent installation page and terminal preview"></a>
    </td>
  </tr>
</table>

[Gauntlet installation page](docs/img/gauntlet.png). Screenshots use the desktop renderer with the bundled catalog.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/maci0/tiinyos-linux/main/install.sh | sh
tiinyos
```

[install.sh](install.sh) puts the launcher in `~/.local/bin` after checking its
SHA-256. The first start adds TiinyOS to the app menu and downloads TiinyOS
(148 MB) and Electron (124 MB) to `~/.local/share/tiinyos`. Later starts update
TiinyOS; `tiinyos update` updates the launcher. ARM64 computers are unsupported.

### Compatibility

| Component | Verified configuration | Coverage |
| --- | --- | --- |
| TiinyOS desktop | 1.1.5, Windows x64 bundle on Linux | Store, model requirements, offline artwork and sidebar recovery |
| Electron | 45.2.2, Linux x86-64 | Runtime checks and bundle loading |
| Tiiny Pocket | USB or Wi-Fi | Discovery and route failover. SSH requires service 0.1.62 or later. Tailscale is tested with a simulated Tiiny only |
| Gauntlet and Microagent | 1.71.0 and 0.71.0 | Local install, update, rollback and removal. Device installs use separate ARM64 packages |

## Command line

Run `tiinyos` to open the desktop. Help, version, schema, agent lists, and
previews work offline without the desktop installed.

```sh
tiinyos --help
tiinyos status --json
tiinyos status --watch
tiinyos doctor
tiinyos update --check
tiinyos update
tiinyos stores refresh
tiinyos models export --help
tiinyos agents list --json
tiinyos schema agents install
tiinyos agents install gauntlet --dry-run
tiinyos agents run gauntlet --help
```

Run `tiinyos stores refresh` and restart TiinyOS to apply updated listings from
`main`. The command saves both catalogs atomically and keeps the previous pair
if either fails validation. Model definitions extend the bundled catalog, and
personal definitions override Linux ones. Agent descriptions, categories, and
release notes update only for matching installer versions. New installers and
artwork require a launcher update.

Pipes and files get plain text: agent lists are tab-separated names and
versions. A terminal gets aligned columns, wrapped to its width. `NO_COLOR`
turns off color and bold. `--output json` writes data to stdout and, on failure,
a final JSON error to stderr. The [CLI Spec](https://clispec.dev/) schema
describes each command. Installs and uninstalls run without confirmation;
preview them with `--dry-run`.

Arguments after `agents run NAME` go to the agent, and those after
`models export TYPE CHECKPOINT OUTPUT` go to `tiiny-export`. Put desktop
switches after `tiinyos --`. Desktop and agent runs preserve child output.

`status` reads the local PC service and installed files. `status --watch` reads
them every second on a terminal and lists the last five connection changes with
their times, newest first, until Ctrl+C. `doctor` suggests
repairs (exit 3 if checks need attention). `update --check` queries GitHub and
Tiiny independently without installing (exit 4 if either fails). `doctor` and
`update --check` still print a usable report to stdout when they exit nonzero.

`update` (or `upgrade`) replaces the launcher with the newest release once its
SHA-256 matches the release's `SHA256SUMS`, and keeps the old file beside it as
`tiinyos.previous`. To go back, rename that file to `tiinyos`. An AppImage is replaced
in place. Update a deb or Arch package with your package manager; `update` leaves
those alone.

Downloads show one progress line on a terminal. When opened from the app menu, a
first start or update sends a desktop notification through `notify-send`, if
installed, and another when ready or failed.

### Repairs and version selection

On auth failure, the Store asks TiinyOS to recheck the active workspace. Sign
in on the device login screen if prompted, then reopen the agent. Pending
commands do not run automatically.

- With the desktop closed, `tiinyos doctor --fix` creates private app and data
  directories, restores owner access, and checks bundled launcher files against
  the embedded payload. It leaves the device and network untouched. Exit 3 means
  checks still need attention.
- `tiinyos support > report.json` writes version and readiness fields only. The
  report has no logs, paths, addresses, account records, or device IDs.
- With the desktop closed, `tiinyos rollback` picks the nearest older installed
  desktop and `tiinyos pin 1.1.5` picks that installed version. Both suspend
  desktop updates until `tiinyos unpin`. The launcher, Electron, and user data
  stay unchanged.
- `tiinyos agents update microagent` installs the bundled pin;
  `tiinyos agents rollback microagent` runs a verified older local copy
  (Microagent and Gauntlet only). Update again to return to the current version.
  Uninstall removes managed binaries and keeps user data. Local installs need
  the network for downloads and run without the box.

Load completions in the current shell after adding `tiinyos` to your PATH.

| Shell | Command |
| --- | --- |
| Bash | `source <(tiinyos completion bash)` |
| Zsh after `compinit` | `source <(tiinyos completion zsh)` |
| Fish | `tiinyos completion fish \| source` |

## What works

- [Model Store overlays](docs/model-store.md) support additional model
  definitions. Source badges distinguish Linux and personal entries.
- [Compile local checkpoints](docs/model-store.md#compile-a-local-checkpoint-on-linux)
  for the Pocket NPU with Tiiny Export. The
  [hybrid exporter](docs/model-store.md#hybrid-text-generation) runs embeddings,
  attention, long-context selection, residual connections, sparse experts and
  the output head on the NPU.
- The desktop has Chat, Model Store, Dashboard, Vault, History, Settings and
  built-in Tesseract OCR. Update the box OS from Settings.
- Switch between USB and Wi-Fi while the app runs. USB setup without
  NetworkManager prompts once for a password. TiinyOS detects active
  NetworkManager VPNs, WireGuard interfaces, and manual proxy settings in KDE
  Plasma and GNOME.
- [Tailscale](docs/how-it-works.md#remote-access-with-tailscale) gives remote
  access to the box.
- Other programs can use the box's API. One password prompt adds names such as
  `openai.api.tiiny` to `/etc/hosts`. See
  [connection and setup](docs/how-it-works.md#reaching-the-box).
- The [Agent Store](docs/agent-store.md) has desktop, terminal, and box apps.
  Box apps, Hermes Agent, and TiinyMeeting have partial support.

## Uninstall

Quit TiinyOS from its tray icon, then remove its local files.

```sh
rm -rf ~/.local/share/tiinyos ~/.tiinyai
rm -f ~/.local/bin/tiinyos ~/.local/bin/tiinyos.previous
rm -f ~/.local/share/applications/tiinyos.desktop ~/.config/autostart/tiiny-ai.desktop
```

If configured, remove the `tiinyos api names` block from `/etc/hosts` and any
`tiiny-usb-<mac>` NetworkManager profile. See
[uninstalling integrations](docs/how-it-works.md#uninstalling-integrations) for
leftover files.

## Development

Build on x86-64 Linux with Go 1.27, curl and tar. CI uses Go 1.27.5.

```sh
pack/build.sh                                                  # dist/tiinyos
for m in pcsvr fetch repackage; do (cd $m && go test ./...); done
```

[Repository layout](docs/how-it-works.md#repository-layout) · [Launcher configuration](linux/README.md) · [PC service API](docs/pcsvr-api.md) · [Brand](docs/brand.md)

The [website](site/) needs Bun 1.5. The [Site workflow](.github/workflows/pages.yml)
publishes it from `main`.

```sh
cd site && bun install
bun run dev                    # local preview
bun run check && bun run build # site/dist, with versions and agents from this repository
bun src/page/capture.ts        # record the terminal answers again after a CLI change
```

### Verify and release

Run `pack/verify.sh` with Python 3.11+, jsonschema, Pillow, Chromium, Noto
Sans, Bash, Zsh, and Fish. It downloads a checksum-pinned CLI schema, builds
twice in different timezones, compares SHA-256 checksums, runs Go/Python
tests, and checks CLI behavior, setup screenshots, and idle PC service cost
(5 s without discovery, 10 s with discovery: <2% of one CPU, <96 MiB RSS, and
voluntary context-switch limits of 40/s and 120/s respectively). Set `CHROMIUM`
to override the browser binary. Failed screenshots land under `.scratch/checks/`.

Run `pack/upstream.sh pinned` after building for desktop tests (Node 24+,
Chromium, network). `pack/upstream.sh candidate` probes the newest offered
desktop in a temp dir and checks path changes, parsing candidate JS without
launching it. Browser tests run only the checksum-pinned package.

The [Linux workflow](.github/workflows/linux.yml) checks PRs, `main`, and
release tags. Bump `const version` in `repackage/cli.go` and push a matching
annotated `vX.Y.Z` tag (CI rejects mismatches). The release job verifies
tested artifacts, signs provenance, publishes launcher/packages/license/payload
inventory/checksums, and re-downloads to verify files and version. Verify
attestations with `gh attestation verify tiinyos --repo maci0/tiinyos-linux`.
Check partial downloads with `sha256sum --check --ignore-missing SHA256SUMS`
and confirm your file is listed.

Six-hourly and manual runs check upstream compatibility and upload an
`integration-review` artifact. Review `report.txt` and `integrations.patch`
before `git apply`. The patch requires matching GitHub asset names and
SHA-256 digests across all pinned architectures; review other publishers,
source commits, and release-channel changes manually. Dependabot checks Go
modules and workflow actions weekly.

### Linux packaging and hardware checks

After `pack/build.sh`, run `pack/packages.sh` (GNU tar, binutils,
desktop-file-utils, squashfs-tools, gzip, zstd) to build Debian, Arch, and
AppImage packages in `dist/`, validate the desktop entry, and run each launcher
in a temp home (AppImage via extract-and-run; no system install).

Run `pack/hardware.sh` (curl, jq, powered Tiiny) to measure discovery via a
temporary PC service on an ephemeral loopback port with DNS, SSH, and USB setup
disabled. The script does not sign in or modify the box.

### Check an upstream release

Use a trusted, extracted TiinyOS package. The browser tests execute vendor code.
Set `candidate` to the directory containing `app.asar` and the fetcher's
`manifest.json`. Run from the repo root with Node and Chromium installed.

```sh
(
  set -eu
  : "${candidate:?set candidate to the extracted app directory}"
  command -v "${CHROMIUM:-chromium}"
  TIINY_TEST_ASAR="$candidate/app.asar" node --test tests/*.test.js
  python3 -B -m unittest discover -s tests
  mkdir -p .scratch
  python3 pack/paths.py "$candidate/app.asar" > .scratch/paths.txt
  cp docs/api-tracker.json .scratch/api-tracker.json
  python3 pack/tracker.py .scratch/api-tracker.json .scratch/paths.txt "$candidate/manifest.json"
  diff -u docs/api-tracker.json .scratch/api-tracker.json
)
```

Review added/removed paths before updating the tracker: `local-path` matches
an implemented method; `referenced` is a bundle literal (prefix, device, or
external route; scan cannot determine host or method). Check the Electron pin
and verified installer metadata in `fetch/main.go` before raising the fallback
version. Rebuild and smoke-test startup, Store, and offline mode.

## License

This repository uses the [MIT license](LICENSE). TiinyOS remains under Tiiny's
terms. The executable bundles 7-Zip 26.05 (`7zz`, LGPL-2.1 with BSD parts).
See `7zz-License.txt` and the [7-Zip source](https://github.com/ip7z/7zip/releases/tag/26.05).

## Plugin Store

Open **Plugin Store** in the sidebar (Ctrl+Shift+P) to set up, start or stop
Tailscale and ZeroTier One on the Pocket. **Check status** shows which services
run and their tunnel addresses; click an address to copy it. After a check, each
plugin offers only the actions its state allows. Every action signs in over SSH on
`localhost:60022` in a terminal and prompts there for Pocket sudo. The
window warns first when stopping a tunnel can end the current session.

Open the Tailscale sign-in URL or enter a private ZeroTier network ID, and
authorize the Pocket on the desktop's network. Keep Wi-Fi and power connected.
Check that the desktop reaches the Pocket's tunnel IPv4 address on TCP ports
39218, 80, and 3588.

To override local discovery for one launch, quit TiinyOS and run
`TIINY_POCKET_IP=10.12.0.2 tiinyos` with the Pocket's own trusted VPN address.
Omit the variable to restore USB and LAN discovery. Stop tunnels from a local connection to
avoid losing access.
