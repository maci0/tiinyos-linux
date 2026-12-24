"use strict";
// Writes ~/.decepticon/.env so Decepticon runs against the connected Tiiny
// workspace model through its "Custom OpenAI-compatible endpoint" provider,
// matching what `decepticon onboard` writes for that choice. Decepticon has no
// non-interactive onboard, and `decepticon start` refuses the shipped fallback
// secrets, so the connection is applied by generating a complete .env here.
//
// shortcut: env.example, the secret shapes, and the custom-openai routing are
// pinned to catalog v2.2.2. Its LiteLLM container was tested with this .env, the
// full agent stack was not; re-check when the Decepticon pin moves.
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");

// Set once by this provider so a later Open may refresh the endpoint without
// clobbering a .env the user wrote themselves with `decepticon onboard`.
const MANAGED_MARKER = ".tiiny-managed";
const TEMPLATE = path.join(__dirname, "env.example");

function decepticonHome() {
  return process.env.DECEPTICON_HOME || path.join(os.homedir(), ".decepticon");
}

function parseEnvLine(line) {
  const idx = line.indexOf("=");
  if (idx < 1) return undefined;
  let val = line.slice(idx + 1).trim();
  if (val.length >= 2 && ((val[0] === '"' && val.endsWith('"')) || (val[0] === "'" && val.endsWith("'"))))
    val = val.slice(1, -1);
  return [line.slice(0, idx).trim(), val];
}

function parseEnv(text) {
  const env = {};
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const parsed = parseEnvLine(line);
    if (parsed) env[parsed[0]] = parsed[1];
  }
  return env;
}

// Port of the launcher's writeEnvFromString: overlay values onto the template,
// replacing the first matching active or commented "KEY=" line and appending
// any value with no template line. Keeps every upstream default and comment.
function renderEnv(template, values) {
  const consumed = new Set();
  const out = template.split("\n").map(line => {
    const trimmed = line.trim();
    if (trimmed === "") return line;
    if (trimmed.startsWith("#")) {
      const parsed = parseEnvLine(trimmed.replace(/^#\s*/, ""));
      if (parsed && Object.hasOwn(values, parsed[0])) {
        consumed.add(parsed[0]);
        return parsed[0] + "=" + values[parsed[0]];
      }
      return line;
    }
    const parsed = parseEnvLine(trimmed);
    if (parsed && Object.hasOwn(values, parsed[0])) {
      consumed.add(parsed[0]);
      return parsed[0] + "=" + values[parsed[0]];
    }
    return line;
  });
  for (const [key, val] of Object.entries(values))
    if (!consumed.has(key)) out.push(key + "=" + val);
  return out.join("\n");
}

// In a container, a loopback host resolves to the container itself. The PC
// service answers host.docker.internal while Decepticon holds a grant.
function containerBase(endpoint) {
  try {
    const url = new URL(endpoint);
    if (["localhost", "127.0.0.1", "::1"].includes(url.hostname)) url.hostname = "host.docker.internal";
    return url.toString();
  } catch {
    return endpoint;
  }
}

function secret(prefix, bytes) {
  return prefix + crypto.randomBytes(bytes).toString("hex");
}

function configure(endpoint, apiKey) {
  const home = decepticonHome();
  const envPath = path.join(home, ".env");
  const marker = path.join(home, MANAGED_MARKER);
  let existing = {};
  if (fs.existsSync(envPath)) {
    if (!fs.existsSync(marker)) return false; // a manual onboard owns this install
    existing = parseEnv(fs.readFileSync(envPath, "utf8"));
  }
  // Reuse existing service secrets: rotating them orphans the Postgres volume
  // and breaks LiteLLM auth on an already-initialized install.
  const values = {
    LITELLM_MASTER_KEY: existing.LITELLM_MASTER_KEY || secret("sk-", 32),
    LITELLM_SALT_KEY: existing.LITELLM_SALT_KEY || secret("sk-", 32),
    POSTGRES_PASSWORD: existing.POSTGRES_PASSWORD || secret("", 24),
    NEO4J_PASSWORD: existing.NEO4J_PASSWORD || secret("", 32),
    DECEPTICON_MODEL_PROFILE: existing.DECEPTICON_MODEL_PROFILE || "eco",
    DECEPTICON_LANGUAGE: existing.DECEPTICON_LANGUAGE || "en",
    DECEPTICON_TELEMETRY: existing.DECEPTICON_TELEMETRY || "off",
    DECEPTICON_AUTH_PRIORITY: "custom_openai_api",
    DECEPTICON_AUTH_CLAUDE_CODE: "false",
    DECEPTICON_AUTH_CHATGPT: "false",
    DECEPTICON_AUTH_GEMINI: "false",
    DECEPTICON_AUTH_GROK: "false",
    DECEPTICON_AUTH_COPILOT: "false",
    DECEPTICON_AUTH_PERPLEXITY: "false",
    CUSTOM_OPENAI_API_BASE: containerBase(endpoint),
    CUSTOM_OPENAI_API_KEY: apiKey,
    CUSTOM_OPENAI_MODEL: "default",
    // Agents request this route, but the proxy only registers models listed here.
    DECEPTICON_LITELLM_MODELS: "custom/default",
  };
  const body = renderEnv(fs.readFileSync(TEMPLATE, "utf8"), values);
  fs.mkdirSync(home, { recursive: true });
  const tmp = path.join(home, ".env.tmp-" + process.pid);
  fs.writeFileSync(tmp, body, { mode: 0o600 });
  fs.renameSync(tmp, envPath);
  fs.writeFileSync(marker, "", { mode: 0o600 });
  return true;
}

if (require.main === module) {
  const action = process.argv[2];
  if (action !== "configure") {
    process.stderr.write("usage: provider.cjs configure\n");
    process.exit(2);
  }
  // Secrets stay in the environment, never argv (visible in the process table).
  const endpoint = process.env.TIINY_CLI_MODEL_ENDPOINT;
  const apiKey = process.env.TIINY_CLI_MODEL_KEY;
  if (!endpoint || !apiKey) {
    process.stderr.write("decepticon provider: missing model connection\n");
    process.exit(1);
  }
  configure(endpoint, apiKey);
}

module.exports = { configure, containerBase, renderEnv, parseEnv, decepticonHome };
