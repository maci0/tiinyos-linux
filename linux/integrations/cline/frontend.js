// Cline desktop on Linux keeps its UI state in WebKitGTK localStorage
// (SQLite, ItemTable key TEXT / value BLOB of UTF-16 JSON). configure
// makes the Tiiny provider the selected model, the local machine the
// execution target, and marks onboarding done, keeping the previous
// and applied values in TIINY_INSTALL_DIR/frontend-baseline.json. Restore
// keeps later user edits. Run only while Cline is stopped.
"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {randomUUID} = require("node:crypto");
const { DatabaseSync } = require("node:sqlite");

const dataHome = process.env.XDG_DATA_HOME || path.join(os.homedir(), ".local", "share");
const DB = path.join(dataHome, "bot.cline.app", "localstorage", "tauri_localhost_0.localstorage");
const KEYS = ["cline.code.model-selection.v1", "cline.code.execution-target.v1", "cline.code.onboarding.v1"];
const itemTable = "CREATE TABLE IF NOT EXISTS ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB NOT NULL ON CONFLICT FAIL)";
const root = process.env.TIINY_INSTALL_DIR;
const baseline = root && path.join(root, "frontend-baseline.json");

const decode = (blob) => (blob === undefined ? undefined : JSON.parse(Buffer.from(blob).toString("utf16le")));
const encode = (value) => Buffer.from(JSON.stringify(value), "utf16le");
const object = (v) => (v && typeof v === "object" && !Array.isArray(v) ? v : {});

function read(db) {
  const rows = {};
  for (const key of KEYS) {
    const row = db.prepare("SELECT value FROM ItemTable WHERE key = ?").get(key);
    rows[key] = row ? Buffer.from(row.value).toString("hex") : undefined;
  }
  return rows;
}

function put(db, rows) {
  for (const key of KEYS) {
    if (rows[key] === undefined) {
      db.prepare("DELETE FROM ItemTable WHERE key = ?").run(key);
    } else {
      db.prepare("INSERT OR REPLACE INTO ItemTable (key, value) VALUES (?, ?)").run(key, Buffer.from(rows[key], "hex"));
    }
  }
}

function transaction(db, change) {
  db.exec("BEGIN IMMEDIATE");
  try {
    change();
    db.exec("COMMIT");
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
}

function preferences(before, model) {
  const asObject = value => {
    if (value === undefined) return {};
    if (object(value) !== value) throw Error("Unsupported Cline desktop preference format.");
    return value;
  };
  const row = key => asObject(before[key] === undefined ? undefined : decode(Buffer.from(before[key], "hex")));
  const selection = row(KEYS[0]), execution = row(KEYS[1]), onboarding = row(KEYS[2]);
  const legacy = !Object.hasOwn(selection, "lastProvider") && !Object.hasOwn(selection, "lastModelByProvider");
  const choices = legacy ? selection : asObject(selection.lastModelByProvider);
  if (Object.values(choices).some(v => typeof v !== "string")) throw Error("Unsupported Cline desktop model selection.");
  const next = { ...before };
  next[KEYS[0]] = encode({
    ...(legacy ? {} : selection),
    lastProvider: "tiinyos",
    lastModelByProvider: { ...choices, tiinyos: model },
  }).toString("hex");
  next[KEYS[1]] = encode({ ...execution, target: "local" }).toString("hex");
  if (!onboarding.completedAt) {
    next[KEYS[2]] = encode({ ...onboarding, completedAt: new Date().toISOString() }).toString("hex");
  }
  return next;
}

function restorePreference(key, current, applied, before) {
  if (current === applied) return before;
  if (!current || !applied || before === applied) return current;
  const unpack = hex => hex === undefined ? {} : decode(Buffer.from(hex,"hex"));
  let value, prior, installed;
  try { value = unpack(current); prior = unpack(before); installed = unpack(applied); }
  catch { return current; }
  if ([value,prior,installed].some(v => object(v) !== v)) return current;
  let changed = false;
  function restoreField(values, from, to, field) {
    if (!Object.hasOwn(from,field) || values[field] !== from[field] || from[field] === to[field]) return;
    if (Object.hasOwn(to,field)) values[field] = to[field];
    else delete values[field];
    changed = true;
  }
  if (key === KEYS[0]) {
    const choices = !Object.hasOwn(prior,"lastModelByProvider") && !Object.hasOwn(prior,"lastProvider")
      ? prior : object(prior.lastModelByProvider);
    restoreField(value,installed,prior,"lastProvider");
    if (object(value.lastModelByProvider) === value.lastModelByProvider) {
      const hadTiiny = Object.hasOwn(value.lastModelByProvider, "tiinyos");
      restoreField(value.lastModelByProvider, object(installed.lastModelByProvider), choices, "tiinyos");
      if (hadTiiny && !Object.keys(value.lastModelByProvider).length && !Object.hasOwn(prior, "lastModelByProvider")) {
        delete value.lastModelByProvider;
        changed = true;
      }
    }
  } else restoreField(value,installed,prior,key === KEYS[1] ? "target" : "completedAt");
  if (changed && before === undefined && !Object.keys(value).length) return undefined;
  return changed ? encode(value).toString("hex") : current;
}

function writeBaseline(record) {
  const temp = baseline + "." + randomUUID();
  try {
    fs.writeFileSync(temp, JSON.stringify(record) + "\n", {flag:"wx", mode:0o600});
    fs.renameSync(temp, baseline);
  } finally { fs.rmSync(temp, {force:true}); }
}

function readBaseline() {
  const file = fs.lstatSync(baseline, {throwIfNoEntry:false});
  if (!file) return;
  if (!file.isFile() || file.nlink !== 1) throw Error("Unsupported Cline desktop backup location.");
  const record = JSON.parse(fs.readFileSync(baseline, "utf8"));
  const validRows = rows => rows && object(rows) === rows && Object.entries(rows).every(([key, hex]) =>
    KEYS.includes(key) && typeof hex === "string" && hex.length % 2 === 0 && !/[^0-9a-f]/i.test(hex));
  if (!record || typeof record.path !== "string" || !validRows(record.before) ||
      (Object.hasOwn(record, "applied") && !validRows(record.applied)) ||
      (Object.hasOwn(record, "pendingFrom") && !validRows(record.pendingFrom)) ||
      (Object.hasOwn(record, "transaction") && (typeof record.transaction?.id !== "string" || !validRows(record.transaction.before)))) {
    throw Error("Invalid Cline desktop backup.");
  }
  return record;
}

function restoredRows(current, saved, original) {
  const restored = {...current};
  // Old backups recorded neither the applied values nor the generated onboarding timestamp.
  const applied = saved.applied ?? preferences(original, configuredModel());
  for (const key of KEYS) {
    if (!saved.applied && key === KEYS[2]) continue;
    if (saved.pendingFrom && current[key] === saved.pendingFrom[key]) {
      restored[key] = original[key];
    } else {
      restored[key] = restorePreference(key, current[key], applied[key], original[key]);
      if (saved.pendingFrom && restored[key] !== original[key])
        restored[key] = restorePreference(key, restored[key], saved.pendingFrom[key], original[key]);
    }
  }
  return restored;
}

function configuredModel() {
  return JSON.parse(process.env.TIINY_INTEGRATION_CONFIG || "{}").provider?.model || "default";
}

function updateProfile(db, action) {
  const tx = process.env.TIINY_INSTALL_TRANSACTION_ID;
  let written, final;
  transaction(db, () => {
    const saved = readBaseline();
    if (saved && saved.path !== DB) throw Error("The Cline backup belongs to a different desktop profile.");
    if (action === "rollback" && (!tx || saved?.transaction?.id !== tx)) return;
    if (action === "restore" && !saved) return;
    if (action === "configure") db.exec(itemTable);
    const current = read(db);
    const before = saved ? restoredRows(current, saved, saved.before) : current;
    if (action === "restore") {
      put(db, before);
      written = saved;
      return;
    }

    const start = tx && saved?.transaction?.id === tx ? restoredRows(current, saved, saved.transaction.before) : current;
    const applied = action === "rollback" ? start : preferences(current, configuredModel());
    written = {id:randomUUID(), path:DB, before, applied, pendingFrom:current};
    if (tx) written.transaction = {id:tx, before:start};
    writeBaseline(written);
    put(db, applied);
    if (action === "configure" || KEYS.some(key => before[key] !== applied[key])) {
      final = {...written};
      delete final.pendingFrom;
      if (action === "rollback") delete final.transaction;
    }
  });

  if (!written) return;
  // A crash before commit leaves pendingFrom on disk. A later configure owns a new ID.
  transaction(db, () => {
    const latest = readBaseline();
    if (latest?.path !== DB || latest.id !== written.id) return;
    if (final) writeBaseline(final);
    else fs.unlinkSync(baseline);
  });
}

function providerFile(env) {
  const home = env.HOME || os.homedir();
  const config = env.CLINE_DATA_DIR?.trim() || path.join(env.CLINE_DIR?.trim() || path.join(home, ".cline"), "data");
  return path.resolve(home, env.CLINE_PROVIDER_SETTINGS_PATH?.trim() || path.join(config, "settings", "providers.json"));
}

function openPreferences(dir, create) {
  if (create) fs.mkdirSync(dir, {recursive:true, mode:0o700});
  for (const part of ["bot.cline.app", "localstorage"]) {
    dir = path.join(dir, part);
    if (create) {
      try { fs.mkdirSync(dir, {mode:0o700}); } catch (err) { if (err.code !== "EEXIST") throw err; }
    }
    if (!fs.lstatSync(dir, {throwIfNoEntry:false})?.isDirectory()) return;
  }
  const target = path.join(dir, "tauri_localhost_0.localstorage");
  if (create) {
    try { fs.closeSync(fs.openSync(target, "wx", 0o600)); } catch (err) { if (err.code !== "EEXIST") throw err; }
  }
  const existing = fs.lstatSync(target, {throwIfNoEntry:false});
  if (!existing?.isFile() || existing.nlink !== 1) return;
  return new DatabaseSync(target, {timeout:3000});
}

// The CLI provider and desktop onboarding live in separate stores on Linux.
function initializeFromProvider(env, select = false) {
  const home = env.HOME || os.homedir();
  const file = providerFile(env);
  const stat = fs.lstatSync(file, {throwIfNoEntry:false});
  if (!stat?.isFile() || stat.size > 1024 * 1024) return;
  const settings = JSON.parse(fs.readFileSync(file, "utf8"));
  const provider = settings?.providers?.tiinyos?.settings;
  if (settings?.version !== 1 || settings.lastUsedProvider !== "tiinyos" ||
      provider?.provider !== "tiinyos" || typeof provider.apiKey !== "string" || !provider.apiKey.trim() ||
      typeof provider.model !== "string" || !provider.model.trim()) return;

  const db = openPreferences(env.XDG_DATA_HOME || path.join(home, ".local/share"), true);
  if (!db) return;
  try {
    let initialized = false;
    transaction(db, () => {
      db.exec(itemTable);
      const before = read(db);
      const value = key => before[key] && decode(Buffer.from(before[key], "hex"));
      const selection = value(KEYS[0]), execution = value(KEYS[1]), onboarding = value(KEYS[2]);
      if ([selection, selection?.lastModelByProvider, execution, onboarding].some(v => v !== undefined && object(v) !== v)) return;
      if (!select && (onboarding?.completedAt || selection?.lastProvider && selection.lastProvider !== "tiinyos" ||
          execution?.target && execution.target !== "local")) return;
      const model = select ? provider.model : selection?.lastModelByProvider?.tiinyos || selection?.tiinyos || provider.model;
      if (typeof model === "string") {
        put(db, preferences(before, model));
        initialized = true;
      }
    });
    return initialized;
  } finally { db.close(); }
}

module.exports = {initializeFromProvider, providerFile};

if (require.main === module) {
  if (!root) throw new Error("TIINY_INSTALL_DIR is required");
  const action = process.argv[2];
  if (action === "status") process.exit(fs.existsSync(DB) ? 0 : 1);
  if (!["configure", "restore", "rollback"].includes(action)) throw new Error(`unknown action ${action}`);
  if (action !== "configure" && !fs.existsSync(DB)) process.exit(0);
  const db = openPreferences(dataHome, action === "configure");
  if (!db) throw Error("Unsupported Cline desktop storage location.");
  try { updateProfile(db, action); } finally { db.close(); }
}
