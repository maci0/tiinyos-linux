#!/usr/bin/env node
// Regenerate the Agent Store pictures in docs/img from the shipped renderer.
// Usage: TIINY_TEST_ASAR=/path/to/app.asar node pack/screenshots.js [OUTPUT_DIR]
"use strict";

const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const run = require("node:util").promisify(require("node:child_process").execFile);
const bundleAsset = require("../linux/bundle-asset");
const store = require("../linux/agent-store");

const root = path.join(__dirname, "..");
const out = path.resolve(process.argv[2] || path.join(root, "docs/img"));
const asar = process.env.TIINY_TEST_ASAR;
if (!asar) throw Error("Set TIINY_TEST_ASAR to the desktop's app.asar");
const SHOTS = [
  {name: "agent-store", width: 1280, height: 860, theme: "light"},
  {name: "agent-store-dark", width: 1280, height: 860, theme: "dark"},
  {name: "gauntlet", width: 1080, height: 760, theme: "light", agent: "Gauntlet"},
  {name: "microagent", width: 1080, height: 760, theme: "light", agent: "Microagent"},
];

const bytes = fs.readFileSync(asar);
const header = JSON.parse(bytes.toString("utf8", 16, 16 + bytes.readUInt32LE(12)));
const files = header.files.dist.files.renderer.files.assets.files;
function content(file) {
  const start = 8 + bytes.readUInt32LE(4) + Number(file.offset);
  return bytes.subarray(start, start + file.size);
}
function chunk(stem, candidates = Object.keys(files)) {
  const name = bundleAsset(candidates, stem);
  if (!name) throw Error("Missing or ambiguous bundle asset " + stem);
  return name;
}

async function mount(names, shot) {
  const [{AgentStoreEntry}, {tn: dom, d: Notifications}, {n: react}] = await Promise.all([
    import("/linux-store.js"), import("/" + names.styles), import("/" + names.react)]);
  const catalog = await (await fetch("/catalog")).json();
  window.tiinyLinuxInventory = async () => [];
  // Headless captures never scroll, so load every banner at once.
  window.IntersectionObserver = undefined;
  const api = {
    platform: "linux",
    getAppInfo: async () => ({ok: true, value: {platform: "linux", nativeArchitecture: "x64"}}),
    agentCatalog: {read: async () => ({ok: true, value: catalog}), onVisibilityChanged: () => () => {}, cancel: async () => {}},
    // Unavailable live artwork leaves the bundled icons and banners in place.
    agentArtwork: {read: async () => ({ok: false, error: "unavailable"}), cancel: async () => {}},
    openAgentModelPanel: async () => ({ok: true}),
  };
  const host = document.getElementById("fixture");
  const h = react().createElement;
  dom().createRoot(host).render(h(Notifications, null, h(AgentStoreEntry, {
    api, entry: {page: "workspace", phase: "idle", authorityGeneration: 1, targetGeneration: 1}, reducedMotion: true})));
  async function until(read) {
    for (let tries = 0; tries < 300; tries++) {
      const value = read();
      if (value) return value;
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    throw Error("Timed out: " + (host.querySelector(".agent-store-promotion-track")?.outerHTML ?? host.textContent).slice(0, 1500));
  }
  if (shot.agent) {
    (await until(() => host.querySelector(`.agent-store-card[aria-label="${shot.agent}"]`))).click();
    await until(() => host.querySelector(".agent-store-detail .agent-store-preview img")?.naturalWidth);
    document.activeElement?.blur();
  } else {
    await until(() => host.querySelectorAll(".agent-store-card").length > 15);
    await until(() => [...host.querySelectorAll(".agent-store-promotion-track .agent-artwork")].every(slide =>
      slide.querySelector("img")?.naturalWidth || slide.style.backgroundImage));
  }
  await until(() => [...host.querySelectorAll("img")].filter(image => image.getBoundingClientRect().top < innerHeight)
    .every(image => image.complete));
}

async function main() {
  const {stdout} = await run("go", ["run", ".", "-print-store-catalog"], {cwd: path.join(root, "pcsvr")});
  const raw = JSON.parse(stdout);
  const source = content(header.files.dist.files.main.files["index.js"]).toString();
  const catalog = new Function(source.slice(source.indexOf("function nativeAgentCatalogIdentity(value)"),
    source.indexOf("// ../../packages/platform/src/index.ts")) + ";return parseAgentCatalog;")()(raw);
  const names = {
    store: chunk("agent-store-entry"), artwork: chunk("agent-artwork-source"), react: chunk("jsx-runtime"),
    styles: chunk("styles", Object.keys(files).filter(name => /^styles-.*\.js$/.test(name) && / as tn\b/.test(content(files[name]).toString()))),
  };
  const patched = {
    "linux-store.js": store.adaptStore(content(files[names.store]).toString(), store.getReleases(catalog.apps), catalog.promotions),
    [names.artwork]: store.adaptCatalogController(store.adaptStoreArtwork(content(files[names.artwork]).toString(), raw)),
  };
  const sheets = Object.keys(files).filter(name => name.endsWith(".css")).map(name => `<link rel="stylesheet" href="/${name}">`).join("");
  const pending = new Map();
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://localhost");
    const file = url.pathname.slice(1);
    const image = store.bundledAssetPath(url.pathname);
    if (image && fs.existsSync(image)) return res.end(fs.readFileSync(image));
    if (file === "wait") return void pending.get(url.search).promise.then(() => res.writeHead(204).end());
    if (file === "ready") { pending.get(url.search).resolve(); return res.writeHead(204).end(); }
    if (file === "catalog") return res.end(JSON.stringify(catalog));
    if (file.startsWith("shot/")) {
      const shot = SHOTS.find(row => row.name === file.slice(5));
      res.setHeader("Content-Type", "text/html; charset=utf-8");
      // The renderer's variables, fonts included, live on .tiiny-theme.
      return res.end(`<!doctype html><html lang="en">${sheets}<style>#root{display:none}body{background:${shot.theme === "dark" ? "#1a1a1a" : "#fdfdfd"}}html,body,.tiiny-theme,#fixture{height:100%;margin:0}</style>
<div id="root" hidden></div><div class="tiiny-theme desktop-shell" data-theme="${shot.theme}" style="display:block;--ui-accent:#08f"><div id="fixture"></div></div>
<img hidden src="/wait?${shot.name}"><script type="module">(${mount})(${JSON.stringify(names)}, ${JSON.stringify(shot)})
.catch(error => { document.body.textContent = error.message; }).finally(() => fetch("/ready?${shot.name}"))</script>`);
    }
    if (patched[file] || Object.hasOwn(files, file)) {
      res.setHeader("Content-Type", file.endsWith(".js") ? "text/javascript" : file.endsWith(".css") ? "text/css" :
        file.endsWith(".svg") ? "image/svg+xml" : "application/octet-stream");
      return res.end(patched[file] || content(files[file]));
    }
    res.writeHead(404).end();
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-screenshots-"));
  try {
    await Promise.all(SHOTS.map(shot => {
      pending.set("?" + shot.name, Promise.withResolvers());
      return run(process.env.CHROMIUM || "chromium", ["--headless", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
        "--user-data-dir=" + path.join(profile, shot.name), `--window-size=${shot.width},${shot.height}`,
        "--force-device-scale-factor=2", "--screenshot=" + path.join(out, shot.name + ".png"),
        `http://127.0.0.1:${server.address().port}/shot/${shot.name}`], {timeout: 60000});
    }));
  } finally {
    server.close();
    fs.rmSync(profile, {recursive: true, force: true});
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
