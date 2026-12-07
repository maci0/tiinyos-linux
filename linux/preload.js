// Runs in the main process before the packaged TiinyOS bundle.
//
// On Linux, Windows auto-launch, registry PC ID, and AppImage-only updater installation
// throw before the Windows/macOS bundle shows the UI. Use the bundle's existing failure
// paths (false, "absent", or a caught error) without spawning powershell, reg, or
// cscript.
"use strict";

const childProcess = require("node:child_process");
const realExecFile = childProcess.execFile;
const realExecFileSync = childProcess.execFileSync;
const realSpawn = childProcess.spawn;

const blocked = new Set([
  "powershell.exe",
  "powershell",
  "pwsh.exe",
  "pwsh",
  "cscript.exe",
  "cscript",
  "wscript.exe",
  "wscript",
  "reg.exe",
  "reg",
  "schtasks.exe",
  "schtasks",
  "wmic.exe",
  "wmic",
  "netsh.exe",
  "netsh",
]);

function baseName(file) {
  const text = String(file || "");
  const parts = text.split(/[\\/]/);
  return parts[parts.length - 1].toLowerCase();
}

function blockedError(file) {
  const error = new Error("linux port: " + baseName(file) + " is not available");
  error.code = "ENOENT";
  return error;
}

function execFile(file, args, options, callback) {
  if (typeof args === "function") {
    callback = args;
    args = [];
    options = {};
  } else if (typeof options === "function") {
    callback = options;
    options = {};
  }
  if (blocked.has(baseName(file))) {
    const error = blockedError(file);
    if (typeof callback === "function") {
      process.nextTick(callback, error, "", "");
      return undefined;
    }
    return realExecFile(file, args, options, callback);
  }
  return realExecFile(file, args, options, callback);
}

function execFileSync(file, args, options) {
  if (blocked.has(baseName(file))) {
    throw blockedError(file);
  }
  return realExecFileSync(file, args, options);
}

function spawn(file, args, options) {
  if (blocked.has(baseName(file))) {
    const child = realSpawn("/bin/false", [], { stdio: "ignore" });
    const error = blockedError(file);
    process.nextTick(() => child.emit("error", error));
    return child;
  }
  return realSpawn(file, args, options);
}

childProcess.execFile = execFile;
childProcess.execFileSync = execFileSync;
childProcess.spawn = spawn;
