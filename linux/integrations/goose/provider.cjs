const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {createHash} = require("node:crypto");

function optional(read) {
  try { return read(); }
  catch (error) { if (error.code !== "ENOENT" && error.code !== "ESRCH") throw error; }
}

function prepareGoose(env, connection) {
  const profile = path.join(env.XDG_CONFIG_HOME || path.join(env.HOME || os.homedir(), ".config"), "Goose");
  let settings;
  try { settings = optional(() => JSON.parse(fs.readFileSync(path.join(profile, "settings.json"), "utf8"))); }
  catch { throw Error("Goose settings could not be read. Check settings.json in the Goose profile and try again."); }
  if (settings?.externalGoosed?.enabled && settings.externalGoosed.url)
    throw Error("Goose is using an external backend. Select its local backend before opening it with Tiiny.");

  // A second Goose process forwards Open to its existing window without forwarding the environment.
  const marker = "--tiiny-model-connection=" + createHash("sha256")
    .update(connection.endpoint).update("\0").update(connection.apiKey).digest("hex");
  const owner = optional(() => fs.readlinkSync(path.join(profile, "SingletonLock")));
  if (owner) {
    const match = /^(.*)-(\d+)$/.exec(owner);
    if (match?.[1] === os.hostname()) {
      const args = optional(() => fs.readFileSync("/proc/" + match[2] + "/cmdline", "utf8"));
      // Goose can flatten its argv into a space-separated process title.
      if (args && !args.split(/[\0 ]+/).includes(marker))
        throw Error("Quit the open Goose window, then select Open again to use this Tiiny connection.");
    }
  }
  delete env.GOOSE_EXTERNAL_BACKEND;
  delete env.OPENAI_CUSTOM_HEADERS;
  Object.assign(env, {
    GOOSE_PROVIDER:"openai", GOOSE_MODEL:"default", GOOSE_CONTEXT_LIMIT:"131072",
    OPENAI_HOST:connection.endpoint.replace(/\/v1\/?$/, ""), OPENAI_BASE_PATH:"v1/chat/completions",
    OPENAI_BASE_URL:connection.endpoint, OPENAI_API_KEY:connection.apiKey,
  });
  return marker;
}

module.exports = {prepareGoose};
