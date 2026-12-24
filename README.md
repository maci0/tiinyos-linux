<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
    <img src="docs/logo-light.svg" alt="TiinyOS on Linux" width="400">
  </picture>
</h1>

Run Tiiny’s official desktop app on x86-64 Linux with a Tiiny box over USB or
Wi-Fi. This unofficial port has no affiliation with or endorsement from Tiiny AI.

[Watch the 20-second tour](docs/tiinyos-linux.mp4) · [USB setup](docs/img/setup-usb.png) · [API setup](docs/img/setup-api.png)

| Agent Store | Microagent on Linux |
| --- | --- |
| [![Browse desktop and terminal apps in the Agent Store](docs/img/agent-store.png)](docs/img/agent-store.png) | [![Microagent installation page and terminal preview](docs/img/microagent.png)](docs/img/microagent.png) |

[Gauntlet installation page](docs/img/gauntlet.png). Screenshots use the desktop renderer with the bundled catalog.

## Install

```sh
curl -fLo tiinyos https://github.com/maci0/tiinyos-linux/releases/latest/download/tiinyos
chmod +x tiinyos && ./tiinyos
```

The standalone launcher adds TiinyOS to the app menu. On first
start it downloads TiinyOS from Tiiny (140 MB) and Electron (110 MB) to
`~/.local/share/tiinyos`. It checks for app updates at startup. ARM64 is unsupported.

### Compatibility

| Component | Verified configuration | Coverage |
| --- | --- | --- |
| TiinyOS desktop | 1.1.5, Windows x64 bundle on Linux | Store, model requirements, offline artwork and sidebar recovery |
| Electron | 45.2.2, Linux x86-64 | Runtime checks and bundle loading |
| Tiiny Pocket | USB or Wi-Fi | Discovery and route failover. SSH requires service 0.1.62 or later. Tailscale is tested with a simulated Tiiny only |
| Gauntlet and Microagent | 1.67.0 and 0.70.0 | Local install, update, rollback and removal. Device installs use separate ARM64 packages |

## Command line

Run `tiinyos` to open the desktop. Help, version, schema, agent lists and
previews work offline without installing the desktop.

```sh
./tiinyos --help
./tiinyos status --json
./tiinyos doctor
./tiinyos update --check
./tiinyos stores refresh
./tiinyos models export --help
./tiinyos agents list --json
./tiinyos schema agents install
./tiinyos agents install gauntlet --dry-run
./tiinyos agents run gauntlet --help
```

Run `tiinyos stores refresh` and restart TiinyOS to apply updated listings
from this repository's main branch. The command saves both catalogs together
and keeps the previous pair if either fails validation. Model definitions
extend the bundled catalog. Personal definitions take priority over Linux
entries. Agent descriptions, categories and release notes update only for
matching installer versions. New installers and artwork still require a
launcher update.

Agent lists default to tab-separated names and versions, including in pipes.
Use `--output json` for data on stdout and a final JSON error on stderr
on failure. The [CLI Spec](https://clispec.dev/) schema describes each command.
Install and uninstall run without confirmation. Preview either with `--dry-run`.
Arguments after `agents run NAME` go to the agent. Pass desktop switches
after `tiinyos --`. Both launch modes preserve child output.

`status` reads the local PC service and installed files. `doctor` suggests
repairs and exits 3 when a check needs attention. `update --check` queries
GitHub and Tiiny independently. It installs nothing and exits 4 if either
lookup fails. Both outcomes leave a usable report on stdout.

### Repairs and version selection

On an authentication failure, the Store asks TiinyOS to recheck the active
workspace. If prompted, sign in on the device login screen. Open the agent
again once connected. No pending command runs automatically.

- Run `tiinyos doctor --fix` with the desktop closed. It creates private app
  and data directories, restores owner access and checks bundled launcher
  files against the embedded payload. It leaves the device and network alone.
  Exit 3 means checks still need attention.
- Run `tiinyos support > report.json` to share version and readiness fields.
  It excludes logs, paths, addresses, account records and device identifiers.
- Close the desktop before selecting a version. `tiinyos rollback` selects
  the nearest older installed desktop. `tiinyos pin 1.1.5` selects that
  installed version. Both suspend desktop updates until `tiinyos unpin`.
  They leave the launcher, Electron and user data unchanged.
- `tiinyos agents update microagent` installs the bundled pin. Use
  `tiinyos agents rollback microagent` to run a verified older local copy.
  Update again to resume the current version. Rollback supports Microagent
  and Gauntlet. Uninstall removes their managed binaries and keeps user data.
  Local installs need network access for downloads and work without the box.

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
  for the Pocket NPU with Tiiny Export. The [hybrid exporter](docs/model-store.md#hybrid-text-generation) runs embeddings, attention, long-context selection, residual connections, sparse experts and the output head on the NPU.
- **Desktop features** include Chat, Model Store, Dashboard, Vault, History,
  Settings and built-in Tesseract OCR. Update the box OS from Settings.
- Switch between **USB and Wi-Fi** while running. USB setup without
  NetworkManager prompts once for a password. TiinyOS detects active NetworkManager
  VPNs, active WireGuard interfaces and KDE Plasma or GNOME manual proxy settings.
- Reach your Tiiny **away from home** through Tailscale. [Remote access](docs/how-it-works.md#remote-access-with-tailscale)
- For **API access from other programs**, one password prompt sets up names such as `openai.api.tiiny` in
  `/etc/hosts`. [Connection and setup guide](docs/how-it-works.md#reaching-the-box)
- Use the **Agent Store** for desktop, terminal and box apps. Box apps, Hermes
  Agent and TiinyMeeting have partial support. [Supported agents, downloads and uninstall](docs/agent-store.md)

## Uninstall

Quit TiinyOS from its tray icon, then remove its local files.

```sh
rm -rf ~/.local/share/tiinyos ~/.tiinyai
rm -f ~/.local/share/applications/tiinyos.desktop ~/.config/autostart/tiiny-ai.desktop
```

If configured, remove the `tiinyos api names` block from `/etc/hosts` and
any `tiiny-usb-<mac>` NetworkManager profile. For files each integration leaves behind, see
[uninstalling integrations](docs/how-it-works.md#uninstalling-integrations).

## Development

Build on x86-64 Linux with Go 1.27, curl and tar. CI uses Go 1.27.5.

```sh
pack/build.sh                                                  # dist/tiinyos
for m in pcsvr fetch repackage; do (cd $m && go test ./...); done
```

[Repository layout](docs/how-it-works.md#repository-layout) · [Launcher configuration](linux/README.md) · [PC service API](docs/pcsvr-api.md)

### Verify and release

Run `pack/verify.sh` with Python 3.11+, jsonschema, Pillow, Chromium, Noto
Sans, Bash, Zsh and Fish. It downloads a checksum-pinned CLI schema, builds
twice in different timezones, compares SHA-256 checksums, runs Go and Python
tests, and checks CLI behavior, setup screenshots and idle PC service costs.
The idle checks sample five seconds without discovery and ten seconds with
discovery enabled. Both require less than 2% of one CPU and 96 MiB RSS.
The voluntary switch limits are 40 and 120 per second respectively.
Set `CHROMIUM` to the browser executable if needed. Inspect failed screenshots
under `.scratch/checks/`.

Run `pack/upstream.sh pinned` after building for the desktop tests. It needs
Node 24+, Chromium and network access. `pack/upstream.sh candidate` probes
the newest offered desktop in a temporary directory and checks path changes.
It parses candidate JavaScript without launching it. Browser tests use only
the checksum-pinned package.

The [Linux workflow](.github/workflows/linux.yml) verifies pull requests,
main and release tags. Change `const version` in `repackage/cli.go` and push a
matching annotated `vX.Y.Z` tag. CI rejects mismatches. The release job
checks the tested artifacts, signs provenance and publishes the launcher,
packages, license, payload inventory and checksums. It downloads the release
again to verify the files and version. For releases with attestations, run
`gh attestation verify tiinyos --repo maci0/tiinyos-linux`. To check a
partial download, run `sha256sum --check --ignore-missing SHA256SUMS`
and confirm your file appears in the output.

Six-hourly and manual runs also check upstream compatibility and generate an
`integration-review` artifact. Review `report.txt` and `integrations.patch`
before applying with `git apply`. The patch requires matching GitHub asset
names and SHA-256 digests across all pinned architectures. Review other
publishers, source commits and changed release channels manually. Dependabot
checks Go modules and workflow actions weekly.

### Linux packaging and hardware checks

After `pack/build.sh`, run `pack/packages.sh` with GNU tar, binutils,
desktop-file-utils, squashfs-tools, gzip and zstd. The script builds Debian,
Arch and AppImage packages in `dist/`, checks the desktop entry and runs
each launcher in a temporary home. AppImage uses extract-and-run for this
test. No system installation is required.

Run `pack/hardware.sh` with curl, jq and a powered Tiiny to measure discovery
through a temporary PC service. It uses an ephemeral loopback port with DNS,
SSH and USB setup disabled. It does not sign in or change the box.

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

Expect a diff when the package changes. Review added and removed paths before
updating the tracker. A `local-path` matches at least one implemented method.
A `referenced` path is a literal in the bundle. It may be a prefix or a device
or external service route. The scan cannot establish the host or method. Check the Electron
pin and verified installer metadata in `fetch/main.go` before raising the
fallback version. Rebuild and smoke-test startup, the Store and offline mode.

## License

This repository uses the [MIT license](LICENSE). TiinyOS remains under Tiiny’s
terms. The executable bundles 7-Zip 26.05 (`7zz`, LGPL-2.1 with BSD parts).
See `7zz-License.txt` and the [7-Zip source](https://github.com/ip7z/7zip/releases/tag/26.05).

## Plugin Store

Open **Plugin Store** or press Ctrl+Shift+P. Choose Tailscale or ZeroTier One to configure, start or disable the Pocket's systemd service. Check status lists both services and tunnel addresses. Setup uses SSH on localhost port 60022 and prompts for Pocket sudo in a terminal.

Open the Tailscale sign-in URL or enter a private ZeroTier network ID. Authorize the Pocket on the same network as the desktop. Keep Wi-Fi and power connected. Confirm the desktop can reach the Pocket's tunnel IPv4 address on TCP 39218, 80 and 3588.

Quit TiinyOS and run `TIINY_POCKET_IP=10.12.0.2 ./tiinyos` with the actual tunnel address. This replaces local discovery for that launch. Use only a trusted VPN address. Omit the variable to restore USB and LAN discovery. Stop tunnels from a local connection to avoid losing access.
