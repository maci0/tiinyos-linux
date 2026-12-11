"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {spawnSync} = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

test("a fresh launcher profile is private on desktops with a shared umask", t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-profile-"));
  t.after(() => fs.rmSync(root, {recursive:true,force:true}));
  const script = path.join(root, "tiinyos.sh");
  fs.copyFileSync(path.join(__dirname, "../linux/tiinyos.sh"), script);
  for (const tool of ["7zz", "pcsvr"]) fs.symlinkSync("/bin/true", path.join(root, tool));
  fs.writeFileSync(path.join(root, "fetch"), "#!/bin/sh\numask >&2\nexit 27\n", {mode:0o700});
  const result = spawnSync("sh", ["-c", 'umask 0002; exec sh "$1"', "sh", script], {
    env:{HOME:root, PATH:"/usr/bin:/bin"}, encoding:"utf8",
  });
  assert.equal(result.status, 27, result.stderr);
  assert.equal(parseInt(result.stderr.trim(), 8), 2);
  for (const dir of ["data", "app"]) {
    assert.equal(fs.statSync(path.join(root,dir)).mode & 0o777, 0o700, dir);
  }
});

test("a launcher handoff from a long profile gives Electron a usable socket path", t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-start-"));
  t.after(() => fs.rmSync(root, {recursive:true, force:true}));
  const profile = path.join(root, "界".repeat(35));
  fs.mkdirSync(profile);
  const app = path.join(root, "app on disk");
  const linkedApp = path.join(root, "app-link");
  fs.mkdirSync(app);
  fs.symlinkSync(app, linkedApp);
  const script = path.join(root, "tiinyos.sh");
  fs.copyFileSync(path.join(__dirname, "../linux/tiinyos.sh"), script);
  for (const tool of ["pcsvr", "7zz"]) fs.symlinkSync("/bin/true", path.join(root, tool));
  for (const [name, command] of [
    ["fetch", 'echo "$2"'], ["electron", 'printf "%s\\n" "$TMPDIR" "$TIINY_ASAR"'], ["xdg-mime", "echo tiinyos.desktop"],
  ]) fs.writeFileSync(path.join(root,name), "#!/bin/sh\n" + command + "\n", {mode:0o700});
  const result = spawnSync("flock", [path.join(profile,"launcher.lock"), "sh", script], {
    encoding:"utf8", timeout:5000,
    env:{PATH:root + ":/usr/bin:/bin", HOME:root, TIINY_DATA_DIR:profile, TIINY_APP_DIR:linkedApp, TIINY_ELECTRON:path.join(root,"electron")},
  });
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(result.stdout.trim().split("\n"), ["/tmp", path.join(fs.realpathSync(app),"app.asar")]);
});

test("Electron's desktop opener restores user directories and passes the URL unchanged", t => {
  const bin = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny opener "));
  t.after(() => fs.rmSync(bin, {recursive:true, force:true}));
  fs.writeFileSync(path.join(bin, "xdg-open"), `#!/bin/sh
printf '%s\\n' "$#" "$1" "$PATH" "\${XDG_CONFIG_HOME-unset}" "\${XDG_DATA_HOME-unset}" "\${TMPDIR-unset}" "\${CHROME_DESKTOP-unset}"
exit 3
`, {mode:0o700});
  const shim = path.resolve(__dirname, "../linux/desktop-bin");
  const url = "http://127.0.0.1:51001/?track=a%20b&name=$(echo)";
  const env = {
    PATH:shim + ":" + bin, TIINY_DESKTOP_PATH:bin, XDG_CONFIG_HOME:"/private/config", XDG_DATA_HOME:"/private/share",
    TMPDIR:"/private/shm", CHROME_DESKTOP:"tiinyos.desktop", TIINY_USER_XDG_CONFIG_HOME:"/user/config space",
  };
  const result = spawnSync("xdg-open", [url], {env, encoding:"utf8"});
  assert.equal(result.status, 3);
  assert.deepEqual(result.stdout.trimEnd().split("\n"), ["1", url, bin, "/user/config space", "unset", "unset", "unset"]);
});

test("the Store resolves the current HTTP browser and its icon outside the private desktop profile", async t => {
  const electron = process.env.TIINY_TEST_ELECTRON || path.join(os.homedir(),".local/share/tiinyos/app/electron-45.2.2/electron");
  if (!fs.existsSync(electron) || !(process.env.DISPLAY || process.env.WAYLAND_DISPLAY))
    return t.skip("Requires the packaged Linux Electron and a display");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-browser-test-"));
  t.after(()=>fs.rmSync(dir,{force:true,recursive:true}));
  const linux = path.resolve(__dirname,"../linux");
  const data = path.join(dir,"share");
  const desktop = path.join(dir,"desktop"), privateDir = path.join(dir,"private");
  for (const folder of [desktop,privateDir,path.join(data,"applications")]) fs.mkdirSync(folder,{recursive:true});
  for (const id of ["first","second"]) {
    const icon = path.join(linux,"agent-icons",id === "first" ? "cline.png" : "coopanion.png");
    fs.writeFileSync(path.join(data,"applications",id+".desktop"),
      "[Desktop Entry]\nType=Application\nName="+id+"\nExec=/bin/true %u\nIcon="+icon+"\nMimeType=x-scheme-handler/http;\n");
  }
  const choose = (folder,id)=>fs.writeFileSync(path.join(folder,"mimeapps.list"),"[Default Applications]\nx-scheme-handler/http="+id+".desktop;\n");
  choose(desktop,"first");
  choose(privateDir,"second");
  const env = {...process.env,HOME:dir,XDG_CONFIG_HOME:privateDir,XDG_DATA_HOME:data,TIINY_USER_XDG_CONFIG_HOME:desktop,TIINY_USER_XDG_DATA_HOME:data};
  const code = fs.readFileSync(path.join(linux,"main.js"),"utf8");
  const helper = code.slice(code.indexOf("let browserHandlerRead;"),code.indexOf("  source = source.replace(\"new NativeNetworkRiskObserver"));
  const desktopEnv = code.slice(code.indexOf("function agentEnvironment(base)"),code.indexOf("const AGENT_SCRIPT"));
  const holder = {};
  const load = id => id === "electron" ? {nativeImage:{createFromDataURL:url=>url}} : require(id);
  require("node:vm").runInNewContext(desktopEnv+helper,{module:holder,process:{env,execPath:electron},
    app:{commandLine:{getSwitchValue:()=>process.env.DISPLAY ? "x11" : "wayland"}},
    fs,path,require:load,__dirname:linux,childProcess:require("node:child_process")});
  const first = holder.linuxBrowserHandler();
  assert.equal(first,holder.linuxBrowserHandler());
  const original = await first;
  assert.equal(original.name,"first");
  assert.match(original.icon,/^data:image\/png;base64,/);
  const png = Buffer.from(original.icon.split(",")[1],"base64");
  assert.deepEqual([png.readUInt32BE(16),png.readUInt32BE(20)],[24,24]);
  choose(desktop,"second");
  const next = await holder.linuxBrowserHandler();
  assert.equal(next.name,"second");
  assert.notEqual(original.icon,next.icon);
});

test("main.js sets the Wayland app_id and window icon from the desktop entry and app icon", t => {
  const electron = process.env.TIINY_TEST_ELECTRON || path.join(os.homedir(),".local/share/tiinyos/app/electron-45.2.2/electron");
  if (!fs.existsSync(electron) || !process.env.WAYLAND_DISPLAY)
    return t.skip("Requires the packaged Linux Electron and Wayland");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-wayland-icon-"));
  t.after(()=>fs.rmSync(dir,{force:true,recursive:true}));
  const asar = path.join(dir,"app.asar"), data = path.join(dir,"data");
  fs.mkdirSync(asar,{recursive:true});
  fs.mkdirSync(data,{recursive:true});
  fs.copyFileSync(path.resolve(__dirname,"../linux/agent-icons/cline.png"),path.join(dir,"icon.png"));
  fs.writeFileSync(path.join(asar,"package.json"),JSON.stringify({main:"index.js",version:"1.0.0"}));
  fs.writeFileSync(path.join(asar,"index.js"),`const {app,BrowserWindow}=require("electron");
app.setName("TiinyOS");
app.whenReady().then(()=>{
  new BrowserWindow({show:true,width:1,height:1,frame:false,transparent:true}).loadURL("about:blank");
  setTimeout(()=>app.exit(0),250);
});`);
  const result = spawnSync(electron,[
    path.resolve(__dirname,"../linux/main.js"),
    "--ozone-platform=wayland","--no-sandbox","--disable-dev-shm-usage","--disable-gpu-sandbox",
  ],{
    encoding:"utf8", timeout:10000,
    env:{
      ...process.env, HOME:dir, TIINY_DATA_DIR:data, TIINY_ASAR:asar, TIINY_CATALOG_PORT:"60000",
      CHROME_DESKTOP:"tiinyos.desktop", ELECTRON_OZONE_PLATFORM_HINT:"wayland", WAYLAND_DEBUG:"client",
    },
  });
  assert.equal(result.status,0,result.stderr);
  assert.match(result.stderr,/xdg_toplevel#\d+\.set_app_id\("tiinyos"\)/);
  assert.match(result.stderr,/xdg_toplevel_icon_manager_v1#\d+\.set_icon\(/);
});
