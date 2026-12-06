// The Linux 1.2.8 publisher installer creates two user units and two launchers.
// Record them on a fresh install so removal can distinguish a later replacement.
const fs = require("node:fs");
const path = require("node:path");
const {createHash} = require("node:crypto");
const {execFileSync} = require("node:child_process");

const [action, dir, version, installer] = process.argv.slice(2);
const home = process.env.HOME;
const bin = path.join(home, ".local/bin");
const root = path.resolve(process.env.MEMMY_INSTALL_ROOT || path.join(home, ".local/share/memmy-agent"));
const units = path.resolve(process.env.MEMMY_SYSTEMD_USER_DIR || path.join(home, ".config/systemd/user"));
const names = ["memmy-gateway.service", "memmy-memory.service"];
const files = [...names.map(name => path.join(units, name)), path.join(bin, "memmy-memory"), path.join(bin, "memmy")];
const current = path.join(root, "current");
const receipt = path.join(dir, "memmy-install.json");
const stat = file => fs.lstatSync(file, {throwIfNoEntry:false});
const readReceipt = () => JSON.parse(fs.readFileSync(receipt, "utf8"));

function save(record) {
  fs.writeFileSync(receipt + ".tmp", JSON.stringify(record), {mode:0o600});
  fs.renameSync(receipt + ".tmp", receipt);
}
function digest(file) {
  if (!stat(file)?.isFile()) throw Error("Unexpected Memmy installation file: " + file);
  return createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}
function matches(record) {
  const {release, removing} = record;
  return typeof release === "string" && path.dirname(release) === path.join(root, "releases") &&
    path.basename(release).startsWith(version + "-") && /^\d+-\d+$/.test(path.basename(release).slice(version.length + 1)) &&
    (stat(release) ? releaseIdentity(release) === record.identity : removing) &&
    (stat(current)?.isSymbolicLink() ? fs.readlinkSync(current) === release : removing && !stat(current)) &&
    files.every(file => (!stat(file) && removing) || digest(file) === record.hashes[file]);
}
function releaseIdentity(release) {
  const info = fs.lstatSync(release, {bigint:true});
  if (!info.isDirectory()) throw Error("Unexpected Memmy release directory.");
  return info.dev + ":" + info.ino;
}
function resolveDataPath(file) {
  if (fs.existsSync(file)) return fs.realpathSync(file);
  return path.join(resolveDataPath(path.dirname(file)), path.basename(file));
}
function dataPaths() {
  const data = process.env.MEMMY_HOME || path.join(home, ".memmy");
  return [data, process.env.MEMMY_CONFIG || path.join(data, "config.yaml"),
    process.env.MEMMY_AGENT_WORKSPACE || path.join(data, "workspace"),
    process.env.MEMMY_MEMORY_DB || path.join(data, "memory-service/memory.sqlite"),
    path.join(data, "systemd/gateway.env")].map(file => path.resolve(file));
}
// Receipts from older launchers recorded hashes of the publisher's units, but no data paths.
function unitDataPaths() {
  const paths = [];
  for (const file of files.slice(0, 2)) {
    if (!stat(file)) continue;
    for (const line of fs.readFileSync(file, "utf8").split("\n")) {
      const value = line.match(/^Environment="MEMMY_(?:HOME|CONFIG|AGENT_WORKSPACE|GATEWAY_ENV_FILE)=(.*)"$/) ||
        line.match(/^ExecStart=.* --db "(.*)"$/);
      if (value) paths.push(path.resolve(home, value[1].replace(/\\(["\\])|%%/g, (_, escaped) => escaped || "%")));
    }
  }
  return paths;
}
function containsUserData(release, paths) {
  const runtime = resolveDataPath(release);
  return paths.some(file => {
    const data = resolveDataPath(file);
    return data === runtime || data.startsWith(runtime + path.sep);
  });
}
function removalPaths(record) {
  if (!matches(record)) throw Error("The Memmy installation has changed since the Store installed it.");
  const paths = [...new Set([...dataPaths(), ...(record.dataPaths ?? unitDataPaths())])];
  if (containsUserData(record.release, paths)) throw Error("The Memmy release contains a configured data path. Move the data before uninstalling.");
  return paths;
}
function install() {
  const releases = path.join(root, "releases");
  let owned = [...files, current].every(file => !stat(file)) &&
    (!stat(releases) || (stat(releases).isDirectory() && !fs.readdirSync(releases).length));
  if (stat(receipt)) {
    const record = readReceipt();
    if (record.removing) throw Error("Finish uninstalling Memmy before reinstalling.");
    if (!matches(record)) throw Error("The Memmy installation has changed since the Store installed it.");
    if (fs.existsSync(path.join(current, "App/memmy-agent/dist/main.js"))) return;
    owned = true;
  }
  // The 1.2.8 agent lock omits peer-only entries that npm 12 otherwise tries to resolve.
  const env = {...process.env, npm_config_legacy_peer_deps:"true",
    MEMMY_GITHUB_REPOSITORY:"MemTensor/memmy-agent", MEMMY_VERSION:version, MEMMY_BIN_DIR:bin};
  delete env.ELECTRON_RUN_AS_NODE;
  execFileSync("bash", [installer], {stdio:"inherit", env});
  if (owned) {
    const release = fs.readlinkSync(current);
    // The publisher lets users put persistent state anywhere, even inside the release.
    const paths = dataPaths();
    if (containsUserData(release, paths)) {
      if (stat(receipt)) fs.unlinkSync(receipt);
      return;
    }
    const record = {release, dataPaths:paths, identity:releaseIdentity(release), hashes:Object.fromEntries(files.map(file => [file, digest(file)]))};
    if (!matches(record)) throw Error("The publisher's Memmy installation layout changed.");
    save(record);
  }
}
function uninstall() {
  const record = readReceipt();
  const paths = removalPaths(record);
  if (!record.removing) {
    for (const name of names) {
      const fragment = execFileSync("systemctl", ["--user", "show", "--property=FragmentPath", "--value", name], {encoding:"utf8"}).trim();
      if (fs.realpathSync(fragment) !== fs.realpathSync(path.join(units, name)))
        throw Error("Another installation provides " + name);
    }
    execFileSync("systemctl", ["--user", "disable", "--now", ...names], {stdio:"inherit"});
    save({...record, dataPaths:paths, removing:true});
  }
  // Leave the publisher's config, memory database, workspaces and other releases in place.
  for (const name of names) fs.rmSync(path.join(units, name), {force:true});
  execFileSync("systemctl", ["--user", "daemon-reload"], {stdio:"inherit"});
  if (containsUserData(record.release, paths)) throw Error("The Memmy release contains a configured data path. Move the data before uninstalling.");
  for (const name of ["memmy-memory", "memmy"]) fs.rmSync(path.join(bin, name), {force:true});
  fs.rmSync(current, {force:true});
  fs.rmSync(record.release, {recursive:true, force:true});
  fs.unlinkSync(receipt);
}
try {
  if (action === "install") install();
  else if (action === "uninstall") uninstall();
  else if (action === "store-action") {
    const record = readReceipt();
    try {
      removalPaths(record);
      console.log(record.removing ? "finish-uninstall" : "uninstall");
    } catch {
      if (record.removing) console.log("uninstall-blocked");
    }
  } else if (action === "can-uninstall") removalPaths(readReceipt());
  else process.exitCode = 1;
} catch (error) {
  if (action !== "can-uninstall" && action !== "store-action") console.error(error.message);
  process.exitCode = 1;
}
