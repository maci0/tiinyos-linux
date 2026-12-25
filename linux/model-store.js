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

function load(publish = () => {}) {
  const config = process.env.TIINY_USER_XDG_CONFIG_HOME || path.join(os.homedir(), ".config");
  const user = process.env.TIINY_MODEL_STORE || path.join(config, "tiinyos", "model-store.json");
  const models = new Map(), overrides = new Map();
  const refreshed = require("./store-refresh").cached()?.models;
  for (const [file, source] of [[path.join(__dirname, "model-store.json"), "linux"], [null, "linux"], [user, "personal"]]) {
    if (!file && !refreshed) continue;
    try {
      const overlay = file ? read(file) : refreshed;
      for (const row of overlay.models || []) models.set(row.id, {row, source});
      for (const row of overlay.overrides || []) overrides.set(row.id, {row, source});
    } catch (err) {
      if (err.code !== "ENOENT" || process.env.TIINY_MODEL_STORE)
        console.warn("Ignoring Model Store overlay", file, err instanceof SyntaxError ? "Invalid JSON" : err.message);
    }
  }
  if (!models.size && !overrides.size) return;
  return (raw, decode) => {
    const rows = Array.isArray(raw) ? raw : raw?.data ?? raw?.models;
    if (!Array.isArray(rows)) return;
    const ids = new Set(), sources = new Map();
    const merged = rows.map(row => {
      for (const id of [row.id, row.model_id, row.fullname, row.hf_repo_id]) ids.add(id);
      if (Array.isArray(row.tags)) for (const tag of row.tags) ids.add(tag?.id);
      const edit = overrides.get(row.id);
      if (!edit) return row;
      const patch = edit.row;
      sources.set(row.id, edit.source + "-edit");
      const next = {...row, ...patch};
      if (patch.description) delete next.desc;
      if (patch.model_task) delete next.modeltask;
      return next;
    });
    for (const {row, source} of models.values()) {
      if (ids.has(row.id) || (row.hf_repo_id && ids.has(row.hf_repo_id))) continue;
      merged.push({...row, fullname:row.id});
      sources.set(row.id, source);
    }
    const result = Array.isArray(raw) ? merged : {...raw, [Object.hasOwn(raw, "data") ? "data" : "models"]:merged};
    const canonical = decode(result);
    publish(canonical ? [...sources] : []);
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

// Runs in the desktop renderer. Use the same directory row on both surfaces.
function linuxModelBadge(row) {
  if (!row || row.imported) return null;
  const id = row.identities?.find(identity => identity.role === "group")?.value;
  const source = id && window.tiinyLinuxModelSource?.(id);
  const label = {
    linux:"TiinyOS Linux", personal:"Personal",
    "linux-edit":"Tiiny, Linux edit", "personal-edit":"Tiiny, personal edit",
  }[source] || "Tiiny";
  return Y.jsx("span", {
    "data-linux-model-source":source || "upstream", title:"Listing source: " + label,
    style:{flexShrink:0,marginInlineStart:4,whiteSpace:"nowrap",fontSize:11,fontWeight:500,lineHeight:"18px",borderRadius:6,padding:"0 6px",
      color:source ? "light-dark(#24495a, #b9d4e0)" : "var(--ui-secondary)",
      background:source ? "light-dark(#41687a24, #9dbccb33)" : "var(--ui-hover)"},
    children:label,
  });
}

// The row title is already a flex row. The detail heading is a column, so its name and
// badge need a row of their own.
function adaptBadges(source) {
  const heading = "(0,Y.jsx)(`h2`,{id:j,children:dx(t)})";
  for (const [before, after] of [
    ["{className:`model-store-row-name`,children:o})", "{className:`model-store-row-name`,children:o}),linuxModelBadge((f)?.data)"],
    [heading, '(0,Y.jsxs)("div",{style:{display:"flex",alignItems:"center",gap:4,minWidth:0,maxWidth:"100%"},children:[' +
      heading + ",linuxModelBadge((t.kind===`discover`?t.row:n)?.data)]})"],
  ]) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS Model Store heading");
    source = source.replace(before, () => after);
  }
  return source + "\n" + linuxModelBadge.toString();
}
module.exports.adaptBadges = adaptBadges;
