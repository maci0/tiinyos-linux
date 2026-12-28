# Provenance

## Publication layout

The gitignore excludes vendor installers, downloaded TiinyOS and Electron
(`linux/app/`), Electron profile data, `dist/`, `.scratch/`, and
`repackage/payload.zip`. `dist/tiinyos` and `payload.zip` hold this project's
files only; each user's launcher downloads the official TiinyOS installer from
Tiiny. The connect stub returns a local user with an empty email. Tests use
placeholder device ID `TNYM000000000000000`.

## Agent Store fallback catalog

The Linux PC service includes public listing and integration metadata from the
November 9, 2026 device catalog. The packaged first-run fallback omits a
private-network carousel image and an internal community URL. A successful device
response takes precedence, followed by the saved profile catalog, then the
fallback during upstream failures. Publishers and Tiiny host the packages
referenced by these records.

Craft Anything uses its upstream release’s unmodified 128-pixel Linux icon. The
ArtCraft team owns the raven artwork.
[Upstream icon and attribution](https://github.com/storytold/craft-anything/tree/v0.6.1/assets/app-icon)

OpenCode and Pi use Tiiny's catalog icons. Pi’s catalog URL identified its image in the desktop artwork cache. [OpenCode](https://files.tiinycdn.com/aibox-app/blobs/agent_store/opencode.png), [Pi](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/blobs/agent_store/Pi.png).

Decepticon's model connection is applied by `integrations/decepticon/provider.cjs`,
which writes `~/.decepticon/.env` the way `decepticon onboard` does for its Custom
OpenAI-compatible provider: generated LiteLLM/Postgres/Neo4j secrets, the Tiiny
grant as `CUSTOM_OPENAI_*` (loopback host rewritten to `host.docker.internal`),
and `DECEPTICON_AUTH_PRIORITY=custom_openai_api`. `integrations/decepticon/env.example`
is Decepticon's v2.2.2 template, overlaid by the same algorithm the launcher's
`WriteEnvFromEmbed` uses. Both are pinned to catalog v2.2.2.

Decepticon's icon crops the chameleon-and-magnifier mark from the publisher's
banner onto a dark square tile, and its preview is the publisher's workspace
screenshot. BitterSecurity owns both.
[Banner](https://github.com/BitterSecurity/Decepticon/blob/main/assets/logo_banner.png),
[Workspace screenshot](https://github.com/BitterSecurity/Decepticon/blob/main/assets/web-preview/01-workspace.png).

TradingAgents, Goose and Cline use Tiiny's published square artwork.
[TradingAgents](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/blobs/agent_store/TradingAgents.png),
[Goose](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/blobs/agent_store/Goose.png),
[Cline](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/blobs/agent_store/Cline.png).

## 2026-12-29 (Plugin Store window, website filter and previews)

- **Owner and reason.** The repository owner asked for a better UI and left the choice
  open.
- **Plugin Store.** The window has the setup windows' scene: the bar is lit while Tiiny
  is connected and light runs along it while a terminal works. Each plugin has the same
  mark: outline (not checked), two dots (off), lit bar (on). After a check, plugins offer
  only the actions their state allows. Addresses can be copied. ZeroTier enabled but not
  running, shown as "Off" before, has its own state. The window is 560 x 510.
- **Website.** Agent filter and search, screenshot previews, terminal completion, a
  second plug button, copy feedback and the current section in the header. Review
  before commit fixed Shift+Tab in the terminal, silent route announcements, lost focus
  after "Restore all links" and a missing focus outline, and removed a reading-progress
  line that was amber without meaning connected.
- **Verification.** In Electron 45.2.2 on a virtual display, 17 window states fit in
  light and dark, and clicks, keys, copying and focus worked. `tests/release_checks.py`
  now compares the window with `docs/img/plugin-store*.png` and allows amber only while
  connected. 116 Node tests, the build, Go and Python tests and the site's check and
  build passed. The website was checked in Chromium at 1440 and 390 px.
- **Failed once.** The discovery-enabled idle check read 31.9 times a second (limit 20),
  then 8.2 on a second run. `pcsvr` is unchanged; see 2026-12-26.
- **Not verified.** The window against a real Tiiny.

## 2026-12-29 (live status in the terminal)

- **Owner and reason.** The repository owner asked for a surprising improvement
  to the UI.
- **Change.** `tiinyos status --watch` reads the status every second, lights the
  mark's bar from left to right when a box connects, and lists the last five
  connection changes with their times. Ctrl+C prints the last readout and exits 0.
  It needs a terminal and refuses pipes and `--json` with exit 2.
- **Unchanged.** `status` without the option prints the same bytes. In
  `repackage/testdata/help.txt`, only the `status` line differs.
- **Verification.** Go tests for `repackage` (with the race detector) and `fetch`
  passed. The built launcher ran at 80x24 and 40x14 in a terminal emulator against
  a stub service that connected, disconnected and changed route. No real box was
  used.

## 2026-12-28 (film tools: 4K, missing shot)

- **Owner and reason.** The repository owner asked for the film in 4K, then
  stopped the work before any 4K frame was rendered.
- **Change.** `film.sh frames4k` and `film.sh cut4k` render, grade and encode in
  3840x1608. `film.sh frames` left out the shot `launch` when no shot was named;
  it now renders it.
- **Verification.** At 1920 wide, five graded frames are byte-identical to the
  film's. The title and end card were checked in 4K on two enlarged frames.
  Rendering in 4K and the 4K encode have not been run.

## 2026-12-27 (second film: new scenes, edit and score)

- **Owner and reason.** The repository owner asked for a more ambitious and more
  realistic film with a new score, revised against an outside critic's notes on
  stills, clips and sound.
- **Film.** `docs/tiinyos-linux.mp4` is now 1680 Cycles frames, 70 s at 24 fps.
  It replaces the 1312-frame film of the entry below, scenes and score included.
  `site/film/timeline.json` holds the cuts and cues for picture, text and music.
  The only words are the name at the start and the end card.
- **Landscape.** REMA v2 elevation data as before. The wall behind the mark is
  resampled to 1.5 m with added rock relief, textured from an 8k rock scan (Poly
  Haven, CC0). The stars are NASA's Deep Star Maps 2020. The snow crystal comes
  from a growth model and the aurora from a simulated volume. The Poly Haven
  skies are no longer used.
- **Score.** `sound/score.py` writes 1035 notes on 43 tracks at 72 BPM. The
  sampled instruments and room recordings are listed in `docs/brand.md`; the
  website carries the credits that their licenses ask for.
- **Generated effects.** Nine sound effects are generated clips. They are in the
  film's mix and not in the repository; the website says that they are generated.
- **Website.** The film section has no visible heading or story text; screen
  readers get both. Captions describe the sounds. The hero posters, the social
  preview and the README banner were rendered again with the box at its measured
  size.
- **Rendering.** 520 frames were rendered on the owner's RX 7900 XTX and 1160 on
  rented RTX 4090s, up to eight at a time, for $5.46 with all revisions. Three
  frames of `join` rendered on both differ by at most 3 of 255 in any broad area.
- **GPU faults.** The driver reset the card six more times on 2026-12-27: four
  times between 00:53 and 01:00, then at 13:50 and 14:08, again crashing other
  running programs. The first four came before `kit.py` capped the Cycles batches,
  which had run longer than the 2 s the driver allows. The last two came with the
  cap, while HIP RT was starting; `kit.py` now turns it off. Why HIP RT faulted
  is unknown. With both changes no render has reset the card. No shot renders on
  the CPU any more.
- **Critic.** It never ran out of notes. In the last round it gave the stills of
  the whole film 79 for realism, 83 for impact and 86 for craft, and the five
  clips it saw between 61 and 87. It had two serious notes. One was that no shot
  showed the light leaving the box: `launch` (frames 960 to 999) was added for
  that. The other rested on an old cue in its brief. `hero` and `status` were
  reframed after smaller notes. These three shots were not reviewed again, because
  the critic's account ran out of credit.
- **Verification.** The encoded film has 1680 frames, 70.0 s, bt709, -14.2 LUFS
  and a -1.1 dB true peak. Every shot was checked for flicker, and the key sounds
  are within 2 ms of their frames. `bun run check`, `bun run build`, biome, ruff
  and black pass, as do the 115 JavaScript tests and five Python test modules. In
  Chrome the page loads the film only on play, and mouse, keyboard and captions
  work. `ty` finds nothing but missing Blender and numeric modules; with type
  stubs for Blender it reports about 300 mismatches, which are open. The mix was
  judged only by measurements and by the critic.

## 2026-12-27 (new film, score, website film section, box size)

- **Owner and reason.** The repository owner asked for a photorealistic Blender
  film rendered on their GPU, an orchestral score from MIDI and sampled
  instruments, the film on the website, and the box at its real size.
- **Film.** `docs/tiinyos-linux.mp4` is now 1312 Cycles frames, 1920x804 at 24 fps,
  built by `site/film/film.sh`. It replaces the 26 s tour drawn from the website's
  hero scene. `film.ts` and `render.ts` keep only the posters, banner and preview;
  the old synthesized `score.py` is gone.
- **Terrain.** REMA v2 elevation data around 71.87 S 6.9 E, CC BY 4.0. The website
  carries the credit. Skies are from Poly Haven (CC0).
- **Score.** `sound/score.py` writes the MIDI file. `sound/play.py` plays it
  through sfizz with VSCO 2 CE and VCSL (CC0), and through FluidSynth with
  MuseScore General (MIT). The samples are not in the repository.
- **Box.** The maker's product pictures measure 142 x 80 x 21.7 mm plus 2.4 mm feet,
  with 10 mm corners. tiiny.ai's text says 142 x 87 x 22 mm, which does not match
  the proportions in its pictures. The film and the website's hero scene, which had
  25 mm and 12.5 mm corners, now use the measured size.
- **Text.** The owner asked for no platitudes. Website headings, the film's titles
  and 16 agent descriptions (`linux/agent-details.json`, `linux/agent-store.js`,
  `site/src/page/facts.ts`) now state plain facts. The Gauntlet and Microagent
  pictures in `docs/img` were taken again with the new text.
- **GPU faults.** Rendering the `desk` shot on an RX 7900 XTX (Blender 5.3.1) hung
  the GPU three times on 2026-12-26, at 23:30, 23:31 and 23:37. Each driver reset
  crashed other running programs. Turning HIP RT off did not help; the cause is
  unknown. `desk` and `agents` render on the CPU.

## 2026-12-26 (upstream audit, agent pins, catalog refresh and export flags)

- **Owner and reason.** Checked Tiiny's official channels, CDN, Agent Store,
  Model Store and `Tiiny-AI/tiiny-export` for new TiinyOS changes to reverse
  and fold in.
- **TiinyOS desktop and box service.** `help.tiiny.ai` continues to publish
  TiinyOS 1.1.5 and Service 0.1.64 (`tiinyos-1.1.5-windows-amd64.exe`,
  147,772,792 bytes). `tiinyos-1.1.6-windows-amd64.exe` and
  `tiinyos-1.1.7-windows-amd64.exe` on `files.tiinycdn.com/update/blobs/` have
  older Dec 21 timestamps; inspecting `1.1.6`'s `app.asar` confirmed internal
  `package.json` version `1.1.5` and zero API path differences from `1.1.5`.
  `tiiny-upgrade-r34.zip` now ships an official `upgrade-tiiny-linux.sh`.
- **Agent Store and TiinyMeeting.** Refreshed `pcsvr/store-catalog.json` from
  `webagent.tiinycdn.com/apps/metadata` (34 publisher listings, adding Pocket
  web apps `wa-edgeever` and `wa-gameanything`, updating `wa-dailymail`,
  `wa-deepseekharness`, `wa-tiinystudio`, and `tiiny-meeting`'s 1.1.3
  integration bundle) and synced the 17 new/updated offline preview images in
  `linux/agent-previews/` while removing 10 unreferenced orphans. Hardened the
  Linux `tiiny-meeting` companion handoff in `linux/main.js` and
  `linux/agent-store.js` with directory symlink checks, `fsync` before atomic
  rename, and `tiinyOsVersion` format validation.
- **Agent pins.** Updated 11 upstream Linux agent pins across `linux/agents.sh`,
  `linux/agent-details.json`, `pcsvr/linuxstore.go` (preserving Tiiny's macOS
  `bundleVersion` matches), `README.md`, and `site/index.html`: `opencode`
  v2.6.7, `pi` v1.12.0, `goose` v1.64.0, `cline` v0.0.52, `oh-my-pi` 19.8.14,
  `gauntlet` 1.71.0, `microagent` 0.71.0, `tradingagents` 1.0.4, `genoffice`
  0.15.893, `coopanion` 0.2.31, and `memmy` 1.3.1.
- **Model export.** Updated `tiinyos models export TYPE CHECKPOINT OUTPUT
  [ARGS...]` in `repackage/export.go` to forward extra `tiiny-export` 0.2.0+
  flags (such as `--context-length` and `--dflash2` for `muse_glimmer_1_5_30b`)
  while blocking overrides of wrapper-managed staging flags and rejecting extra
  flags on `qwen4_35b_a3b`. Checked `Tiiny-AI/tiiny-export` through `cfd57e3`
  (no Qwen4 profile yet).
- **Verification.** `go vet` and `go test -count=1 ./...` passed in `fetch`,
  `pcsvr`, and `repackage`; 16 Python unit tests passed; `site` synced,
  linted, and built cleanly; `pack/upstream.sh pinned` verified 193 API paths
  (0 added, 0 removed) and passed the desktop Node test suite with the 1.1.5
  bundle.

## 2026-12-26 (condensed documentation and comments)

- **Owner and reason.** The repository owner asked for denser Markdown and code
  comments with unchanged meaning, and for lasting rules.
- **Change.** Edited 6 Markdown files and 14 source files. `docs/pcsvr-api.md` now
  states repeated WireGuard, temporary-key, capture and uncalled-route facts once,
  and names `fetch/main.go` instead of the absent `pack/fetch.py`. `agents.md`
  became `AGENTS.md`, with exclusions and an equivalence rule.
- **Verification.** Source without comments is identical before and after. Go tests
  in `fetch` and `pcsvr`, Python and Node tests, and the site's checks passed.

## 2026-12-26 (idle reads, Memmy download size, live update test)

- **Owner and reason.** The repository owner asked to fix the points the entry
  below left open.
- **Idle reads.** The service runs `tailscale status --json` every 10 s, down from
  every 2 s, until a Tiiny is reachable or advertised on Tailscale. It then
  returns to 2 s. A remote Tiiny can take up to 8 s longer to appear.
- **Memmy.** Its download size was the 18,001-byte `install.sh`. It is now the
  23,987,913-byte archive that script fetches; npm packages come on top.
  `pack/agent_updates.py` records the archive size for later versions, and the
  site build rejects a download below 0.5 MB.
- **Verification.** The discovery-enabled idle check passes on the host where it
  failed. A build labelled 0.12.0 updated itself to the published 0.12.1 with the
  checksum in that release's `SHA256SUMS`, and renaming `tiinyos.previous`
  restored 0.12.0. Go tests in `pcsvr`, 17 Python tests, and the site's checks and
  build passed.

## 2026-12-26 (modeled box, install script, launcher update, text pass)

- **Owner and reason.** The repository owner asked for a website box that looks
  like the real Tiiny Pocket, an install script for `~/.local/bin`, a launcher
  that updates itself, and an edit of the documents and website text.
- **Box.** `site/src/scene/props.ts` models the box in code after photos on
  tiiny.ai and in Yanko Design's article. The repository includes no photo,
  render or wordmark from them. The amber light moved from an invented front bar
  to the power button. `bun film/render.ts posters` draws the website posters;
  the posters, banner, link preview and tour were rendered again.
- **Install.** `install.sh` downloads the latest release, checks its SHA-256
  against `SHA256SUMS` and installs `~/.local/bin/tiinyos`.
- **Update.** `tiinyos update` and `tiinyos upgrade` replace the launcher after
  the same checksum check and keep the old file as `tiinyos.previous`. They
  refuse files under `/usr` except `/usr/local`, and replace an AppImage in place.
- **Text.** Edited the README, the website, `linux/README.md` and the guides in
  `docs/`: restored missing subjects, removed bold labels, and changed
  `./tiinyos` to `tiinyos`. Fixed a dead link and a repeated phrase in
  `docs/pcsvr-api.md`. Older ledger entries are unchanged.
- **Verification.** Go vet and tests passed in `fetch`, `pcsvr` and `repackage`,
  as did 16 Python tests, shellcheck on `install.sh`, and the site's type check,
  lint and build. `install.sh` installed 0.12.1 from the live release into a
  scratch home. Chromium screenshots at 1440 and 500 px showed the new box and
  the install section. In a separate copy, the build was reproducible and the CLI
  schema, setup screenshot and discovery-disabled idle checks passed.
- **Failed.** The discovery-enabled idle check read 36 times a second; its limit
  is 20. Commit 9ba515b reads as often on the same host. That host has Tailscale
  installed, and the service runs `tailscale status --json` every 2 s. The
  measured counter includes finished child processes.
- **Not verified.** `tiinyos update` against a published release, since none
  contains the command yet. The `install.sh` address works after a push to `main`.

## 2026-12-25 (new design, website, terminal output)

- **Owner and reason.** The repository owner asked for a redesign of the branding,
  website, app and every other visible surface, and for a GitHub Pages site.
- **Brand.** New icon, wordmark, colors and rules in [brand.md](brand.md): two i's for
  the computer and the box, joined by one bar of light while connected. The mark is
  original. [SUSE and SUSE Mono](https://github.com/SUSE/suse-font) 2.001 (OFL 1.1,
  no reserved font name) are subset by `site/fonts/build.py`, which also redraws
  SUSE Mono's 1.
- **Website.** `site/` is a static page with a three.js 0.188.0 scene. Versions,
  agents and compatibility come from this repository at build time. Its terminal
  answers were recorded from the launcher; the connected ones used a simulated Tiiny.
- **Desktop.** Redrawn USB and API setup windows, a Plugin Store window with its own
  sidebar row, and model badges beside the name. TiinyOS 1.0.x, which ships no
  Control Center, gets a new status page. Setup says whether the password prompt was
  closed (`pkexec` 126) or setup could not run as administrator (127).
- **Command line.** `status`, `doctor`, `update`, `agents list` and help have a
  terminal layout. Downloads show one progress line, and a start without a terminal
  sends desktop notifications. Piped output is unchanged, except that
  `agents install` writes plain download lines to stderr instead of curl's meter.
- **Pictures.** Agent Store pictures come from `pack/screenshots.js`, which draws the
  1.1.5 renderer in its own theme; the earlier ones fell back to a serif font. The
  Gauntlet 1.67.0 and Microagent 0.70.0 previews are new terminal captures. The
  README banner, link preview and tour are rendered from the hero scene; the tour's
  music is synthesized by `site/film/score.py`.
- **Verification.** Two builds in different timezones were byte-identical. Go tests and
  `go vet` passed in all three modules, as did 115 Node tests with the 1.1.5 bundle, 11
  Python tests, and the Debian, Arch and AppImage build with a start of each. The setup
  and Plugin Store windows ran in the 1.1.5 desktop against a simulated Tiiny, with
  stand-ins for `pkexec`, `ssh` and the terminal. 147 piped commands matched 0.11.0.
  In headless Chromium the site passed scripted checks for keyboard use, copy buttons,
  reduced motion, no JavaScript and sideways scrolling from 320 to 1920 pixels. Header
  text kept a contrast of at least 9.1:1 in the six window and light states measured.
- **Open.** `tests/release_checks.py` passed except idle file reads with discovery on:
  31 per second against a limit of 20 on this host. The committed service read as often.
- **Not verified.** A physical Tiiny, a real password prompt, a delivered desktop
  notification, Wayland, Safari, Firefox, phones and screen readers.

## 2026-12-24 (Decepticon model connection)

- **Owner and reason.** The repository owner asked to fix the connection recorded
  as not expected to work on 2026-12-23.
- **Change.** `pcsvr` serves the model routes on Docker's default bridge while
  Decepticon holds a grant. [Rules](pcsvr-api.md#container-model-gateway) The
  generated `.env` also sets `DECEPTICON_LITELLM_MODELS=custom/default`.
  Decepticon 2.2.2 agents request that model, and its proxy rejected it as unknown
  without this setting.
- **Verification.** Decepticon's published 2.2.2 LiteLLM container, on its own bridge
  network and with the generated `.env`, returned a chat reply from a simulated
  Tiiny. Another container got 404 for the device list and grant routes and 401
  without a key. A Go test covers peer, key, path and revocation checks.
- **Not verified.** The complete Decepticon stack and a physical Tiiny.

## 2026-12-23 (TiinyOS 1.1.5, agent updates, Tailscale and outbound file bridge)

- **Owner and reason.** The repository owner asked to upgrade to the latest
  versions and reverse engineer what changed.
- **Desktop.** The published pin is 1.1.5, SHA-256
  `ff8d2dcd50447bb2841d5279cf81231ad76de018cb8dc55c0d0bacb4c51d8e19`,
  147,772,792 bytes. Tiiny Help lists it and the update endpoint offers it.
  Builds up to 1.1.7 exist on the CDN and are not offered. The Store adapters,
  packaged catalog, artwork and API tracker follow 1.1.5. The tracker gained 12
  paths and lost none.
- **Agents.** Tiiny Studio 0.7.4, Oh My Pi 19.8.10, Gauntlet 1.67.0, Microagent
  0.70.0, TradingAgents 1.0.3, ZCode 4.2.1, Craft Anything 0.7.0, LearnHarness
  0.9.3, GenOffice 0.15.259, Coopanion 0.2.30, Memmy 1.3.0, Hermes 1.0.8 and
  TiinyMeeting 1.1.4. OpenCode, Pi, Goose and Cline stay at the versions in
  Tiiny's catalog because the Store offers them only on an exact match.
- **Service.** PC service 0.1.64 was compared with the 1.1.2 service by function
  list, strings and disassembly. `pcsvr` gained the outbound file bridge and
  Tailscale discovery. [Rules](pcsvr-api.md#tiinyos-115)
- **Fetcher.** 1.1.5 renamed the packed service program, so new installs lost the
  offline API documents. Both names are now read.
- **Dependency.** `golang.org/x/crypto` 0.62.0.
- **Correction.** The Decepticon guide claimed its container reaches the Tiiny
  endpoint. The endpoint listens on loopback only, so Docker Engine containers
  are not expected to reach it. No live Docker stack was tested.
- **Verification.** The Go, Store, Chromium renderer, desktop helper, Python and
  release checks passed with the 1.1.5 bundle and Electron 45.2.2. In a network
  namespace, a stand-in `tailscale` and device appeared in the 1.1.5 desktop's
  device list, received requests from the Tailscale address and disappeared when
  the tunnel stopped. Oh My Pi, Microagent, TradingAgents, Craft Anything and
  Hermes replied through a simulated model endpoint.
- **Not verified.** Nothing ran against a physical Tiiny or a real tailnet. ZCode,
  Tiiny Studio, Coopanion and Memmy were downloaded and checksummed, not run.

## 2026-12-06 (connection warnings)

The 1.1.2 Apple Silicon installer has SHA-256
`eee7b5214134010d7cd118513617a29751587a9371195fbe3ae81302c0021c77`. Its desktop
JavaScript is under `Contents/Resources/app/dist`. Both the macOS and Windows
builds enable the network observer on Linux. The macOS helper reports system VPN
status and manual HTTP, HTTPS or SOCKS proxy settings over a local pipe. The
desktop rechecks the findings before showing its notice.
[macOS installer](https://files.tiinycdn.com/update/blobs/tiinyos-1.1.2-macos-arm64.pkg)

The Linux helper speaks protocol 1, reads NetworkManager connection
types and kernel WireGuard link state, and checks the current KDE Plasma
or GNOME proxy settings. Unavailable sources report an unknown state.
The desktop receives fingerprints for matching settings. In isolated
profiles, the real KDE and GNOME tools reported manual, automatic and
disabled settings as expected. The shipped desktop controller accepted
a simulated VPN and proxy change, confirmed it and issued its combined
notice. The global text-selection hook in 1.0.3 was absent from the
1.1.2 desktop packages inspected here.

## 2026-12-05 (TiinyOS 1.1.2 desktop update)

Tiiny Help published the Windows x64 installer for 1.1.2 while the
Windows update endpoint still offered 1.1.0. The launcher downloads
the published installer and checks its SHA-256. Version 1.1.2 uses
`dist/main/index.js` and Electron 45.2.2. The shipped Windows
`local-log-files.node` prevented startup on Linux. The launcher
supplies a Linux implementation for the state and log ABI while
keeping the existing Linux PC service.

The app loaded its desktop renderer under Xvfb and KDE Wayland and received its
device list through the local PC service. The service saw no box during these
checks. The new desktop stores its profile under `data/config/TiinyOS Next`. The
previous app and profile remained. Account and app data migration went unverified.

## 2026-11-10 (websocket leak on /devices_list/ws)

The owner reported TiinyOS's Electron main process (pid 444676) holding
about 28,000 connections to its pcsvr on 127.0.0.1:60000. `ss` showed
28,225 ESTABLISHED on both ends, each having sent one ~582-byte
handshake and still receiving pcsvr heartbeats; their send times grew
by 2,880 per hour (one per 1.25 s) over the 10.7 h run, until the
ephemeral port range (32768-60999) was exhausted (`go test` could no
longer bind 127.0.0.1:0). The app's main process reads the device list
by opening `/devices_list/ws`, taking the first frame and calling
`close()` (`getPcServiceDeviceListWsUrl` caller in `out/main/index.js`).
`devicesWS` (`pcsvr/main.go`) stopped reading after the client's close
frame but never answered it or returned, so neither side closed. It now
answers a client close with a close frame (status 1000) and returns,
closing the connection; `TestDevicesWSClosesOnClientClose` failed
before (no close frame within 2 s) and passes after; `go test -race`
passes. With the fixed build the connections to :60000 stayed at 3 over
three minutes while short polls kept opening and closing (8 client ports
seen in 15 s).

## 2026-11-09 (clean reinstall; tiinyai:// handler, 23:12 to 23:27)

The owner requested a complete uninstall, README reinstall, then cleanup
of earlier Wine and Faugus attempts. Removed by
exact path (processes stopped by PID first): `~/.local/share/tiinyos`,
`~/.tiinyai`, the menu and autostart entries, each integration's files,
the KiloCode extension and the test-created VSCodium `settings.json`,
the `tiiny-usb-*` NetworkManager profile and the `/etc/hosts` block
(pkexec). Files that predated today (OpenCode `opencode.jsonc`, Pi
extensions and skills, the rest of `~/Library`) were kept; Pi's
`auth.json` went back to `{}`. The README install (`curl -fLo tiinyos
.../releases/latest/download/tiinyos`, sha256 matching v0.3.0's
`SHA256SUMS`) had the app up in 18 s; pcsvr recreated the NetworkManager
profile without a prompt, found the box at 172.29.41.121, and the owner
accepted the API names prompt (block written 23:18:09). The Wine
install was removed from the shared `~/.wine` (program and data
folders, Start Menu link, registry keys via `wine reg delete`), the
`~/Faugus/tiinyos` prefix and its `games.json` entry (Battle.net kept),
the Wine menu entries and icons, and both downloaded Windows installers.

The owner asked about `tiinyai://` registration. The launcher sets it (`tiinyos.desktop` has `MimeType=x-scheme-handler/tiinyai`;
`xdg-mime query default x-scheme-handler/tiinyai` gives
`tiinyos.desktop` through `mimeinfo.cache`). `xdg-open
'tiinyai://tray-panel/?presentation=tray-only'` started `tiinyos.sh`
with the URL and passed it to Electron. The running app receives it through `second-instance`. A fresh profile logs only warnings, so the
hand-over was not seen in the app log.

## 2026-11-09 (Cline on Linux; README status table, 23:00 to 23:10)

The owner confirmed Goose works and asked to try Cline. Tiiny's macOS
bundle (`cline-darwin-arm64-integration-v0.0.48.zip`) keeps the
provider in `~/.cline/data/settings/providers.json` through
`runtime.cjs` (no macOS dependency for `begin`, `configure`, `restore`,
`rollback`); everything else (app checks, launch, hub, `frontend.cjs`
writing WKWebView localStorage under `~/Library` with `/usr/bin/sqlite3`)
is macOS or Windows only. Upstream `cline/cline` `desktop-v0.0.48`
publishes `Cline_0.0.48_amd64.deb` (`72cb5990...`, 170534396 bytes):
`usr/bin/cline-app` (Tauri, links `libwebkit2gtk-4.1`) and
`usr/bin/cline-cli` 3.0.73. In a throwaway HOME the Linux app kept its
UI state in `~/.local/share/bot.cline.app/localstorage/tauri_localhost_0.localstorage`
(ItemTable `key TEXT, value BLOB`, UTF-16 JSON; the same keys as macOS,
`lastProvider` empty). Added `linux/integrations/cline/` (install,
detect, configure, open, uninstall, rollback, cleanup scripts and
`frontend.js` using `node:sqlite`, which sets the three keys the macOS
script sets and restores them on uninstall) and the pcsvr entry.

Through the Agent Store on the owner's desktop: the first Get failed in
configure (`cline hub ensure`: a hub from the throwaway-HOME test held
port 25463 without a discovery record in the real HOME); after stopping
those test processes by PID the retry installed it, Open started
`cline-app` with `lastProvider: "tiinyos"`, execution target `local` and
onboarding completed in its storage, and `cline-cli -P tiinyos` answered
"cline ok" from the box. In the throwaway HOME the configured app opened
past onboarding to its session list. The README now leads with a
works/does-not table; integration leftovers moved to
`docs/how-it-works.md`.

## 2026-11-09 (Goose answers through the box, 22:58)

The Goose 1.54.0 install from the Agent Store ships its CLI at
`app/usr/lib/goose/resources/bin/goose`; with the `~/.config/goose`
config that TiinyOS's Open wrote, `goose run --no-session -t "Reply with
exactly: goose ok"` started a session on "openai default" and answered
"goose ok" from the box.

## 2026-11-09 (Agent Store integrations on Linux, 22:00 to 22:55)

The owner chose to add the integrations that have official Linux
builds. The box's store metadata (`agent-services
/api/services/apps/metadata`, served by box OS 0.1.39, plain JSON)
lists `integration_body` platforms per tool, each with a script bundle
(`bundle_url`, sha256, size) and an `artifact`; only darwin and windows
platforms exist. `pcsvr/linuxstore.go` now adds `linux-x86-64` to the
app list and `integration_body` for: OpenCode (upstream
`opencode-linux-x64.tar.gz` v1.18.35, GitHub digest
`c8f888b4...`), Pi (`badlogic/pi-mono` v0.84.4 `pi-linux-x64.tar.gz`,
`c2f3c3e6...`, for Tiiny bundle v1.1.0), Goose (`aaif-goose/goose`
v1.54.0 `goose_1.54.0_amd64.deb`, `3ae99bae...`) and OpenClaw (its
own install script, which handles Linux, reused as is). Each entry keeps
Tiiny's macOS script bundle and is added only while that bundle's
artifact version is the pinned one (`TestLinuxIntegration*`).
`linux/main.js` copies `linux/integrations/common` and `<app>/` into the
bundle and replaces the scripts that need macOS (Terminal/`osascript`,
`open`, `.app`, `ditto`); Tiiny's `runtime.js`/`configure.js` run
unchanged (read: no platform branch other than win32 for OpenCode and
Pi).

Checked on the owner's desktop through the Agent Store (DevTools on
loopback for the clicks): each showed the Linux size, Get installed it,
Open started it. OpenCode 1.18.35 in Konsole, and `opencode run -m
hardware-box/default` answered "opencode ok" through the box (with
separate XDG dirs: the owner's own OpenCode database is from another
version and fails with "Database is not empty and has no session
table"). Pi 0.84.4 in Konsole; `pi --provider hardware-box -p` answered
"pi ok". OpenClaw 2026.9.9 installed by its script (Node 24.21.0 under
`~/.openclaw`), the gateway started and a dashboard client connected;
`openclaw agent --agent main -m` answered "openclaw ok". Goose 1.54.0
unpacked from the `.deb` (7-Zip skips one absolute symlink, unused) and
started from Open; its process had the owner's own XDG environment and
`~/.config/goose/config.yaml` pointed at `http://openai.api.tiiny`; a
Goose chat answer was not checked. For desktop apps the app shows
"Manual uninstall required" instead of uninstalling.

Also found: tiinyos.sh's private `XDG_*` reached integration
scripts and the tools they start (Goose's menu entry landed in the
profile, Kilo's data dir and the editor settings would have too).
`main.js` now wraps `child_process.spawn` for `/bin/sh` runs of
`~/.tiinyai/desktop-agents/` scripts and restores `TIINY_USER_XDG_*`.
Also, with TiinyOS started with `--remote-debugging-port`, processes the
scripts start inherit the DevTools listening socket (port 9223 was held
by OpenClaw's node, as 9222 had been by VSCodium); normal starts have no
such port. OpenClaw's own `open.sh` stops gateways with `pkill -f
'[o]penclaw.*gateway'`, which also matched (and killed) a shell whose
command line contained that text. Cline (`desktop-v0.0.48` has Linux
`.deb`s) was not added: Tiiny's setup writes into macOS WebKit storage
and uses `/Applications`, PlistBuddy and `hdiutil`.

## 2026-11-09 (owner confirmation: Kilo default model)

The owner confirmed that Kilo Code in VSCodium now works
with the Tiiny provider as the default for new chats, on the v0.1.0
build running on their desktop.

## 2026-11-09 (OCR works; repository public, 21:50)

The owner chose "optional Tesseract" for OCR and asked to make the
repository public (`gh repo edit --visibility public`; the README's
curl URL then answered 200). Checking the app first: `out/main/index.js`
registers OCR providers `tesseract` (tesseract.js) and `paddleocr` on
every platform and `system` (`@napi-rs/system-ocr`) only when not on
Linux (`!bc&&b7.register(RG.system,...)`, `bc=platform==="linux"`), and
the renderer's default image provider is `system` on macOS and Windows,
else `tesseract` (`S$={image:ah||Mo?T$:x$}`). Running the bundled
tesseract.js under TiinyOS's Electron in Node mode, as the provider
does (`createWorker(["eng"], undefined, {langPath:"", cachePath})`), on
a rendered PNG returned "Tiiny OCR works on Linux 42" and cached
`eng.traineddata` (5 MB). So OCR needs no system Tesseract and nothing
was added; README, `how-it-works.md` and the release notes no longer
call OCR missing.

## 2026-11-09 (self-contained release build, 21:20 to 21:45)

The owner requested one executable that needs nothing
installed, Go 1.27 idioms, cleaner screenshots, the missing store items
in the README, a release.

- `fetch/` (Go, stdlib only) replaces `pack/fetch.py` and
  `pack/extract.py`; the macOS `.pkg` branch (cpio, gzip, never used)
  was dropped. It runs the pinned static 7-Zip shipped beside it
  (`7zzs` 26.05 from github.com/ip7z/7zip, tarball sha256
  `22cf82fc...a232e`, checked in `pack/build.sh`; 26.06 was three days
  old) because Go has no NSIS reader. Tests: the Python cases ported,
  plus Electron's SHASUMS256 check, unzip modes and symlinks, path
  escapes, and `FuzzAsarFile` (20 s; a corrupt header could ask for a
  4 GB allocation before the size checks were added). With
  `env -i PATH=/nonexistent`, `fetch app` downloaded and installed
  TiinyOS 1.0.3 (`app.asar` byte-identical to the Python install,
  unpacked tree identical) and `fetch electron` installed 40.10.6.
  `dist/tiinyos` (18 MB) with a fresh HOME on Xvfb reached the box's
  login screen with the box found; quitting left no pcsvr.
- All modules are `go 1.27`; `go fix` applied `strings.SplitSeq`,
  `maps.Copy`, `slices.Contains`, integer ranges and a promoted-field
  composite literal.
- The self-extractor's temporary files are `.part`, and the launcher no
  longer prefers a `pcsvr.new` (a leftover could have been run).
- The owner reported Kilo Code using the Kilo gateway. Kilo Code 7.8.27
  starts new chats on `kilo-code.new.model.providerID`/`modelID`
  (defaults `kilo`, `kilo-auto/free`) even though `kilo debug config`
  showed `tiiny/default` and `kilo run -m tiiny/default` answered
  through the box. The Linux `configure.sh` now also runs
  `editor-settings.js`, which sets those two settings to `tiiny` /
  `default` in each editor with the extension, keeping a value the user
  changed and skipping a settings file with comments (checked with a
  throwaway HOME); run on the owner's VSCodium it wrote both settings.
- While testing, VSCodium (pid 3844298, started by the KiloCode Open
  click while TiinyOS ran with `--remote-debugging-port=9222`) held
  127.0.0.1:9222 itself; its environment and `argv.json` show no debug
  setting, so how it got the port is not known. The owner was told to
  restart VSCodium.
- The setup prompt without the app's photo shows a gradient and a line
  icon instead of a grey block; README screenshots retaken (`vnu`
  clean). The README lists the six desktop integrations the store
  offers only for macOS and Windows (from the asar's
  `desktop-agent-integrations/*/release.json` platforms).

## 2026-11-09 (owner confirmation)

The owner confirmed on their desktop that Tiiny Music works
(with a text model loaded) and that KiloCode answers in VSCodium.

## 2026-11-09 (KiloCode from the desktop app, 21:12)

On the owner's KDE desktop (TiinyOS restarted on the build with the
port 80 removal, DevTools on loopback for the click, then restarted
without): Agent Store, KiloCode, Open. The bundle's `linux/open.sh` was
the new one; it started `codium --open-url
vscodium:extension/kilocode.kilo-code` (KiloCode is installed in
VSCodium; the earlier version opened Cursor, the first editor found);
configure rewrote `~/.config/kilo/kilo.jsonc` at 21:12:25. With Kilo's
own key file and provider settings, `POST
http://openai.api.tiiny/v1/chat/completions` model `default` answered
"kilo ok" from `Qwen/Qwen3.6-35B-A3B` (`finish_reason` stop; a 20-token
limit had returned empty content, all of it spent on reasoning).

## 2026-11-09 (API names: Not now and Don't ask again, 21:15)

The owner accepted "Update API names" at 21:10:53: `/etc/hosts` holds
`172.29.41.121 openai.api.tiiny anthropic.api.tiiny ollama.api.tiiny`,
all three answered 401 from the box, and nothing listened on port 80.
The quit before it left no pcsvr running. Asked by the owner, the API
names prompt now has "Not now" (that run only; the API Key page offers
it again) and "Don't ask again" (remembered in `api-names-dismissed`,
also honoured by the API Key page). `vnu` clean; screenshot updated.

## 2026-11-09 (API names without port 80, 21:15)

The owner asked not to use port 80 after a restart left "address
already in use": both pcsvr processes (API and catalog) run the same
binary, so with `cap_net_bind_service` on it the catalog instance bound
127.0.0.1:80 first (`/proc/net/tcp` inode owned by uid 1000, held by
the non-dumpable catalog pcsvr) and the API instance's bind failed and
was reported as a missing capability. Removed the port 80 listener,
the capability and the re-exec. The `/etc/hosts` block now points the
names at the box's own address (the box answers them on its port 80:
`curl -H 'Host: openai.api.tiiny' http://172.29.41.121/v1/models` gave
401 earlier); pcsvr compares it with discovery every 2 s and reports
`needs_update` when the box is elsewhere; only the instance with
`APINames.Enabled` (`linux/pcsvr-api.yaml`) does this. The owner also
asked about gvproxy: it gives VMs a user-mode network and does not
change name resolution for host programs, so it was not used.
`TestAPINamesFor`, `TestBlockAddress`, `TestWithHostsBlock` pass; in
`unshare -rm`, `pcsvr -api-names 172.29.41.121` replaced a 127.0.0.1
block and `getent hosts openai.api.tiiny` gave 172.29.41.121, and
`-api-names '1.2.3.4; rm -rf /'` was refused.

## 2026-11-09 (KiloCode in VSCodium, 21:10)

The owner confirmed Tiiny Music works on the desktop and asked for the
KiloCode plugin in their VSCodium. The bundle's scripts search only VS
Code, VS Code Insiders and Cursor. Added Linux `find-editor.sh`,
`detect.sh`, `preflight.sh`, `install.sh`, `open.sh` and `uninstall.sh`
under `linux/integrations/KiloCode-Tiiny/` that also cover `codium` and
`~/.vscode-oss/extensions`; `main.js` copies the folder into the bundle
as `linux/`. With a throwaway HOME, detect exited 1 (empty), 0
(installed), 1 (listed in `.obsolete`). `codium --install-extension
kilocode.kilo-code` installed v7.8.27 in the owner's VSCodium. After
the rebuild and restart the bundle held the new `linux/` scripts and
its `detect.sh` exited 0. The API names stayed `ready` through that
update with `cap_net_bind_service` still on the unchanged pcsvr.

## 2026-11-09 (KiloCode extension installed, 21:00)

Installed the real extension into a throwaway HOME:
`codium --extensions-dir <HOME>/.vscode/extensions --install-extension
kilocode.kilo-code` installed `kilocode.kilo-code-7.8.27-linux-x64`,
and the bundle's `extension/detect.sh` then exited 0. Cursor's AppImage
launcher ignored `--install-extension` and opened its GUI instead, so
Cursor was not used for this. The owner's own editors were not touched.

## 2026-11-09 (KiloCode scripts on Linux, 20:55)

Ran the KiloCode bundle's scripts under `/bin/sh` with a throwaway HOME
(the owner's editors untouched): `extension/detect.sh` exited 1, then 0
once `~/.cursor/extensions/kilocode.kilo-code-4.122.1` existed;
`extension/configure.sh` (TiinyOS's Electron as Node) exited 0 and wrote
`~/.config/kilo/kilo.jsonc` with a `tiiny` provider at
`http://openai.api.tiiny/v1`, the name the API-names setup resolves.
The extension install inside an editor was not done.

## 2026-11-09 (API names kept across restarts, 20:52)

The owner accepted the "Allow API names again" prompt at 20:51:57
(`getcap`: `cap_net_bind_service=ep`; the three names answered 401
from the box). Quitting TiinyOS (TERM to Electron) then left no pcsvr
running, so `stop_pids` now stops a pcsvr that has the capability.
Starting `dist/tiinyos` again reported `ready` at once, with no prompt,
and `openai.api.tiiny` answered 401.

## 2026-11-09 (API names prompt after a pcsvr rebuild, 20:55)

The owner reported being asked again after the previous push. Cause:
that build changed pcsvr, and a rewritten file has no capability; the
`/etc/hosts` block was intact. pcsvr now reports `needs_capability`
for that case and the prompt says the names are still set up and only
the permission is asked again (`setup.html?mode=api-update`, `vnu`
clean, screenshot checked). Accepting runs the same pkexec helper.

## 2026-11-09 (API names: /etc/hosts first, capability kept, 20:50)

The owner requested an `/etc/hosts` check before prompting. pcsvr
now reports `external` and never prompts when `/etc/hosts` lists all
three names outside its block (`TestNamesInHosts`; in `unshare -rnm`
with them mapped to 172.29.41.121, `/pcsvr/api-names` said `external`
and nothing listened on port 80). The self-extractor no longer deletes
the launcher tree on update: it rewrites only changed files (by
temporary file and rename) and removes files the payload dropped, so an
unchanged pcsvr keeps `cap_net_bind_service` (`TestExtractKeepsUnchangedFiles`:
same inode for an unchanged file). Headless Chromium on
`tiinymusic.agent.tiiny.local` showed Qwen3.6-35B-A3B selected once the
owner had loaded it; the "Select an LLM model" toast was gone.

## 2026-11-09 (KiloCode integration, launcher stop fix, 20:40 to 20:47)

The owner asked to make the agent integrations work and
chose MIT for the license. The app's integration runner picks
`manifest.scripts[action][process.platform]` (`J0` in
`out/main/index.js`) and runs it with `/bin/sh`; the bundle manifests
(`~/.tiinyai/desktop-agents/<app>/bundle/manifest.json`) name `darwin`
and `win32` only, hence the minutely "Manifest does not provide
detect" warning. `linux/main.js` now adds `linux` entries when the app
reads such a manifest (the darwin `.sh`, or the launcher's
`linux/integrations/<app>/<name>`). Under Xvfb with the box, the Agent
Store listed KiloCode as the only desktop integration; it showed
"Open"; clicking it started `cursor --open-url
cursor:extension/kilocode.kilo-code`; the bundle got `linux/open.sh`;
the last detect warning was 20:41:37, from the instance before. Installation inside Cursor was untested.

On restart, quitting left the API pcsvr (with
`cap_net_bind_service`) running, holding 60000. A process with file
capabilities is not dumpable, so `readlink /proc/<pid>/exe` failed and
`stop_pids` skipped it. `stop_pids` now matches `/proc/<pid>/cmdline`.
A quit of the next (capability-less) instance stopped both services.

## 2026-11-09 (API names on the desktop, 20:33)

The owner accepted the API-names prompt and the pkexec password
prompt on the KDE desktop. pcsvr logged "configured, restarting" and
"listening on 127.0.0.1:80" at 20:33:29; `getcap` shows
`cap_net_bind_service=ep`; `getent hosts openai.api.tiiny` gives
127.0.0.1. `curl` from a shell: `openai.api.tiiny/v1/models`,
`anthropic.api.tiiny/v1/messages` and `ollama.api.tiiny/api/tags`
answered 401 (the box's missing-token reply), `Host: example.com` on
port 80 answered 404. The box stayed listed (`device_count` 1) and the
app logged no new warning or error through 20:34 apart from the box's
KiloCode manifest warning. The restart also ran in
`unshare -rnm` with a stand-in pkexec (`.scratch/apirestart.sh`): same
PID after the re-exec, state `ready`.

## 2026-11-09 (API names for other programs, 20:45)

The owner requested “do the api names ... just askpass”.
The app's API Key page (`n={openai:"http://openai.api.tiiny/v1",...}` in
`app.asar`) and the agent integrations' `release.json` files hand out
`openai`, `anthropic` and `ollama.api.tiiny`. The box answers all three
on port 80 by Host (`curl -H 'Host: openai.api.tiiny'
http://172.29.41.121/v1/models` returned 401, missing token). Added
`pcsvr -api-names` (pkexec): a marked `/etc/hosts` block to 127.0.0.1
and `cap_net_bind_service` on the pcsvr executable itself, then a
re-exec; pcsvr serves only those three names on 127.0.0.1:80 and routes
them to the box. `linux/usb-setup.html` became `linux/setup.html` with a
`usb` and an `api` mode. Verified in `unshare -rnm`
(`.scratch/apitest.sh`): the helper wrote the block, `/pcsvr/api-names`
said `ready`, `openai.api.tiiny` reached the proxy (502, no box in the
namespace), another Host on port 80 got 404. `TestWithHostsBlock`,
`TestNetBindCapability` and a routing case were added; `go test ./...`
passed. The desktop pkexec prompt and re-exec remained untested. Removed `pcsvr/pcsvr-api.yaml` (an unused near-copy of
Tiiny's macOS config) and the unread `ConnectPage` section of
`linux/pcsvr-api.yaml`. The README now says the project is unofficial.

## 2026-11-09 (publication cleanup, 20:30)

At the owner's request before the GitHub push, removed `pcsvr/swagger_ui.html` and
`pcsvr/connect_page.html` with their routes (`GET /docs/swagger-ui`,
`GET /connect-page`): line 12 of each appeared verbatim in Tiiny's `tiiny_svr`
binary (`rg -a -c -F`), so both were Tiiny content. The app never requests either
path (`rg -a` over `app.asar` finds only the bundled `swagger-ui-dist` package).
Removed `docs/screenshot.png` (it showed Tiiny's welcome photo). Replaced the box
serial in tests and docs with a placeholder and dropped the owner's account name,
home path and LAN address from the docs. pcsvr no longer logs the expected 404 on
aliased routes (`api.tiiny` Wi-Fi status every 15 s); the alias target still logs
its own failures. Added websocket session logging: after the 20:21 restart the
three startup sockets (resource usage, running models, authd heartbeat) each
closed once from the box side within 8 s, then no websocket closed through 20:23.
`go test ./...` in `pcsvr/` passed.

## 2026-11-09 (physical power cycle, 20:04)

The owner power-cycled the box with TiinyOS (`dist/tiinyos`)
open on the desktop. Kernel: USB disconnect 20:04:51, reconnect
20:05:06. device.json was unreachable on USB and Wi-Fi from 20:04:59 to
20:05:08; at 20:05:08 `/v1/data/state` was `unlocked`, service `ok`
(box OS 0.1.39, `key_arch: vault`; no password needed). pcsvr logged
"NetworkManager DHCP profile up" for the new USB link at 20:05:13 and
selected the box over USB. Box services answered 502 (update versions,
chat history, NPU status) until about 20:05:27; after that pcsvr
logged no box failures except the Wi-Fi status alias. The box exposes
no uptime; `GET hardware-upgrade /api/v2/device` `server_instance`
changed from `8e897e0c-3137-443b-9ef0-7ef1738418a5` (17:12) to
`692fd2aa-dfd2-4606-96e7-997e36b0e660`, so the update service was
restarted, and the USB gadget re-enumerated. A full reboot is likely
but not proven.

## 2026-11-09 (Model Store import icon, 17:30)

The unlabeled icon at the top right of the Model Store, clicked over
DevTools on the KDE Wayland desktop, opened the app's own "Import
Models" dialog (requirements, supported models, Hugging Face URL, Next
disabled while empty); `busctl --user monitor
org.freedesktop.portal.Desktop` showed no file-chooser call. No import
was started. A 30 s DevTools timeout at that step under Xvfb was not
reproduced on the desktop; its cause is not known.

## 2026-11-09 (box OS update to 0.1.39, 16:16 to 17:15)

The owner approved updating the box through TiinyOS (Settings, TiinyOS) under Xvfb.

- The screen's control resumed an OS download already paused on the box
  (`POST /api/upgrade/resume_prepare`, 200). The box stepped through
  `upgrade_path` 0.1.34 to 0.1.39, reached `PREPARED`
  (`MULTI_VERSION_PREPARE_COMPLETED`) at about 16:51; "Click to update"
  opened "Update Detail" ("Upgrading. Do not shut down or cut power."),
  and `/api/upgrade/status` reported `SUCCESS` for 0.1.39 at 17:04:34.
- After the reboot `/v1/data/state` reported `data_state: locked`,
  `key_arch: password-wrapped`, `credential_state:
  password_or_auth_key_required`; `unlock_with_auth_key` with the saved
  key returned `status: ok` and the box stayed locked, so the app's
  password screen was the expected path. The owner logged in on the
  desktop; the box reported `unlocked` at 17:11:27.
- Packager end to end: `rm -rf ~/.local/share/tiinyos/{app,launcher}`
  (the profile kept), `dist/tiinyos` on the KDE Wayland desktop: CDN
  installer download, extraction, sharp-wasm32, Electron 40.10.6
  download, pcsvr and window in 30 s (17:10:14 to 17:10:44).
- On 0.1.39: `GET api.tiiny/api/v1/models/<id>/update` 200 (was 405);
  `agent-services /api/services/apps/metadata` 200 (was 404);
  `hardware-upgrade /api/v2/versions` `code 0`, current and latest
  0.1.39 (one transient 409); legacy `/api/upgrade/check` 404. The only
  box failure the app hit after login was `GET api.tiiny
  /api/v1/sys/wifi/connection_status` 404 (four times); the box serves it
  on `wifi.api.tiiny`. pcsvr now retries that 404 there (`boxAlias`,
  `TestProxyRouting`).

## 2026-11-09 (UI sweep, 15:40)

The owner requested checks of every screen and button.
`.scratch/crawl.py` clicked every visible control on each main-window
route and in the Settings window over DevTools (skipping delete, remove,
sign out, shutdown, reboot, reset, uninstall, downloads, upgrades and
send), recording renderer errors, failed requests and pcsvr box errors.
The renderer logged no errors or failed requests; every finding came
from pcsvr's new box log (`catalog.log`).

- Agent Store empty: the list is `agent-services.api.tiiny
  /api/services/apps/metadata`, 404 on box OS 0.1.33; pcsvr answered it
  with a one-app stub. pcsvr now answers that 404 with the box's
  `api.tiiny/api/v1/apps` (same `{app, categories, carousel}`); the
  store showed KiloCode, n8n, Open WebUI, Odysseus, OpenHands, Tiiny
  Music, SillyTavern, AutoGPT. The stub was removed.
- Box OS update state: `hardware-upgrade` stubs answered
  `/api/v2/versions` (box 404) with made-up versions and `/api/upgrade/*`
  with made-up DOWNLOADING/PREPARING states. Removed; `hardware-upgrade`
  is box-only. The box's `POST /api/upgrade/check` (current 0.1.33,
  available 0.1.39) took 6.9 to 13.6 s directly and through pcsvr; the
  app aborts after 5 s (25 aborts logged). pcsvr now finishes that fetch
  and serves the box's answer for 60 s (`TestSlowBoxAnswerIsCached`);
  the next run logged one 7.5 s fetch and the sidebar showed the update
  badge. The fake-OK `POST /v1/chat/turns/insert` stub was removed (the
  box serves it).
- Model update check: `GET api.tiiny/api/v1/models/<id>/update` gets 405
  (`allow: DELETE`) from the box directly; box OS 0.1.33 has no such
  check. Not a port issue; box OS 0.1.39 is offered.
- Auto start wrote `~/.config/autostart/tiiny-ai.desktop` with
  `Exec=<electron binary>` (the sweep created one; it was deleted).
  `main.js` answers `app.getPath("exe")` with `TIINY_LAUNCH`; toggling
  then wrote `Exec=~/tiiny/linux/tiinyos.sh`, and off
  removed the file.
- Settings pages with box data: user profile, feedback (empty submit
  refused), My Device (service version 0.1.33), storage, connector,
  Wi-Fi (scan list), networks (usb0, wlan0), API key, privacy policy;
  the floating button and auto start toggles. Tray panel: model list,
  load state, unload. `openai`, `anthropic` and `ollama.api.tiiny`
  appear only as text on the API Key page; they do not resolve for
  other programs on Linux.

## 2026-11-09 (USB without a network daemon, 15:10)

The owner asked for USB to work with no network daemon, with
a graphical password prompt as the fallback, announced first by a screen
in the app's style.

- `pcsvr/usblink.go`: pcsvr (PC service process, `USBLink: Enabled`)
  watches for links whose USB device reports manufacturer `Tiiny`. A
  link without IPv4 gets the NetworkManager DHCP profile when
  NetworkManager runs; otherwise it is reported as `needs_admin` on
  `GET /pcsvr/usb-link`. `POST /pcsvr/usb-link/setup?name=` runs
  `pkexec <pcsvr> -usb-dhcp <link>`; the root side refuses non-Tiiny
  links, raises the link with `SIOCSIFFLAGS`, takes a DHCP lease over an
  `AF_PACKET` socket, and sets the address with `SIOCSIFADDR` and
  `SIOCSIFNETMASK`. `linux/usb-link.py` was removed.
- Tests: `TestDHCPMessageAndReply`; `FuzzParseDHCPReply` (20 s, about
  6 million inputs, no failure); `.scratch/dhcptest.sh` in a user and
  network namespace against dnsmasq (link DOWN to UP, lease
  `172.29.41.122/30`, no default route, `lo` refused);
  `.scratch/ndtest.sh` ran systemd-networkd 262 with
  `linux/tiiny-usb.network` against dnsmasq: matched by
  `Property=ID_VENDOR=Tiiny`, lease taken, gateway offered and not
  installed.
- Real box: the owner approved `pkexec linux/pcsvr.new -usb-dhcp
  enp19s0u5u2u2`; output `172.29.41.122/30 from 172.29.41.121`, only the
  /30 route. With the app started on a PATH without `nmcli`, pcsvr
  logged "NetworkManager is not installed; needs admin setup", the
  "Connect Tiiny over USB" window (`linux/usb-setup.html`, `vnu` clean)
  opened by itself, "Set up USB" showed "Setting up USB" while polkit
  asked, the link got `172.29.41.122/30` about 4 s later, the window
  closed, and pcsvr selected the box over USB. With NetworkManager, a
  `nmcli device disconnect` while the app ran was repaired by pcsvr's
  profile within 15 s.
- Unlock cause: `_Ot` in `out/main/index.js` posts
  `/api/v1/account/unlock_with_auth_key` and polls `/v1/data/state`
  only after that request did not fail or report `locked`; the 14:56:05
  `[LocalDataUnlock] main data state polling failed` line is from the
  polling stage, so the app's request unlocked the box. Both endpoints
  answer on the box (`status: ok`, `boot_state: ready`).
- Wayland: `kwin_wayland --virtual` (private D-Bus session) with the
  app on `--ozone-platform=wayland`: no color-manager errors; child
  processes carry `--enable-features=...GlobalShortcutsPortal...` and
  `--disable-features=...WaylandWpColorManagerV1`; chat answered
  "wayland ok" (28 tokens/s).

## 2026-11-09 (box back online, 14:32)

The owner powered the box on and asked for USB without
NetworkManager and for every function to be tested under Xvfb.

- DHCP. The earlier entry's "the gadget runs no DHCP server" was wrong.
  A temporary NetworkManager profile with `ipv4.method auto` on
  `enp19s0u5u2u2` received `172.29.41.122/30` as a `dynamic` lease.
  The USB device reports `manufacturer` `Tiiny` and udev sets
  `ID_VENDOR=Tiiny` on the network device. `linux/usb-link.py` now
  finds the link by that, needs no discovery, and adds a NetworkManager
  DHCP profile (`ipv4.never-default`, `ipv4.ignore-auto-dns`) only when
  the link has no address; tested with the link configured, with
  NetworkManager (it converted the earlier static profile; only the
  /30 route was added), and with `nmcli` hidden (prints the
  systemd-networkd instruction). `linux/tiiny-usb.network` matches
  `Property=ID_VENDOR=Tiiny`; it was not installed here.
- No root at all is not possible: the link comes up DOWN without a
  network manager, and raising it or reading frames needs
  `CAP_NET_ADMIN` or `CAP_NET_RAW`.
- Lock state. For 20 minutes after power-up every box name but
  `auth.api.tiiny` returned nginx 502 and port 22 was closed. The box's
  `POST /api/v1/connect` answered `data_state: locked`, while pcsvr's
  catalog answered `auth.api.tiiny` itself with `data_state: unlocked`.
  `auth.api.tiiny` now goes to the box; the fake `/api/v1/connect`,
  `/api/v1/connect/ws` and `/api/v1/account/device_name` handlers were
  removed (the box serves all three: 200, 101, 401). After the app was
  restarted with that change it logged `dataState: locked`, and within
  about a minute the box reported `unlocked` and every name returned
  200. Whether the app's saved key unlocked it or the box finished on
  its own is not shown by the logs.
- Routing. Every Tiiny name now goes to the box; the catalog answers a
  box 404 on a path it implements, and the store and upgrade names when
  no box is present (`TestProxyRouting`). With the box unlocked the
  page sweep (`.scratch/routes.py`: home, app store, model store,
  dashboard, vault, history) logged no renderer errors; the model store
  listed the box's models and the dashboard showed NPU 0 %, SoC 3.3 %,
  RAM 14.1 %.
- Chat, real box, under Xvfb with `xdotool` input: over USB the box's
  Qwen3.6-35B-A3B answered "linux port ok" (27 tokens/s) and the tab
  got a generated title; with the NetworkManager profile taken down,
  pcsvr selected `192.168.1.9` within 2 s and the same app run got
  "wifi ok"; with USB back it selected `172.29.41.121` within 2 s.
  `dist/tiinyos` (rebuilt 15:01) on the owner's profile answered "final
  build ok" (28 tokens/s) over USB.
- `PC timezone update confirmation was not received`: the box's
  `/api/v1/npu/status` socket, opened directly with subprotocols
  `bearer, <auth key>` (`.scratch/tzprobe.py`), sent `snapshot` and
  `update` frames and no reply to `pc_timezone_update`.
- The one `/connect probe failed` after restart (`not_auth`) did not
  repeat. The stored key returns `status: ok` from the box with and
  without a `pc_id`.

## 2026-11-09 (first user run of dist/tiinyos)

The owner ran `dist/tiinyos` on KDE Wayland and asked to fix
every problem in its output. Checked under Xvfb `:99`.

- Lost services. Both pcsvr processes were gone one minute after startup (both logs end after their start lines, so they were
  signalled), while Electron kept running; an earlier launch ran from
  13:17:45 to 13:17:58. Reproduction: a second start while the first window was quitting left an Electron holding the profile's
  `SingletonLock` with no launcher and no pcsvr, because the old
  owner stopped the services when its own Electron exited.
  `linux/tiinyos.sh` now takes `flock` on `launcher.lock` (a second
  start only runs Electron), runs pcsvr under `setsid`, forwards
  INT/TERM/HUP to Electron, stops only its own two PIDs, and keeps them
  while any Electron holds `SingletonLock`. Checked with
  `.scratch/launchtest.sh`, `.scratch/sigtest.sh` and
  `.scratch/racetest.sh`: second start keeps the same services; TERM to
  the process group quits in about 10 s and stops both; HUP stops all;
  a second start during quit keeps services for the survivor.
- `authd heartbeat websocket error`. The heartbeat uses the undici copy
  bundled in the app (`qM`), whose WebSocket dials without the patched
  `fetch`, so it reached port 80 ("Received network error or non-101
  status code."). `main.js` now rewrites the port in `net.connect` and
  `net.createConnection` (and `http.Agent`); a probe under Electron
  40.10.6 got 200 from fetch, 502 from `http.get` on `api.tiiny`, and a
  `pong` frame over WebSocket. The `fetch` and `http.request` wrappers
  were removed.
- sharp warning. `@img/sharp-wasm32` 0.34.5 with `@emnapi/runtime`
  1.11.3 placed in `<version>/node_modules` (outside the asar, found by
  Node's upward module search) ran a sharp PNG encode under Electron
  40.10.6 (libvips 8.17.3). `pack/fetch.py` adds them with an npm sha512
  check; failure leaves the app on its existing fallback.
- `tiinyai://` registration returned `registered: false`: Electron ran
  `xdg-mime` with the launcher's private XDG directories and no desktop
  file. The launcher writes `tiinyos.desktop` and sets the
  `x-scheme-handler/tiinyai` default with the real ones; the log then
  shows `registered: true`.
- `.env`: the bundle reads `<cwd>/.env` first (`Itr` in
  `out/main/index.js`). The launcher runs from the profile with an
  empty `.env` and sets `DOTENV_CONFIG_QUIET=true`.
- Wayland: the bundle appends `enable-features` twice, so
  `GlobalShortcutsPortal` was dropped; `main.js` merges repeated
  feature switches. `WaylandWpColorManagerV1` (string present in the
  Electron binary) is disabled to stop the color-manager errors.
- `main.js` set the app version to `1.0.3`; it now reads
  `package.json` from the installed asar.
- A run of `dist/tiinyos` at 13:52:32 found 60000 taken; pcsvr's 30 s
  retry ran out (`bind: address already in use`) while `ss` showed
  `127.0.0.1:60000` in TIME-WAIT, and Electron had started anyway
  ("Bundled Linux PC Server resources not found"). The retry is now
  65 s (TIME_WAIT is 60 s), the PC service writes `pcsvr.port`, and the
  launcher starts Electron only after both services answer, or exits
  with pcsvr's last log line. The next run at 13:56 bound 60000 first
  and logged neither error.
- Not changed: the duplicate `StartTransientUnit` (the first call
  succeeds per the journal), the app's own startup warnings, and the
  no-device 502s; the box was still offline.

## 2026-11-09 (launcher rework)

The owner requested a fully working Linux version,
over USB and Wi-Fi, with a random catalog port, and with the single
executable downloading the official package instead of shipping it.
Checked under Xvfb `:99` (screenshots and DevTools on 9222).

- Download source. The bundle's own update check is
  `POST https://service.online.tiiny-svr.com/update/check_update`
  (`out/main/index.js`, function building `/update/check_update`). An
  anonymous request with `platform` `windows`, `arch` `amd64`,
  `now_version` `0.0.0` returned `newest_version` `1.0.3`,
  `total_bytes` 138851312 and
  `https://files.tiinycdn.com/update/blobs/tiinyos-1.0.3-windows-amd64.exe`;
  that file's size matches the local installer
  (sha256 `c37ccf6216b25b750167370d9e32db48439c0ab4f6fd683c97a5e55f87e0e9c2`).
  The `app-update.yml` feed `https://releases.tiiny-ai.com` does not
  resolve (also not via 1.1.1.1 or 8.8.8.8). `pack/fetch.py` uses the
  update check; `tests/test_fetch.py` covers install, update, pruning,
  a refused package, and offline fallback.
- sharp. The Windows 1.0.3 package has no `@img/sharp-linux-x64`; the
  tree in `.scratch/app` came from npm (0.34.5, libvips 1.2.4). Loaded
  under Electron 40.10.6 it segfaults in `g_object_unref` (gdb: system
  `libgobject-2.0.so.0` called from `sharp::OpenInput`), also with
  `LD_PRELOAD` of libvips. The only `require("sharp")` is in `OcrUtils`,
  which falls back to the original image. sharp is no longer added;
  `pack/asar_linux.py` was removed. The app log shows the sharp load
  failure and the app keeps running.
- Hand-patched `linux/app.asar`. Its `out/main/index.js` differed from
  the pristine 1.0.3 asar in three places: Entry window `show:!0`, an
  extra reveal on `dom-ready`, and `TIINY_PCSVR_DIR`. No script made
  them. The pristine asar shows the Entry window under Xvfb, so the
  copy was moved to `.scratch/app.asar.handpatched`.
- Names and ports. `--host-rules` (Chromium) maps every Tiiny name to
  `127.0.0.1:<catalog port>` and keeps the Host header; a websocket to
  `ws://p8800.api.tiiny/...` failed through a webRequest redirect and
  succeeded through `--host-rules`. The catalog binds port 0 and writes
  the port to `catalog.port` (`-port-file`). pcsvr forwards
  `api`, `kb.api`, `tts.api`, `connector.api` and `backup.managed`
  `.tiiny` to the address discovery reports, read per request. In a
  user and network namespace with a fake box answering discovery as
  Wi-Fi only (`.scratch/nstest.sh`), `api.tiiny` returned 502 before the
  box started and the box's reply 4 s after, in the same app run, and
  three SSE chunks arrived 500 ms apart. `linux/hosts.py`,
  `linux/hosts.js`, `repackage.sh`, `linux/nm-dnsmasq-tiiny.conf` and
  the hardcoded `172.29.41.121` were removed.
- Ports 60000, 60022 and 60053 are inside the ephemeral range
  `32768 60999` (`/proc/sys/net/ipv4/ip_local_port_range`); about 1950
  loopback sockets were in that range. One start lost 60022 and one
  lost 60000. pcsvr now retries those binds for 30 s
  (`TestListenRetryWaitsForPort`).
- USB address. The gadget's address 172.29.41.122/30 had been added
  with `sudo ip addr add` (journal, 09:20:25). `linux/usb-link.py` now
  adds a NetworkManager profile owned by the user and bound to the
  gadget MAC (`settings.modify.own` is `yes` here), else `sudo -n`.
  The box disconnected from USB at 12:29:44 and was not reachable on
  the LAN for the rest of the session, so the profile and a real-device
  chat were not exercised after this rework. The profile in
  `~/.local/share/tiinyos/data` shows a chat answered by the box at
  12:20 with the earlier build.
- Launchers. `linux/tiinyos.sh` no longer kills processes by pattern
  (its `ps | awk /pcsvr/` loop killed the invoking shell); it tracks its
  two pcsvr PIDs in `pcsvr.pids` and stops them when Electron exits.
  `dist/tiinyos` is 9.7 MB and only unpacks `linux/` and `pack/` files
  and execs `linux/tiinyos.sh`. A first run with an empty app directory
  downloaded the installer from the CDN and Electron 40.10.6 from
  GitHub (SHASUMS256 checked) and reached the Entry window.

## 2026-11-09

`pack/build.sh` extracts `app.asar` from a TiinyOS Windows NSIS
installer or a macOS pkg and packs it with the Linux `pcsvr` and the
system Electron runtime into `dist/tiinyos`. The macOS 1.0.3 pkg
(`510004aece8bd87c7a0566d498e3c081accc778b8d548b599e2c23f2bf7b2822`)
was extracted. `app.asar` was at
`TiinyOS.app/Contents/Resources/app.asar`, sha256
`42fbaf708be84aa49713083425c15547ed84af191b3c35b7feb9ecd11bada8de`.
`docs/api-tracker.json` was seeded from the Linux handlers and merged
with the paths named by that asar. A second merge kept implemented
status and did not mark Linux-only routes removed.

Official developer portal: `https://docs.dev.tiiny.ai/`. DNS lookup from this
network returned `Name or service not known`. Tiiny describes a TiinySDK and
OpenAI-compatible device APIs. `pcsvr` is the companion PC service and is not part
of that public device reference.

## 2026-11-08

Ported TiinyOS 1.0.3 to Linux. The Windows NSIS installer contains an
Electron 37 app plus `TiinyPCService_Installer.exe`. That installer
contains `pcsvr.exe`, a Go 1.27.1 binary (`path pcsvr`, module
`github.com/zeromicro/go-zero`) whose config listens on 127.0.0.1:60000
and discovers the box with UDP 39217 / `GADGET_DISCOVER_V1`. The macOS
package ships the same service as Mach-O (`tiiny_svr`, `pcsvr`), which
cannot run here. The Electron main process already starts
`resources/pcsvr/linux/pcsvr -f pcsvr-api.yaml` on linux x64
(`checkAndInstallOnFirstLaunchLinux` in `out/main/index.js`) and reads
devices from `ws://127.0.0.1:60000/devices_list/ws`.

Wrote `pcsvr/` (DNS, discovery, device socket, SSH forward) and
`linux/tiinyos.sh`, which loads the repacked asar under Electron 40.
`go test` in `pcsvr/` passed. A live run of `linux/pcsvr` returned
version `1.0.3-linux`, NXDOMAIN for `api.tiiny.local` with no device,
and a `connection` websocket frame. The UI process reached
`StartupVersionReport` version 1.0.3, spawned `pcsvr` on 60000/60022/60053,
and the renderer logged linux/amd64. The Entry window stayed unmapped
(`xwininfo` `IsUnMapped`); a plain Electron `BrowserWindow` in the same
session also reported `visible=false`. No device was plugged in to verify hardware discovery.
