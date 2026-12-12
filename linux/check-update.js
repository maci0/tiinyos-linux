"use strict";

// Parse adapted chunks in the staging directory without running vendor code.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const store = require("./agent-store");
const workspace = require("./workspace-reads");
const bundleAsset = require("./bundle-asset");
const asar = process.argv[2];
const read = file => fs.readFileSync(path.join(asar, file), "utf8");
// Distinguish patch mismatches from a missing runtime or a failed filesystem operation.
process.on("uncaughtException", error => {
  console.error(error.message);
  process.exitCode = error instanceof SyntaxError || /^(Unsupported desktop entry|Cannot identify|Unrecognized TiinyOS)/.test(error.message) ? 42 : 1;
});
const entry = JSON.parse(read("package.json")).main;
if (entry !== "dist/main/index.js") throw Error("Unsupported desktop entry " + entry);

function chunk(dir, stem) {
  const name = bundleAsset(fs.readdirSync(path.join(asar, dir)), stem);
  if (!name) throw Error("Cannot identify " + stem);
  return read(path.join(dir, name));
}

let main = store.adaptWebDownloads(read(entry));
main = store.prepareStorePreload(asar, main);
main = store.adaptCatalogDisplay(main, path.join(__dirname, "store-catalog.json"));
main = store.adaptSidebarPreferences(main);
main = store.adaptCliModel(main);
new vm.Script(require("./model-store.js").adapt(workspace.adaptWorkspaceReads(main)), {filename:entry});
new vm.Script(fs.readFileSync(path.join(path.dirname(asar), "linux-store-preload.js"), "utf8"));
new vm.Script(store.adaptStoreGateway(chunk("dist/main", "vault-legacy-stream-types")));
for (const [stem, adapt] of Object.entries(bundleAsset.rendererAdapters(() => []))) {
  new vm.SourceTextModule(adapt(chunk("dist/renderer/assets", stem)), {identifier:stem});
}
