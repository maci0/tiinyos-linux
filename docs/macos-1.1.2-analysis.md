# TiinyOS 1.1.2 for macOS arm64

The Agent Store has three owners. The Electron renderer draws the cards, details, model warnings and controls. Electron's main process selects packages, tracks installation state and issues device requests. The PC Service discovers the selected Tiiny and forwards requests to services on that device. A working catalog read and a working agent download exercise different operations. [Official installer examined](https://files.tiinycdn.com/update/blobs/tiinyos-1.1.2-macos-arm64.pkg)

The comparisons below describe the port before the December 6 fixes. Linux now
retains per-address dial failures, accepts phase-only download progress, checks
Store version requirements, configures the three AppImage model providers, and
installs TiinyMeeting with its matching Linux runtime. The shipped Store renderer
passed 92 model-state checks on each of the three platform projections.

## Artifacts and method

| Artifact inside the installer | Identification | SHA-256 |
|---|---|---|
| Installer | `tiinyos-1.1.2-macos-arm64.pkg` | `eee7b5214134010d7cd118513617a29751587a9371195fbe3ae81302c0021c77` |
| `application.pkg/Payload` → `TiinyOS.app/Contents/Resources/app/dist/main/index.js` | Electron main bundle | `cf4c4bd504a37fad37d29d2e641a72765d3235f7c09402cbcc7e860c6b119d18` |
| Same app, `dist/renderer/assets/agent-store-entry-DAznUGnv.js` | Agent Store renderer | `fd03896d5358616620c45843c647a911a37077998c7f4c91c36e1d263a489d17` |
| `pc-service.pkg/Scripts` → `payload/tiiny_svr` | arm64 Mach-O, PC Service `1.0.91.20261204` | `3072c45880b6c2d0baa4e089d79ce0d11aedab560b428568f7cc2e4d9e46efa7` |

The app ships readable bundled JavaScript with module boundaries. The service was built with Go 1.27.1 from revision `c2d5f0d0a8d47ad639ec24be047e195fbbe83be0` and stripped with `-s -w`. Its Mach-O `__gopclntab` still contains Go function names and address ranges. The addresses below are static virtual addresses. Call relationships were checked against arm64 branch instructions. The installer configuration supplies the service defaults.

## Desktop app and service boundaries

The packaged preload exposes `tiinyDesktop` and `tiinyBackupExport`. Main constructs the local service URLs and opens HTTP requests and WebSockets. These callers identify which upstream supplies a given part of the desktop UI.

| Desktop feature | Evidence in the macOS main bundle |
|---|---|
| Running models and device load | Lines 47993 and 138773 open WebSockets through the `model` service for running models and NPU status. Line 152054 uses the model-check WebSocket for warnings. |
| Chat history | The history transport at line 120298 maps device history requests to `chat-history`. Model operations use a separate `model` route at line 121939. |
| Backup and restore | Line 145613 addresses `backup` at `/v1/backup`. Line 145683 constructs the versioned device-proxy URL for the restore event stream. |
| Connectors and skills | Lines 148775 and 147702 construct requests for `connector` and `skill-host` respectively. |
| Hardware upgrade | Line 75534 maps download telemetry to `hardware-upgrade`. The app also packages a separate arm64 Mac updater under `dist/mac-updater`. |

This separation explains how one page can fail while another continues working over the same selected device connection.

### Which service triggers the update message

The connection screen and the Agent Store use the word “Service” for two different checks. The connection screen reads the **PC Service on the computer**. A native agent's catalog entry can also require a minimum **service version on the selected Tiiny device**.

The macOS selection method at main bundle line 26506 concurrently reads `GET /version` and `GET /status` on the PC Service. Each response must parse as a JSON object within 65,536 bytes. The method then tests the top-level `status.api_capabilities` array for both `device-proxy-v1` and `service-paths-v1`. Missing either flag produces the renderer notice **Update Tiiny PC Service to connect to your device**. The method does not compare the host's version number. After a successful selection reply it reads `GET /devices_list` and checks the effective device ID, the USB/LAN selection flag and `reachable === true`.

I ran that shipped method with a transport fixture. For the first case I read the running Linux host's actual version and status responses. All selection calls were simulated, so the check left the selected device in place.

| Input to the macOS selection method | Result |
|---|---|
| Linux PC Service `1.0.3-linux` and its advertised capabilities | Passed the capability check and completed simulated selection |
| A valid empty version object and the same status | Passed |
| macOS PC Service version string with an empty capabilities array | Update notice before selection |
| Either required flag missing, or both nested under `data` | Update notice before selection |
| Invalid JSON from the version endpoint, or a status body larger than 65,536 bytes | Connection error before selection |
| Effective device ID changed, interface changed or effective device unreachable | Target-changed result after selection |

The native Agent Store version check has different inputs. `createNativeAgentMainOptions` at line 17543 supplies the desktop app version and the selected device's current version. The device version reader at line 75489 takes `data.current_version` from the hardware-upgrade service's version catalog or legacy version check. The catalog admission function at line 5990 compares three integer components. In the inspected catalog, LearnHarness requires desktop app 1.0.2 and device service 0.1.36. With desktop 1.1.2, the shipped functions accepted device versions `0.1.36` and `0.1.61`, returned `version-too-old` for `0.1.35`, and returned `version-unavailable` for a missing value or `v0.1.61`. Those Agent Store results came from fixtures. The host compatibility result used the running Linux service's metadata.

## Catalog, details and warnings

* **Catalog.** Main requests `GET /services/agent-services/api/services/apps/metadata` through the loopback PC Service. The metadata reader has a 30-second request budget and a 1 MiB response limit. The catalog parser consumes the `app` array and optional `carousel`. These budgets apply to catalog reads. Downloads have their own timers.
* **Details.** The parser reads screenshots from `header_pictures`, artwork from `icon` and `small_icon`, and likes from `total_likes`. Platform rows carry `app_type`, `app_size`, `app_version`, `license`, `update_time` in seconds, and `update_description`. The shipped author and avatar keys are spelled `auther` and `auther_avator`. On desktop, the renderer can reuse release notes from another platform row with the same version. The card requests the main icon first and can try the small icon as an alternate.
* **Model warnings.** The renderer reads `model_type` and falls back to types from `model_list` when the declared list is empty. It compares them with the connected device's model inventory. Missing models lead to a download prompt. Once there are no missing types, an unloaded required type leads to **Load required models to start** and **Manage**. The renderer also tracks whether the catalog omitted `model_type` when choosing recommended downloads.
* **Linux selection.** The renderer recognizes both `linux-x64` and `linux-arm64`. The bundled artifact selector in main maps only Darwin and Windows targets to package formats. A visible Linux card therefore supplies no evidence by itself that a Linux installer or detector exists for that agent.

Main bundle anchors are `agentCatalogLimits` at line 5359, `parseAgentCatalog` at 5574, `selectBundledAgentArtifact` at 14353, and `createAgentMetadataReadOwner` at 64332. The renderer fragment containing the model comparison is searchable by the literal `Load required models to start`.

### Initial catalog comparison

On December 6, 2026 the public publisher endpoint returned 23 app listings, 21 integration declarations and four carousel entries. Its raw response had SHA-256 `5266e0abbff0bc36fa102c01df9cd689ab7610a20a430410330f51645ef06ba4`. All 23 app IDs and all integration declarations matched the repository snapshot. Two like counts had changed. Ten listings declare the `web` platform, one declares `extension`, and none declares a Linux artifact in the publisher's app rows. [Publisher catalog](https://webagent.tiinycdn.com/apps/metadata)

I mounted the Agent Store component from the official macOS installer in isolated Chromium profiles, supplied each host platform and architecture through the desktop API, and clicked every visible card. The Linux port case used its adapted component and generated catalog. Each profile started with empty local inventory.

| Store configuration | Cards | Detail pages opened |
|---|---:|---:|
| Shipped renderer, macOS arm64 | 23 | 23 |
| Shipped renderer, Windows x64 | 23 | 23 |
| Shipped renderer, Linux x64, public feed | 11 | 11 |
| Linux port, x64 | 25 | 25 |

The 11 cards on stock Linux were the ten device-hosted web agents and the KiloCode editor extension. The port showed **22 of the 23** entries visible on macOS. TiinyMeeting was the missing entry. ZCode, Coopanion and Memmy CLI appeared as additional Linux listings. TiinySound was present under that display name in all four grids, although its catalog name was `TiinyMusic`.

Seven shared cards displayed different package versions between macOS and the port. Those cards were Hermes Agent, Pi, TradingAgents, omp, Craft Anything, LearnHarness and GenOffice. For example, LearnHarness showed v0.5.0 on macOS and 0.8.0 on Linux. Seeing different release notes for these two builds is consistent with the different artifacts. Opening a detail page exercised catalog navigation only. This test did not install the agents.

### Current Linux catalog

Linux keeps the publisher's grid order when a local launcher supplies a
card. The Chromium comparison checks the order and descriptions of the
23 shared entries on all three platforms. Four Linux additions follow them.
Publisher icon changes use the desktop artwork cache. Bundled artwork
provides a fallback, including a square replacement for the published
Craft Anything wordmark.

The Linux build now renders 27 cards. All 23 publisher listings have the same like counts on their cards and detail pages across the Linux, macOS and Windows renderer configurations. Tiiny's statistics service returned no entry for Tiiny Studio, ZCode, Coopanion or Memmy CLI under those names. Both Linux views show a dash with an accessible explanation for those four. A reported zero displays as zero.

The TiinyMeeting 1.1.2 detail page shows 246.1 MB on Linux. This includes the app archive, Electron runtime and SQLite binding fetched by Get. The macOS and Windows pages show 125.9 MB and 110 MB respectively. The Chromium regression checks all three sizes and exercises the model requirements for every publisher listing.

### TiinyMeeting package requirements

Both TiinyMeeting 1.1.2 application archives and their integration bundles were retrievable from the publisher during this inspection. All four matched their published byte sizes and SHA-256 digests. The macOS integration installs an application bundle with `ditto`. The Windows integration extracts and runs the packaged setup executable. The catalog declares neither an installer nor an integration bundle for Linux. [Apple Silicon package](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/blobs/desktop-releases/68230f399a8e90da2234ba266bd9b342efdf155b9b77ecbaeab565b5c56d4292/TiinyMeeting-1.1.2-mac-arm64.zip) · [Windows x64 package](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/blobs/desktop-releases/29d254badbb340f56833031682ce4d8bd78318a6c1af9088aa18edfa2553d9cd/TiinyMeeting-1.1.2-windows-x64.zip)

All 12 compiled application files under `app.asar/out/` are byte-identical between these builds, including Electron main, preload, renderer and the audio worklet. The macOS runtime is Electron 43.1.1. Each release ships a platform-specific `better_sqlite3.node` native module. A Linux desktop package needs a compatible Linux Electron runtime and SQLite binding.

Microphone recording calls `getUserMedia`. System-audio recording calls `getDisplayMedia`. The main process requests Electron loopback audio and the renderer rejects a stream with no audio track. These are separate paths to verify on Linux. In isolation, the shipped worklet processed 100 ms of synthetic stereo input at 48 kHz into one 1,600-sample mono 16-bit PCM frame at 16 kHz and acknowledged the flush. This isolated test covered the shared signal-processing code. The physical-device test below also exercised the Store handoff and transcription.

## Install, open, sidebar and removal

On Linux, opening Meeting 1.1.2 from the Agent Store passed the connected
device to the editor. Loading Whisper-large-v3-turbo on the physical Tiiny
made it appear in the ASR selector. A 14-second synthetic microphone recording
produced three timestamped segments. The transcript included “We will meet at
the station on Tuesday morning” and some extra words. SQLite retained the
segments after Stop. Only the ASR model was loaded for this recording.

In a separate Linux profile, Meeting opened a synthetic transcript with
one decision and two assigned tasks. The Summary tab prompted for a
language model. After Qwen3.8-27B loaded on the physical Tiiny, Retry
generated Meeting Minutes containing the decision, both owners and their
deadlines. SQLite recorded the summary as complete. After unloading Qwen
and restarting Meeting, the Summary tab still displayed all three items.

On Linux, the session menu’s Save action also exports handwritten notes as
`notes.md`. In Meeting 1.1.2, Save produced a ZIP for a notes-only meeting
and included the original Markdown alongside the transcript and summary
for a meeting with all three. Existing installations receive the fix on launch.

The shipped Linux fallback requested borderless windows and offered no Close
button in Settings. The Linux launcher enables native decorations for Meeting
and Settings. Existing installations receive the change on launch.

| Action | Web agent hosted on the device | Native agent hosted on the computer |
|---|---|---|
| Get | Main submits `POST /api/services/download/stream` with the catalog app ID and decodes the event stream. | Main checks the current catalog entry, target platform, compatible release and applicable driver before starting the installer. |
| Progress | A fresh Get immediately publishes 0%. Stream progress requires a recognized percentage. The decoder accepts `overall_progress`, `pull_progress` and legacy spellings. Byte counts alone do not advance the display. The stream has a 30-second idle budget and a five-minute overall budget. | Main owns the transfer, install transaction and recovery records. A download finishing and a local installation being detected are separate events. |
| My Agents | The membership predicate accepts `downloaded`, `installed`, or an update in progress. The inventory reader reconciles the installed service ID. | An authorized detector must report a committed `present` installation. A matching detector reporting `absent` removes the row. Main checks app identity and platform before publishing a detected row. |
| Open | Main can start the installed instance with `POST /api/services/{serviceId}/start/stream`. | The published open driver uses the observed installation and the approved agent integration. |
| Uninstall | Main sends `DELETE /api/services/{serviceId}` for the installed instance and reconciles device inventory. | Main distinguishes managed, external and absent installations. A managed uninstall rechecks product ID, path and version before removal and inspects again before recording completion. External installations get a manual-uninstall result. |

The web paths in the table are relative to `/services/agent-services` on the PC Service. Download status uses `GET /api/services/download/{appId}/status`. The catalog app ID identifies the transfer and the installed service ID identifies the instance. A normal first Get sends only `app_id` in its JSON body. The device supplies progress and completion. A fresh transfer receiving a `done` frame can publish `downloaded` before installed inventory is refreshed. Inventory refresh uses a three-second active interval and a 60-second idle interval, subject to visibility and outstanding work.

### Download progress on the wire

The macOS service passes the request to Go's reverse proxy at `0x10069923c`. Its response path calls `flushInterval` at `0x1005561cc` and `copyResponse` at `0x100556208`. A parsed media type of `text/event-stream` selects immediate flushing, as does an unknown body length. The Linux device proxy sets immediate flushing explicitly. Neither behavior makes an upstream server send a progress event.

I connected the macOS download client and the Linux-adapted client to the Linux service with a simulated agent backend on loopback. The backend sent one event in two writes, then withheld the second event and completion until the client's progress callback acknowledged the first. Both clients received 31% while the response was still open, then 78% and completion. The macOS client used the ordinary service route and the Linux client used the versioned device-proxy route.

| First item in an HTTP 200 event stream | Result with later valid progress and completion waiting |
|---|---|
| SSE comment heartbeat | Both clients continued to the later events. |
| Progress with a recognized numeric field, including nested `data.pullProgress` set to the string `" 45.5 "` | Both clients delivered the percentage. |
| Progress containing only a byte count or only a phase | Both clients rejected the stream before delivering the later valid events. |
| Progress containing only `percent`, or `progress` set to `"31%"` | Both clients rejected the stream before delivering the later valid events. |
| Progress explicitly naming a different app ID | Both clients rejected the stream. |

The download decoder in `dist/main/index.js` returns no decoded event for the rejected samples. In `vault-legacy-stream-types-VSuhQAn9.js`, the gateway's `receive` function treats that result as `invalid-response` and ends consumption. The Linux adapter reports the start as unconfirmed. A single incompatible first frame can therefore prevent the UI from seeing valid progress sent later. These 16 fixture runs establish a reproducible failure mode. They do not establish which frames, if any, the physical device sent during the reported hang.

Since those runs, the Linux adapter has changed how it reads transfer progress. It accepts numeric and percentage-string reports from both the stream and status polls. When the percentage is absent, it can derive one from a downloaded and total byte count in the same record. A loopback TiinySound transfer with 84 of 200 bytes now yields 42%, and the Downloads subtitle shows `84 B / 200 B`. A stream update containing only a phase or one byte count lets later progress through.

The package ships 16 native inspection profiles. Four directly relevant examples are below. These identities tell the macOS detector what to look for on the computer.

| Profile | Shipped macOS identity |
|---|---|
| LearnHarness | Application and executable named `LearnHarness` |
| Coopanion | Application and executable named `Coopanion`, bundle ID `ai.pal.coopanion` |
| Craft Anything | Application and executable names include `Craft Anything` and `craft-anything` |
| Memmy | Application and executable named `Memmy`, bundle ID `cn.memtensor.memmy` |

The full profile index is `dist/main/native-agents/inspection/catalog.json`. Main bundle anchors are `uninstallNativeAgent` in the module starting at line 9034, `recordSidebarInstallation` at 57651, `isWebAgentSidebarMember` at 66379, `createWebAgentDownloadTransport` at 67194, `createWebAgentTransferStream` at 67745, and `createWebAgentInstalledInventory` at 68045.

### What clicking LearnHarness actually runs

Selecting a card records its catalog ID and the list's scroll position in the Store renderer, then displays the details in the same window. The **Open** button on that page starts a separate native operation. A grey window immediately after selecting a card places the failure earlier than launching the application. The unmodified Store renderer in the installed Linux 1.1.2 package has the same SHA-256 as the macOS renderer above. Linux applies its adapter when serving that JavaScript.

In the macOS main bundle, `openNativeAgent` at line 8880 checks installation, runs `configure`, then runs `open` for a managed desktop app. The published driver at line 9355 inspects the managed installation and passes its exact path to detection and launch. The LearnHarness driver stops the selected app before configuration. It registers the Tiiny model provider in LearnHarness and assigns it to the strong, cheap and vision model selections. The launch hook runs `/usr/bin/open -a` against the selected application. A successful hook means macOS accepted the open request. The hook does not observe the application's first rendered frame. [Catalog LearnHarness integration, v0.5.0](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/integrations/desktop-releases/5817c3d23e4d8fcbf3f68ec9bd6f278812a4d1ee989387164f631a87715077c0/learnharness-darwin-arm64-integration-v0.5.0.zip)

The macOS Craft Anything v0.6.0 and GenOffice v0.12.852 integrations follow the same configure-then-launch sequence. All three archives matched their catalog sizes and SHA-256 digests. Their shared `configure.cjs` digest is `486097046d875f4298ce8a636681dc4b130817a35b10491ed45b60a369bb1b7e`. The module selects different settings for each product. [Craft Anything integration](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/integrations/desktop-releases/a24c602bc27067f297fd57df913f95c9ec1ab04dbf439d58593b3949de0d1da9/craft-anything-darwin-arm64-integration-v0.6.0.zip) · [GenOffice integration](https://tiiny-agent-store-public.tiiny.cloud/aibox-app/integrations/desktop-releases/0b0ab4f219da56ee599906f7d0696532576e9ed7b9d2afea58f392f05ab10e23/genoffice-darwin-arm64-integration-v0.12.852.zip)

Linux **Get** verifies the AppImage and prepares the publisher's configuration helper before publishing the executable. For Craft Anything it also extracts the matching credential tool from that AppImage. **Open** runs the prepared helper with the current workspace's model grant. Existing installations that predate this change can still prepare the helper on first use. In isolated Linux profiles, LearnHarness 0.8.0, GenOffice 0.14.96 and Craft Anything 0.6.1 each applied the provider settings and opened a window with external networking disabled.

In the isolated Chromium renderer test, publishing a LearnHarness installation made both **Open** and the sidebar row appear, a transient inventory failure preserved them, and a confirmed removal cleared the row. This exercises selection and sidebar updates with supplied inventory. The check does not launch LearnHarness or explain a historical grey window.

For Hermes Agent and Memmy CLI installed outside the Linux Store, the detail
page offers the desktop's **Delete agent** control. It opens the **Manual
uninstall required** dialog. The **Uninstall** button for Store-managed copies
uses the Linux launcher's ownership checks.

## What the macOS service does

The installer registers `ai.tiiny.pcsvr` with launchd and installs the executable at `/usr/local/bin/tiiny_svr`. The packaged YAML places the application API at `127.0.0.1:60000` and the control UI at `127.0.0.1:60001`. Device discovery uses UDP 39217 and fetches `/device.json` on HTTP 39218. Its defaults include a one-second broadcast interval, a one-second HTTP probe timeout and an eight-second device TTL.

| Service function | Address | Evidence from the binary |
|---|---|---|
| `handler.RegisterHandlers` | `0x100786ab0` | Host route registration entry |
| `devicediscovery.(*Manager).Start` | `0x1007392e0` | Discovery manager entry |
| `deviceproxy.(*Handler).serveHTTP` | `0x100698930` | Calls route resolution, target selection, USB preference and request classification, and sets read and write deadlines |
| `deviceproxy.(*deviceTransport).RoundTrip` | `0x10069be30` | Checks address backoff, traces writes, performs the request and distinguishes unsent dial failures when considering another address |
| `deviceproxy.(*deviceTransport).next` | `0x10069c8b0` | Looks up candidates and the last working address |
| `deviceproxy.Target.DialContext` | `0x1006972a0` | Reads cached host-interface addresses, selects a source and calls the Go network dialer |
| `deviceproxy.adaptResponse` | `0x100699c50` | Handles origin and cookie details on the reply path |

The configured device proxy permits 128 requests, 64 streams, 16 transfers and 64 WebSockets, with a 310-second request timeout. The service also contains model access, file bridge and virtual filesystem, event delivery, SSH forwarding, and USB storage management code. The Electron bundle separately contains ordinary chat, vault, connectors, skills, feedback, backup and upgrade modules.

### USB and LAN when one address stops answering

The service tracks discovery, device selection and HTTP route health separately. One device ID can have both a USB address and a LAN address. An address in DHCP or discovery is enough to identify a candidate. Serving a request also requires a working connection to the relevant service. In the shared CLI transcript the refused request explicitly targeted `172.29.41.122`, while the scan displayed `172.29.41.121` for USB. That refusal establishes what happened on the former address only. The CLI and the desktop PC Service are also distinct clients.

* **Address failure.** In the macOS transport, `RoundTrip` calls `unsentDialFailure` at `0x10069c4f8` before recording a failure for a device ID and address. The delay starts at five seconds and doubles to a ceiling of one minute. To check the units, the original arithmetic instructions at `0x100695e8c` through `0x100695ed0` were extracted from the Mach-O and executed in an arm64 harness under QEMU. Prior failure counts 0 through 5 yielded **5, 10, 20, 40, 60 and 60 seconds**. These are deadlines used during route selection. They do not make every request sleep.
* **Recovery.** `backingOff` at `0x100696320` compares the current time with that address's deadline. A successful HTTP round trip calls `succeed` at `0x10069c38c`, clears the failure entry and records the working address for that device. Receiving an HTTP 502 is a completed HTTP exchange. It does not trigger the unsent-dial retry path.
* **USB preference.** The binary also stores a short-lived preference for a verified USB target. The update path checks for HTTP 101 or 200–299, adds five seconds to the current time and atomically updates the preference. `applyUSBPreference` at `0x10069daf0` checks the device identity and expiry before applying it. This five-second preference and the address-failure backoff are separate.
* **Linux implementation.** The Linux transport keeps a connection pool and per-address failure deadlines for the selected device. During backoff it checks the alternate’s identity through `/device.json` before forwarding. The loopback tests exercise the failure deadlines, the five-second USB preference, and an interrupted upload. When the primary returns HTTP 502, it receives the request once.

The arm64 experiment exercised the time calculation. The Linux transport tests exercised request delivery on loopback. Neither experiment changed the physical device’s network configuration.

Two OpenAPI documents are embedded in the native binary. Both carry the document version `2026.10.29`. The PC Service document lists 375 paths and 446 HTTP operations. The device nginx document lists 348 paths and 394 operations. Their Agent Store coverage is incomplete. For example, the device document lists the metadata endpoint, but the download-stream path above comes directly from the shipped Electron caller. Counts describe documented operations, not the set of endpoints exercised on a live device.

## Cross-platform check and limits

The macOS and Windows 1.1.2 main bundles have different whole-file hashes. Eleven complete function bodies compared byte-for-byte identically, covering catalog reading and publication, bundled artifact selection, published and system installation, native operation ownership, web download transport, stream processing, download ownership, installed inventory and web sidebar membership. Identical functions can still take different OS branches and load different platform assets.

The initial 0% on TiinySound is fully explained by the client state machine. Determining why a particular transfer stayed there requires its stream response or status read. Likewise, a 502 identifies an HTTP failure along the forwarding path. Assigning it to a particular device process requires runtime evidence. This analysis traces the shipped code on Linux. macOS launchd execution, individual agent installs and a live transfer were outside this static inspection.
