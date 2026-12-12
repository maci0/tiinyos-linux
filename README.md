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

## Install

```sh
curl -fLo tiinyos https://github.com/maci0/tiinyos-linux/releases/latest/download/tiinyos
chmod +x tiinyos && ./tiinyos
```

The standalone launcher adds TiinyOS to the app menu. On first
start it downloads TiinyOS from Tiiny (140 MB) and Electron (110 MB) to
`~/.local/share/tiinyos`. It checks for app updates at startup. ARM64 is unsupported.

## Command line

Run `tiinyos` to open the desktop. Help, version, schema, agent lists and
previews work offline without installing the desktop.

```sh
./tiinyos --help
./tiinyos status --json
./tiinyos doctor
./tiinyos update --check
./tiinyos agents list --json
./tiinyos schema agents install
./tiinyos agents install gauntlet --dry-run
./tiinyos agents run gauntlet --help
```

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

Load completions in the current shell after adding `tiinyos` to your PATH.

| Shell | Command |
| --- | --- |
| Bash | `source <(tiinyos completion bash)` |
| Zsh after `compinit` | `source <(tiinyos completion zsh)` |
| Fish | `tiinyos completion fish \| source` |

## What works

- **Desktop features** include Chat, Model Store, Dashboard, Vault, History,
  Settings and built-in Tesseract OCR. Update the box OS from Settings.
- Switch between **USB and Wi-Fi** while running. USB setup without
  NetworkManager prompts once for a password. TiinyOS detects active NetworkManager
  VPNs, active WireGuard interfaces and KDE Plasma or GNOME manual proxy settings.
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
checks the tested artifacts again before publishing the launcher, license
and checksums to GitHub. To verify a download, place all three files in one
directory and run `sha256sum --check SHA256SUMS`.

Daily and manual runs also check upstream compatibility and generate an
`integration-review` artifact. Review `report.txt` and `integrations.patch`
before applying with `git apply`. The patch requires matching GitHub asset
names and SHA-256 digests across all pinned architectures. Review other
publishers, source commits and changed release channels manually. Dependabot
checks Go modules and workflow actions weekly.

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
