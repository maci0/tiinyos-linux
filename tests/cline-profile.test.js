"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {DatabaseSync} = require("node:sqlite");
const {initializeFromProvider} = require("../linux/integrations/cline/frontend");

test("Cline uninstall and rollback preserve later desktop choices across repeated configuration", t => {
  const {execFileSync} = require("node:child_process");
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-cline-restore-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const dir = path.join(home,"bot.cline.app/localstorage");
  fs.mkdirSync(dir,{recursive:true});
  const file = path.join(dir,"tauri_localhost_0.localstorage");
  const db = new DatabaseSync(file);
  t.after(()=>db.close());
  db.exec("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value BLOB NOT NULL)");
  const model = "cline.code.model-selection.v1", target = "cline.code.execution-target.v1", onboarding = "cline.code.onboarding.v1";
  const write = (key,value) => db.prepare("INSERT OR REPLACE INTO ItemTable VALUES (?,?)").run(key,Buffer.from(JSON.stringify(value),"utf16le"));
  const read = key => {
    const row = db.prepare("SELECT value FROM ItemTable WHERE key=?").get(key);
    return row && JSON.parse(Buffer.from(row.value).toString("utf16le"));
  };
  const run = (action,selected="default",tx="") => execFileSync(process.execPath,[require.resolve("../linux/integrations/cline/frontend"),action],{
    env:{...process.env,XDG_DATA_HOME:home,TIINY_INSTALL_DIR:home,TIINY_INSTALL_TRANSACTION_ID:tx,TIINY_INTEGRATION_CONFIG:JSON.stringify({provider:{model:selected}})},stdio:"pipe",
  });
  const receipt = path.join(home,"frontend-baseline.json");
  const original = {work:"model-one"}, later = {lastProvider:"work",lastModelByProvider:{work:"model-two"}};
  write(model,original);
  write(target,{target:"remote",id:"workspace"});
  run("configure");
  write(model,later);
  run("configure","next");
  assert.equal(read(model).lastProvider,"tiinyos");
  write(target,{target:"remote",id:"new-workspace"});
  run("restore");
  assert.deepEqual(read(model),later);
  assert.deepEqual(read(target),{target:"remote",id:"new-workspace"});
  assert.equal(read(onboarding),undefined);
  assert.equal(fs.existsSync(receipt),false);
  run("restore");
  assert.deepEqual(read(model),later);

  run("configure");
  db.exec("CREATE TRIGGER fail_config BEFORE INSERT ON ItemTable BEGIN SELECT RAISE(ABORT,'interrupted write'); END");
  assert.throws(()=>run("configure","new-version"));
  db.exec("DROP TRIGGER fail_config");
  run("restore");
  assert.deepEqual(read(model),later);
  assert.equal(read(onboarding),undefined);

  run("configure");
  const rotated = {...read(model), lastModelByProvider:{...read(model).lastModelByProvider, personal:"custom"}};
  write(model,rotated);
  write(target,{...read(target), label:"New name"});
  write(onboarding,{...read(onboarding), dismissed:["tips"]});
  run("restore");
  assert.deepEqual(read(model),{lastProvider:"work",lastModelByProvider:{work:"model-two",personal:"custom"}});
  assert.deepEqual(read(target),{target:"remote",id:"new-workspace",label:"New name"});
  assert.deepEqual(read(onboarding),{dismissed:["tips"]});

  run("configure");
  const legacy = JSON.parse(fs.readFileSync(receipt));
  fs.writeFileSync(receipt,JSON.stringify({path:legacy.path,before:legacy.before}));
  const completed = read(onboarding);
  run("restore");
  assert.deepEqual(read(target),{target:"remote",id:"new-workspace",label:"New name"});
  assert.deepEqual(read(model),{lastProvider:"work",lastModelByProvider:{work:"model-two",personal:"custom"}});
  assert.deepEqual(read(onboarding),completed,"legacy records cannot identify their generated timestamp");

  const personal = read(model);
  run("configure","installed-version","first");
  run("configure","upgrade-model","upgrade");
  run("rollback","installed-version","first");
  assert.equal(read(model).lastModelByProvider.tiinyos,"upgrade-model");
  run("configure","revised-upgrade-model","upgrade");
  run("rollback","installed-version","upgrade");
  assert.equal(read(model).lastModelByProvider.tiinyos,"installed-version");
  run("rollback","installed-version","upgrade");
  assert.equal(read(model).lastModelByProvider.tiinyos,"installed-version");
  run("restore");
  assert.deepEqual(read(model),personal);
  assert.equal(fs.existsSync(receipt),false);

  db.exec("DELETE FROM ItemTable");
  run("configure","default","fresh");
  run("rollback","default","fresh");
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM ItemTable").get().n,0);
  assert.equal(fs.existsSync(receipt),false);
  run("configure");
  write(model,{lastProvider:"tiinyos",lastModelByProvider:{}});
  run("restore");
  assert.deepEqual(read(model),{lastModelByProvider:{}});
  write(model,{lastModelByProvider:["unrecognized"]});
  assert.throws(()=>run("configure"));
  assert.deepEqual(read(model),{lastModelByProvider:["unrecognized"]});
  assert.equal(fs.existsSync(receipt),false);
});

test("Cline opens with the selected Tiiny model and respects existing desktop choices", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-cline-test-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const env = {HOME:home, XDG_DATA_HOME:path.join(home, "data"), CLINE_PROVIDER_SETTINGS_PATH:path.join(home, "providers.json")};
  const file = path.join(env.XDG_DATA_HOME, "bot.cline.app/localstorage/tauri_localhost_0.localstorage");
  initializeFromProvider(env);
  assert.equal(fs.existsSync(file), false);
  fs.writeFileSync(env.CLINE_PROVIDER_SETTINGS_PATH, JSON.stringify({version:1, lastUsedProvider:"tiinyos",
    providers:{tiinyos:{settings:{provider:"tiinyos", model:"default", apiKey:"test"}}}}));
  initializeFromProvider(env);
  assert.equal(fs.statSync(file).mode & 0o077, 0);
  const db = new DatabaseSync(file);
  t.after(() => db.close());
  const get = key => JSON.parse(Buffer.from(db.prepare("SELECT value FROM ItemTable WHERE key=?").get(key).value).toString("utf16le"));
  const model = "cline.code.model-selection.v1", onboarding = "cline.code.onboarding.v1";
  assert.deepEqual(get(model), {lastProvider:"tiinyos", lastModelByProvider:{tiinyos:"default"}});
  assert.deepEqual(get("cline.code.execution-target.v1"), {target:"local"});
  assert.ok(get(onboarding).completedAt);
  db.prepare("DELETE FROM ItemTable WHERE key=?").run(onboarding);
  for (const previous of [{lastProvider:"another", lastModelByProvider:{another:"example"}}, ["unsupported"]]) {
    db.prepare("UPDATE ItemTable SET value=? WHERE key=?").run(Buffer.from(JSON.stringify(previous),"utf16le"), model);
    initializeFromProvider(env);
    assert.deepEqual(get(model), previous);
    assert.equal(db.prepare("SELECT 1 FROM ItemTable WHERE key=?").get(onboarding), undefined);
  }
});

test("the bundled Cline installer preserves custom shortcuts and recovers a failed update", t => {
  const {execFileSync} = require("node:child_process");
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-cline-package-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const bundle = path.join(home, "bundle/linux");
  const install = path.join(home, "Cline install");
  const bin = path.join(home, "bin");
  const data = path.join(home, "data");
  for (const dir of [bundle, install, bin, path.join(data, "applications")]) fs.mkdirSync(dir, {recursive:true});
  const integrations = path.resolve(__dirname, "../linux/integrations");
  for (const dir of ["common", "cline"]) fs.cpSync(path.join(integrations, dir), bundle, {recursive:true});
  const tool = (name, lines) => {
    const file = path.join(bin, name);
    fs.writeFileSync(file, ["#!/bin/sh", "set -eu", ...lines, ""].join("\n"), {mode:0o700});
    return file;
  };
  const seven = tool("7zz", ['dest=${3#-o}', 'mkdir -p "$dest"', 'case "$4" in',
    '*.deb) touch "$dest/data.tar" ;;', '*) mkdir -p "$dest/usr/bin"',
    'for binary in cline-app cline-cli; do',
    'echo "#!/bin/sh" > "$dest/usr/bin/$binary"', 'echo "echo $RELEASE" >> "$dest/usr/bin/$binary"',
    'chmod 700 "$dest/usr/bin/$binary"', 'done ;;', 'esac']);
  const mv = execFileSync("sh", ["-c", "command -v mv"], {encoding:"utf8"}).trim();
  tool("mv", ['for arg do src=${dest:-}; dest=$arg; done',
    'if [ "$dest" = "$TIINY_INSTALL_DIR/app" ]; then',
    'case "$src" in */previous) ;; *) case "${FAIL_PUBLISH:-}" in',
    'error) exit 23;; term) kill -TERM "$PPID"; exit 23;; kill) kill -KILL "$PPID"; exit 23;; esac;; esac',
    'fi', 'exec "'+mv+'" "$@"']);
  const log = path.join(home, "actions");
  const node = tool("node-stub", ['echo "${1##*/} $2" >> "$ACTION_LOG"']);
  const env = {...process.env, HOME:home, XDG_DATA_HOME:data, TIINY_INSTALL_DIR:install, ACTION_LOG:log,
    TIINY_7ZZ:seven, TIINY_NODE_EXECUTABLE:node, TIINY_APP_ARCHIVE:path.join(home,"package.deb"),
    PATH:bin+":"+process.env.PATH, RELEASE:"original"};
  fs.writeFileSync(env.TIINY_APP_ARCHIVE, "");
  const run = (action, extra) => execFileSync("sh", [path.join(bundle,action+".sh")], {env:{...env,...extra}, stdio:"pipe"});
  const menu = path.join(data, "applications/tiiny-cline.desktop");
  const custom = path.join(home, "my-shortcut.desktop");
  fs.writeFileSync(custom, "Custom Cline shortcut\n");
  fs.symlinkSync(custom, menu);
  run("install");
  assert.equal(fs.readFileSync(custom, "utf8"), "Custom Cline shortcut\n");
  const app = path.join(install,"app/usr/bin/cline-app");
  for (const failure of ["error","term"]) {
    assert.throws(() => run("install", {RELEASE:"replacement", FAIL_PUBLISH:failure}));
    assert.equal(execFileSync(app, {encoding:"utf8"}).trim(), "original");
  }
  assert.throws(() => run("install", {RELEASE:"replacement", XDG_DATA_HOME:custom}));
  run("detect");
  assert.equal(execFileSync(app, {encoding:"utf8"}).trim(), "original");
  run("uninstall");
  assert.equal(fs.readlinkSync(menu), custom);
  assert.equal(fs.existsSync(app), false);
  assert.deepEqual(fs.readFileSync(log,"utf8").trim().split("\n"),
    ["runtime.cjs begin","runtime.cjs begin","runtime.cjs begin","runtime.cjs restore","frontend.js restore"]);
  fs.unlinkSync(menu);
  assert.throws(() => run("install", {FAIL_PUBLISH:"error"}));
  assert.equal(fs.existsSync(menu), false);
  run("install");
  assert.match(fs.readFileSync(menu,"utf8"), /^StartupWMClass=cline-app$/m);
  run("uninstall");
  assert.equal(fs.existsSync(menu), false);

  // Launcher updates install each release in its own directory.
  const helper = path.join(integrations, "common/desktop-deb.sh");
  const releaseDir = release => path.join(data, "tiinyos/linux-agents/cline", release);
  const packageAction = (action, release, extra) => execFileSync("sh", [helper, action, "cline"], {
    env:{...env, TIINY_INSTALL_DIR:releaseDir(release), RELEASE:release, ...extra}, stdio:"pipe",
  });
  const launchMenu = () => {
    const [,exe] = fs.readFileSync(menu, "utf8").match(/^Exec="([^"]+)"$/m);
    return execFileSync(exe, {encoding:"utf8"}).trim();
  };
  packageAction("install", "v1");
  // Losing the installer after it moved the working app aside must allow offline recovery.
  assert.throws(() => packageAction("install", "v1", {RELEASE:"replacement",FAIL_PUBLISH:"kill"}));
  assert.equal(fs.existsSync(path.join(releaseDir("v1"),"app")),false);
  const unrelated = path.join(releaseDir("v1"),".install.keep1234");
  fs.mkdirSync(unrelated,{mode:0o700});
  fs.mkdirSync(path.join(unrelated,"deb"));
  fs.writeFileSync(path.join(unrelated,"user-file"),"keep");
  const linked = path.join(releaseDir("v1"),".install.link1234");
  fs.symlinkSync(unrelated,linked);
  packageAction("repair-menu", "v1");
  assert.equal(launchMenu(), "v1");
  assert.deepEqual(fs.readdirSync(releaseDir("v1")).filter(n=>n.startsWith(".install.")).sort(),[".install.keep1234",".install.link1234"]);
  assert.equal(fs.readFileSync(path.join(unrelated,"user-file"),"utf8"),"keep");
  assert.equal(fs.readlinkSync(linked),unrelated);
  assert.throws(() => packageAction("install", "v2", {FAIL_PUBLISH:"error"}));
  assert.equal(launchMenu(), "v1");
  packageAction("install", "v2");
  assert.equal(launchMenu(), "v2");
  packageAction("uninstall", "v1");
  assert.equal(launchMenu(), "v2");
  fs.appendFileSync(menu, "Comment=My shortcut\n");
  packageAction("install", "v3");
  assert.equal(launchMenu(), "v2");
});

test("opening an already installed Goose or Cline repairs a shortcut left by an older launcher", t => {
  const {execFileSync} = require("node:child_process");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-menu-"));
  t.after(() => fs.rmSync(dir, {recursive:true, force:true}));
  const env = {...process.env, HOME:dir, XDG_DATA_HOME:dir};
  delete env.TIINY_STORE_OPEN;
  const launcher = (...args) => execFileSync("sh", [path.join(__dirname, "../linux/agents.sh"), ...args], {env, encoding:"utf8"}).trim();
  const versions = new Map(launcher("list").split("\n").map(line => line.split("\t")));
  fs.mkdirSync(path.join(dir, "applications"));
  for (const [name,label,binary,icon,args] of [
    ["cline","Cline","usr/bin/cline-app","usr/share/icons/hicolor/128x128/apps/cline-app.png",""],
    ["goose","Goose","usr/lib/goose/Goose","usr/share/pixmaps/goose.png"," %U"],
  ]) {
    const root = path.join(dir,"tiinyos/linux-agents",name);
    const previous = path.join(root,"v0.0.1/app");
    const current = path.join(root,versions.get(name),"app");
    const exe = path.join(current,binary);
    fs.mkdirSync(previous,{recursive:true});
    fs.mkdirSync(path.dirname(exe),{recursive:true});
    fs.writeFileSync(exe,"#!/bin/sh\necho current\n",{mode:0o700});
    if (name === "cline") fs.copyFileSync(exe,path.join(current,"usr/bin/cline-cli"));
    const entry = app => `[Desktop Entry]\nName=${label}\nExec="${app}/${binary}"${args}\nIcon=${app}/${icon}\nTerminal=false\nType=Application\nCategories=Development;\n`;
    const menu = path.join(dir,"applications","tiiny-"+name+".desktop");
    for (const action of ["run","install"]) {
      const work=path.join(root,versions.get(name),".install.aBc12345");
      fs.mkdirSync(work,{mode:0o700});
      fs.mkdirSync(path.join(work,"deb"));
      fs.renameSync(current,path.join(work,"previous"));
      fs.cpSync(path.join(work,"previous"),path.join(work,"app"),{recursive:true});
      const marker=path.join(dir,"tiinyos/linux-agents/.inventory-changed");
      fs.rmSync(marker,{force:true});
      fs.writeFileSync(menu,entry(previous));
      assert.equal(launcher(action,name),action === "run" ? "current" : "");
      assert.equal(fs.existsSync(work),false);
      assert.equal(fs.existsSync(marker),true,"open Store must observe the recovered installation");
      assert.ok(launcher("inventory","--actions").split("\n").includes(name+"\tuninstall"));
      assert.equal(fs.readFileSync(menu,"utf8"),entry(current));
    }
    launcher("uninstall",name);
    assert.equal(fs.existsSync(menu),false);
  }
});
