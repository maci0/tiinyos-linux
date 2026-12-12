<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
    <img src="docs/logo-light.svg" alt="TiinyOS on Linux" width="400">
  </picture>
</h1>

Run Tiiny’s official desktop app on x86-64 Linux with a Tiiny box over USB or
Wi-Fi. This unofficial port has no affiliation with or endorsement from Tiiny AI.

## Install

```sh
curl -fLo tiinyos https://github.com/maci0/tiinyos-linux/releases/latest/download/tiinyos
chmod +x tiinyos && ./tiinyos
```

The standalone launcher (28 MB in v0.6.1) adds TiinyOS to the app menu. On first
start it downloads TiinyOS from Tiiny (140 MB) and Electron (110 MB) to
`~/.local/share/tiinyos`. It checks for app updates at startup. ARM64 is unsupported.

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

Build from source with Go 1.27, python3, curl and tar.

```sh
pack/build.sh                                                  # dist/tiinyos
for m in pcsvr fetch repackage; do (cd $m && go test ./...); done
```

[Repository layout](docs/how-it-works.md#repository-layout) · [Launcher configuration](linux/README.md) · [PC service API](docs/pcsvr-api.md)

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
