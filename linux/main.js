// Linux Electron entry for the packaged TiinyOS bundle.
// Points stock Electron's resourcesPath at the dir holding app.asar and pcsvr.
"use strict";

const dns = require("node:dns");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { app, dialog, ipcMain, nativeImage, session } = require("electron");

// Route Tiiny hostnames to local pcsvr (TIINY_CATALOG_PORT), keeping Host.
// proxyOrLocal (pcsvr/proxy.go) tracks USB/Wi-Fi without restart and answers
// locally only for missing box routes.
const TIINY_NAMES = new Set([
  "api.tiiny",
  "kb.api.tiiny",
  "tts.api.tiiny",
  "connector.api.tiiny",
  "backup.managed.tiiny",
  "p8800.api.tiiny",
  "agent-services.api.tiiny",
  "hardware-upgrade.api.tiiny",
  "auth.api.tiiny",
  "chat-history.api.tiiny",
  "wifi.api.tiiny",
]);
const LOOPBACK = "127.0.0.1";
const catalogPort = process.env.TIINY_CATALOG_PORT;
if (!catalogPort) {
  process.stderr.write("tiinyos: TIINY_CATALOG_PORT is not set\n");
  process.exit(1);
}

// --host-rules rewrites host:port at socket creation, preserving Host (incl. WS).
// --host-resolver-rules drops port; webRequest cannot redirect WS handshakes.
app.commandLine.appendSwitch(
  "host-rules",
  [...TIINY_NAMES].map((name) => `MAP ${name} ${LOOPBACK}:${catalogPort}`).join(", "),
);
const lookup = dns.lookup;
dns.lookup = function (hostname, options, callback) {
  if (typeof options === "function") {
    callback = options;
    options = {};
  }
  if (!TIINY_NAMES.has(hostname)) {
    return lookup.call(dns, hostname, options, callback);
  }
  if (options && options.all) {
    process.nextTick(callback, null, [{ address: LOOPBACK, family: 4 }]);
    return undefined;
  }
  process.nextTick(callback, null, LOOPBACK, 4);
  return undefined;
};

// All main-process clients (fetch, WS, bundled undici, ws, http.Agent) go through
// net.connect/createConnection. dns.lookup supplies address; rewrite port here, keeping Host.
function toCatalog(options) {
  if (options && typeof options === "object" && TIINY_NAMES.has(options.host) && String(options.port) !== catalogPort) {
    return { ...options, port: Number(catalogPort) };
  }
  return options;
}
for (const name of ["connect", "createConnection"]) {
  const real = net[name];
  net[name] = function (...args) {
    args[0] = toCatalog(args[0]);
    return real.apply(this, args);
  };
}
http.Agent.prototype.createConnection = net.createConnection;

// Run before app ready: unwritable /dev/shm makes Chromium GPU and network processes
// abort when creating shared-memory files.
app.commandLine.appendSwitch("disable-dev-shm-usage");
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch(
  "ozone-platform",
  process.env.ELECTRON_OZONE_PLATFORM_HINT === "wayland" ? "wayland" : "x11",
);

// Chromium keeps only the last repeated switch; merge lists so the bundle's
// second enable-features does not drop GlobalShortcutsPortal on Wayland.
const FEATURE_SWITCHES = new Set(["enable-features", "disable-features"]);
const features = new Map();
const appendSwitch = app.commandLine.appendSwitch.bind(app.commandLine);
app.commandLine.appendSwitch = (name, value) => {
  if (!FEATURE_SWITCHES.has(name) || !value) {
    return appendSwitch(name, value);
  }
  const merged = features.get(name) || new Set();
  for (const feature of String(value).split(",")) {
    if (feature) {
      merged.add(feature);
    }
  }
  features.set(name, merged);
  return appendSwitch(name, [...merged].join(","));
};
// KWin advertises wp_color_manager_v1 but rejects Chromium's sRGB image description,
// logging an error per window. The app uses neither HDR nor wide gamut.
app.commandLine.appendSwitch("disable-features", "WaylandWpColorManagerV1");

// Launcher registers tiinyai:// via desktop entry + x-scheme-handler default.
// Electron's xdg-mime fails under private XDG dirs; return launcher's result.
if (process.env.TIINY_PROTOCOL_REGISTERED === "1") {
  app.setAsDefaultProtocolClient = (protocol) => protocol === "tiinyai";
  app.isDefaultProtocolClient = (protocol) => protocol === "tiinyai";
}

// Auto start writes Exec=app.getPath("exe") to ~/.config/autostart/tiiny-ai.desktop.
// Return the launcher (not APPIMAGE, which arms the updater and deletes the file).
const realGetPath = app.getPath.bind(app);
app.getPath = (name) => (name === "exe" && process.env.TIINY_LAUNCH ? process.env.TIINY_LAUNCH : realGetPath(name));

// Deprecation warnings come from the bundle's dependencies (punycode),
// which this port cannot change.
process.noDeprecation = true;

require("./preload.js");

// The bundle sets its name after loading. Set userData before its load-time mkdir and
// setName: some launching sessions cannot write XDG config.
app.setName("TiinyOS");
const dataHome =
  process.env.TIINY_DATA_DIR ||
  path.join(process.env.XDG_DATA_HOME || path.join(app.getPath("home"), ".local", "share"), "TiinyOS");
app.setPath("userData", dataHome);

const asar = process.env.TIINY_ASAR;
if (!asar) {
  process.stderr.write("tiinyos: TIINY_ASAR is not set\n");
  process.exit(1);
}

// Stock Electron resets CHROME_DESKTOP to "electron.desktop" before main.js runs,
// emitting app_id/WM_CLASS "electron".
if (typeof app.setDesktopName === "function") {
  app.setDesktopName("tiinyos.desktop");
}
const windowIconPath = path.join(path.dirname(asar), "icon.png");
let windowIcon;
app.on("browser-window-created", (_event, win) => {
  if (windowIcon === undefined) {
    const icon = nativeImage.createFromPath(windowIconPath);
    windowIcon = icon.isEmpty() ? null : icon;
  }
  if (windowIcon) win.setIcon(windowIcon);
});

// Stock Electron appears unpackaged; packaged mode reads the asar renderer.
// Use package.json's version (bundle rejects Electron's version).
const { main: appMain, version: appVersion } = require(path.join(asar, "package.json"));
Object.defineProperty(app, "isPackaged", { get: () => true });
app.setVersion(appVersion);
app.getVersion = () => appVersion;
app.getAppPath = () => asar;

// Copy integrations/common and integrations/<app> into bundle's linux/ on read
// (for /bin/sh scripts in ~/.tiinyai/desktop-agents/<app>/bundle). Prefer
// Linux replacements; fall back to darwin shell scripts.
const AGENT_MANIFEST = /\/\.tiinyai\/desktop-agents\/([^/]+)\/bundle\/(?:[^/]+\/)?manifest\.json$/;
const INTEGRATIONS = path.join(__dirname, "integrations");
// Integration scripts that unpack a .deb use the launcher's 7-Zip.
process.env.TIINY_7ZZ = path.join(__dirname, "7zz");

// Restore user's TIINY_USER_XDG_* (unset if originally unset) for /bin/sh
// integration scripts and tools they launch.
const childProcess = require("node:child_process");
function agentEnvironment(base) {
  const env = { ...base };
  const prefix = path.join(__dirname, "desktop-bin") + path.delimiter;
  if (env.PATH?.startsWith(prefix)) env.PATH = env.PATH.slice(prefix.length);
  for (const key of ["XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
    "TMPDIR", "CHROME_DESKTOP", "ELECTRON_OZONE_PLATFORM_HINT"]) {
    const saved = process.env[`TIINY_USER_${key}`];
    if (saved) env[key] = saved;
    else delete env[key];
  }
  return env;
}
const AGENT_SCRIPT = /\/\.tiinyai\/desktop-agents\//;
const spawn = childProcess.spawn;
childProcess.spawn = function (command, args, options) {
  if (command === "/bin/sh" && Array.isArray(args) && AGENT_SCRIPT.test(String(args[0])) && options?.env) {
    return spawn.call(this, command, args, { ...options, env: agentEnvironment(options.env) });
  }
  return spawn.call(this, command, args, options);
};

function withLinuxScripts(file, text) {
  const own = path.join(INTEGRATIONS, file.match(AGENT_MANIFEST)[1]);
  const ownNames = fs.existsSync(own) ? fs.readdirSync(own) : [];
  if (ownNames.length > 0) {
    const linux = path.join(path.dirname(file), "linux");
    fs.cpSync(path.join(INTEGRATIONS, "common"), linux, { recursive: true });
    fs.cpSync(own, linux, { recursive: true });
  }
  const manifest = JSON.parse(text);
  const scripts = manifest.scripts || {};
  for (const [action, entry] of Object.entries(scripts)) {
    if (typeof entry === "string") {
      if (ownNames.includes(path.basename(entry))) {
        scripts[action] = `linux/${path.basename(entry)}`;
      }
      continue;
    }
    if (!entry || typeof entry !== "object" || entry.linux || typeof entry.darwin !== "string") {
      continue;
    }
    const name = path.basename(entry.darwin);
    if (ownNames.includes(name)) {
      entry.linux = `linux/${name}`;
    } else if (entry.darwin.endsWith(".sh")) {
      entry.linux = entry.darwin;
    }
  }
  return JSON.stringify(manifest);
}

const readFile = fs.promises.readFile;
fs.promises.readFile = async function (file, options) {
  const data = await readFile.call(this, file, options);
  return typeof file === "string" && typeof data === "string" && AGENT_MANIFEST.test(file)
    ? withLinuxScripts(file, data)
    : data;
};

// Supply the Linux implementation for the desktop's platform-specific state and log addon.
const extensions = require("node:module")._extensions;
const loadNative = extensions[".node"];
const stateAddon = path.join(asar, "dist", "main", "local-log-files.node");
extensions[".node"] = function (module, file) {
  if (file === stateAddon) {
    module.exports = require("./local-log-files.js");
    return;
  }
  return loadNative(module, file);
};

// Use a separate preload so the vendor's Store and installer stay intact.
app.whenReady().then(() => {
  session.defaultSession.registerPreloadScript({
    type: "frame",
    filePath: path.join(__dirname, "agents-preload.js"),
  });
});
const { bundledAssetPath, agents: linuxAgentLabels, isTerminalAgent, getReleases, createLinuxDownloads, superviseLinuxDownload, linuxCatalogId, readLinuxInventory } = require("./agent-store");
const electronNet = require("electron").net;
const fetchAsset = electronNet.fetch.bind(electronNet);
const bundleAsset = require("./bundle-asset");
const assetDir = path.join(asar, "dist/renderer/assets");
const assets = fs.existsSync(assetDir) ? fs.readdirSync(assetDir) : [];
let linuxReleases;
const adapters = bundleAsset.rendererAdapters(() =>
  linuxReleases ??= getReleases(require.cache[vendorMain]?.linuxPackagedCatalog?.()?.apps));
const rendererPatches = new Map();
for (const [stem, adapt] of Object.entries(adapters)) {
  const file = bundleAsset(assets, stem);
  if (file) rendererPatches.set(pathToFileURL(path.join(assetDir, file)).href, adapt);
}
const rendererRoot = pathToFileURL(path.join(asar, "dist/renderer")).href;
electronNet.fetch = async (url, ...args) => {
  if (typeof url === "string" && url.startsWith(rendererRoot + "/assets/tiiny-linux-")) {
    const file = bundledAssetPath(url.slice(rendererRoot.length));
    if (file) return fetchAsset(pathToFileURL(file).href, ...args);
  }
  const response = await fetchAsset(url, ...args);
  const adapt = rendererPatches.get(url);
  if (!adapt || !response.ok) return response;
  let body = await response.text();
  try { body = adapt(body); }
  catch (error) { console.error("Linux Agent Store:", error.message); }
  const headers = new Headers(response.headers);
  headers.delete("content-length");
  return new Response(body, { headers, status: response.status });
};

let modelSources = [];
ipcMain.handle("tiiny-linux:model-sources", event => linuxAgentWindow(event) ? modelSources : []);

function linuxAgentWindow(event) {
  const frame = event.senderFrame;
  if (!frame || frame !== event.sender.mainFrame || !URL.canParse(frame.url)) return;
  const url = new URL(frame.url);
  if (url.protocol !== "tiiny-app:" || url.hostname !== "desktop") return;
  return require("electron").BrowserWindow.fromWebContents(event.sender);
}

// Installations from the launcher CLI also update this marker.
const agentData = process.env.TIINY_USER_XDG_DATA_HOME || path.join(require("node:os").homedir(), ".local/share");
const inventoryMarker = path.join(agentData, "tiinyos/linux-agents/.inventory-changed");
const agentOperations = new Map();
app.on("before-quit", () => {
  for (const operation of agentOperations.values()) operation.transfer?.pause?.();
});
const localDownloads = createLinuxDownloads(snapshot => sendAgentEvent("tiiny-linux:downloads", snapshot));
async function refreshPausedDownloads() {
  const before = localDownloads.snapshot();
  const paused = await readLinuxInventory("paused");
  if (paused) {
    for (const task of before.tasks) {
      if (task.phase === "paused" && task === localDownloads.get(task.linuxAgent) && !paused.has(task.linuxAgent) && !agentOperations.has(task.linuxAgent))
        localDownloads.remove(task.linuxAgent);
    }
    for (const [name, receipt] of paused) {
      const task = localDownloads.get(name);
      if (!agentOperations.has(name) && task === before.tasks.find(old=>old.linuxAgent===name) && !(task?.id === receipt.id && task.phase === "paused"))
        localDownloads.update(name, receipt, "Paused", "paused", receipt.progress);
    }
  }
  return localDownloads.snapshot();
}
ipcMain.handle("tiiny-linux:downloads", event => linuxAgentWindow(event) ? refreshPausedDownloads() : null);
ipcMain.on("tiiny-linux:download-read", (event, name, id) => {
  if (linuxAgentWindow(event)) localDownloads.markRead(name, id);
});
function sendAgentEvent(channel, ...args) {
  for (const window of BrowserWindow.getAllWindows()) {
    if (window.webContents.getURL().startsWith("tiiny-app://desktop/"))
      window.webContents.send(channel, ...args);
  }
}
function notifyAgentInventory() {
  sendAgentEvent("tiiny-linux:inventory-changed");
}
app.whenReady().then(() => {
  const changed = () => { notifyAgentInventory(); void refreshPausedDownloads(); };
  const dir = path.dirname(inventoryMarker);
  let watcher;
  function fallback() {
    watcher?.close();
    fs.watchFile(inventoryMarker, {persistent:false, interval:5000}, changed);
  }
  try {
    fs.mkdirSync(dir, {recursive:true, mode:0o700});
    watcher = fs.watch(dir, {persistent:false}, (_, file) => {
      if (!file || file === path.basename(inventoryMarker)) changed();
      if (file === path.basename(dir) && !fs.existsSync(dir)) fallback();
    });
    watcher.once("error", fallback);
  } catch { fallback(); }
  app.once("will-quit", () => {
    watcher?.close();
    fs.unwatchFile(inventoryMarker, changed);
  });
});

let inventoryRevision = 0;
ipcMain.handle("tiiny-linux:inventory", async event => {
  if (!linuxAgentWindow(event)) return [];
  const revision = ++inventoryRevision;
  const completed = localDownloads.snapshot().tasks.filter(task => task.phase === "ready");
  const installed = await readLinuxInventory("details");
  if (!installed) return null;
  for (const task of completed) {
    const name = task.linuxAgent, row = installed.get(name);
    if (revision !== inventoryRevision || localDownloads.get(name) !== task || agentOperations.has(name)) continue;
    if (!row || (row.identity && task.installIdentity && row.identity !== task.installIdentity)) localDownloads.remove(name);
  }
  return [...new Set([...installed.keys(), ...agentOperations.keys()])].filter(key =>
    installed.has(key) || agentOperations.get(key)?.action === "install").map(key => ({
    linuxAgent:key, installIdentity:installed.get(key)?.identity,
    canUninstall: ["uninstall", "finish-uninstall", "update"].includes(installed.get(key)?.action),
    updateAvailable: installed.get(key)?.action === "update",
    incompleteRemoval: ["finish-uninstall", "uninstall-blocked"].includes(installed.get(key)?.action),
    installing: agentOperations.get(key)?.action === "install",
    removing: agentOperations.get(key)?.action === "uninstall",
    opening: agentOperations.get(key)?.action === "run",
    operationId: agentOperations.get(key)?.id,
    progress: agentOperations.get(key)?.progress,
    downloadId: agentOperations.get(key)?.transfer?.cancellable ? agentOperations.get(key).id : undefined,
    catalogId: linuxCatalogId(key), label: linuxAgentLabels[key][0],
    linuxIcon: "/assets/tiiny-linux-" + key + ".png",
  }));
});

ipcMain.on("tiiny-linux:agents-launch", async (event, action, name, downloadId) => {
  const owner = linuxAgentWindow(event);
  if (!owner?.isFocused() || typeof name !== "string" || !Object.hasOwn(linuxAgentLabels, name)) return;
  const paused = localDownloads.get(name);
  const resumeId = action === "resume" ? downloadId : undefined;
  if (action === "resume") {
    if (paused?.phase !== "paused" || paused.id !== downloadId) return;
    action = "install";
  }
  if (action === "pause" || action === "cancel") {
    const op = agentOperations.get(name);
    if (typeof downloadId === "string" && op?.id === downloadId) {
      try { await op.transfer?.[action]?.(); }
      catch (error) { dialog.showErrorBox(linuxAgentLabels[name][0], error.message); }
    } else if (action === "cancel" && !op && paused?.phase === "paused" && paused.id === downloadId) {
      await discardPausedDownload(name, paused);
    }
    return;
  }
  if (!["install", "run", "uninstall"].includes(action) || agentOperations.has(name)) return;
  if (action === "install") {
    const warning = require.cache[vendorMain]?.linuxVersionWarning?.(name, event.senderFrame, require("./store-catalog.json"));
    if (warning) { dialog.showErrorBox(linuxAgentLabels[name][0], warning); return; }
  }
  if (action === "uninstall" && dialog.showMessageBoxSync(owner, {
    type: "question", message: `Uninstall ${linuxAgentLabels[name][0]}?`,
    detail: `This removes the app${paused?.phase === "paused" ? " and its paused update" : ""}. Its local data stays on this computer.`,
    buttons: ["Cancel", "Uninstall"], defaultId: 0, cancelId: 0,
  }) !== 1) return;

  const operation = {action, resumeId, id:require("node:crypto").randomUUID(), createdAt:Date.now()};
  if (resumeId) operation.resumeProgress = paused.progress;
  if (action === "install") operation.deviceId = require.cache[vendorMain]?.linuxDownloadDevice?.(event.senderFrame);
  const offerCheck = action === "install" && ["cline", "goose", "opencode", "pi", "tiiny-meeting"].includes(name) ? new AbortController() : null;
  if (offerCheck) operation.transfer = {cancellable:true, cancel() {
    offerCheck.abort();
    if (resumeId) return discardPausedDownload(name, paused);
    agentOperations.delete(name);
    localDownloads.remove(name);
    notifyAgentInventory();
  }};
  agentOperations.set(name, operation);
  if (action === "install") localDownloads.update(name, operation, offerCheck ? "Checking catalog…" : "Preparing…", "preparing", operation.resumeProgress);
  notifyAgentInventory();
  if (offerCheck) {
    let offered = false;
    try {
      const packaged = require("./store-catalog.json");
      offered = await require.cache[vendorMain]?.linuxInstallOffer?.(event.senderFrame,
        raw => require("./agent-store").matchesLinuxOffer(raw, packaged, name), offerCheck.signal);
    } catch { /* Catalog or workspace retired during Get. */ }
    if (offerCheck.signal.aborted) return;
    delete operation.transfer;
    if (!offered || owner.isDestroyed() || linuxAgentWindow(event) !== owner) {
      agentOperations.delete(name);
      if (offered) localDownloads.remove(name);
      else if (resumeId) localDownloads.update(name, {...paused}, "Couldn’t confirm this package in the current catalog", "paused", paused.progress);
      else localDownloads.update(name, operation, "Catalog check failed", "failed");
      notifyAgentInventory();
      if (resumeId) void refreshPausedDownloads();
      if (!offered && !owner.isDestroyed() && owner.isFocused() && linuxAgentWindow(event) === owner)
        dialog.showErrorBox(linuxAgentLabels[name][0], "This Linux package could not be confirmed in the current catalog. Reopen the Agent Store and try again.");
      return;
    }
    localDownloads.update(name, operation, "Preparing…", "preparing", operation.resumeProgress);
  }
  try {
    await startLinuxAgent(event, owner, action, name, operation);
  } finally {
    if (action === "run") {
      agentOperations.delete(name);
      notifyAgentInventory();
    }
  }
});

async function discardPausedDownload(name, task) {
  const discard = {action:"discard", id:task.id, createdAt:task.createdAt};
  agentOperations.set(name, discard);
  localDownloads.update(name, discard, "Cancelling…", "cancelling");
  try {
    const env = {...agentEnvironment(process.env), TIINY_RESUME_ID:task.id};
    const args = [path.join(__dirname,"agents.sh"), "discard-paused", name];
    await require("node:util").promisify(childProcess.execFile)("/bin/sh", args, {env});
    localDownloads.remove(name);
  } catch (error) {
    localDownloads.update(name, discard, "Paused", "paused", task.progress);
    dialog.showErrorBox(linuxAgentLabels[name][0], error.stderr?.trim() || error.message);
  } finally {
    agentOperations.delete(name);
    notifyAgentInventory();
    await refreshPausedDownloads();
  }
}

let clineWindow;
async function startLinuxAgent(event, owner, action, name, operation) {
  const installer = path.join(__dirname, "agents.sh");
  const terminal = path.join(INTEGRATIONS, "common", "terminal.sh");
  const env = agentEnvironment(process.env);
  if (action === "run" && name === "tiiny-meeting") {
    let ready = false;
    try {
      const packaged = require("./store-catalog.json");
      await require("node:util").promisify(childProcess.execFile)("/bin/sh", [installer,"installed",name], {env});
      ready = await require.cache[vendorMain]?.linuxMeetingHandoff?.(event.senderFrame,
        raw => require("./agent-store").matchesLinuxOffer(raw, packaged, name), handoff => {
          if (owner.isDestroyed() || !owner.isFocused() || linuxAgentWindow(event) !== owner) throw Error();
          let dir = env.XDG_CONFIG_HOME || path.join(require("node:os").homedir(), ".config");
          for (const segment of ["tiiny-ai", "companion-bootstrap"]) {
            dir = path.join(dir, segment);
            fs.mkdirSync(dir, {recursive:true,mode:0o700});
            if (!fs.lstatSync(dir).isDirectory()) throw Error("Invalid Meeting handoff directory");
          }
          const temp = path.join(dir, "." + handoff.handoffId + ".tmp");
          const fd = fs.openSync(temp, "wx", 0o600);
          try {
            try {
              fs.writeFileSync(fd, JSON.stringify(handoff));
              fs.fsyncSync(fd);
            } finally { fs.closeSync(fd); }
            fs.renameSync(temp, path.join(dir,"tiiny-meeting.json"));
          } catch (error) { fs.rmSync(temp, {force:true}); throw error; }
        });
    } catch { /* A stale selection or incomplete package cannot receive a handoff. */ }
    if (!ready) {
      dialog.showErrorBox("TiinyMeeting", "Tiiny could not confirm the Meeting package and connected workspace. Reopen Meeting from the Store.");
      return;
    }
  }
  let gooseConnectionMarker;
  if (action === "run" && ["opencode","pi","oh-my-pi","gauntlet","microagent","tradingagents","decepticon","learnharness","genoffice","craft-anything","hermes","goose"].includes(name)) {
    let connection;
    try { connection = await require.cache[vendorMain]?.linuxCliModel?.(name, event.senderFrame); }
    catch { /* The session or service can retire while the grant is issued. */ }
    if (owner.isDestroyed() || !owner.isFocused() || linuxAgentWindow(event) !== owner) return;
    if (!connection) {
      dialog.showErrorBox(linuxAgentLabels[name][0], "Open the connected workspace and try again. Tiiny could not authorize the model connection.");
      return;
    }
    if (name === "goose") {
      try { gooseConnectionMarker = require("./integrations/goose/provider.cjs").prepareGoose(env, connection); }
      catch (error) { dialog.showErrorBox(linuxAgentLabels[name][0], error.message); return; }
    } else if (name === "opencode" || name === "gauntlet") {
      env.OPENCODE_CONFIG_CONTENT = JSON.stringify({
        model: "hardware-box/default",
        provider: {"hardware-box": {npm:"@ai-sdk/openai-compatible", name:"Tiiny",
          options:{baseURL:connection.endpoint, apiKey:"{env:TIINY_CLI_MODEL_KEY}"},
          models:{default:{name:"default"}}}},
      });
    } else if (name === "microagent") {
      env.MICROAGENT_BASE_URL = connection.endpoint;
      env.MICROAGENT_MODEL = "default";
    } else if (name === "tradingagents") {
      env.TRADINGAGENTS_BASE_URL = connection.endpoint;
      env.TRADINGAGENTS_MODEL = "default";
    } else if (name === "pi" || name === "oh-my-pi") env.TIINY_PI_MODEL_ENDPOINT = connection.endpoint;
    else {
      env.TIINY_CLI_MODEL_ENDPOINT = connection.endpoint;
      env.TIINY_PROVIDER_NODE = process.execPath;
    }
    if (name === "tradingagents") env.TRADINGAGENTS_MODEL_API_KEY = connection.apiKey;
    else if (name === "microagent") env.MICROAGENT_API_KEY = connection.apiKey;
    else if (name !== "goose") env.TIINY_CLI_MODEL_KEY = connection.apiKey;
  }
  const cwd = action === "run" ? require("node:os").homedir() : undefined;
  const changesInventory = action !== "run";
  let clineConnection, reuseCline = false;
  if (action === "run" && name === "cline") {
    const {initializeFromProvider, providerFile} = require("./integrations/cline/frontend");
    const focused = () => !owner.isDestroyed() && owner.isFocused() && linuxAgentWindow(event) === owner;
    try {
      await require("node:util").promisify(childProcess.execFile)("/bin/sh", [installer,"installed",name], {env});
      const file = providerFile(env);
      const ready = await require.cache[vendorMain]?.linuxClineOpen?.(event.senderFrame, env.HOME || cwd, file,
        focused, () => initializeFromProvider(env, true), connection => {
          clineConnection = require("node:crypto").createHash("sha256")
            .update(JSON.stringify([file,connection.endpoint,connection.apiKey])).digest("hex");
          reuseCline = clineWindow?.connection === clineConnection &&
            clineWindow.child.exitCode === null && clineWindow.child.signalCode === null;
          return reuseCline;
        });
      if (!focused()) return;
      if (!ready) throw Error("configuration");
      env.CLINE_HUB_HOST = "127.0.0.1";
    } catch (error) {
      if (focused()) dialog.showErrorBox("Cline", error.message === "cline-busy"
        ? "Cline or its hub is already running. Quit Cline and stop its hub before opening it with this Tiiny connection."
        : "Tiiny could not configure the local Cline profile. Check the connected workspace and open Cline again.");
      return;
    }
  }
  if (changesInventory || !isTerminalAgent(name)) {
    delete env.ELECTRON_RUN_AS_NODE;
    if (action === "install") {
      env.TIINY_STORE_CONTROL = "1";
      env.TIINY_STORE_TASK_ID = operation.id;
      if (operation.resumeId) env.TIINY_RESUME_ID = operation.resumeId;
      else delete env.TIINY_RESUME_ID;
    }
    if (action === "run") env.TIINY_STORE_OPEN = "1";
    const args = [installer, action, name];
    if (gooseConnectionMarker) args.push(gooseConnectionMarker);
    if (action === "run" && name === "hermes") args.push("desktop");
    let child;
    try {
      child = childProcess.spawn("/bin/sh", args, {env, cwd, detached:true, stdio:[action === "install" ? "pipe" : "ignore", "ignore", "pipe", action === "run" ? "pipe" : "ignore"]});
    } catch (error) {
      if (changesInventory) {
        agentOperations.delete(name);
        if (action === "install") localDownloads.update(name, operation, "Couldn’t start the installer", "failed");
        notifyAgentInventory();
        if (operation.resumeId) void refreshPausedDownloads();
      }
      dialog.showErrorBox(linuxAgentLabels[name][0], error.message);
      return;
    }
    if (clineConnection && !reuseCline) clineWindow = {child, connection:clineConnection};
    if (action === "install") operation.transfer = superviseLinuxDownload(child, (label, phase, percent) =>
      localDownloads.update(name, operation, label, phase, percent), operation.resumeProgress);
    let detail = "";
    child.stderr.on("data", chunk => { detail = (detail + chunk.toString()).slice(-2048); });
    child.unref();
    if (action === "run") {
      await new Promise(resolve => {
        const ready = child.stdio[3];
        ready.once("data", resolve);
        ready.once("close", resolve);
        ready.once("error", resolve);
        let reported = false;
        const failed = message => {
          if (!reported && app.isReady()) dialog.showErrorBox(linuxAgentLabels[name][0], message);
          reported = true;
        };
        child.once("error", error => { failed(error.message); resolve(); });
        // A descendant can hold the stderr and readiness pipes open after the app exits.
        child.once("exit", (code, signal) => {
          if (signal ? !["SIGHUP", "SIGINT", "SIGTERM"].includes(signal) : code !== 0) {
            const status = signal ? `Stopped by ${signal}.` : `Exited with status ${code}.`;
            failed([status, detail.trim()].filter(Boolean).join("\n\n"));
          }
          resolve();
        });
      });
      return;
    }
    child.once("error", error => { detail = error.message; });
    child.once("close", async (code, signal) => {
      let held = operation.transfer?.pausing && code === 75 && !signal;
      const interruptedDownload = operation.phase === "downloading" && !signal && code > 0 && ![75,130,143].includes(code);
      if (!held && action === "install" && !operation.transfer.cancelled && (signal || [75,130,143].includes(code) || interruptedDownload)) {
        const receipt = (await readLinuxInventory("paused"))?.get(name);
        held = receipt?.id === operation.id;
      }
      if (action === "install" && code === 0 && !signal && operation.deviceId && !operation.transfer.cancelled)
        operation.installIdentity = (await readLinuxInventory("details"))?.get(name)?.identity;
      agentOperations.delete(name);
      if (held) localDownloads.update(name, operation, interruptedDownload ? "Download interrupted" : "Paused", "paused", localDownloads.get(name)?.progress);
      else if (action === "install" && !operation.transfer.cancelled) {
        const success = code === 0 && !signal;
        const failure = operation.phase === "downloading" ? "Download failed" :
          operation.phase === "verifying" ? "Package verification failed" : "Installation failed";
        localDownloads.update(name, operation, success ? "Installed" : failure, success ? "ready" : "failed");
      } else if (action === "install" || code === 0 && !signal) localDownloads.remove(name);
      notifyAgentInventory();
      if ((operation.resumeId || action === "uninstall") && (code !== 0 || signal) && !held) void refreshPausedDownloads();
      if (!held && !operation.transfer?.cancelled && (code !== null && code !== 0 || signal) && app.isReady())
        dialog.showErrorBox(linuxAgentLabels[name][0], detail.trim() || `Exited with ${signal || "status " + code}.`);
    });
    return;
  }
  const keepTerminal = 'sh "$@"; printf "\\nPress Enter to close… "; read -r answer';
  const args = ["-c", '. "$1"; shift; run_in_terminal /bin/sh -c "$@"', "linux-agents",
    terminal, keepTerminal, "linux-agents", installer, action, name];
  try { await require("node:util").promisify(childProcess.execFile)("/bin/sh", args, {env,cwd}); }
  catch (error) { dialog.showErrorBox(linuxAgentLabels[name][0], error.stderr?.trim() || error.message); }
}

const vendorMain = path.join(asar, appMain);
const mainDir = path.dirname(vendorMain);
const gateway = bundleAsset(fs.readdirSync(mainDir), "vault-legacy-stream-types");
const vendorGateway = gateway && path.join(mainDir, gateway);
const loadJS = extensions[".js"];
extensions[".js"] = function (module, file) {
  if (file === vendorGateway) {
    let source;
    try { source = require("./agent-store").adaptStoreGateway(fs.readFileSync(file, "utf8")); }
    catch (error) {
      console.error("Linux Agent Store gateway:", error.message);
      return loadJS(module, file);
    }
    return module._compile(source, file);
  }
  if (file !== vendorMain) return loadJS(module, file);
  let source;
  try { source = require("./agent-store").adaptWebDownloads(fs.readFileSync(file, "utf8")); }
  catch (error) {
    console.error("Linux web agent downloads:", error.message);
    return loadJS(module, file);
  }
  try { source = require("./agent-store").prepareStorePreload(asar, source); }
  catch (error) { console.error("Linux Agent Store preload:", error.message); }
  try { source = require("./agent-store").adaptCatalogDisplay(source, path.join(__dirname, "store-catalog.json")); }
  catch (error) { console.error("Linux Agent Store:", error.message); }
  try { source = require("./agent-store").adaptSidebarPreferences(source); }
  catch (error) { console.error("Linux My Agents preferences:", error.message); }
  try { source = require("./agent-store").adaptCliModel(source); }
  catch (error) { console.error("Linux CLI model connection:", error.message); }
  try { source = require("./workspace-reads").adaptWorkspaceReads(source); }
  catch (error) { console.error("Linux workspace reads:", error.message); }
  try {
    const models = require("./model-store.js");
    module.linuxModelStore = models.load(rows => {
      modelSources = rows;
      sendAgentEvent("tiiny-linux:model-sources", rows);
    });
    if (module.linuxModelStore) source = models.adapt(source);
  } catch (error) { console.error("Linux Model Store:", error.message); }
  module.linuxDashboardArtwork = require("./agent-store").bundledDashboardIcon;
  module.linuxNetworkObserver = path.join(__dirname, "tiiny-network-observer");
  let browserHandlerRead;
  module.linuxBrowserHandler = () => browserHandlerRead ??= (async () => {
    const profile = await fs.promises.mkdtemp(path.join(require("node:os").tmpdir(), "tiiny-browser-"));
    try {
      const {stdout} = await require("node:util").promisify(childProcess.execFile)(process.execPath,
        ["--no-sandbox","--disable-dev-shm-usage","--ozone-platform="+app.commandLine.getSwitchValue("ozone-platform"),
          "--user-data-dir="+profile,path.join(__dirname,"browser-handler.js")],
        {env:agentEnvironment(process.env),timeout:3000,maxBuffer:32768});
      const {name,path:executable,image} = JSON.parse(stdout);
      return {name,path:executable,icon:require("electron").nativeImage.createFromDataURL(image)};
    } finally {
      await fs.promises.rm(profile,{recursive:true,force:true});
    }
  })().finally(() => { browserHandlerRead = undefined; });
  source = source.replace("new NativeNetworkRiskObserver(executable, options.warn)",
    "new NativeNetworkRiskObserver(module.linuxNetworkObserver, options.warn)");
  module.linuxCatalogId = linuxCatalogId;
  module.linuxInstalledIds = async () => {
    const installed = await readLinuxInventory();
    return installed && [...installed.keys()].map(linuxCatalogId);
  };
  module.linuxCatalogChanged = () => sendAgentEvent("tiiny-linux:catalog-changed");
  module.linuxDownloadFailure = (id, started, reason) => sendAgentEvent("tiiny-linux:download-failure", id, started, reason);
  return module._compile(source, file);
};
try { require(vendorMain); } finally { extensions[".js"] = loadJS; }

// Prompt when /pcsvr/usb-link or /pcsvr/api-names needs admin setup. Only the
// primary button runs pcsvr setup (polkit); app never handles the password.
const { BrowserWindow } = require("electron");
const PC_SERVICE = "http://127.0.0.1:60000";
const SETUP_POLL_MS = 3000;
const SETUP_DONE_CLOSE_MS = 2500;
const API_NAMES_READY_MS = 10000;
const API_KEY_ROUTE = "api-key";
const apiNamesDismissed = path.join(app.getPath("userData"), "api-names-dismissed");
const offeredLinks = new Set();
let setupWindow = null;
let apiNamesOffered = false;

async function getJSON(route) {
  return (await fetch(`${PC_SERVICE}${route}`, {signal:AbortSignal.timeout(5000)})).json();
}

async function postSetup(route) {
  try {
    return await (await fetch(`${PC_SERVICE}${route}`, { method: "POST" })).json();
  } catch {
    return { state: "failed", error: "The TiinyOS PC service did not answer." };
  }
}

// waitForAPINames polls until pcsvr sees the updated /etc/hosts.
async function waitForAPINames() {
  const until = Date.now() + API_NAMES_READY_MS;
  let last = { state: "failed", error: "The TiinyOS PC service did not come back after setup." };
  while (Date.now() < until) {
    await new Promise((resolve) => setTimeout(resolve, SETUP_POLL_MS / 3));
    try {
      last = await getJSON("/pcsvr/api-names");
      if (last.state === "ready") {
        return last;
      }
    } catch {
      // pcsvr did not answer; poll again.
    }
  }
  return { state: "failed", error: last.error || "The names do not lead to Tiiny yet." };
}

async function setUpAPINames() {
  const result = await postSetup("/pcsvr/api-names/setup");
  return result.state === "configured" ? waitForAPINames() : result;
}

// offerAPINames prompts once per run unless apiNamesDismissed records "Don't ask again".
// Without force, wait for a connected box.
async function offerAPINames(force) {
  if (setupWindow || apiNamesOffered || fs.existsSync(apiNamesDismissed)) {
    return;
  }
  let status;
  try {
    status = await getJSON("/pcsvr/api-names");
    if (!force && ((await getJSON("/devices_list")).device_count || 0) === 0) {
      return;
    }
  } catch {
    return;
  }
  // needs_update: after a USB/Wi-Fi move, /etc/hosts still points to the box's previous
  // address.
  const mode = { needs_admin: "api", needs_update: "api-update" }[status.state];
  if (mode) {
    apiNamesOffered = true;
    openSetup(mode, setUpAPINames, () => fs.writeFileSync(apiNamesDismissed, ""));
  }
}

async function pollSetup() {
  if (setupWindow) {
    return;
  }
  let links = [];
  try {
    links = (await getJSON("/pcsvr/usb-link")).links || [];
  } catch {
    return;
  }
  const link = links.find((l) => l.state === "needs_admin" && !offeredLinks.has(`${l.index}:${l.attempt}`));
  if (link) {
    offeredLinks.add(`${link.index}:${link.attempt}`);
    openSetup("usb", () => postSetup(`/pcsvr/usb-link/setup?name=${encodeURIComponent(link.name)}`));
    return;
  }
  await offerAPINames(false);
}

// openPanel opens one of this port's own pages. The page has no preload and cannot
// navigate; it asks for an action by changing its URL fragment.
function openPanel(file, query, options) {
  const win = new BrowserWindow({
    useContentSize: true,
    resizable: false,
    maximizable: false,
    minimizable: false,
    fullscreenable: false,
    autoHideMenuBar: true,
    backgroundColor: require("electron").nativeTheme.shouldUseDarkColors ? "#1a1a1a" : "#fdfdfd",
    show: false,
    webPreferences: { sandbox: true, contextIsolation: true },
    ...options,
  });
  win.webContents.on("will-navigate", (event) => event.preventDefault());
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.loadFile(path.join(__dirname, file), { query });
  win.once("ready-to-show", () => win.show());
  return win;
}

// openSetup shows setup.html in the given mode. run performs the setup
// and resolves to pcsvr's answer; onNever runs on "Don't ask again".
function openSetup(mode, run, onNever = () => {}) {
  const win = openPanel("setup.html", { mode },
    { width: 480, height: mode === "usb" ? 414 : 484, title: "TiinyOS setup" });
  setupWindow = win;
  win.on("closed", () => {
    setupWindow = null;
  });
  const show = (state, detail = "") => {
    if (!win.isDestroyed()) {
      win.webContents.executeJavaScript(`show(${JSON.stringify(state)}, ${JSON.stringify(detail)})`);
    }
  };
  win.webContents.on("did-navigate-in-page", async (_event, url) => {
    const action = new URL(url).hash;
    if (action === "#close" || action === "#never") {
      if (action === "#never") {
        onNever();
      }
      win.close();
      return;
    }
    if (action !== "#setup") {
      return;
    }
    show("working");
    const result = await run();
    if (result.state === "configured" || result.state === "ready") {
      show("done");
      setTimeout(() => !win.isDestroyed() && win.close(), SETUP_DONE_CLOSE_MS);
    } else {
      show("failed", result.error || "");
    }
  });
}

// Visiting the API Key page, which lists the API names, offers setup again after "Not
// now" but never after "Don't ask again".
app.on("web-contents-created", (_event, contents) => {
  contents.on("did-navigate-in-page", (_e, url) => {
    if (url.includes(API_KEY_ROUTE)) {
      apiNamesOffered = false;
      offerAPINames(true);
    }
  });
});

// Plugin Store. Its page can only name one of these linux/plugins/pocket actions. Each
// runs in a terminal, where the user signs in to Pocket.
const PLUGIN_ACTIONS = new Set(["status", "tailscale", "zerotier", "stop-tailscale", "stop-zerotier"]);
// The job leaves its exit status in $3, and for a status check what Pocket printed.
const PLUGIN_JOB = `trap '{ printf closed >"$3/result"; } 2>/dev/null; exit 1' HUP TERM
if [ "$2" = status ]; then "$1" "$2" | tee "$3/output"; else "$1" "$2"; fi
{ printf %s "$?" >"$3/result"; } 2>/dev/null
printf "\\nPress Enter to close."; read -r answer`;
let plugins = null;

// pluginTarget describes the box the SSH proxy forwards to and how this session reaches it.
async function pluginTarget() {
  const { POCKET_HOST: host, POCKET_PORT: port = "60022" } = process.env;
  if (host) return { host: `${host}, port ${port}` };
  let device;
  try { device = (await getJSON("/devices_list")).effective_device; }
  catch { return { unanswered: true }; }
  if (!device?.reachable) return null;
  const address = device.device_ip;
  const kind = device.endpoints?.find((endpoint) => endpoint.address === address)?.kind || device.interface;
  const tailnet = /^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(address);
  return { id: device.device_id, name: device.device_name, address, route: device.usb ? "usb" : tailnet ? "tailscale" : kind || "other" };
}

// readPluginStatus reduces the output of "pocket status" to each plugin's state, the words
// for it and its address. It returns null when Pocket did not get to answer.
function readPluginStatus(output) {
  const text = output.replaceAll("\r", "");
  const daemon = /^Tailscale daemon (running|unavailable)$/m.exec(text)?.[1];
  const unit = /^zerotier-one$([\s\S]*)/m.exec(text)?.[1];
  if (!daemon || unit === undefined) return null;
  const off = { state: "off", text: "Off" };
  const running = (prefix) => {
    const address = new RegExp(`^${prefix}\\S* +\\S+ +(\\d+(?:\\.\\d+){3})/`, "m").exec(unit)?.[1];
    return address ? { state: "on", text: "On", address } : { state: "idle", text: "Running, no address" };
  };
  return {
    tailscale: daemon === "running" ? running("tailscale") : off,
    zerotier: /^(not-found|Failed to get unit file state)/m.test(unit) ? { state: "missing", text: "Not installed" }
      : /^active$/m.test(unit) ? running("zt")
      : /^enabled$/m.test(unit) ? { state: "stuck", text: "Enabled, not running" } : off,
  };
}

function renderPlugins(view) {
  if (view.win.isDestroyed()) return;
  const args = [view.target, view.run, view.status].map((value) => JSON.stringify(value) ?? "undefined").join(", ");
  view.win.webContents.executeJavaScript(`show(${args})`).catch(() => {});
}

async function refreshPlugins(view = plugins) {
  if (!view) return;
  const target = await pluginTarget();
  if (target?.id !== view.target?.id) view.status = null;
  view.target = target;
  renderPlugins(view);
}

async function runPlugin(view, action) {
  const run = { action };
  view.run = run;
  const update = (phase, detail) => {
    Object.assign(run, { phase, detail });
    renderPlugins(view);
  };
  update("opening");
  const env = agentEnvironment(process.env);
  let dir, watcher;
  const discard = () => {
    app.off("will-quit", discard);
    watcher?.close();
    if (dir) fs.rmSync(dir, { recursive: true, force: true });
  };
  try {
    dir = fs.mkdtempSync(path.join(env.XDG_RUNTIME_DIR || require("node:os").tmpdir(), "tiinyos-plugin-"));
    app.once("will-quit", discard);
    watcher = fs.watch(dir, { persistent: false }, () => {
      const read = (name) => { try { return fs.readFileSync(path.join(dir, name), "utf8"); } catch { return ""; } };
      const result = read("result");
      if (!result) return;
      const status = action === "status" ? readPluginStatus(read("output")) : null;
      discard();
      view.status = status && { ...status, time: new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) };
      update(status || action !== "status" && result === "0" ? "done" : result === "closed" ? "closed" : "failed");
      void refreshPlugins(view);
    });
    await require("node:util").promisify(childProcess.execFile)("/bin/sh", ["-c",
      '. "$1"; shift; run_in_terminal /bin/sh -c "$@"', "plugins", path.join(INTEGRATIONS, "common", "terminal.sh"),
      PLUGIN_JOB, "plugins", path.join(__dirname, "plugins", "pocket"), action, dir], { env });
    if (run.phase === "opening") update("open");
  } catch (error) {
    discard();
    update("failed", error.stderr?.trim() || error.message);
  }
}

ipcMain.on("tiiny-linux:plugins", (event) => {
  const owner = linuxAgentWindow(event);
  if (!owner?.isFocused()) return;
  if (plugins) {
    plugins.win.focus();
    return;
  }
  const win = openPanel("plugins.html", {}, { parent: owner, width: 560, height: 510, title: "Plugin Store" });
  const view = { win, run: null, status: null };
  plugins = view;
  win.on("closed", () => { plugins = null; });
  win.on("focus", () => void refreshPlugins(view));
  win.webContents.on("did-navigate-in-page", (_event, url) => {
    const action = new URL(url).hash.slice(1);
    if (action === "close") win.close();
    else if (PLUGIN_ACTIONS.has(action) && win.isFocused() && view.run?.phase !== "opening") void runPlugin(view, action);
  });
  void refreshPlugins(view);
});

app.whenReady().then(() => {
  // USB links awaiting administrator approval have no discovery event yet.
  let timer, checking = false, pending = false;
  async function refresh() {
    clearTimeout(timer);
    if (checking) { pending = true; return; }
    checking = true;
    try { await pollSetup(); }
    finally {
      checking = false;
      timer = setTimeout(refresh, pending ? 0 : 30000);
      pending = false;
    }
  }
  require("electron").powerMonitor.on("resume", refresh);
  let delay = 1000;
  function connect() {
    const ws = new WebSocket("ws://127.0.0.1:60000/devices_list/ws");
    ws.onmessage = ({data}) => {
      let event;
      try { event = JSON.parse(data).event; } catch { return; }
      if (event === "heartbeat") { ws.send('{"event":"ping"}'); return; }
      if (!["connection","device_added","device_selected","device_unreachable"].includes(event)) return;
      delay = 1000;
      sendAgentEvent("tiiny-linux:catalog-changed");
      void refresh();
      void refreshPlugins();
    };
    ws.onclose = () => {
      setTimeout(connect, delay);
      delay = Math.min(30000, delay * 2);
    };
  }
  connect();
  timer = setTimeout(refresh, SETUP_POLL_MS);
});
