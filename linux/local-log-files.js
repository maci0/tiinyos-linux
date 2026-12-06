"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { O_APPEND, O_CREAT, O_DIRECTORY, O_EXCL, O_NOFOLLOW, O_NONBLOCK, O_RDONLY, O_WRONLY } = fs.constants;
const uid = BigInt(process.getuid());
const limits = Object.freeze({
  "appearance.json": 512,
  "entry-state.json": 262144,
  "workspace-bounds.json": 512,
});
const logName = /^tiiny-log-\d{13}-[a-f0-9]{32}\.jsonl$/;

function stat(file) {
  return fs.lstatSync(file, { bigint: true, throwIfNoEntry: false });
}

function ownedFile(info) {
  return info?.isFile() && info.uid === uid && info.nlink === 1n && (info.mode & 0o022n) === 0n;
}

function identity(info) {
  return [info.dev, info.ino, info.ctimeNs, info.mtimeNs, info.size].map((n) => n.toString(16)).join(":");
}

function withDirectory(directory, operation) {
  const open = typeof directory === "string";
  const fd = open ? fs.openSync(directory, O_RDONLY | O_DIRECTORY | O_NOFOLLOW) : directory;
  try {
    const info = fs.fstatSync(fd, { bigint: true });
    if (!info.isDirectory() || info.uid !== uid || (info.mode & 0o077n) !== 0n) {
      throw new Error("Unsafe TiinyOS data directory");
    }
    return operation(`/proc/self/fd/${fd}`, { kind: "root", token: `${info.dev.toString(16)}:${info.ino.toString(16)}` }, fd);
  } finally {
    if (open) fs.closeSync(fd);
  }
}

function readState(file, limit) {
  const before = stat(file);
  if (!before) return { kind: "missing", identity: { kind: "absent" } };
  if (!ownedFile(before)) return { kind: "unsafe" };
  if (before.size > limit) return { kind: "oversized" };
  const fd = fs.openSync(file, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
  try {
    const token = identity(before);
    const current = () => fs.fstatSync(fd, { bigint: true });
    if (identity(current()) !== token) return { kind: "unsafe" };
    const data = Buffer.alloc(limit + 1);
    const size = fs.readSync(fd, data);
    if (size !== Number(before.size) || identity(current()) !== token) return { kind: "unavailable" };
    const contents = new TextDecoder("utf-8", { fatal: true }).decode(data.subarray(0, size));
    if (contents.includes("\0")) return { kind: "unsafe" };
    return { kind: "candidate", identity: { kind: "file", token }, contents };
  } finally {
    fs.closeSync(fd);
  }
}

async function inspectState(directory) {
  return withDirectory(directory, (base, root) => {
    const targets = Object.fromEntries(Object.entries(limits).map(([name, limit]) => {
      try {
        return [name, readState(path.join(base, name), limit)];
      } catch {
        return [name, { kind: "unavailable" }];
      }
    }));
    return { revision: 2, root, namespace: "eligible", retained: 0, reconciled: 0, retainedBytes: 0, targets };
  });
}

async function replaceState(directory, target, temporary, contents, expected) {
  const rejected = (reason) => ({ revision: 2, publication: "none", phase: "prepublication", target, reason });
  if (!Object.hasOwn(limits, target) || !temporary.startsWith(target + ".") ||
      !/^(?:\d+\.\d+|[a-f0-9-]{36})\.tmp$/.test(temporary.slice(target.length + 1)) ||
      typeof contents !== "string" || !contents || contents.includes("\0") || Buffer.byteLength(contents) > limits[target]) {
    return rejected("invalid-operation");
  }
  return withDirectory(directory, (base, root, directoryFD) => {
    const file = path.join(base, target);
    const staged = path.join(base, temporary);
    const matches = () => {
      const current = stat(file);
      return root.token === expected.root.token && (expected.target.kind === "absent"
        ? !current
        : ownedFile(current) && identity(current) === expected.target.token);
    };
    if (!matches()) return rejected("identity-conflict");
    let fd;
    try {
      fd = fs.openSync(staged, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600);
    } catch (error) {
      return rejected(error.code === "EEXIST" ? "transaction-collision" : "unavailable-io");
    }
    try {
      fs.writeFileSync(fd, contents);
      fs.fsyncSync(fd);
      if (!matches()) return rejected("identity-conflict");
      // The desktop single-instance lock serializes state writers in the private profile.
      fs.renameSync(staged, file);
    } finally {
      try {
        const stagedInfo = stat(staged);
        if (stagedInfo?.ino === fs.fstatSync(fd, { bigint: true }).ino) fs.unlinkSync(staged);
      } finally {
        fs.closeSync(fd);
      }
    }
    fs.fsyncSync(directoryFD);
    const saved = readState(file, limits[target]);
    if (saved.kind !== "candidate" || saved.contents !== contents) throw new Error("TiinyOS state publication changed");
    return { revision: 2, publication: "published", phase: "acknowledged", root, target, published: saved.identity, cleanup: "complete" };
  });
}

async function scan(directory) {
  return withDirectory(directory, (base) => fs.readdirSync(base).filter((name) => logName.test(name)).map((name) => {
    const info = stat(path.join(base, name));
    const owned = Boolean(ownedFile(info));
    return { name, owned, regular: owned, inert: false, identity: owned ? identity(info) : "", bytes: owned ? Number(info.size) : 0 };
  }));
}

async function append(directory, name, line, expected) {
  if (!logName.test(name) || typeof line !== "string" || Buffer.byteLength(line) > 1024) {
    throw new Error("Invalid TiinyOS log record");
  }
  withDirectory(directory, (base) => {
    const file = path.join(base, name);
    const fd = fs.openSync(file, O_WRONLY | O_APPEND | O_NOFOLLOW | O_NONBLOCK | (expected ? 0 : O_CREAT | O_EXCL), 0o600);
    try {
      const info = fs.fstatSync(fd, { bigint: true });
      if (!ownedFile(info) || (expected && identity(info) !== expected)) throw new Error("TiinyOS log segment changed");
      fs.writeFileSync(fd, line);
    } finally {
      fs.closeSync(fd);
    }
  });
}

async function remove(directory, name, _stage, expected) {
  if (!logName.test(name)) throw new Error("Invalid TiinyOS log segment");
  withDirectory(directory, (base) => {
    const file = path.join(base, name);
    const info = stat(file);
    if (!ownedFile(info) || identity(info) !== expected) throw new Error("TiinyOS log segment changed");
    fs.unlinkSync(file);
  });
}

module.exports = Object.freeze({
  stateApiRevision: 2, inspectState, replaceState, scan, append, remove,
  exitAfterFatalTimeout: () => process.exit(1),
});
