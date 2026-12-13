"use strict";

const fs = require("node:fs");
const path = require("node:path");
const bundled = require("./agent-details.json");
const file = () => path.join(process.env.TIINY_DATA_DIR, "store-overlays.json");

function validate({agents, models}) {
  require("./model-store.js").validate(models);
  if (!agents || Array.isArray(agents) || typeof agents !== "object" || !Object.keys(agents).length)
    throw Error("Invalid Agent Store catalog");
  // Only copy display text for installers shipped with this launcher.
  const details = {...bundled};
  for (const [key, base] of Object.entries(bundled)) {
    const entry = agents[key];
    if (!entry) continue;
    const {description, type, version, platform} = entry;
    const releaseNotes = platform?.releaseNotes;
    if (![description, type, version, releaseNotes].every(s => typeof s === "string" && s.trim() && s.length <= 65536))
      throw Error("Invalid Agent Store entry " + key);
    if (version === base.version)
      details[key] = {...base, description, type, platform:{...base.platform, releaseNotes}};
  }
  return {agents:details, models};
}

function cached() {
  if (!process.env.TIINY_DATA_DIR) return;
  try {
    return validate(JSON.parse(fs.readFileSync(file(), "utf8")));
  } catch (error) {
    if (error.code !== "ENOENT") console.warn("Ignoring store refresh:", error.message);
  }
}

async function download(name) {
  const url = "https://raw.githubusercontent.com/maci0/tiinyos-linux/main/linux/" + name + ".json";
  const response = await fetch(url, {signal:AbortSignal.timeout(20000), redirect:"error"});
  if (!response.ok) throw Error(name + " returned HTTP " + response.status);
  const chunks = [];
  let size = 0;
  for await (const chunk of response.body) {
    size += chunk.length;
    if (size > 1048576) throw Error(name + " exceeds 1 MiB");
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString());
}

async function refresh(get = download) {
  const [agents, models] = await Promise.all([get("agent-details"), get("model-store")]);
  validate({agents, models});
  const target = file();
  const temp = target + "." + process.pid;
  fs.writeFileSync(temp, JSON.stringify({agents, models}), {flag:"wx", mode:0o600});
  try { fs.renameSync(temp, target); }
  finally { fs.rmSync(temp, {force:true}); }
}

module.exports = {cached, refresh};
if (require.main === module) refresh().then(() => {
  console.log("Agent and Model Store overlays refreshed. Restart TiinyOS to apply.");
}).catch(error => {
  console.error("Store refresh failed:", error.message);
  process.exitCode = 1;
});
