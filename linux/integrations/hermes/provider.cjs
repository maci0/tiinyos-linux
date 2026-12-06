// The packaged publisher driver owns individual YAML fields and restores user edits on uninstall.
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const {hermesHome, run} = require("./hermes-config.cjs");

function configure(action, directory) {
  if (action !== "configure" && action !== "uninstall") throw Error("Unknown provider action");
  if (action === "configure" && !(process.env.TIINY_CLI_MODEL_KEY && process.env.TIINY_CLI_MODEL_ENDPOINT))
    throw Error("Missing model connection");
  const receipt = path.join(directory, "hermes-provider-home.json");
  const attempt = path.join(directory, "hermes-config-attempt.json");
  const home = hermesHome();
  const previous = fs.existsSync(receipt) && JSON.parse(fs.readFileSync(receipt, "utf8"));
  process.env.TIINY_INSTALL_DIR = directory;
  process.env.TIINY_INSTALL_TRANSACTION_ID = "linux-open";
  if (previous) {
    if (typeof previous !== "string" || !path.isAbsolute(previous)) throw Error("Invalid profile receipt");
    process.env.HERMES_HOME = previous;
    if (fs.existsSync(attempt)) run("rollback-attempt");
    if (previous !== home || action === "uninstall") {
      run("rollback");
      fs.unlinkSync(receipt);
    }
  }
  if (action === "uninstall") return;
  process.env.HERMES_HOME = home;
  if (home !== previous) {
    const temporary = receipt + "." + crypto.randomUUID();
    try {
      fs.writeFileSync(temporary, JSON.stringify(home), {flag:"wx",mode:0o600});
      fs.renameSync(temporary, receipt);
    } finally { fs.rmSync(temporary, {force:true}); }
  }
  process.env.TIINY_AUTH_KEY = process.env.TIINY_CLI_MODEL_KEY;
  process.env.TIINY_INTEGRATION_CONFIG = JSON.stringify({provider:{
    base_url:process.env.TIINY_CLI_MODEL_ENDPOINT, model:"default", context_window:131072,
  }});
  try {
    run("configure");
    fs.unlinkSync(attempt);
  } catch (error) {
    if (fs.existsSync(attempt)) run("rollback-attempt");
    throw error;
  }
}
try { configure(process.argv[2], process.argv[3]); }
catch {
  console.error("Could not update the Hermes model provider. Check the Hermes profile and try again.");
  process.exitCode = 1;
}
