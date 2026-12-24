# pcsvr API notes

## TiinyOS 1.1.5

The Windows 1.1.5 package contains PC service 0.1.64. Its OpenAPI document keeps
version `2026.10.29`, the same 375 paths and the same 18 device services as 1.1.2.
The box contract is byte-for-byte equal as JSON. Its 123 registered routes and
320 response fields match the 1.1.2 service. The installer stores the program as
`$PLUGINSDIR/candidate.exe` instead of `pcsvr.exe`. The Linux fetcher accepts both.

The 1.1.5 desktop adds 12 device routes for Tailscale, recovery keys, storage
cleanup and download cancellation. The device proxy forwards them unchanged.

### Container model gateway

This listener exists only on Linux. While an unexpired model grant for `decepticon`
exists, the service also listens on the `docker0` IPv4 address at the API port. It
closes within two seconds of the grant's removal or expiry. Requests must come from
an address on a Docker bridge (`docker0` or `br-<12 hex digits>`), carry that grant's
key and use a `/agent-model/v1/` route. Grant management, account and device routes
are unavailable there.

### Outbound file bridge

A device whose bridge status reports `transport.mode: "pc_outbound"` waits for the
PC to open the data connection. The connect request then carries
`"transport":"pc_outbound"`, names port 60023 and opens no PC listener. The reply
must hold `transport` with the mode and a port. The PC connects to that port from
the address used for management, retries a refused connection every 100 ms for up to
five seconds, and serves SSH on that single connection. Its loss ends the attempt
with 56003. Workspace status reports `listen_address: null`. Older firmware keeps
the inbound listener. A simulated device exercised this path; no device with this
firmware was available.

### Tailscale discovery

The service has contained this logic since 1.1.2; the 1.1.5 desktop adds the
settings for it. The Linux rules follow the Windows binary except where noted.

| Step | Rule |
| --- | --- |
| Status | `tailscale status --json`, 1.5 s limit, 2 MiB limit, every 2 s |
| Peers | Same `UserID` as this computer. No tags, sharing or expired key. An address claimed by two nodes is dropped |
| Probe | `GET http://<100.64.0.0/10 address>:39218/device.json`, 3 s limit, four at a time, bound to the local Tailscale address, no redirects |
| Offline peers | Probed only when a USB or LAN record advertises the address or the peer answered before |
| Identity | The device ID must match the USB or LAN record for that address and must not change for a node. Two peers with one ID are both ignored |
| Loss | Two failed probes remove the route. A stopped tunnel removes it at once |
| Order | Direct routes first, Tailscale last. The fallback checks `device.json` again |

Linux accepts `tailscale` from `/usr/bin`, `/usr/sbin`, `/usr/local/bin`, NixOS's
system profile and Snap, when root owns the file and no one else can write to it.
Probe retry delays and the 5 s cap for known devices are Linux choices. The file
bridge rejects Tailscale addresses.

## TiinyOS 1.1.2

The Windows x64 and macOS arm64 services embed the same PC-Svr OpenAPI document,
version `2026.10.29`, from commit `76195131f27cd17c3073f09c3014e88be1196dbb`. Its
`x-device-proxy-routes` table specifies 18 device services. Linux forwards all 18
through `/services/<service>/…` and `/device-proxy/v1/services/<service>/…`. The
versioned route requires the selected device ID in `X-Device-Id`.

The Windows 1.1.2 service advertises `agent-model-grants-v1` through
`GET /status`. Linux advertises it for its scoped agent model gateway. Control
Center browser requests can send `Last-Event-ID` when reconnecting to the status
stream. File Bridge uses a separate preflight with the request, runtime and
pairing ID headers.

Linux advertises the Presenton and title-model routes, HTTP, SSE, WebSocket and
streaming upload in the `api_capabilities` field of `GET /status`. These describe
the PC proxy. Each device reports its own service availability. On device
selection the shipped 1.1.2 desktop reads both `/version` and `/status`. Its
“Update Tiiny PC Service to connect to your device” branch checks for
`device-proxy-v1` and `service-paths-v1` in the status response. The installed
Linux service advertises both.

The Apple Silicon installer ships service build `1.0.91.20261204`.
Its Mach-O build metadata identifies revision
`c2d5f0d0a8d47ad639ec24be047e195fbbe83be0`, distinct from the
embedded contract revision. The service binary's SHA-256 is
`3072c45880b6c2d0baa4e089d79ce0d11aedab560b428568f7cc2e4d9e46efa7`.
[TiinyOS 1.1.2 macOS installer](https://files.tiinycdn.com/update/blobs/tiinyos-1.1.2-macos-arm64.pkg)

The 1.1.2 desktop discovery client sends `{"event":"heartbeat"}` every five
seconds and allows 30 seconds for a fresh observation. Linux answers immediately
with a timestamped heartbeat. A JSON ping receives a pong. The initial WebSocket
snapshot uses the same device list as HTTP, including the USB and network view
count.

The macOS `pcsvr/internal/deviceproxy.classify` function at `0x10069af80`
classifies upstream paths after stripping the service prefix. The Linux service
uses the shipped limits of 128 ordinary requests, 64 streams, 16 transfers and 64
WebSockets. A full queue waits up to three seconds before returning
`503 DEVICE_PROXY_BUSY`. The ordinary request timeout is 310 seconds. A binary
upload occupies a transfer slot. A download status poll can use an ordinary slot.
A Go integration test fills the transfer pool and checks that the status poll
still reaches the upstream service.

The desktop API and legacy Tiiny hostnames share the selected device. If the first
connection fails to dial, Linux checks the alternate interface's device ID through
discovery before forwarding the request. An HTTP error or a connection lost after
the request starts ends the operation. After an unsent dial failure, Linux prefers
a verified alternate for 5, 10, 20, 40 and then 60 seconds on successive failures.
A completed HTTP exchange clears that address's failure count. A successful USB
response keeps the verified USB route preferred for five seconds. The guarded
proxy, legacy hostnames and model gateway share route health for the selected
device. An explicit interface preference survives temporary link loss. LAN
discovery uses the IPv4 source address of a recent device reply even if the device
still advertises its previous DHCP address. USB discovery preserves that
observation until its original expiry. The discovery WebSocket reports the
effective interface when the service switches between USB and LAN. It announces
the new selection before the old interface disappears from the desktop list. The
1.1.2 desktop discovery controller followed both handoffs and returned to its
preferred interface over one WebSocket in a simulated two-link test.

Linux serves the release's interactive Swagger UI at `GET /docs`. The host
contract at `/docs/openapi` describes 375 paths, and the device contract at
`/docs/box-openapi` describes 348. `/docs/swagger` is the host's Swagger 2.0
export. All three documents match byte for byte across the 1.1.2 macOS and Windows
services. They describe the vendor API, including features the Linux service still
needs to implement.

The 1.1.2 host contract documents HTTP 200 for OPTIONS on `/docs`,
`/docs/swagger`, `/docs/openapi` and `/docs/box-openapi`. Linux handles
these requests locally before loading the contract files. All four returned
200 to the local Control Center origin on the installed service.

New installs extract the contracts from the official package. Existing 1.1.2
installs recover them on the first docs request using the installer hash in the
installed manifest. Later visits use local documents, stylesheet and JavaScript.
Desktop startup does not fetch docs.

The separate PC Service Control Center on port 60001 uses a Go-embedded
`static/index.html`, `app.js`, `styles.css` and two favicons. The page
injects its API port and status, log and documentation paths through
`window.__WEB_UI_CONFIG__`. The 276,037-byte JavaScript bundle is
identical on Windows and macOS. It subscribes to `/status/stream` and
`/devices_list/ws`. Linux serves the same page and assets at `http://127.0.0.1:60001/`.
The running API also serves it at `/webui`. The secondary listener only
serves the page and its assets. The Network tab can read the HTTP status
of its six documented service endpoints on the API port. The hardware
upgrade service redirects to a trailing slash, which Linux resolves
within that service. Device errors are visible in the diagnostic results.

Linux supports the File Bridge workspace registry through
`GET /file_bridge/workspaces`, `POST /file_bridge/add_workspace`,
`POST /file_bridge/update_workspace` and `DELETE /file_bridge/workspaces`.
It persists names, modes, device bindings and stable virtual paths in the
private profile. Registration and re-enabling use the selected device.
Revocation and removal also work offline. Removing a registration preserves the original
directory and its contents.

The Linux service records workspace additions, updates and deletions in
`$TIINY_DATA_DIR/audit/file_bridge.jsonl`. The macOS 1.1.2 logger (`0x1007161d0`)
and a matching Windows fixture established the JSONL format. A deletion has
operation `workspaces`. Each record, including a rejected edit, contains a UTC
timestamp, request ID, source, workspace ID and result code. Paths, names and
account keys are excluded. A storage failure appears in the File Bridge status
warnings with code 56004. The next successful record reports how many records were
dropped. Linux rotates the private log at 8 MiB or one hour and prunes archives
after seven days or when the total exceeds 64 MiB.

For SFTP, Linux records file opens, reads, writes, directory listings and file
commands with the device and SSH session identifiers. Records identify the virtual
path by SHA-256. Reads and writes include byte counts. The Windows 1.1.2 fixture
recorded a directory listing as `unknown`, a successful upload as `open` and
`write`, and a rejected read-only upload as `open` with `result: denied` and SFTP
error code 3. An isolated OpenSSH comparison against the Linux executable matched
the 13 writable-workspace and nine read-only-workspace records after normalizing
generated identifiers, timestamps and durations. The uploaded and downloaded bytes
matched.

The macOS 1.1.2 service selects the default filename `file_bridge.json` at
`0x100765ef4`. The shipped Windows service also created that filename on
first startup. Its schema 2 registry contains the PC and box service versions,
revision sequence, workspace entries and verified device mappings.
Linux stores it at `$TIINY_DATA_DIR/file_bridge.json`.

When that file is absent, Linux reads the previous Linux
`file-bridge/config.json`, then `file-bridge/workspaces.json` if needed. The first
successful change writes the new file and preserves the originals. A damaged
higher-priority file reports a configuration error. The macOS field validator at
`0x1006a4f80` requires a boolean `enabled` and checks the type of an optional
`needs_confirmation`. Linux checks those fields before admitting a saved folder
and rejects duplicate JSON keys, missing revision fields and ambiguous field
names.

An isolated Linux service loaded the Windows 1.1.2 installer's service registry
at its recorded revision. Replacing
the sequence with JSON null produced a configuration error. Restoring
the original bytes cleared the error on the next status read.

Schema 2 entries marked `needs_confirmation` stay on the PC. File Bridge
reports warning 46003 and excludes them from the device manifest. Renaming
a folder or changing its mode retains that warning. Explicitly re-enabling
it for the matching device checks the path and clears the flag, including
when its saved `enabled` value was already true.

The macOS service at `0x1006b21f0` opens the chosen directory, resolves
its physical path, compares file identity and generates a `ws_` UUID.
Linux validates the opened directory the same way and applies Linux path
restrictions. Each management request needs its own Bearer header.
Credentials are excluded from the workspace registry and its responses.

Re-enabling a workspace revalidates its registered directory.
A moved or disallowed directory returns 46001, and the previous revision
remains available. An unknown workspace returns 46006, including when
the device is offline.

The macOS service checks the encoded size of each device's complete
`workspaces_updated` event at `0x1006a3d10`. It reserves 128 characters
for each service version and the largest signed 64-bit sequence number.
The transmitted workspace fields are ID, name, virtual path, mode and
enabled. Only the PC registry contains local filesystem paths.
A Windows reference run with 1,136 registered directories and a Linux
HTTP test accepted an event of 1,048,576 bytes. Adding one byte to a
name returned 46001 and allowed a smaller edit on the next request.

Both `/status` and `/status/stream` report the File Bridge schema 3
snapshot. The macOS status handler calls the File Bridge manager at
`0x100788198`. With an idle connection, Linux reports closed admission,
disconnected SSH, unknown peer state and the saved config sequence.
Each service process has a new runtime ID. A damaged registry reports a
config error while preserving the file.

In isolation, both Windows and Linux services advanced the sequence to 1 on
registration, 2 on a mode change and 3 on removal. Repeating the same edit or
removal kept the sequence stable. On both services, `POST /file_bridge/disconnect`
with an empty object and a Bearer header returns idle when no connection is
running. Invalid JSON returns HTTP 400.

`POST /file_bridge/connect` accepts an empty JSON object and checks the
selected device's Compose Manager at `GET /file_bridge/status`. The
Apple Silicon service's `runConnect` at `0x1006a8c40` reads this result
before preparing the SSH listener. Linux follows the same sequence.
The setup attempt owns its 30-second deadline, and status shows
`connecting` with file admission closed during the request. On failure,
`last_error` identifies the stage, source and error code.

The macOS management client at `0x1006b46b0` retries the read-only status
request after a transport failure or truncated response. In an isolated
Windows/Linux comparison, each service made at most three GETs, one second
apart. HTTP 503 and an invalid schema each ended the request after one GET.
Each Linux attempt has a ten-second timeout within the connection deadline.

File Bridge records the discovery ID, device ID and serial in its private registry
after validating the peer and preparing its host identity. Recording a mapping
preserves existing workspace paths and their revision. The macOS mapping check
starts at `0x1006a86d0`. The Windows and Linux services both accepted a changed
display name for an existing mapping and returned 46003 when the same discovery ID
reported a different serial. Restoring the original identity allowed the next
attempt to proceed. Linux also accepts profiles predating device mappings.

The macOS device-selection check at `0x1006a6908` rejects a discovery ID
that equals an existing mapping's device ID but differs from its discovery
ID. In isolated Windows and Linux runs, switching discovery to that ID
returned 46003 on add, re-enable and connect without another box request.
Disabling the original workspace still succeeded.

Linux uses the source IP of the successful management TCP connection when
checking whether the route can host the SSH listener. The macOS address
check at `0x10072fff0` accepts loopback, private IPs and IPv4 link-local
addresses. With a public IPv4 source address, Windows and Linux both
returned 56004 and left the device mapping empty.

The macOS management dialer at `0x1006bdc00` binds subsequent requests to the
first connection's local IP. Linux also pins that IP throughout each connect
attempt. In a loopback test, the simulated device received all three status
requests from the pinned address after dropping the first two connections.

The macOS target validator at `0x100732730` looks up the captured device
and route again. The host network revision at `0x100767cd0` is a SHA-256
of sorted interface index, name and address records for interfaces that
are up. The observer checks once a second as well as on discovery changes.
Linux cancels a pending connection with 56004 when its discovered route
disappears or changes, or when the host network revision changes.

In a simulated device test, switching the selected device left the original
request running. Changing the original device’s interface closed its pending
HTTP connection and left the registry empty. Restoring the route allowed a
fresh attempt. Adding a loopback address in an isolated Linux network
namespace also cancelled a pending request within one observer tick.

The Windows and Linux services produced matching responses for an offline
selection, simultaneous connect requests and 17 simulated peer responses.
These included HTTP rejection, incompatible schema, missing identity, a
peer-reported failure and a valid idle peer. The Linux service opens a dedicated SSH listener for a compatible peer on
a distinct address and sends its endpoint to Compose Manager.

The macOS service prepares its File Bridge host identity at startup and
checks it again before opening the listener. The Apple Silicon key generator
at `0x10071c290` writes an Ed25519 private key in PKCS#8 PEM format.
Linux creates the same `file-bridge/host.pem` under its service profile
and reuses it across restarts. Concurrent starts publish one identity.
A malformed, linked or incorrectly permissioned key is preserved. After
successful device validation, a connection with an unusable identity
returns 56002. Repairing the store allows the next connection to retry.

The macOS session handler at `0x100730840` accepts the SSH subsystems
`sftp` and `file-bridge-events`. File transfers and configuration
acknowledgements use separate channels. The event reader at `0x1006abb50`
reads a four-byte big-endian length followed by one JSON object, with a
1 MiB payload limit. The initial event identifies the box service version
and runtime. An SSH handshake alone does not establish mount readiness.

A simulated box completed the event exchange with the shipped Windows service
1.0.91.20261204. The service answered `hello` with `subscribed` and a revision
containing the PC service version, box service version and sequence. The box
acknowledged that revision with `workspaces_ack` and sent `bridge_status`
with the same revision applied and the mount ready. The connect call then
returned `connected` and the status endpoint reported `ready: true`.

An OpenSSH client opened SFTP as a second channel on that SSH connection.
It listed the registered workspace, retrieved a test file byte for byte and
received permission denied on an upload to the read-only workspace.
`/.file_bridge/manifest.json` used schema 1 and contained the revision and
each workspace's ID, name, virtual path, mode and enabled flag. The host's
local path was absent. This exercised the Windows file server under Wine
with a simulated mount report.

With the 1.1.2 Windows service, an authenticated OpenSSH SFTP client read the
manifest, uploaded and retrieved a fixture in a writable workspace, and removed it
before opening an event channel. Linux also serves the saved workspace revision to
the authenticated device during this interval. Read-only registrations still
reject writes. On greeting, the device receives a `subscribed` frame followed by
`workspaces_updated`. The host reports ready once the device acknowledges the
revision and reports both an applied configuration and a ready mount. Management
status polls run every five seconds. Reports older than fifteen seconds are stale.
When either service version changes, the macOS greeting handler at `0x1006ad7f0`
persists the new version pair with sequence zero. Linux uses that revision for the
manifest, events and Control Center status.

On a physical Tiiny running firmware 0.1.61, the device mounted a disposable
read-only workspace, applied a name change while connected, and returned
to idle after disconnect. Its connect reply carried box metadata and
connection state. The initial status and event stream supplied the runtime
and report. A separate two-way SFTP test transferred bytes, changed file
attributes, rejected writes to a read-only workspace, and revoked existing
file handles when the workspace was disabled.

If the event stream drops, the macOS service starts a 30-second SSH
recovery window. Control Center shows the connection as `connecting` and
the workspace acknowledgement as `pending`. Linux revokes the old
session's file handles and keeps the listener available for the device to
reconnect. A fresh mount report and acknowledgement of the current
workspace revision restore readiness. Firmware 0.1.61 scheduled its retry
at the deadline and applied a workspace edit made during the outage
30.1 seconds after both SSH sockets were interrupted. Linux allows one
additional observer tick for a device reporting that boundary retry.
If recovery expires, the listener closes and status reports error 56003.

Linux uses `openat2` for workspace-relative access, with symlink and nested
mount traversal disabled. Special files and multiply linked files are
excluded. Only the selected device's enabled and confirmed registrations
are accessible. The SSH server accepts the file and event subsystems only.

The macOS manifest encoder at `0x1006bb1b0` resolves workspace discovery
IDs through the saved device mappings. Linux uses the same per-device
grouping when it checks the one-MiB event limit. A test with entries under
two IDs for one device accepted a boundary-sized change and rejected an
edit one byte larger.

The macOS 1.1.2 registry validator at `0x1006a3460` resolves device
aliases before checking for duplicate directories. It compares cleaned
paths and checks workspace IDs with the UUID parser at `0x1006a3c40`.
Linux enforces those checks on load and before committing an edit. It also
checks that the registry belongs to the service user and that group and
other permission bits are clear, matching the macOS check at `0x1006bd4b0`.
An invalid registry remains available for repair. Restoring private file
permissions makes a valid registry readable again.

When adding a folder or re-enabling it, the macOS service resolves saved
discovery IDs through the verified mapping (`0x1006b1740`,
`0x1006b28a0` and `0x1006b3a70`). Linux stores new registrations under
the verified device ID once known. Existing registrations under the serial
number still belong to the same device. Both forms participate in
duplicate-folder checks, including after a service restart.

Linux validates the device's connection, retry, FUSE, configuration and audit
fields before proceeding. A Windows/Linux comparison of 98 status responses
covered missing fields, bad timestamps, retry counts, applied revisions and
peer errors. Both services returned the same result for each request.
The Apple Silicon parser starts at `0x1006b5d00`.

The schema-3 management parser checks exact field names, duplicate JSON keys,
nesting depth and retired envelope fields. The selected device ID must match
the peer's device ID or serial number. An identity mismatch returns 46003.
In a further 37-case Windows/Linux comparison, 34 invalid responses returned
matching errors and three valid responses passed this check on both services.

During the initial status request, the Control Center shows the peer as
`pending`. If the box rejects setup while two disconnect callers are waiting,
both receive 56003. The local connection returns to idle and the recorded
peer status stays pending. A separate idle disconnect returns `idle/unknown`.
Cancelling an HTTP wait leaves the ongoing setup independent of the caller.

In a separate Windows reference test, a compatible peer and a distinct PC
source address let the shipped service open its SSH listener. It then sent
`POST /file_bridge/connect` with schema 3 and the listener addresses and port
under `pc.ssh`. On IPv4 the observed fields were `ipv4` (the PC's source
address), `ipv6` (an empty string) and `port` (the chosen listener port).
After the box acknowledged the connection, two concurrent
disconnect calls generated one `POST /file_bridge/disconnect` to Compose
Manager with `{"schema_version":3}`. A rejected stop left admission open.
An accepted idle response closed admission and both callers received
`disconnecting/confirmed`. Linux shares one management stop request among concurrent callers.
The macOS stop worker starts at `0x1006aa5f0`.

TiinyOS 1.1.2 uses its session-scoped loopback model gateway when the
PC service returns 404 for `POST /agent-model/grants`. The Linux Store
routes Open through the desktop controller for installations tracked by
TiinyOS. In an isolated test, the shipped desktop gateway gave Cline and
Goose separate connections that each listed models and streamed chat through
the Linux service. Retiring one connection left the other usable.
In a Chromium test with both installation records present, opening Cline and
Goose twice each called the shipped Store component's desktop controller on
all four clicks. The separate Linux uninstall action remained available.

Opening a launcher-managed copy of Goose 1.54.0 passes the scoped model
credential and chat endpoint in its process environment. Its desktop opened
directly to New Chat with the default model selected, displayed an answer
from Qwen3.8-27B on the physical Tiiny, and saved the reply in session history.
Goose forwards a second launch to its existing window. Linux checks the
connection before doing so and asks the user to quit Goose if it must switch.

For launcher-managed Cline 0.0.48, Store Open applies the desktop's provider
and model catalog writer to the user's Cline settings. It selects TiinyOS,
`default` and local execution in WebKitGTK. The provider writer rolls back if
the desktop settings cannot be applied. The packaged Linux desktop showed
the selected provider and model in an isolated profile. Its bundled CLI used
that profile to receive a reply from Qwen3.8-27B on the physical Tiiny.

The disk-based Cline integration initializes the same WebKitGTK preferences during
configuration, including on a fresh profile with no display. It records the model,
execution target and onboarding values it applied. Update rollback restores
preferences from the start of that installation transaction. Uninstall restores
the original values and keeps later user edits, including other model choices in
the same preference.

The macOS 1.1.2 package contains PC Service build 1.0.91.20261204. Its agent model
HTTP handler is at `0x100377490` and its grant manager is at `0x100377cd0` in the
Apple Silicon binary. Linux implements the behavior below, verified against the
shipped Windows service.

- `POST /agent-model/grants` takes an account Bearer credential and a JSON
  object containing `agentId`, `deviceId` and `local`. A successful response
  is HTTP 201 with `apiKey` and `expiresAt`. Each agent gets a separate
  64-character hex key for up to 24 hours, bounded by the account's expiry.
- Requests to `GET /agent-model/v1/models` and POST requests to
  `chat/completions`, `completions`, `embeddings` and `responses` under
  `/agent-model/v1/` accept that agent's key. Linux checks the selected
  device, transport and current account before forwarding to `api.tiiny`.
  Streaming responses pass through as they arrive.
- Repeated issuance in one service process returns the same key. Existing
  clients can continue using their keys after a service restart. Reissuing
  after restart creates a new key. Linux persists only fingerprints of the
  model key and parent credential in the model grant registry.
- `DELETE /agent-model/grants` with the same account and scope returns
  HTTP 204 and retires that agent's keys. Account replacement and logout
  retire the device's previous grants. An authenticated request to the
  optional `/agent-model/grants/reauthenticate` route returns HTTP 404.

The shipped TiinyOS desktop grant client obtained separate Linux service
keys for Cline and Goose and used both to list models and stream chat from
a disposable device fixture. The Linux service tests also exercise
revocation during a stream, selection changes and account replacement.

Linux forwards the six root namespaces in the embedded contract.
`/v1`, `/api`, `/kb`, `/upgrade`, `/connectors` and `/agents` use the
selected device's default HTTP site. The three individual paths are
`/health`, `/listen` and `/rerank`. Callers supply their own credentials.
The PC service's own liveness check is `GET /healthz`.

Proxy failures include `error.code` and `error.message`. The shipped
Windows service and Linux both report `DEVICE_UPSTREAM_CONNECT_FAILED`
with status 503 when a selected device refuses the connection before
the proxy sends the request. A device's own HTTP 502 reaches the caller
with its upstream body. The Apple Silicon handler at `0x100698930`
and its reverse proxy error handler at `0x10069e1d0` supply the public
error codes and messages to `proxyError` at `0x100698080`.

`GET /status/stream` sends an SSE `status` event immediately and every
two seconds. Its JSON matches `GET /status`. Linux also supports the
older explicit WebSocket upgrade described below.

The Network tab reads `usb_networks` from this snapshot. In the 1.1.2 macOS
service, `buildStatusBase` calls `USBNetworkAggregate` at `0x1007888a8`.
The aggregate matches device addresses to interface networks and sorts by
interface index. Linux reports each Tiiny USB interface, its local addresses,
link state and matching local discovery count. Reading status also works
when automatic USB link configuration is disabled.

The macOS 1.1.2 device list applies USB interface state at
`0x100778e40`. Its lookup at `0x10076e950` matches the peer against
the host interface addresses and returns the interface name, link flag
and address match. Linux supplies `interface_up` and `address_present`
in both the HTTP list and the initial WebSocket snapshot. On a physical
USB connection, the shipped Control Center displayed the Linux network
interface, and both API responses reported the matching subnet as present.

The desktop app reads IPv4 addresses from the discovery views in
`/devices_list` for Model Store statistics and browser agents. Each view
lists its preferred address first. When discovery sees the same device
over USB and LAN, the two views share a device ID and have independent
WebSocket events. An explicit selection stays bound to that device if
it disconnects.

On December 6, a Tiiny running firmware 0.1.61 still answered USB discovery
while its model catalog, running-model list, storage and both weekly usage
endpoints returned HTTP 504 after 60 seconds. The account and Compose Manager
health checks answered in about 10 ms. The device accepted a graceful reboot
and reappeared over USB. The Linux desktop reader then returned 108 models in
0.26 seconds and both Dashboard usage sections in 1.48 seconds.

In a separate live Linux desktop 1.1.2 test, the Model Store
showed recommended models within 0.36 seconds of a sidebar click. Opening a
model displayed its Information and Introduction sections. Dashboard showed
device resources and the current week's token usage within 0.55 seconds.
Selecting the previous week displayed its empty usage state. Returning to
the current week restored the populated agent usage table.

Model Store shares the result of any startup prefetch it joins. The
prefetch retries a short transient gateway error once after 250 ms. A timeout,
a slow failure or HTTP 504 ends the read and leaves Retry available.
Reopening Model Store within five seconds of a successful catalog or category
read reuses that result, including an empty list. Returning to the page does
not extend the five seconds. Model-like changes invalidate the catalog read.
If that refresh takes over a loading page, a failed read reports the failure
with the previous rows available. An empty response finishes the page load.
If a populated directory arrived after the user left and was never displayed,
the next visit can display it while fetching a current copy.

In the installed Linux desktop, returning from Dashboard to Model Store
made the model rows interactive in 65 ms and issued zero new catalog or
category reads. One click opened the Qwen3.6-35B-A3B detail heading in
20 ms. Both Information and Introduction were present. After a 5.5-second
absence the Store fetched the catalog and categories again.

Dashboard releases its catalog lookup as soon as the usage
requests finish if there are no agent rows to label.
The Dashboard gives each usage request five seconds and shares a one-second
artwork budget across its rows, so a slow section or missing icons cannot
discard a successful usage section by exhausting the overall deadline.
For a publisher icon with a content-addressed release URL, Dashboard uses the
matching packaged WebP immediately. For mutable URLs it prefers the live icon
and uses the packaged copy if the request fails or its artwork budget expires.
Dashboard keeps the two most recently fetched complete weeks in memory for
30 seconds. Previous week, Next week and This week can reuse those results.
Refresh fetches both sections for the displayed week. Reopening the same
week during Refresh shares the pending request. If one section fails, the
next visit retries it. Switching accounts or devices retires the cached weeks.
If the Store retires its catalog while the Dashboard fetches artwork or
displays a cached week, the next Dashboard read returns the device's agent
names and token totals without the retired artwork or display names.
Selecting a different week starts its read while the cancelled request
finishes. If two reads are already outstanding, further clicks queue the
most recently selected week. Late results cannot replace the visible week.

With the shipped Dashboard view in Electron and a connected Tiiny, returning
from the previous week to the populated current week took 6 ms and sent
zero statistics requests. Refresh then sent two requests and displayed the
updated sections in 409 ms.

The macOS 1.1.2 `SelectDevice` function at `0x1007790e0` trims the device ID and
passes the requested `local` flag to `FindDiscoveredDeviceViewByID` at
`0x10076b370`. In an isolated USB network, the packaged Windows service returned
the advertised Wi-Fi address for a default selection. Its device list still
contained only the USB view, and its effective route used USB. With no Wi-Fi
address in discovery, the same request returned the USB address with
`local: false`, and the effective route identified it as USB. Linux follows both
cases. Clearing a selection empties both selection fields until the next
selection. The Windows and Linux services matched on the selection replies and
route fields for all 12 tested requests across these two simulated USB networks.
The shipped 1.1.2 desktop selection code selected USB and released it on Linux
while the box remained discoverable.

TiinyOS 1.1.2 checks each discovery view's `endpoints` before using its
`ipv4` fallback. The macOS service builds that list in `DirectEndpoints`
at `0x100736970`. Reachable addresses sort first, then Wi-Fi, Ethernet,
USB, other and VPN. Within a kind, IPv4 precedes IPv6. The desktop
prefers the kind matching the selected connection.
For Model Store likes on Linux, a reachable IPv4 endpoint that matches
both the selected interface's discovery view and the effective device IP
takes precedence. This covers a DHCP renewal when the older Wi-Fi
address is still listed on the same subnet.

Linux reports the list on HTTP and WebSocket discovery. An address or reachability
change emits `device_updated` for the affected views. The service checks LAN IPv4
against active local interface subnets, as the macOS `HostIPv4OnLink` function
does at `0x1007371a0`. A matching subnet alone does not establish a TCP
connection. An advertised VPN address becomes reachable only after
[Tailscale discovery](#tailscale-discovery) verifies it. The list excludes
link-local addresses from this list. Linux ignores the older object-shaped
`preferred_endpoints` field and uses the rest of the discovery record. On firmware
0.1.61 the shipped desktop chose the USB IPv4 address for a physical USB
selection. The box also advertised Wi-Fi IPv4 on the PC's subnet. A direct check
returned `EHOSTUNREACH` and the Linux neighbor entry read `FAILED`.

The Agent Store uses `agent-services.api.tiiny` on the device for both catalog and
package requests. Cached listings remain visible during a cloud outage. Package
installation still requires a successful device response.

If the authenticated metadata request returns 404, 502, 503 or 504, the
Linux service issues a separate anonymous request to the publisher's
`/apps/metadata` endpoint. It forwards no device headers or query parameters.
It accepts up to 1 MiB and caches a successful response for 15 minutes.
If another process holds the profile directory lock, the Store can still
return the publisher response. The service keeps the previous offline file
and retries saving the new one on a catalog read after one minute. That retry
can use the public document already in memory. Offline reads accept regular
files and fall back to the packaged catalog for a pipe or symbolic link.
The desktop recognizes `X-Tiiny-Catalog-Source: publisher` and can replace
an older saved display. If that public copy expires and its refresh fails,
the service labels the retained copy `snapshot`. The desktop then prefers
the catalog saved for the current device and account. A live catalog from
the device takes priority for
the rest of that device and account session. A fresh Get checks the
catalog returned for that request. Device authentication errors propagate
to the desktop. [Tiiny's public Agent Store catalog](https://webagent.tiinycdn.com/apps/metadata)

When a workspace opens, the Linux desktop starts reading that device and
account's saved catalog. If the read is still pending when the Store opens,
it shows the bundled listings immediately. When the saved catalog arrives, the open Store rereads it for the
current workspace while the device refresh continues. Switching devices or
losing account access retires the pending result. In Chromium the shipped
Store opened n8n, added Open WebUI from the saved catalog, then added Odysseus
from the device response. The n8n detail page stayed open throughout, with
one device refresh.

My Agents shows confirmed entries as each inventory arrives, after loading
the user's visibility preferences. The sidebar editor checks local Linux
installations alongside native and device installations when saving. In a
Chromium test with TiinyOS 1.1.2, TiinySound appeared while another inventory
was pending. Moving TiinySound above LearnHarness and hiding LearnHarness
survived reloading the sidebar.

If the local inventory read fails, the sidebar and Store keep the last confirmed
installations. On a first-read failure the agent detail page and the empty sidebar
offer Retry. Browse agents appears once both launcher and device inventories
confirm an empty list. A successful scan also retires completed Downloads rows for
removed or replaced installations.

At startup, My Agents lists installed browser agents as soon as it reads the
device inventory and saved transfer records. TiinyOS checks pending
transfers in the background. Opening an installed agent rechecks its device
instance independently of other agents’ download status requests.

An open Store picks up catalog changes fetched by other desktop views.
It rereads the current workspace's display copy and keeps the selected
detail page if the agent is still listed. Reopening the Store can show
that copy while a device refresh is pending. Identical listings send no
update to the renderer.

Launcher installs appear in the desktop's Downloads panel and on the agent detail
page. Both use the same transfer ID and progress from the installer. Downloads
allow cancellation until verification begins. Pausing saves the transfer's ID and
progress alongside its partial package and releases the installation lock. Normal
desktop shutdown also pauses active launcher downloads. Before receiving package
bytes, the launcher saves the transfer ID under the release lock. After a process
crash, Downloads can restore the transfer as paused once that lock is free. The
percentage can be unknown until the publisher responds to Resume. When a
percentage was saved, it stays visible during the catalog check and the range
request. If the publisher requires a fresh download, the progress ring resets to
the beginning of that part. Resume checks the saved ID under the release lock and
requests the remaining bytes. Cancel removes the saved transfer. Retrying creates
a new ID, so an old Cancel action cannot stop the retry. The panel keeps the
latest transfer for each local agent until TiinyOS exits. Installed entries in My
Agents come from the installation inventory. While a launcher update is paused,
the detail page can still open or uninstall the installed version. Uninstall also
discards the paused update.

In an isolated Linux profile, Tiiny Studio v0.7.3 paused at 6%, resumed,
and passed the release checksum. Its AppImage opened the device setup
window, and uninstall removed the test copy from the launcher inventory.

The shipped 1.1.2 renderer showed the same model requirements for all 22
Linux-compatible catalog entries in Chromium across the Linux, macOS and
Windows platform settings. The checks covered missing models, installed
models, loading and unloading, and opening the model manager.

The 1.1.2 desktop reads an installer's SHA-256 from
`integration_body[].platforms[].artifact.sha256`. The separate
`app[].platforms[].sha256sum` belongs to the listing. The bundled installer
has macOS and Windows artifact selectors for OpenCode and Pi. The published
installer reads its hooks directly from a verified ZIP. Linux serves the
pinned Linux listing to this client and installs the publisher archive
through the launcher. The legacy client still receives its disk-based
integration bundle. A publisher-provided Linux release takes precedence
when the desktop reports that it can install it.

The legacy proxy adds Linux packages on both the agent metadata route and
the older `api.tiiny/api/v1/apps` fallback. It lets the HTTP transport
decode gzip before reading the catalog.

Linux takes the application type from the matching install declaration. The
service skips disabled declarations and coming-soon releases. Get compares
the listing's version, archive name, URL, digest and size with the packaged
Linux release. An offline catalog cannot restore an offer withdrawn by the
last live catalog in the same workspace session. Installed copies retain
their Open and Uninstall actions when the publisher withdraws the listing.

The Linux Store packages the current catalog's screenshots, icons, avatars and
public banner images. Each
`agent-previews/catalog-*.webp` is named for the SHA-256 of its public URL.
The desktop loads these files on demand while waiting for the original
artwork. A new or withdrawn image URL cannot pick up a previous image by
its position in the gallery. Banners retain their individual destinations
when two slides share artwork. The Store shows the neighboring banners
and can advance every five seconds while the original images load.
Reduced motion disables automatic advance. An older device catalog that omits a
launcher-managed listing can still display its packaged gallery and publisher.

In Chromium with the shipped Store component, OpenCode 1.18.35 and Pi
0.84.4 both went from Get to Open and back to Get after removal. Each
Linux executable sent a chat request through a simulated model endpoint
and displayed the streamed reply. The app requests a model grant at Open
and checks that the same workspace and document still own the request
before passing the connection to the terminal.

Pi v1.1.0 returned a reply from Qwen3.8-27B on the physical Tiiny. The
macOS and Windows Pi integrations use the upstream managed-install layout.
Linux prepares that layout on first launch of the catalog release, including
for an existing v1.1.0 installation. In an isolated Linux profile, Pi’s
`update --self` upgraded v1.1.0 to v1.8.0 and the next launch reported
v1.8.0.

Oh My Pi also uses the current workspace's model grant. Its CLI
expects a bare environment variable name for the key and selects the
extension's model as `hardware-box/default`. The Store supplies these
settings for that launch and skips the provider sign-in wizard. The Linux
binary of 19.4.5 returned a test reply from Qwen3.8-27B on the physical Tiiny.
Version 19.8.10 replied through a simulated endpoint.

TradingAgents receives the workspace model grant through
`TRADINGAGENTS_MODEL_API_KEY`. Its OpenAI-compatible client queries
`/v1/models` for the context window of the model named `default`.
For this grant, Linux exposes the device's unique default alias as a
model entry with `max_model_len`. An explicit `default` entry takes
precedence. Qwen3.8-27B reported 262,144 tokens on the test device,
and the TradingAgents 1.0.2 terminal returned a reply through that grant. Version
1.0.3 replied through a simulated endpoint.

Clicking Get in the focused Store window starts the install even if the
user switches windows during the catalog check. Closing the requesting
window cancels a pending catalog check. With Electron 45.2.2 and two
windows on Linux, Pi 0.84.4 completed installation in the background,
reported its version when launched, and was removed through the installer.

For browser agents, Get checks the catalog and installed inventory before
requesting the package. The Linux client sends the selected device ID on
these HTTP requests and on transfer controls through the versioned proxy.
The Linux catalog lookup allows 70 seconds. On firmware 0.1.61, a direct
connection to the device's agent-services health endpoint took 2 ms to
connect and returned nginx HTTP 504 after 60 seconds. The PC service can
spend another four seconds reading publisher metadata after an upstream
error. A desktop regression test advances the clock 64 seconds with the
catalog read pending and verifies that the publisher result still arrives.
The initial Store view can use its saved or bundled listings during that read.

The 1.1.2 workspace preload also times out a catalog read at 31 seconds and
a web-agent Get at 30 seconds. With a 64-second IPC reply, stock Electron
returned `timeout` for the catalog and `outcome-unknown` for Get while the
request remained in progress. The Linux workspace gives the catalog bridge
71 seconds and Get 170 seconds for restoration and its fresh catalog and
inventory checks. The same delayed replies succeeded with one Get submission.
If a Get outcome is still unknown, the notification directs the user to
Recent downloads. A rejected catalog check and a withdrawn listing have
separate messages.

The December 6 catalog lists Tiiny Meeting 1.1.2 archives for Windows x64,
Windows ARM and Apple Silicon. In the 1.1.2 desktop,
`selectBundledAgentArtifact` accepts Meeting archives on `darwin-arm64`.
The catalog declares no Linux artifact. Both public package origins returned
HTTP 403 during the initial inspection. A later read retrieved both
application archives and the native integrations and verified their catalog
checksums. The compiled app code is shared and both installers supply a
platform-specific SQLite binding. See the [Meeting package analysis](macos-1.1.2-analysis.md#what-tiinymeeting-would-need-on-linux). [Publisher catalog](https://webagent.tiinycdn.com/apps/metadata)

For TiinyMusic (previously TiinySound), the Store sends `{"app_id":"tiinymusic"}` to
`POST /api/services/download/stream`. An HTTP 502 with
`dependency failure: CloudUnavailable` comes from the device's agent
service. Check `GET /api/services` for installed instances. The separate
`GET /api/services/download/tiinymusic/status` can retain a completed image
pull from an earlier installation. Its `updated_at` identifies that pull.

On firmware 0.1.61 the same device reported an empty installed inventory,
a healthy Compose Manager, and a November 9 completed pull. A new Get
returned the device's 502 in 23 seconds with zero progress frames. The Linux
Store shows a pending request until the device reports progress, then shows
the download error and offers Get again if the request fails. The 0.1.61
Compose Manager uses `https://webagent.tiinycdn.com` as its cloud server.
[Tiiny firmware service manifest](https://files.tiinycdn.com/update/blobs/docker-compose.v0.1.61.yml)

On December 6, the device reported Wi-Fi connected and Compose Manager's
`GET /health` returned 200. Its read-only `GET /api/services/cloud/apps` and a new
TiinySound download both returned `502 CloudUnavailable` after 22 seconds. The
installed inventory stayed empty. An HTTPS reply from the cloud host confirmed
reachability only from the Linux PC.

In a later USB check, the device's agent-services and KB health endpoints each
returned HTTP 504 after 60 seconds. The connector and hardware-upgrade health
checks returned HTTP 200 in about 10 ms. An anonymous inventory request
immediately returned HTTP 401. The delay was route-specific. Its root cause
remains unknown.

After a graceful device reboot, the cloud app list returned HTTP 200. A single Get
using the Linux desktop download transport for TiinyMusic v1.1.6 completed in 30.5
seconds and delivered 27 progress updates. The device listed the new instance as
stopped. The desktop start operation brought it to running, and Chromium rendered
**New song** and the model selector on its advertised port. Stopping and removing
the test instance emptied the installed inventory. The download status still
reported completed after removal.

TiinySound v1.1.6 required both SongGeneration-v2-large and a text model,
even with Instrumental selected. With Qwen3.8-27B loaded, a single song
finished in 9 minutes 12 seconds. Chromium played the preview and final
track. The downloaded MP3 decoded as 180.08 seconds of 48 kHz stereo audio.
The device's legacy `/agents/tiinymusic/` URL returned HTTP 502 during
this run. The running instance's advertised port served the editor and audio.

The Linux workspace must reserve the device-scoped agent-services URL and
include it in the renderer's `connect-src` policy. Without both, Get failed
at its catalog check before contacting the box. The Store then displayed
cached TiinySound v0.68. After the fix, Get refreshed the listing to v1.1.6
and the running desktop received download progress from the box. The normal
frame, request, credential and selected-device checks apply to this route.

TiinyImage uses the device app ID `tiinyvisuals`. The same box offered v1.1.2
and retained a completed November pull even though its installed inventory
was empty. A new Get progressed through the image pull to 100%. The new
instance started successfully, and Chromium rendered Create, Organize,
Enhance and the model selector on its advertised port. A Linux inventory
refresh can now clear a failed Get once a single ready instance of that
catalog app appears, including when the request failed before it received
a service ID.

TiinyImage also has a generation queue after installation. With Z-Image-Turbo
and Qwen loaded together, Create accepted one 512 × 512 request. While Qwen
was processing an API call, the image stayed **In Queue**. The app's
`GET /api/image/generations` reported `queue.gate.waiting_for = "occupant"`
and named the API as the NPU occupant. The queue reported zero consecutive
failures. The same request started after 10 minutes and 48 seconds in the
queue and completed all eight steps in 18.3 seconds. Chromium displayed the
thumbnail, and the full-size file decoded as a 512 × 512 PNG. Removing the
test generation cleared its history record and its file URL returned 404.

The ARM64 Compose Manager shipped in the 0.1.61 manifest calls its
authorized HTTP client with `/apps` to list installable apps
(`CloudCatalogPort::list` at `0x41bbd8`). From the PC, an anonymous
request to that path returned 401. The public `/apps/metadata` endpoint
returned 23 listings, with no package URL or checksum for TiinyMusic.
These are separate requests. The device's 502 did not include its upstream
HTTP status.

At 23:42 UTC on December 5, the box and
public service clocks agreed within one second. Compose Manager's local
health endpoint answered immediately while its cloud app list returned 502
after 24.6 seconds. For an upstream HTTP rejection the firmware's cloud
client emits a diagnostic at `agent_infrastructure::cloud::catalog`,
`catalog.rs:206`, with fields for the upstream HTTP status and CloudFront
request ID. The public device error omits both fields.

After installing the Linux catalog fallback, the same device's metadata
request returned 23 publisher listings and four promotions in 30 seconds.
In Chromium, the shipped Store opened TiinyMusic, LearnHarness and Craft
Anything from that catalog and displayed their introductions, release notes,
authors, licenses and update dates. A separate TiinyMusic download still
returned `502 CloudUnavailable` after 23 seconds. The device reported zero
installed agents after the request.

For Linux-managed desktop agents, the detail page uses the catalog publisher
and avatar when the publisher listings agree across platforms. The version,
size and release notes come from the Linux package. The screenshot viewer
uses the same app icon as the Store tile. In Chromium, Coopanion opened both
bundled previews and returned to its detail page. Its publisher row used the
app icon as the fallback avatar.

The December 6 catalog included a KiloCode promotion whose internal image
address timed out on this PC. A second promotion declared the same image
path on Tiiny's public artwork host. Linux uses that public image for both
slides and keeps their individual destination links. In Chromium, clicking the
two slides selected the KiloCode and OpenCode targets respectively. All 132 public
image references and uses in that catalog passed the 1.1.2 image decoder.

The Linux desktop reads the device's cloud error through the gateway's
existing bounded JSON reader. Fixed-length, chunked and gzip replies show
the same message. A download stream that ends before reporting usable
progress triggers a status check. If the device explicitly rejects Get with
`CloudUnavailable`, the Store stops polling that attempt and shows the device error in agent
details and the downloads panel. A retained
status from an earlier pull cannot restart the rejected task. Inventory can
still confirm an installation, and selecting Get starts one fresh request.
An initial Get rejected with HTTP 400, 401, 403, 404, 422 or 429 also
returns the detail page to a retryable failure without polling. Only the
specific device cloud error displays the cloud dependency message.

After a failed Get without an instance ID, a later inventory refresh can
identify the transfer by a unique catalog app match. The Store
then shows the device's transfer state and clears the failure notice
when the transfer pauses or reports download progress. It does not send
another Get.

When a web agent's update stream fails, Linux checks the installed instance.
If the same instance is still transferring its update, the Store and Recent
Downloads follow device progress. Restarting the desktop also resumes that
check when the device already reports the target version as installing.
If the device rolls back, Open uses the installed version, Update offers
the target again, and Downloads keeps the earlier installation time and size
when available.

If an initial Get returns HTTP 504 before sending progress, the Linux desktop
checks the existing download. This covers HTML gateway timeouts from the box and
JSON timeouts from the PC proxy. The status and installed inventory reads start
together. A confirmed installation ends the outstanding status read. While
confirmation is pending, the Store and Downloads panel show “Checking download on
device…” and hold the Get action. Two idle observations with empty inventory
re-enable Get. The client never resubmits the download automatically.

A transient failure refreshing an open Store keeps the visible catalog for
the current device and session. Get still performs its fresh validation.
Losing account or device access invalidates the display cache.

When a stream ends without a definitive response, a previous pull’s status counts
toward the two idle observations required to re-enable Get. These checks do not
issue another download.

Linux reads the existing device status alongside the catalog or inventory
check for Get. If the read finishes before submission, it compares the
device's original timestamp, status, service ID and version with later
observations. This distinguishes even a recent retained terminal result.
Submitting Get never waits for this extra read. On the physical device,
TiinyMusic and Tiiny Image returned retained completed pulls while n8n and
Odysseus returned idle.

A Chromium test exercised the TiinyOS 1.1.2 detail controls and download
transport with a simulated device. The controls showed the pending request,
displayed the cloud error alongside Get, then showed progress and Open on
a successful retry.

For an installed browser agent, the 1.1.2 desktop's `web-agent-instance-open` code
waits for the instance to run, rechecks the selected device and opens its IP with
the instance's advertised port. On Linux the Open button looks up the HTTP handler
using the user's desktop settings. On KDE the private TiinyOS profile reported
Google Chrome while the desktop opened HTTP links in Brave Origin. The shipped
renderer updates the icon when focus returns after a browser change. The PC
service also supports the documented `/agents/{appId}/` gateway. Direct HTTP
clients receive the device response. A browser opening an agent on Linux gets a
loopback hostname specific to that device and app. This keeps the app's scripts
and cookies on a separate origin from the PC service. Once that page has opened,
the Linux proxy also forwards absolute paths on its origin under the same device
and app prefix. In Chromium, the TiinySound frontend loaded its JavaScript,
stylesheet, and model list from a simulated device and displayed the New song
screen. Switching devices invalidates requests from the old page.

In an isolated network, the shipped 1.1.2 Windows service and the Linux
service both forwarded a web agent page, storage status, a KB file, upgrade
status and a connector listing to the same simulated device. Chromium
loaded the agent's script on Linux and used its cookie for a relative JSON
request.

## Earlier releases

Sources: shipped binaries and Electron client. The Windows and Apple builds
share a git revision. With function bodies stripped, listed paths come from
binary route registrations or app calls. Methods appear only where the
client or a script states them.

## Builds

| Binary | OS | Go | Version ldflag | Git |
|---|---|---|---|---|
| `pcsvr.exe` (Windows amd64) | windows, CGO off | 1.27.1 | `1.0.7.20261022` | `be1113a530cc3385c6411a2db6db132b235c76d4` (dirty), 2026-10-21, built 2026-10-22 18:13:32 +08 |
| `tiiny_svr` (macOS arm64) | darwin, CGO on | 1.27.1 | `1.0.7.20261022` | same revision, built 5 seconds earlier |
| `pcsvr` (macOS x86_64) | darwin | 1.24.0 | not the same build | module `pcsvr v0.0.0-20251215101532-8b01b3945d73+dirty`, December 2025 |

Build machine source tree: `/Users/syn/work/Tiiny/02-pc/pc-service`.
Module path `pcsvr`. Framework `github.com/zeromicro/go-zero v1.9.2`.
WebSocket library `github.com/gorilla/websocket v1.5.3`. JWT library
`github.com/golang-jwt/jwt/v4`.

macOS install (`pcsvr-apple/install_pcsvr_service.sh`):

- launchd label `ai.tiiny.pcsvr`, display name `Tiiny PC Service`
- legacy label `com.pc.pcsvr`
- binary `/usr/local/bin/tiiny_svr`
- work dir `/usr/local/share/pcsvr`
- config dir `/etc/pcsvr`
- logs `/var/log/pcsvr` and `/etc/pcsvr/logs`
- signed `Developer ID Application: TIINY AI INC (UFXWCR59YG)`
- request JSONL is capped at 100 MiB and kept 7 days

The Intel package ships an older, smaller `pcsvr` and a two-line config
(`Host: 0.0.0.0`, `Port: 60000`). The Apple package is the current one.

## Listeners

| Port | Config | Role |
|---|---|---|
| 60000 | `Host` / `Port` | HTTP API and the device websocket |
| 60053 | `DNS.ListenPort` | DNS for `tiiny.local`. `TTLSeconds` 60. `DefaultIPv4` is `127.0.0.1` until a device is selected |
| 60022 | `SSHProxy.Port` | TCP copy to the selected device's `TargetPort` (3588) |
| 80 and 443 | `ConnectPage.HTTPPort`, `HTTPSPort` | "Please connect Tiiny device". `ProxyMode: device` forwards through `LocalProxyPort` 8004 |
| 60001 | `WebUI.Port` | pcsvr's own status page. `DefaultLanguage: en`. The page shows this port and the API port |
| 60002 | WireGuard `ListenPort` in `tiiny-wg.conf` | Host side of the tunnel. Address `10.0.0.1/24` and `fd81:7:7:7::1/128` |
| 39217 UDP | `DeviceDiscovery.UDPPort` | Broadcast `RequestToken` (`GADGET_DISCOVER_V1`) every `BroadcastIntervalSeconds` (1). Wait `ResponseWindowMillis` (800) |
| 39218 | `DeviceDiscovery.HTTPPort` | `GET <peer>:39218/device.json`. Timeout `HTTPTimeoutMillis` (1000). Also the USB-storage decision port |

`DeviceTTLSeconds` is 8. A device with no refresh in that window leaves
the list.

Linux honors `DNS.ListenHost`, `DNS.ListenPort`, `DNS.TTLSeconds`, `SSHProxy.Host`,
`SSHProxy.Port` and `SSHProxy.TargetPort`. The DNS and SSH status fields
report whether their listeners have bound and the addresses in use.
An explicit IPv4 record set through `/dns/update_record` takes precedence over
the selected device address for that name in the Tiiny DNS zones. The UDP
listener and `/dns/resolve` return the configured record and TTL. Deleting
an override restores the device address. DNS names are case-insensitive.
The SSH proxy forwards a client's write-side EOF to the device and lets
the client read the device's remaining reply. Enable SSH on device service
0.1.62 or later through `tiiny ssh enable`. With a selected, SSH-enabled
device, connect through the Linux proxy using `ssh -p 60022 tiiny@127.0.0.1`.
Set `SSHProxy.TargetPort: 22` for a device configured to listen on port 22.
[Tiiny SDK SSH guide](https://dev.tiiny.ai/#/api-reference-ssh)

`WindowsCompatListener` (default true) is the extra DNS listener the
Windows build uses so the system resolver picks up `*.tiiny`. The Apple
config still sets it. `AutoConfigureResolver` (default true) points the
OS resolver at port 60053. The vendor config sets `RecordsPath` to
`dns_data/records.json`. Linux currently keeps explicit records in memory. These are legacy Linux
compatibility routes. In an isolated run the Windows 1.1.2 service returned
404 for `/dns/records`, `/dns/resolve` and `/dns/update_record`. Its status
response omits DNS.

## Device discovery

The UDP request body is exactly `GADGET_DISCOVER_V1`. The reply is JSON.
Fields named by the binary and the app:

```json
{
  "schema_version": "",
  "device_id": "",
  "device_name": "",
  "serial_number": "",
  "hostname": "",
  "discovery_token": "GADGET_DISCOVER_V1",
  "ipv4_addresses": [{"interface": "wlan0", "address": "192.168.1.9"}],
  "usb": {
    "interface": "usb0",
    "active": 1,
    "network": "172.29.41.120/30",
    "device_ip": "172.29.41.121",
    "host_ip": "172.29.41.122",
    "host_mac": "02:99:24:e9:fa:02"
  },
  "service": {"http_port": 39218, "http_path": "/device.json"},
  "preferred_metadata_url": "",
  "preferred_usb_metadata_url": "",
  "preferred_backend_url": "",
  "preferred_usb_backend_url": "",
  "preferred_endpoints": {}
}
```

A live box on this host returned a Wi-Fi address and the USB `/30`. The USB reply
is the one that carries `host_mac`. The host must assign `usb.host_ip` to the
interface with that MAC before `usb.device_ip` answers.

The devices websocket writes `device_added`, `device_updated`,
`device_unreachable`, and `device_selected`. The string `device_removed`
is in the binary and has no reference in that handler. The app's first
read is `{"event":"connection","data":{devices, local_devices,
selected_device}}`.

`ListDevicesLogic.applyUSBInterfaceState` marks the USB-answered device
as local. `SelectDeviceLogic.refreshDNSSelectionState` rewrites the DNS
zone to that device.

## USB storage

`USBMonitor` is the old label scan. It polls every
`PollIntervalSeconds` (2) for volumes whose label contains `tiiny`, and
ejects them. The Apple config turns it off. The comment in
`pcsvr-api.yaml` says it also ejects disks the user plugged in on
purpose, and exists only for firmware that has no `/usb-storage`.

`USBStorageBlock` replaces it. On a fresh plug, pcsvr asks the box to
keep the mass-storage function disabled for that plug. The box's own
timeout is `USB_STORAGE_DECISION_TIMEOUT`, and
`DecisionWindowSeconds` (3) must match it. Retries are
`RetryIntervalMillis` (200) against `HTTPPort` 39218. The binary names
the call path `/usb-storage` and the failure event `block_failed`.
The local `/usb-storage` reply is `ok`, `blocked`, and `error`.

`POST /account/update_usb_auto_eject` reads the eject monitor before the
action. With no monitor it returns `error_code` 50010 and
`usb auto eject monitor is unavailable`. The body is `status`,
`error_code`, `enabled`, `supported`, and `msg`.

## WireGuard

Apple only. `WireGuard.ConfigPath` is
`/usr/local/etc/wireguard/tiiny-wg.conf`. `AutoStart: true`. The bundle
ships `wg`, `wg-quick`, and `wireguard_manager.sh`, installed under
`/usr/local/lib/pcsvr/wireguard`.

`tiiny-wg.conf` puts the host at `10.0.0.1/24` and `fd81:7:7:7::1/128`,
listening on UDP 60002. The peer is `10.0.0.2/32` and
`fd81:7:7:7::10/128`, endpoint `169.254.0.1:60001`, keepalive 10 seconds.
NAT is installed with `pfctl` on `en0`. The private key is in that file
in the package.

`POST /account/update_wireguard` is the runtime switch. The Windows
binary logs `pcsvr-wg-quick`, `stop_requested`, and `stop_succeeded`.

## Handlers that exist

The Apple and Windows binaries are stripped (`-s -w`), so function
bodies are not recoverable as source. The pclntab still names every Go
file that was compiled. These are all of the HTTP handlers. There is no
`guard` package and no `statusstream` file. Earlier notes that listed
`/guard/*` and `/status/stream` were string collisions, not handlers.

| File | Route it serves |
|---|---|
| `account/updateauthkeyhandler.go` | `POST /account/update_auth_key` |
| `account/gettemporaryauthkeyhandler.go` | temporary auth key |
| `account/listauthkeyshandler.go` | list stored keys |
| `account/listtemporaryauthkeyshandler.go` | list temporary keys |
| `account/deleteauthkeyhandler.go` | delete a key |
| `account/updateusbautoejecthandler.go` | `POST /account/update_usb_auto_eject` |
| `account/updatewireguardhandler.go` | `POST /account/update_wireguard` |
| `devices/listdeviceshandler.go` | `GET /devices_list` |
| `devices/listdeviceswshandler.go` | `GET /devices_list/ws` |
| `devices/selectdevicehandler.go` | `POST /select_device` |
| `dns/listrecordshandler.go` | `GET /dns/records` |
| `dns/resolverecordshandler.go` | `/dns/resolve` |
| `dns/updaterecordhandler.go` | `/dns/update` |
| `docs/swaggerhandler.go` | swagger JSON |
| `docs/swaggeruihandler.go` | swagger UI |
| `loghandler.go` | `/log` |
| `requestdebughandler.go` | `/requests`, capture, clear |
| `debugauthhandler.go` | `/debug/unlock` |
| `statushandler.go` | `/status` |
| `versionhandler.go` | `/version` and `/pcsvr/version` |
| `routes.go` | the table that registers the rows above |

Logic files match those handlers one for one, plus
`logic/versionlogic.go`. Device discovery, DNS, SSH, USB storage,
WireGuard, the connect page, and the web UI are packages, not extra
HTTP handlers.

## Account

| Method | Path | Symbol |
|---|---|---|
| POST | `/account/update_auth_key` | `UpdateAuthKey` then `compareAuthInfo`. Account slot `+0x70` is closure `0x6d3290`. Success is status `ok`, error code 0, and message `Updated auth key for device`. The log at `0x6bd18c` is level `info`, category `auth`, event `auth_key_updated`, and the same 27-byte message. The route table also registers `POST /account/get_temporary_auth_key`, `GET` and `DELETE /account/auth_keys`, and `GET` and `DELETE /account/temporary_auth_keys` |
| | `/account/get_temporary_auth_key` | `GetTemporaryAuthKey`, `generateTemporaryAuthKey`, `isAuthKeyExpired` |
| | `/account/list_auth_keys` | `ListAuthKeys`. Each key is `device_id`, `expire_time` (RFC3339, empty when the file has no time), `expired` (`expire_time` is before now), and `key_preview`. A key of 8 bytes or fewer previews as `****`. A longer key keeps every byte except the last four and appends `****`. The list also includes `auth_data/*.json` files that are not in memory |
| | `/account/list_temporary_auth_keys` | `ListTemporaryAuthKeys`. Each key uses the same summary as `ListAuthKeys`: `device_id`, `expire_time`, `expired`, and `key_preview`. The preview is the stored token, masked by the same 8-byte rule. A nil service context takes the writer at `0x6bb2f4`: status `error`, code 50010, and the 30-byte message `service context is unavailable`. This process always has a context, so the HTTP handler does not return it |
| | `/account/delete_auth_key` | `DeleteAuthKey` |
| | `/account/delete_temporary_auth_keys` | `DeleteTemporaryAuthKeys` |
| POST | `/account/update_usb_auto_eject` | `UpdateUSBAutoEject` |
| POST | `/account/update_wireguard` | `UpdateWireGuard` |

`update_auth_key` body, from the Electron client:

```json
{"device_id": "", "auth_key": "", "user_id": "", "agent_id": "", "device_name": "", "auto_eject": false}
```

The client treats `status` other than `"ok"` as failure and throws
`msg`. `jwt/v4` is linked. The temporary-key `data` field is the
`tak|` string below, not a JWT.
`generateTemporaryAuthKey` loads `0x45d964b800` nanoseconds, which is
300 seconds. Its stack frame runs from the morestack check at file
`0x6b9a40` to `add sp, sp, #0x850; ret` at `0x6ba87c`. The pclntab entry
`0x6ba130` is inside that frame. The lookup at `0x6bab90` (returns at
`0x6baee8`) loads the stored auth key from service-context field
`0x5a8` and passes that string to `0x69db0`, which copies at most 32
bytes. The call at `0x6bad54` enters `0x290520`, which calls `0x716890`.
That body is `hmac.New`: it XORs the key with `0x36` and `0x5c`. The
hash factory is the function at `0x2600a0`, which stores the SHA-256
initialization vector `0x6a09e667, 0xbb67ae85, …` and returns the itab
at `0x109b318` whose methods are `fips140/sha256`. The message is the
8-byte big-endian counter. The signed division magic
`0x6d3a06d3a06d3a07` shifted right by 7 is division by 300. Unix
seconds, after subtracting `0xe7791f700`, sit at `[sp,#0x48]`. The
counter `floor(unix/300)` sits at `[sp,#0x58]`. The code sits at
`[sp,#0x70]`. The lookup then formats the 14-byte string
`%s|%s|%d|%s|%s` and prefixes the 4 bytes `tak|`. The five interface
values stored at `0x6baf6c` are, in order: the first five HMAC bytes,
`sprintf("%d")` of the unix seconds, the counter (the `%d`),
`sprintf("%06d")` of the code, and `sprintf("%x")` of a 4-byte copy of
the digest prefix. The success path stores that string in `data`. The response is
`status` `ok`, `error_code` 0, `data`, and an empty `msg`.
`tiiny_svr` is Mach-O arm64 and does not run here, so the mux test
recomputes the token.
After the token is stored, the function logs
`Generated temporary auth key for agent: %s, device: %s`. The key file
write fails with `failed to write auth file: %v`. That error is logged.
The HTTP body on that path is the 45-byte sentence `Failed to save
auth key to persistent storage`, code 50001. The directory is the
9-byte slice `auth_data` and the file name is `%s.json`. An empty
device id fails with `invalid auth device id: empty`. The 40002 message is the 35-byte slice `auth key time out, please try
again`. The predicate at `0x6bec30` returns true when the auth key
length is not zero, and the false path logs the 53-byte `Rejected auth
key update because the auth key expired`. The file record is
`svc.AuthInfo`: `auth_key` and `expire_time`. `expire_time` is the
`time.Time` passed to `time.Before`. A time before now returns
`Auth key expired for device: ` plus the device id. The stored
`expire_time` is 24 hours after the update.

Recovered response text and error codes, from length-prefixed slices
and the immediates stored next to `status: "error"`:

| Branch | `error_code` | `msg` |
|---|---|---|
| Temporary auth key delete, body without `device_id` or `token` | 40001 | `device_id is required` |
| Temporary auth key delete | 0 | The success struct is `status`, `error_code`, `removed`, `msg`. The writer at `0x6b985c` stores status `ok`, error code 0, `removed` as the count of keys whose device id or token matched, and an empty `msg`. An empty body removes nothing. The log at `0x6b9810` is level `info`, category `auth`, event `temporary_auth_keys_deleted`, message `Temporary auth keys deleted` |
| Auth key delete, empty body or empty `device_id` | 40001 | `device_id is required` |
| Auth key delete, id not stored and no auth file | 50011 | `failed to remove auth file for device ` plus the id. The log at `0x6b9264` is level `error`, category `auth`, event `delete_auth_key_failed`, message `Failed to delete auth key`. Success logs level `info`, category `auth`, event `auth_key_deleted`, message `Auth key deleted`, and the HTTP message is empty |
| Auth key delete, stored id | 0 | `status` `ok`, `error_code` 0, empty `msg`. The log message is `Auth key deleted` |
| Auth key, select, DNS update, or temporary-key delete body is not JSON | 40001 or 40011 | `type mismatch for field "body"` |
| Auth key, empty body | 40001 | `Rejected auth key update because request is empty` |
| Auth key, device or key missing | 40001 | `Rejected auth key update because device_id or auth_key is missing` |
| Auth key shorter than 10 bytes | 40001 | `Rejected auth key update because the auth key is too short` |
| Auth key, length predicate false | 40002 | `auth key time out, please try again`. The log data is `Rejected auth key update because the auth key expired`. The predicate at `0x6bec30` is true when the auth key length is not zero. The empty-key check earlier in the handler returns 40001 first |
| Auth key, file write failed | 50001 | `Failed to save auth key to persistent storage`. The log at `0x6bcab4` is level `error`, category `auth`, event `update_auth_key_failed`, message `Failed to persist auth key`. The file is `auth_data/<device_id>.json` |
| Auth key, saved file cannot be reloaded | 50001 | `Failed to verify auth key persistence`. The log before the writer at `0x6bce18` is level `error`, category `auth`, event `update_auth_key_failed`, message `Failed to verify persisted auth key` |
| Auth key, reloaded record differs | | The compare at `0x6bd3b0` logs level `warn`, category `auth`, event `storage_inconsistency`, message `Detected auth key storage inconsistency`, then joins the success response |
| Temporary key, empty body | 41001 | `Rejected temporary auth key request: empty request` |
| Temporary key, agent or device missing | 41001 | `Rejected temporary auth key request because agent_id or device_id is missing` |
| Temporary key, no memory key and no auth file | 50001 | `PC Service don't have auth key for device: ` plus the device id. The log event is `temporary_auth_key_failed` and its data is `Temporary auth key request failed because auth key is missing`. A missing memory key first loads `auth_data/<device_id>.json`. The file error is `auth file not found for device: %s`. A loaded file supplies `auth_key` |
| Temporary key, `expire_time` is before now | 50001 | `Auth key expired for device: ` plus the device id. The log data is `Temporary auth key request failed because auth key expired`. The file record is `auth_key` plus `expire_time` (`time.Time`). A zero time skips `time.Before`. The update stores `expire_time` 24 hours ahead |
| Temporary key, generator failed | 50002 | `Failed to generate temporary auth key` |
| USB auto eject, nil monitor (Linux) | 50010 | `usb auto eject monitor is unavailable`. The handler checks the monitor at `svc+0x600` before the action. Both nil checks write `status` `error`, `error_code` 50010, `enabled` false, `supported` false, and that 37-byte `msg`. The log is category `usb`, event `auto_eject_unavailable`, message `USB auto eject monitor is unavailable`. A present monitor still has the later writers: invalid action 40003 `action must be empty, on, or off`; unsupported platform 50011 `usb auto eject is not supported on this platform` with `supported` false; empty action status `ok`, `error_code` 0, empty `msg` |
| WireGuard, action other than `on` or `off` | 40004 | The check runs before the nil-manager check. HTTP `msg` is the 32-byte `action must be empty, on, or off`. The log at `0x6be83c` is level `warn`, category `wireguard`, event `invalid_action`, message `Rejected invalid WireGuard action` |
| WireGuard, manager missing | 50020 | `wireguard manager is unavailable`. `enabled` is false and `wireguard_status` is `Unavailable`. The log event is `manager_unavailable` |
| WireGuard, manager present and platform unsupported | 50021 | The manager method at `0x6be05c` returns false and the `tbz` at `0x6be060` reaches the writer at `0x6be9bc`. HTTP `msg` is `wireguard is not supported on this platform`. The log at `0x6be970` is level `warn`, category `wireguard`, event `unsupported`, message `WireGuard is not supported on this platform`. Linux returns false from that method, so a present manager takes this path before the script runs |
| WireGuard, start failed after the platform check | 50022 | `Failed to start WireGuard from API request` |
| WireGuard, stop failed after the platform check | 50023 | `Failed to stop WireGuard from API request` |
| WireGuard, start or stop succeeded | 0 | `Updated WireGuard state from API request` |
| DNS update, action other than `set` or `delete` | 40012 | `action must be set or delete` |
| DNS update, no host | 40010 | `host is required` |
| DNS `set` with no address | 40011 | `value is required for set action` |
| DNS update while DNS is disabled | 50031 | `dns server is disabled` |
| DNS `delete` of a host that is absent | 0 | `Delete DNS record skipped: host not present` |
| DNS `set` succeeded | 0 | `Updated DNS record` |
| DNS `delete` of a host that is present | 0 | `Deleted DNS record` |
| DNS update failed | 50032 | `Failed to update DNS record` |
| DNS delete failed | 50033 | `Failed to delete DNS record` |

`UpdateWireGuardResp` at file `0x1067450` is 56 bytes: `status`,
`error_code`, `enabled`, `supported`, `installed`, `running`,
`wireguard_status`, `msg`. The shared writer at `0x6beab0` stores those
fields and does not store `action`. `UpdateWireGuard` compares the
action with the two bytes `on` and the three bytes `off`.
`{"enabled": true}` is the same request as `{"action":"on"}`.
`IsSupported` runs before the script lookup. No manager returns 50020
`wireguard manager is unavailable`. A manager whose support method
returns false takes 50021, as documented above. The script lookup runs
only after that method returns true. Linux returns false, so the
script is not run. Start then looks up `wireguard_manager.sh`
on `PATH`, next to the binary, or at that variable. A missing script
returns
50022 and `WireGuard manager script not found`. A found script is run
with the arguments the manager uses: `install` then `start` for `on`,
and `stop` for `off`. A non-zero `install` is logged as
`install_failed` with `WireGuard installation failed`. The error Start
returns is `failed to install WireGuard before starting: %w`. The HTTP
reply stays 50022 `Failed to start WireGuard from API request`. A
non-zero `stop` returns 50023
`Failed to stop WireGuard from API request`. A zero exit returns
`Updated WireGuard state from API request` with `running` true after
start and false after stop. The shipped macOS script is the one a
production install places on that path. It calls `wg-quick` and `pfctl`.

`tiiny_user_info_refresh_failed` is the log line when the user-info
client cannot refresh. The client host string in the binary is
`compose-manager.managed.tiiny`.

## Devices, DNS, status

| Method | Path | Notes |
|---|---|---|
| GET | `/pcsvr/version` | `version`, `build_time`, `git_commit`, `go_version`, `platform`, `status` |
| GET | `/version` | Same handler, short path |
| GET | `/status` and `/pcsvr/status` | `StatusSnapshotResp`: `updated_at`, `service_status` (`running`), `tracked_auth_devices`, `version` (`version`, `build_time`, `git_commit`, `go_version`, `platform`, `status`), `dns` (`enabled`, `running`, `domain`, `listen_address`, `default_ipv4`, `record_count`), `ssh_proxy` (`status` `ok`, `error_code` 0, `enabled` and `running` from the proxy, `listen_address` `127.0.0.1:60022`, `target_port` 3588 by default, `command` with the selected device address and configured SSH port, empty `msg`), `usb_auto_eject` (`enabled`, `supported`, `msg`), `wireguard` (no manager: `status` `error`, `error_code` 50020, `wireguard_status` `Unavailable`, `msg` `wireguard manager is unavailable`; a manager present: `status` `ok`, `error_code` 0, empty `msg`, and the four bools from the manager), `usb_networks` |
| GET | `/status/stream` | `StatusStreamHandler`. Websocket. First text frame is the snapshot plus `event: status` |
| GET | `/debug/guard/status` and `/debug/guard/probe` | The route table registers both as GET. The response type is `status`, `error_code`, `active`, `enabled`, `msg`. A nil guard is `status` `error`, `error_code` 40302, `msg` `guard unavailable`, with `active` and `enabled` omitted. This process has no guard |
| POST | `/debug/guard/standdown` | Same 48-byte response. The nil-guard path is 40302, `guard unavailable`. The suspend call runs only when a guard pointer is present |
| GET | `/debug/pprof` | A nil pprof manager is `status` `error`, `error_code` 40302, and `msg` `guard unavailable`. `enabled` is omitted on that path |
| POST | `/debug/pprof` | `PprofToggleHandler`. Body `ping` or `heartbeat` enables it. `{"enabled": bool}` sets it. Any other body is error 40011, `invalid pprof toggle payload` |
| POST | `/requests/capture` | A body without `enabled` is error 40007, `invalid capture toggle payload`. Success is `status`, `error_code` 0, and `capture_enabled`. `msg` is omitted |
| DELETE | `/debug/requests` | The route table registers DELETE on this path. The clear writer stores `status` `ok`, `error_code` 0, and the 7-byte `msg` `cleared` |
| OPTIONS | `/account/get_temporary_auth_key`, `/account/temporary_auth_keys`, `/account/update_auth_key`, `/account/auth_keys`, `/account/update_usb_auto_eject`, `/account/update_wireguard`, `/debug/requests`, `/debug/requests/capture`, `/debug/unlock`, `/debug/pprof`, `/debug/guard/status`, `/debug/guard/standdown`, `/devices_list`, `/devices_list/ws`, `/select_device`, `/status`, `/status/stream`, `/version`, `/log`, `/dns/update_record`, `/dns/records`, `/dns/resolve` | The account table, the 28-route builder, and `RegisterHandlers` store the writer at `0x6d4070` on these records. The account stores after `+0x160` are `+0x188` OPTIONS `/account/temporary_auth_keys`, `+0x1b0` OPTIONS `/account/update_auth_key`, `+0x1d8` OPTIONS `/account/auth_keys`, `+0x200` OPTIONS `/account/update_usb_auto_eject`, and `+0x228` OPTIONS `/account/update_wireguard`. `RegisterHandlers` slot `+0x98` is OPTIONS `/dns/update_record`, slot `+0xc0` is OPTIONS `/dns/records` (path `0x742db7`), and slot `+0xe8` is OPTIONS `/dns/resolve`. The later 28-route stores are `+0x2f0` OPTIONS `/devices_list/ws`, `+0x318` OPTIONS `/select_device`, `+0x3e0` OPTIONS `/status`, `+0x408` OPTIONS `/status/stream`, `+0x430` OPTIONS `/version`, and `+0x458` OPTIONS `/log`. It returns 204 and the six headers `Access-Control-Allow-Origin` `*`, `Access-Control-Allow-Methods` `GET, POST, PUT, DELETE, OPTIONS`, `Access-Control-Allow-Headers` `Content-Type, Authorization, X-Requested-With`, `Access-Control-Allow-Credentials` `true`, `Access-Control-Expose-Headers` `Content-Length`, `Access-Control-Max-Age` `86400` |
| POST | `/debug/unlock` | Body `token` (leaf certificate), `nonce` (32 bytes, hex), `signature` (ECDSA SHA-256 over the nonce), optional `chain`. Empty body is error 40010, `invalid unlock payload`. A nonce that is not 32 bytes is error 40101, `invalid nonce length`. A token that is not a certificate is error 40101, `no certificate found`. The leaf must verify to the embedded Tiiny Dev Center root (`O=Tiiny Dev Center`, ECDSA P-256 CA, valid 2026-07-17 to 2036-07-17) and its organization must be `tiiny-debug-tool`. A chain that does not end at that root is error 40101, `unlock denied`. A nonce reused inside 300 seconds is `stale unlock request`. The success struct is `status`, `error_code`, `debug_token`, `expires_at`, `msg`. The success writer stores `status` `ok`, `error_code` 0, a 64-character hex `debug_token` from 32 `crypto/rand` bytes, and `expires_at` as unix seconds ten seconds ahead. It leaves `msg` empty. `Debug unlock granted` is the log line. The Tiiny Dev Center private key is not in the binary |
| GET | `/devices_list` | `DevicesListResp`: `status`, `error_code`, `device_count`, `selected_device`, `local_devices`, `devices`, `user_info`, `msg`. The websocket frame is separate and still starts with `event: connection` |
| GET | `/devices_list/ws` | Websocket. First frame is `event: connection` with the snapshot. Later frames are `{event, data}`. A new device id is `device_added`. An id whose `device_ip`, `device_name`, `reachable`, or `local` changed is `device_updated`, and `changed_fields` names the first three when they differ. `ipv4` is the device address list, USB first. `metadata_url` is `http://` plus that address, port 39218, and `/device.json`. The helper compares both. An id that disappeared is `device_unreachable`. A selection that fails the id-and-local compare is `device_selected`. Each of the first three carries the 184-byte device. `device_selected` carries the 64-byte device: `device_id`, `device_ip`, `device_name`, `local`, `reachable`, `user_info`. A client text frame `heartbeat` is answered with `{"event":"heartbeat","timestamp":"<RFC3339>"}` |
| POST | `/select_device` | Accepts `device_id` and `local` (default false). In 1.1.2 a valid selection returns its ID, address, name, requested local flag, `auto_selected: false`, and an empty message. An empty or whitespace-only ID returns `cleared selected device`. Missing devices return 40440 with `device not found for device_id: <id>` or `local device not found for device_id: <id>` for USB. |
| GET | `/dns/records` | `status`, `error_code`, `domain`, `default_ipv4`, `record_count`, `records`, `msg` |
| POST | `/dns/resolve` | `ResolveRecords`. Body `hosts` (or `name`). Empty is error 40020, `hosts are required`. DNS disabled is error 50030, `dns manager is unavailable`. With no device selected the zone answers `127.0.0.1` |
| POST | `/dns/update` and `/dns/update_record` | `UpdateRecord`. The registration builds both paths with the same closure. Action is `set` or `delete`. An empty action is `set`. Host is `fqdn` or `host` |

DNS record events include `record_deleted` and `record_count`. Fields
named nearby: `default_ipv4`, `metadata_url`, `include_body`.

## Debug and docs

| Path | Symbol |
|---|---|
| `/log` | `LogHandler`. Each event is `id`, `timestamp`, `level`, `category`, `event`, `message`, and `details` |
| `/debug/requests` | `RequestDebugList` on GET. The body is `status` `ok` and `guard`, the capture flag. Capture is `POST /debug/requests/capture`. DELETE is the clear writer: `status` `ok`, `error_code` 0, `msg` `cleared` |
| `/requests/capture` | `RequestDebugCapture`. A body without `enabled` is error 40007, `invalid capture toggle payload`. Success is `status`, `error_code` 0, and `capture_enabled`. `msg` is omitted |
| `/requests/clear` | Older POST path. Same clear writer as `DELETE /debug/requests` |
| `/docs/swagger` and `/docs` | Both GET paths use the same swagger handler. The document is a local JSON catalog |
| `/debug/unlock` | `DebugUnlock` |
| `/debug/pprof` | Go's standard pprof tree, plus `/debug/vars` and `/debug/events`. There is no separate guard API |

Request traces go to `logs/requests.jsonl`. Events use `logs/events.jsonl`. Both
are under `FileLog` in the Apple config (`EventsPath`, `RequestsPath`).

Pprof is off until toggled, then it stays up for `PprofTTLSeconds` on
`PprofPort`.

## Connect page and web UI

`ConnectPage` listens on 80 and 443 and proxies the device through
`127.0.0.1:8004`. Upstream also serves a "Please connect Tiiny device" page
at `GET /connect-page`; this port does not, since the app never requests it.
Events: `connect-page`, `connect_page`, `start_failed`.
Handler symbols: `NewConnectPageProxyHandler`, `NewHandler`.

`WebUI` listens on 60001. The page prints the web UI port and the API
port (`apiPort`, default 60000).

## Box HTTP API that pcsvr does not serve

These are on the device. Windows and macOS reach them by DNS name. On Linux every
name goes to the catalog listener, which forwards it to the discovered device. The
catalog answers only a box 404 on a path it implements (empty lists only, never a
fake success or state), and, for `p8800`, `agent-services`, `chat-history` and
`wifi`, the case of no box (`proxyOrLocal` in `pcsvr/proxy.go`). After power-up
the box reports `data_state: locked` until the user unlocks it; its other services
answer 502 until then. Confirmed against a live box on `172.29.41.121` unless
noted.

| Host | Method | Path | Result seen |
|---|---|---|---|
| `api.tiiny` | POST | `/api/v1/connect` | `status: not_auth`, `error_code: 190002`, `data_state: unlocked`, the account user name. OpenAPI says account calls moved to authd |
| `api.tiiny` | GET | `/api/v1/sys/base_urls` | Requires a POST body. Schema not fully recovered |
| `api.tiiny` | GET | `/openapi.json` | FastAPI spec. Paths include `/api/v1/connect`, `/api/v1/account/auth`, `/api/v1/apps`, `/api/v1/models/`, `/api/v1/sys/*` |
| `api.tiiny` | GET | `/api/v1/apps` | 401 without a bearer token |
| `api.tiiny` | GET | `/api/v1/models/?including_downloading=false` | 401 without a token |
| `api.tiiny` | GET | `/api/v1/models/online_models` | 404 on this firmware |
| `wifi.api.tiiny` | | `/api/v1/sys/wifi/connection_status` | Device route. Catalog must not answer it |
| `wifi.api.tiiny` | | `/api/v1/sys/wifi/connection_switch` | Turn Wi-Fi on or off |
| `wifi.api.tiiny` | | `/api/v1/sys/wifi/wifi_list` | Scan |
| `wifi.api.tiiny` | | `/api/v1/sys/wifi/wifi_connect` | Join |
| `wifi.api.tiiny` | | `/api/v1/sys/wifi/wifi_disconnect` | Leave |
| `wifi.api.tiiny` | | `/api/v1/sys/wifi/wifi_change` | Change network |
| `wifi.api.tiiny` | | `/api/v1/sys/wifi/wifi_auto_connect` | Auto-join flag |
| `chat-history.api.tiiny` | GET | `/v1/chat/conversations` | Chat history list |
| `chat-history.api.tiiny` | GET | `/conversations/{id}/messages` | One conversation |
| `agent-services.api.tiiny` | GET | `/api/services/apps/metadata` | Store list. 404 on box OS 0.1.33; pcsvr answers that 404 with the box's `api.tiiny/api/v1/apps`, the same `{app, categories, carousel}` document. The store picks the `linux-x86-64` entry, else `extension`, else `web` |
| `agent-services.api.tiiny` | GET | `/api/services` | Must be a JSON array |
| `agent-services.api.tiiny` | GET | `/api/services/resource-usage` | Sidebar meters |
| `p8800.api.tiiny` | GET | `/api/v1/npu/status` | Websocket. Frame must include `type`, `devices`, `occupants`, `cpu.total_percent`, `memory.usage_percent` |
| `p8800.api.tiiny` | GET | `/api/v1/models/running/ws` | Websocket. App sends subprotocol `bearer, <token>` and drops the socket if the handshake does not echo one |
| `hardware-upgrade.api.tiiny` | GET | `/api/v2/versions` | 404 on box OS 0.1.33; the app then uses the legacy `/api/upgrade/check`. Box only: pcsvr never answers this host |
| `hardware-upgrade.api.tiiny` | POST | `/api/upgrade/check` | `error_code: "0"`, `data.current_version` `0.1.33`, `available_version` `0.1.39`, `update_available` true (2026-11-09) |
| `hardware-upgrade.api.tiiny` | GET | `/api/upgrade/status` | `data.upgrade_process.status`. `PAUSED` makes resume throw. `IDLE` during `HW_DOWNLOADING` makes the orchestrator pause. `DOWNLOADING` and `PREPARING` keep the task |
| `hardware-upgrade.api.tiiny` | POST | `/api/upgrade/download_and_ota_prepare` | Query `target_version` |
| `auth.api.tiiny` | GET | `/api/v1/connect/ws` | Heartbeat. App treats a non-101 as `authd heartbeat websocket error` |

Online, not on the box:

| Method | URL | Body |
|---|---|---|
| POST | `https://service.online.tiiny-svr.com/update/check_update` | `{"arch":"amd64","platform":"windows","now_version":"0.0.0",...}`; no token or `sn` needed. Returns `need_update`, `newest_version`, `total_bytes`, `downloads_url` (`https://files.tiinycdn.com/update/blobs/tiinyos-<version>-windows-amd64.exe`). `platform` `linux` returns `need_update: false`. `pack/fetch.py` uses this |
| POST | `https://service.online.tiiny-svr.com/v1/upgrade/tiiny-os-version` | `{"sn":"<device id>","tiiny_os_version":"1.0.3"}`. GET returns 405. Empty or unknown `sn` returns `invalid_sn`. A third field returns `invalid_json`. A valid serial returns `{"accepted":true}` |

## Calls the Electron UI makes

Searching every renderer bundle for the route fragments shows four calls
and no others. `60001` appears only as an SVG coordinate, not as the
web UI port.

| Caller | Call |
|---|---|
| `PcServiceDeviceWebSocketService` | `GET ws://127.0.0.1:60000/devices_list/ws` |
| `store` (`HPe`) | `POST http://127.0.0.1:60000/select_device`, 15s timeout, body is the device object |
| `LoginService` (`At`) | `POST <pcsvr base>/account/update_auth_key` with `{device_id, auth_key}` |
| `UpgradeApi` | a `/version` string used for the device upgrade API, not pcsvr |

The base `http://127.0.0.1:60000` is export `T` from `envVars`. The UI
does not call `/dns/*`, `/requests`, `/debug/*`, `/log`, `/docs/*`, or
the temporary-key routes. Those handlers are in the binary for the
service itself and for operators.

## What the Electron client actually reads

The renderer client is `PcServiceDeviceWebSocketService`. It opens
`/devices_list/ws` and ignores a frame whose `event` is `heartbeat`
except to keep the socket alive. The service builds that frame as
`{"event":"heartbeat","timestamp":"<RFC3339>"}`. A client text frame
whose payload is the 9-byte word `heartbeat` gets the same reply.
The client logs every other event with `event` and `data`.

`connection` replaces the whole snapshot. `data.status` other than
`"ok"` or empty is logged as a warning, and the snapshot is still
applied. The snapshot object is:

```json
{
  "status": "ok",
  "devices": [],
  "local_devices": [],
  "selected_device": null
}
```

`devices` and `local_devices` must be arrays. Each item is copied with
`local` defaulting to false for `devices` and forced true for
`local_devices`. A cable device is `local === true` or `usb === true`.

`device_added` appends `data` to `local_devices` when it is a cable device,
otherwise to `devices`. `device_updated` moves the item between those two lists
when its cable flag changes. `device_selected` sets `selected_device` from `data`.
`device_unreachable` removes that `device_id` from both lists and clears
`selected_device` when it matches.

Device fields read:

| Field | Use |
|---|---|
| `device_id` | Identity. Required for add, update, select, and unreachable |
| `device_name` | Display. A name matching `tiiny pocket` or `tiiny pocet`, with an optional ` (2)`, is treated as the same product name |
| `original_device_name` | Preferred over `device_name` for that product-name check |
| `device_ip` | The main process returns this as the API base. Empty or `reachable === false` yields no base URL |
| `local` | Cable versus LAN. `selected_device.local` must be a boolean or the alternate-transport lookup stops |
| `usb` | Same cable test as `local` |
| `reachable` | `false` means the main process will not call the device |

`POST /select_device` sends the device object the UI already holds
(`device_id` and `local` are the fields it logs) with a 15 second
timeout. The response is read as JSON. `status` other than `"ok"` throws
`msg`. The UI also logs `error_code`, `local`, and `auto_selected`.

`POST /account/update_auth_key` sends exactly:

```json
{"device_id": "<id>", "auth_key": "<key>"}
```

HTTP not-ok throws the response text. A `TypeError` whose message
contains `fetch` is rewritten to "Network connection lost". The JSON
body is returned to the caller and not checked for `status` in this
function. The main-process copy of the same call does require
`status: "ok"`.

The main process builds `http://<device_ip>` only when `device_ip` is a
non-empty string and `reachable` is not false. `selected_device` is read
for `device_id` and `local`.

No renderer file calls `/dns/*`, `/guard/*`, `/requests`, `/debug/*`,
`/log`, or the temporary-key routes. Those exist in the binaries and are
not on the UI path.

## Linux port

Linux implements these earlier service features:

- discovery, device list, device websocket (including `heartbeat`), select
- DNS records, resolve, and update
- account keys, temporary JWT keys, USB auto-eject, and the WireGuard flag
- `/usb-storage`, the connect page, and the web UI page
- request capture, event log, debug unlock, pprof status, and swagger
- the device routes this firmware does not serve; device names and
  Wi-Fi paths are forwarded to the address discovery selected

WireGuard itself is not brought up. `UpdateWireGuard` validates the
action, then a missing manager returns error 50020,
`wireguard manager is unavailable`, with `wireguard_status`
`Unavailable`. Start and stop errors (50022 and 50023) require an existing manager.
USB storage blocking records the decision and posts `{"active":0}` to
the selected device when one is selected. The host cannot eject a Linux
volume without privileges the service does not have. The temporary-key
`data` field is `tak|` plus `%s|%s|%d|%s|%s`: the first five HMAC-SHA256
bytes, the unix seconds, the counter `floor(unix/300)`, the code as
`%06d`, and the first four digest bytes as `%x`. It expires 300 seconds
after issue.
