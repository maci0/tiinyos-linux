"use strict";

const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");

const limits = new Map([
  ["id", 192], ["name", 256], ["type", 128], ["model_task", 128], ["description", 65536],
  ["params", 256], ["size", 256], ["version_label", 256], ["input", 256], ["output", 256],
  ["context", 256], ["context_window", 256], ["image_size", 256], ["hf_repo_id", 256],
]);

function validate(value) {
  if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).some(k => !["models", "overrides"].includes(k)))
    throw Error("Expected an object with models or overrides");
  for (const key of ["models", "overrides"]) {
    if (!Object.hasOwn(value, key)) continue;
    const rows = value[key];
    if (!Array.isArray(rows) || rows.length > 256) throw Error(key + " must be an array of up to 256 entries");
    const seen = new Set();
    for (const [index, row] of rows.entries()) {
      const at = key + "[" + index + "]";
      if (!row || typeof row.id !== "string" || !row.id.trim() || row.id !== row.id.trim() || seen.has(row.id))
        throw Error(at + " needs a unique id");
      seen.add(row.id);
      if (key === "models" && (!row.name || !row.type)) throw Error(at + " needs name and type");
      for (const [field, input] of Object.entries(row)) {
        if (["supported", "capabilities"].includes(field) && Array.isArray(input) && input.length <= 32 &&
            input.every(item => typeof item === "string" && item.trim() && item.length <= 128 && !/[\x00-\x1f\x7f]/.test(item))) continue;
        if (field === "description" && typeof input === "string" && Buffer.byteLength(input) > limits.get(field)) throw Error(at + " description too long");
        if (field === "context_window" && Number.isSafeInteger(input) && input > 0) continue;
        if (!limits.has(field) || typeof input !== "string" || !input.trim() || input.length > limits.get(field) ||
            (field === "description" ? /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/ : /[\x00-\x1f\x7f]/).test(input))
          throw Error(at + " invalid field " + field);
      }
    }
  }
  return value;
}

function read(file) {
  const fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NONBLOCK);
  try {
    const stat = fs.fstatSync(fd);
    if (!stat.isFile() || stat.size > 1024 * 1024) throw Error("Expected a JSON file of at most 1 MiB");
    const bytes = Buffer.alloc(stat.size);
    if (fs.readSync(fd, bytes) !== stat.size) throw Error("Incomplete file");
    return validate(JSON.parse(bytes.toString("utf8")));
  } finally { fs.closeSync(fd); }
}

function load() {
  const config = process.env.TIINY_USER_XDG_CONFIG_HOME || path.join(os.homedir(), ".config");
  const user = process.env.TIINY_MODEL_STORE || path.join(config, "tiinyos", "model-store.json");
  const models = new Map(), overrides = new Map();
  for (const file of [path.join(__dirname, "model-store.json"), user]) {
    try {
      const overlay = read(file);
      for (const row of overlay.models || []) models.set(row.id, row);
      for (const row of overlay.overrides || []) overrides.set(row.id, row);
    } catch (err) {
      if (err.code !== "ENOENT" || process.env.TIINY_MODEL_STORE)
        console.warn("Ignoring Model Store overlay", file, err instanceof SyntaxError ? "Invalid JSON" : err.message);
    }
  }
  if (!models.size && !overrides.size) return;
  return (raw, decode) => {
    const rows = Array.isArray(raw) ? raw : raw?.data ?? raw?.models;
    if (!Array.isArray(rows)) return;
    const ids = new Set();
    const merged = rows.map(row => {
      for (const id of [row.id, row.model_id, row.fullname]) ids.add(id);
      if (Array.isArray(row.tags)) for (const tag of row.tags) ids.add(tag?.id);
      const patch = overrides.get(row.id);
      if (!patch) return row;
      const next = {...row, ...patch};
      if (patch.description) delete next.desc;
      if (patch.model_task) delete next.modeltask;
      return next;
    });
    for (const row of models.values()) {
      if (!ids.has(row.id)) merged.push(row);
    }
    const result = Array.isArray(raw) ? merged : {...raw, [Object.hasOwn(raw, "data") ? "data" : "models"]:merged};
    const canonical = decode(result);
    if (canonical) return {raw:result, canonical};
    console.warn("Model Store overlay exceeds desktop limits. Using the original directory.");
  };
}

// Patch only the Store read. Device inventory and download admission stay authoritative.
function adapt(source) {
  const marker = "const canonical = decodeDesktopStoreDirectory(raw);";
  const start = "const raw = await transport.storeDirectory(session, signal, storeReadTimeoutMs);";
  if (source.split(marker).length !== 2 || source.split(start).length !== 2)
    throw Error("Unrecognized TiinyOS Model Store directory");
  return source.replace(start, start.replace("const", "let")).replace(marker, `let canonical = decodeDesktopStoreDirectory(raw);
    if (canonical && module.linuxModelStore) {
      const merged = module.linuxModelStore(raw, decodeDesktopStoreDirectory);
      if (merged) ({raw, canonical} = merged);
    }`);
}

module.exports = {adapt, load, read, validate};
