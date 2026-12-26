const bundleAsset = require("../linux/bundle-asset");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {execFileSync} = require("node:child_process");
const {getReleases} = require("../linux/agent-store");

test("Meeting upgrades atomically and includes nonblank notes in session exports", t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-meeting-frames-"));
  t.after(() => fs.rmSync(dir,{recursive:true,force:true}));
  const archive = path.join(dir,"app.asar");
  const frame = "} : isWindows ? {\n      frame: true";
  const main = Buffer.from([frame,frame].join("\n"));
  const exportSource = `const summary = exportSession.summary?.trim();
    if (summary) { zip.file("summary.md", summary); } else if (!summary && !transcript) { return "empty"; }
    return "saved";`;
  function fixture(settings) {
    const renderer = Buffer.from(settings);
    const exporter = Buffer.from(exportSource);
    const entry = (offset,size) => ({offset:String(offset),size,integrity:{algorithm:"SHA256",blockSize:4096}});
    const header = Buffer.from(JSON.stringify({files:{out:{files:{
      main:{files:{"index.js":entry(0,main.length)}},
      renderer:{files:{assets:{files:{"App-CCreQ9x8.js":entry(main.length,renderer.length),
        "app-store-DvRxj5BB.js":entry(main.length+renderer.length,exporter.length)}}}},
    }}}}));
    const prefix = Buffer.alloc(16);
    const padded = Math.ceil(header.length / 4) * 4;
    [4,padded+8,padded+4,header.length].forEach((v,i)=>prefix.writeUInt32LE(v,4*i));
    return Buffer.concat([prefix,header,Buffer.alloc(padded-header.length),main,renderer,exporter]);
  }
  const original = fixture("different settings implementation");
  fs.writeFileSync(archive,original);
  const adapter = path.join(__dirname,"../linux/integrations/tiiny-meeting/adapt.py");
  const upgrade = [adapter,archive,"--upgrade-installed"];
  const result = require("node:child_process").spawnSync("python3",upgrade);
  assert.equal(result.status,1);
  assert.match(result.stderr.toString(),/Unsupported TiinyMeeting integration in out\/renderer/);
  assert.deepEqual(fs.readFileSync(archive),original);
  assert.deepEqual(fs.readdirSync(dir),["app.asar"]);

  fs.writeFileSync(archive,fixture('standalone && platform === "win32"'));
  execFileSync("python3",upgrade);
  const bytes = fs.readFileSync(archive);
  const header = JSON.parse(bytes.toString("utf8",16,16 + bytes.readUInt32LE(12)));
  const entry = header.files.out.files.renderer.files.assets.files["app-store-DvRxj5BB.js"];
  const start = 8 + bytes.readUInt32LE(4) + Number(entry.offset);
  const save = new Function("exportSession","zip","transcript",bytes.toString("utf8",start,start+entry.size));
  const zip = {files:{},file(name,text){this.files[name]=text}};
  assert.equal(save({notesMarkdown:"  "},zip,""),"empty");
  assert.deepEqual(zip.files,{});
  const notes = "  - Keep indentation\n";
  assert.equal(save({notesMarkdown:notes},zip,""),"saved");
  assert.deepEqual(zip.files,{"notes.md":notes});
  execFileSync("python3",upgrade);
  assert.deepEqual(fs.readFileSync(archive),bytes);
});

test("My Agents inventory includes only installed executables at the pinned version", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-inventory-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const env = { ...process.env, HOME:home, XDG_DATA_HOME:path.join(home, "data") };
  const script = path.resolve(__dirname, "../linux/agents.sh");
  const inventory = () => execFileSync("sh", [script, "inventory"], {env, encoding:"utf8"}).trim();
  assert.equal(inventory(), "");
  const app = getReleases().find(release => release.linuxAgent === "learnharness");
  const file = path.join(env.XDG_DATA_HOME, "tiinyos/linux-agents/learnharness", app.platforms[0].version, "learnharness.AppImage");
  fs.mkdirSync(path.dirname(file), {recursive:true});
  fs.writeFileSync(file, "", {mode:0o600});
  assert.equal(inventory(), "");
  fs.chmodSync(file, 0o700);
  assert.equal(inventory(), "learnharness");
  fs.unlinkSync(file);
  assert.equal(inventory(), "");
});

test("Linux listings supply square artwork and locally authored pages supply bundled previews", () => {
  const {bundledAssetPath} = require("../linux/agent-store");
  assert.ok(Buffer.byteLength(JSON.stringify(getReleases())) < 64000, "Store startup embeds the artwork bytes");
  for (const app of getReleases()) {
    const icon = fs.readFileSync(bundledAssetPath(app.linuxIcon));
    assert.equal(icon.toString("ascii", 12, 16), "IHDR", app.name);
    assert.equal(icon.readUInt32BE(16), icon.readUInt32BE(20), app.name + " needs square Store artwork");
    assert.ok(icon.readUInt32BE(16) >= 64, app.name);
    if (app.catalogOnly) continue;
    const [platform] = app.platforms;
    assert.ok(["Coding","Assistants","Automation","Knowledge","Office","Learning","Creative","Data & Finance"].includes(app.categories[0]), app.name + " needs a Store category");
    assert.ok(app.description && platform.releaseNotes && platform.license && platform.updatedAtSeconds, app.name);
    assert.ok(platform.downloadBytes > 0 || app.linuxAgent === "hermes", app.name);
    assert.ok(app.screenshots.length, app.name);
    for (const image of app.screenshots) {
      assert.equal(fs.readFileSync(bundledAssetPath(image)).toString("ascii", 8, 12), "WEBP");
    }
  }
  for (const ref of ["/assets/tiiny-linux-../data.png","/assets/tiiny-linux-a.js","/assets/tiiny-linux-%2fsecret.png","/anything.webp"])
    assert.equal(bundledAssetPath(ref),undefined);
});

test("desktop launch routing matches the platform shown on each card", () => {
  const {isTerminalAgent} = require("../linux/agent-store");
  for (const app of getReleases()) {
    const cli = ["opencode", "pi", "memmy", "oh-my-pi", "gauntlet", "microagent", "tradingagents", "decepticon"].includes(app.linuxAgent);
    assert.equal(isTerminalAgent(app.linuxAgent), cli, app.name);
    if (!app.catalogOnly) assert.equal(app.platforms[0].kind, cli ? "cli" : "desktop", app.name);
  }
});

test("Tiiny Studio web and desktop editions have distinct Store names", () => {
  const {mergeLinuxAgents} = require("../linux/agent-store");
  const desktop = getReleases().find(card => card.linuxAgent === "tiiny-studio");
  const web = {id:"wa-tiinystudio", name:"Tiiny Studio", platforms:[{name:"web"}]};
  const cards = mergeLinuxAgents([web], () => true, [desktop]);
  assert.deepEqual(cards.map(card => [card.id, card.name]), [
    ["wa-tiinystudio", "Tiiny Studio (Web)"], ["tiiny-studio", "Tiiny Studio"],
  ]);
  assert.equal(cards[0].platforms, web.platforms);
});

test("Device installs select only ARM64 agents through the Tiiny SSH proxy", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-arm-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const env = {...process.env, PATH:home+":"+process.env.PATH, XDG_DATA_HOME:home};
  const stub = (name, body) => fs.writeFileSync(path.join(home,name), "#!/bin/sh\n"+body+"\n", {mode:0o700});
  stub("uname", "echo aarch64");
  stub("ssh", 'test "$1 $2 $3" = "-p 60022 tiiny@127.0.0.1" || exit 1\nshift 3\nexec sh -c "$*"');
  const run = (...args) => execFileSync("sh",[path.resolve(__dirname,"../linux/agents.sh"),...args],
    {env,encoding:"utf8",stdio:"pipe"});
  assert.deepEqual(run("list").trim().split("\n").map(row => row.split("\t")[0]).sort(), ["gauntlet","microagent"]);
  for (const name of ["microagent","gauntlet"]) {
    stub("curl", 'echo "$@" >&2; exit 22');
    assert.throws(() => run("device","install",name), error =>
      error.stderr.includes(name === "microagent" ? "aarch64-linux-musl" : "linux_arm64"));
    run("device","uninstall",name);
  }
  assert.throws(() => run("device","install","pi"), {status:2});
});

test("Gauntlet opens its picker with the Store-installed OpenCode", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-gauntlet-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const env = {...process.env, HOME:home, XDG_DATA_HOME:path.join(home, "data"), TIINY_CLI_MODEL_KEY:"fixture"};
  const root = path.join(env.XDG_DATA_HOME, "tiinyos", "linux-agents");
  const releases = getReleases();
  const versions = Object.fromEntries(releases.map(app => [app.linuxAgent, app.version ?? app.platforms[0].version]));
  const gauntlet = path.join(root, "gauntlet", versions.gauntlet, "gauntlet");
  const opencode = path.join(root, "opencode", versions.opencode, "package", "opencode");
  for (const file of [gauntlet, opencode]) {
    fs.mkdirSync(path.dirname(file), {recursive:true});
    fs.writeFileSync(file, '#!/bin/sh\ncommand -v opencode\nprintf "%s\\n" "$@"\n', {mode:0o700});
  }
  const script = path.resolve(__dirname, "../linux/agents.sh");
  const output = execFileSync("sh", [script, "run", "gauntlet"], {env, input:"repos/my project\n", encoding:"utf8"});
  assert.ok(output.endsWith(`${opencode}\npick\n--dir\nrepos/my project\n`));
});

test("Store and sidebar share inventory reads until an installation changes", async () => {
  const events = new Map();
  const reads = [];
  const exposed = {};
  const sent = [];
  let click;
  const ipc = {
    send: (...args) => sent.push(args),
    on: (name, fn) => events.set(name, fn),
    invoke: channel => {
      if (channel === "tiiny-linux:model-sources") return Promise.resolve([]);
      const read = Promise.withResolvers();
      reads.push(read);
      return read.promise;
    },
  };
  const source = fs.readFileSync(path.resolve(__dirname, "../linux/agents-preload.js"), "utf8");
  let notified;
  require("node:vm").runInNewContext(source, {
    process: {isMainFrame: true}, location: {protocol: "tiiny-app:", hostname: "desktop"},
    require: () => ({ipcRenderer: ipc, contextBridge: {exposeInMainWorld(key, value) { exposed[key] = value; }}}),
    window: {addEventListener() {}, dispatchEvent: event => { notified = event.type; }},
    document: {addEventListener(name, fn) { if (name === "click") click = fn; }}, Event, CustomEvent,
  });
  events.get("tiiny-linux:model-sources")({}, [["test","linux"]]);
  await Promise.resolve();
  assert.equal(exposed.tiinyLinuxModelSource("test"),"linux");
  const old = exposed.tiinyLinuxInventory();
  assert.equal(exposed.tiinyLinuxInventory(), old);
  events.get("tiiny-linux:inventory-changed")();
  assert.equal(notified, "tiiny-linux-inventory-changed");
  const fresh = exposed.tiinyLinuxInventory();
  assert.equal(reads.length, 2);
  reads[0].resolve([]);
  await old;
  assert.equal(exposed.tiinyLinuxInventory(), fresh);
  reads[1].resolve(["cline"]);
  assert.deepEqual(await fresh, ["cline"]);
  const retry = exposed.tiinyLinuxInventory();
  assert.equal(reads.length, 3);
  reads[2].resolve([]);
  await retry;
  events.get("tiiny-linux:downloads")(null, {revision:1,tasks:[]});
  assert.equal(notified, "tiiny-linux-downloads");
  const stop = {disabled:false, closest:() => ({dataset:{linuxAgent:"learnharness", linuxDownloadId:"attempt-2"}})};
  const target = {closest:selector => selector.includes(".recent-downloads-panel") ? stop : null};
  click({target, isTrusted:false});
  stop.disabled = true;
  click({target, isTrusted:true});
  stop.disabled = false;
  click({target, isTrusted:true});
  for (const action of ["pause","resume"]) {
    stop.closest=()=>({dataset:{linuxAgent:"learnharness",linuxDownloadId:"attempt-2",linuxControl:action}});
    click({target,isTrusted:true});
  }
  assert.deepEqual(sent, ["cancel","pause","resume"].map(action=>["tiiny-linux:agents-launch",action,"learnharness","attempt-2"]));
  exposed.tiinyLinuxDownloadRead("learnharness","attempt-2");
  assert.deepEqual(sent.at(-1),["tiiny-linux:download-read","learnharness","attempt-2"]);
});

test("curl transfer progress handles split reads, checksum verification and package installation", () => {
  const {PassThrough} = require("node:stream");
  const {trackLinuxDownload} = require("../linux/agent-store");
  const stderr = new PassThrough();
  const seen = [];
  trackLinuxDownload(stderr, label => seen.push(label));
  stderr.write("tiiny-install-wait\n### 70.0%\r");
  stderr.write("external installer: 80%\rtiiny-down");
  stderr.write("load-start\ntiiny-download-resume\n#### 100.0%\r#### 88.0%\rtiiny-download-restart\n\r#=#=-   \r#####       23.");
  stderr.write("1%\r#####       23.9%\r######     58.2%\r###### 100.0%\n");
  stderr.end("tiiny-download-verify\n### 50.0%\rtiiny-download-install\n### 50.0%\r");
  assert.deepEqual(seen, ["Waiting for another installation…", "Downloading…", "Resuming download…", "Downloading 88%", "Restarting download…", "Downloading 23%", "Downloading 58%", "Downloading 100%", "Verifying…", "Installing…"]);
});

test("Meeting counts the app, runtime and binding in a single download", () => {
  const stream = new (require("node:stream").PassThrough)();
  const seen = [];
  require("../linux/agent-store").trackLinuxDownload(stream, (_label,_phase,percent) => {
    if (percent !== undefined) seen.push(percent);
  });
  stream.end("tiiny-download-start\ntiiny-download-range 0 40 100\n### 100%\rtiiny-download-range 40 59 100\n### 50%\r### 100%\rtiiny-download-range 99 1 100\n### 100%\r");
  assert.deepEqual(seen,[40,69,99,100]);
});

test("a resumed transfer keeps its saved percentage until bytes advance or a part restarts", () => {
  for (const restart of ["tiiny-download-restart","tiiny-download-fresh-part"]) {
    const stream = new (require("node:stream").PassThrough)();
    const seen = [];
    require("../linux/agent-store").trackLinuxDownload(stream, (label,_phase,percent) => seen.push([label,percent]),65);
    stream.end("tiiny-install-wait\ntiiny-download-start\ntiiny-download-range 40 60 100\ntiiny-download-resume\n" +
      "### 100%\r### 10%\r### 50%\r" + restart + "\n### 5%\r");
    assert.deepEqual(seen,[["Waiting for another installation…",65],["Resuming download…",65],
      ["Downloading 70%",70],["Restarting download…",40],["Downloading 43%",43]]);
  }
});

test("Linux cards retain the desktop catalog's model requirements and recommendation-only warnings", () => {
  const {mergeLinuxAgents} = require("../linux/agent-store");
  const releases = getReleases();
  for (const modelTypes of [[], ["ASR", "Music Generation"]]) {
    const app = {id: "ohMyPi", platforms: [{name:"darwin-arm64"}], modelTypes, modelTypesOmitted: !modelTypes.length,
      recommendedModels: [{id:"example-model", type:"Text Generation"}], defaultModels: ["example-model"]};
    const cards = mergeLinuxAgents([app], () => false, releases);
    const card = cards.find(item => item.linuxAgent === "oh-my-pi");
    assert.equal(cards.length, releases.filter(r => !r.catalogOnly).length);
    assert.equal(card.id, app.id);
    for (const key of ["modelTypes", "modelTypesOmitted", "recommendedModels", "defaultModels"]) {
      assert.deepEqual(card[key], app[key]);
    }
    assert.equal(mergeLinuxAgents([app], () => true, releases)[0], app);
  }
  const local = mergeLinuxAgents([], () => false, releases);
  assert.deepEqual(local.find(card => card.id === "tiiny-studio").modelTypes, []);
  assert.ok(local.filter(card => card.id !== "tiiny-studio").every(card => card.modelTypes.includes("Text Generation")));
});

test("My Agents resolves local IDs to live cards and retains their model requirements across refresh", () => {
  const {findStoreCard, mergeLinuxAgents} = require("../linux/agent-store");
  const releases = getReleases();
  const live = {id:"ohMyPi", modelTypes:["Text Generation", "Image-Text-to-Text"], platforms:[{name:"darwin-arm64"}]};
  const cards = mergeLinuxAgents([live], () => false, releases);
  assert.deepEqual(findStoreCard(cards, "oh-my-pi", releases).modelTypes, live.modelTypes);
  assert.equal(findStoreCard(releases, "oh-my-pi", releases).id, "ohMyPi");
  assert.equal(findStoreCard([{id:"Other-Agent"}], "otheragent", releases), undefined);
  const standalone = {...releases.find(r => r.linuxAgent === "oh-my-pi"),id:"oh-my-pi"};
  assert.equal(findStoreCard([live, standalone], "oh-my-pi", releases), standalone);
});

test("Craft Anything uses square artwork even when a refreshed catalog supplies a native card", () => {
  const {mergeLinuxAgents} = require("../linux/agent-store");
  const release = getReleases().find(r => r.linuxAgent === "craft-anything");
  const app = {id:"CraftAnything", icon:"wordmark", platforms:[]};
  assert.deepEqual(mergeLinuxAgents([app], () => true, [release]), [{...app, linuxIcon:release.linuxIcon}]);
});

test("local listings display packaged likes until a catalog refresh supplies a new count", () => {
  const {mergeLinuxAgents} = require("../linux/agent-store");
  const app = {id:"ohMyPi", platforms:[{name:"darwin-arm64"}], catalogLikes:4, modelTypes:[],
    modelTypesOmitted:true, recommendedModels:[{id:"model",type:"Text Generation"}]};
  const release = getReleases([app]).find(row => row.linuxAgent === "oh-my-pi");
  const cached = mergeLinuxAgents([], () => false, [release])[0];
  assert.equal(cached.catalogLikes,4);
  assert.deepEqual(cached.modelTypes,[]);
  assert.deepEqual(cached.recommendedModels,app.recommendedModels);
  assert.equal(cached.modelTypesOmitted,true);
  const live = {id:app.id,platforms:app.platforms,modelTypes:["ASR"]};
  const refreshed = mergeLinuxAgents([live], () => false, [release])[0];
  assert.deepEqual(refreshed.modelTypes,["ASR"]);
  for (const field of ["catalogLikes","modelTypesOmitted","recommendedModels"]) assert.equal(refreshed[field],undefined);
  assert.equal(mergeLinuxAgents([{...app,catalogLikes:0}], () => false, [release])[0].catalogLikes, 0);
  assert.equal(getReleases([app]).find(row => row.id === "coopanion").catalogLikes, undefined);
});

test("Linux detail uses the common catalog publisher and the installed Linux release metadata", () => {
  const {mergeLinuxAgents} = require("../linux/agent-store");
  const release = getReleases().find(r => r.linuxAgent === "learnharness");
  const publisher = {authors:["amosblomqvist"], authorAvatar:"publisher.png", version:"v0.5.0"};
  const app = {id:"LearnHarness", platforms:[{...publisher, name:"darwin-arm64"}, {...publisher, name:"windows-x86-64"}]};
  const detail = () => mergeLinuxAgents([app], () => true, [release], [{catalogId:"learnharness"}])[0].platforms[0];
  assert.deepEqual(detail(), {...release.platforms[0], authors:publisher.authors, authorAvatar:publisher.authorAvatar});
  app.platforms[1].authors = ["Windows distributor"];
  assert.deepEqual(detail(), release.platforms[0]);
});

test("desktop packages attach Linux actions only to matching catalog releases and retain their details", () => {
  const {mergeLinuxAgents} = require("../linux/agent-store");
  for (const release of getReleases().filter(r => r.catalogOnly)) {
    const app = {id:release.name, platforms:[{name:"linux-x86-64", version:release.version}], modelTypes:["Text Generation"], screenshots:["preview"]};
    for (const visible of [true, false]) {
      const cards = mergeLinuxAgents([app], () => visible, [release]);
      assert.deepEqual(cards, [{...app, linuxAgent:release.id, linuxIcon:release.linuxIcon, catalogOnly:true, catalogBacked:true}]);
    }
    assert.deepEqual(mergeLinuxAgents([], () => true, [release]), []);
    const newer = {...app, platforms:[{name:"linux-x86-64", version:"v2"}]};
    assert.deepEqual(mergeLinuxAgents([newer], () => true, [release]), [newer]);
    for (const name of ["linux-x64", "linux-amd64", "linux-x86_64"]) {
      const alias = {name, version:release.version};
      const card = {...app, platforms:[alias]};
      assert.equal(mergeLinuxAgents([card], () => true, [release])[0].linuxAgent, release.id);
      const ambiguous = {...app, platforms:[...newer.platforms, alias]};
      assert.deepEqual(mergeLinuxAgents([ambiguous], () => true, [release]), [ambiguous]);
    }
  }
});

test("Cline requires the desktop and CLI executables and uninstall keeps an external menu entry", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-cline-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const env = {...process.env, HOME:home, XDG_DATA_HOME:path.join(home, "data")};
  const release = getReleases().find(r => r.id === "cline");
  const bin = path.join(env.XDG_DATA_HOME, "tiinyos/linux-agents/cline", release.version, "app/usr/bin");
  const menu = path.join(env.XDG_DATA_HOME, "applications/tiiny-cline.desktop");
  const script = path.join(__dirname, "../linux/agents.sh");
  const run = (...args) => execFileSync("sh", [script, ...args], {env, encoding:"utf8"}).trim();
  fs.mkdirSync(bin, {recursive:true});
  fs.mkdirSync(path.dirname(menu));
  fs.writeFileSync(menu, "User menu entry");
  fs.writeFileSync(path.join(bin,"cline-app"), "", {mode:0o700});
  assert.equal(run("inventory"), "");
  fs.writeFileSync(path.join(bin,"cline-cli"), "", {mode:0o700});
  assert.equal(run("inventory","--actions"), "cline\tuninstall");
  run("uninstall","cline");
  assert.equal(run("inventory"), "");
  assert.equal(fs.readFileSync(menu, "utf8"), "User menu entry");
});

test("the Store repairs missing platform types in an older display cache", () => {
  const {mergeLinuxAgents} = require("../linux/agent-store");
  const platform = {name:"linux-x86-64", version:getReleases().find(r=>r.id==="pi").version, kind:"cli", downloadBytes:59087655};
  const app = {id:"pi",platforms:[platform]};
  const release = getReleases([app]).find(r => r.id === "pi");
  for (const [cached, expected] of [[{...platform,kind:undefined}, "cli"], [{...platform,kind:"desktop"},"desktop"],
    [{...platform,kind:undefined,downloadBytes:2},undefined]]) {
    const card = {...app, platforms:[cached]};
    assert.equal(mergeLinuxAgents([card], () => true, [release])[0].platforms[0].kind, expected);
  }
});

for (const [name, oldVersion, currentVersion, relativeEntry] of [
  ["pi", "v0.84.4", "v1.12.0", "package/pi"],
  ["oh-my-pi", "19.4.5", "19.8.14", "oh-my-pi"],
]) test(`a previous ${name} install stays usable through upgrade and uninstall`, t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-agent-upgrade-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const env = {...process.env,HOME:home,XDG_DATA_HOME:home};
  const run = (...args)=>execFileSync("sh",[path.join(__dirname,"../linux/agents.sh"),...args],{env,encoding:"utf8"}).trim();
  const root = path.join(home,"tiinyos/linux-agents",name);
  const binary = (v)=>path.join(root,v,relativeEntry);
  const add = v=>{
    fs.mkdirSync(path.dirname(binary(v)),{recursive:true});
    fs.writeFileSync(binary(v),"#!/bin/sh\necho "+v+"\n",{mode:0o755});
  };
  add(oldVersion);
  assert.equal(run("inventory","--actions"),name+"\tupdate");
  assert.equal(run("run",name),oldVersion);
  assert.equal(run("installed",name),"");
  add(currentVersion);
  assert.equal(run("inventory","--actions"),name+"\tuninstall");
  assert.equal(run("run",name),currentVersion);
  run("uninstall",name);
  assert.equal(run("inventory"),"");
  assert.ok(!fs.existsSync(binary(oldVersion)) && !fs.existsSync(binary(currentVersion)));
  add(oldVersion);
  // Skipped releases can leave more than one older binary.
  if (name === "oh-my-pi") add("19.4.4");
  const row = fs.readFileSync(path.join(__dirname,"../linux/agents.sh"),"utf8").split("\n").find(line=>line.startsWith(name+"|"+currentVersion+"|"));
  const digest = row.split("|").pop();
  const dir = path.join(root,currentVersion);
  const part = path.join(dir,".resume-"+digest), receipt = path.join(dir,".paused-"+digest);
  const id = require("node:crypto").randomUUID();
  fs.writeFileSync(part,"saved update",{mode:0o600});
  fs.writeFileSync(receipt,id+"\n38\n",{mode:0o600});
  assert.equal(run("run",name),oldVersion);
  assert.equal(run("paused").split("\t")[1],id);
  assert.equal(fs.readFileSync(part,"utf8"),"saved update");
  run("uninstall",name);
  assert.equal(run("inventory"),"");
  assert.equal(run("paused"),"");
  assert.ok(!fs.existsSync(part) && !fs.existsSync(receipt) && !fs.existsSync(binary(oldVersion)));
});

test("Pi follows its committed self-update and keeps management commands separate from chat options", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-pi-self-update-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const env = {...process.env,HOME:home,XDG_DATA_HOME:home,TIINY_PI_MODEL_ENDPOINT:"http://localhost:60000/agent-model/v1",TIINY_CLI_MODEL_KEY:"fixture"};
  const launcher = path.join(__dirname,"../linux/agents.sh");
  const invoke = (...args)=>require("node:child_process").spawnSync("sh",[launcher,...args],{env,encoding:"utf8"});
  const version = getReleases().find(row=>row.id==="pi").version;
  const pkg = path.join(home,"tiinyos/linux-agents/pi",version,"package");
  fs.mkdirSync(pkg,{recursive:true});
  fs.writeFileSync(path.join(pkg,"pi"),'#!/bin/sh\nprintf "%s\\n" "$@"\n',{mode:0o755});
  const run = (...args)=>invoke("run","pi",...args);
  const identity = () => invoke("inventory","--details").stdout.trimEnd().split("\t")[2];
  const original = identity();
  assert.ok(original.startsWith(version.slice(1) + "."));
  assert.equal(fs.existsSync(path.join(pkg,".pi-managed")),false);
  assert.match(run("--version").stdout,/--provider\nhardware-box\n--model\ndefault/);
  const managed = path.join(pkg,".pi-managed");
  assert.equal(JSON.parse(fs.readFileSync(path.join(managed,"managed-install.json"))).layout,"releases-v1");
  assert.equal(identity(),original);
  const pointer = path.join(managed,"current-version");
  assert.equal(fs.readFileSync(pointer,"utf8").trim(),version.slice(1));
  const next = path.join(managed,"releases","1.8.0","node_modules",".bin");
  fs.mkdirSync(next,{recursive:true});
  fs.writeFileSync(path.join(next,"pi"),'#!/bin/sh\nprintf "%s\\n" updated "$@" "${TIINY_CLI_MODEL_KEY-unset}"\n',{mode:0o755});
  assert.equal(run("update","--help").stdout,"update\n--help\n");
  fs.writeFileSync(pointer,"1.8.0\n");
  assert.match(identity(),/^1\.8\.0\./);
  assert.equal(run("update","--self").stdout,"updated\nupdate\n--self\nunset\n");
  fs.writeFileSync(pointer,"../invalid\n");
  assert.equal(identity(),undefined);
  assert.notEqual(run("--version").status,0);
  assert.equal(invoke("uninstall","pi").status,0);
  assert.ok(!fs.existsSync(managed));
});

test("Store-launched Oh My Pi selects the Tiiny provider without account onboarding", async t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-omp-open-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const version = getReleases().find(row=>row.linuxAgent==="oh-my-pi").platforms[0].version;
  const release = path.join(home,"tiinyos/linux-agents/oh-my-pi",version);
  fs.mkdirSync(release,{recursive:true});
  fs.writeFileSync(path.join(release,"oh-my-pi"),'#!/bin/sh\nprintf "%s\\n" "$@"\n',{mode:0o755});
  const installer = path.resolve(__dirname,"../linux/agents.sh");
  const env = {...process.env,HOME:home,XDG_DATA_HOME:home};
  delete env.TIINY_PI_MODEL_ENDPOINT;
  const run = () => execFileSync("sh",[installer,"run","oh-my-pi","--version"],{env,encoding:"utf8"}).trim().split("\n");
  assert.deepEqual(run(),["--version"]);
  env.TIINY_PI_MODEL_ENDPOINT="http://localhost:60000/agent-model/v1";
  const [configFlag,config,extensionFlag,extension,...args] = run();
  assert.equal(configFlag,"--config");
  assert.match(fs.readFileSync(config,"utf8"),/startup:\s+setupWizard: false/);
  assert.equal(extensionFlag,"--extension");
  assert.deepEqual(args,["--model","hardware-box/default","--version"]);
  const provider = await import(require("node:url").pathToFileURL(extension).href);
  provider.default({registerProvider(name,settings){
    assert.equal(name,"hardware-box");
    assert.equal(settings.apiKey,"TIINY_CLI_MODEL_KEY");
    assert.equal(settings.models[0].id,"default");
  }});
});

test("a Linux Get requires the same package after a catalog refresh", () => {
  const {matchesLinuxOffer} = require("../linux/agent-store");
  const platform = {name:"linux-x64", app_version:"v1", blob:"pi.tgz", blob_url:"https://example.test/pi", sha256sum:"abc", app_size:300};
  const app = {app_id:"pi", platforms:[platform]};
  const mac = {name:"darwin-arm64", integration:{enabled:true}};
  const body = {app_id:"pi", platforms:[mac]};
  const catalog = {app:[app], integration_body:[body]};
  assert.ok(matchesLinuxOffer(catalog, catalog, "pi"));
  for (const change of [
    {app:[{...app, coming_soon:true}]}, {app:[app,app]}, {app:[{...app, platforms:[platform,platform]}]},
    {app:[{...app, platforms:[{...platform,sha256sum:"def"}]}]}, {integration_body:[]},
    {integration_body:[body,{app_id:"alt",catalog_app_id:"PI",platforms:[platform]}]},
    {integration_body:[{...body, platforms:[mac, platform]}]}, {integration_body:[{...body, platforms:[{...mac,integration:{enabled:false}}]}]},
  ]) assert.equal(matchesLinuxOffer({...catalog,...change}, catalog, "pi"), false);
});

test("packaged availability applies to local launchers until live catalog data arrives", () => {
  const {mergeLinuxAgents} = require("../linux/agent-store");
  const app = {id:"LearnHarness", name:"LearnHarness", comingSoon:true, platforms:[{name:"darwin-arm64"}]};
  const release = getReleases([app]).find(row => row.id === app.id);
  const detail = (apps, inventory) => mergeLinuxAgents(apps, () => false, [release], inventory)[0];
  assert.equal(detail([], []).comingSoon, true);
  assert.equal(detail([], [{catalogId:app.id}]).comingSoon, false);
  assert.equal(detail([{...app, comingSoon:false}], []).comingSoon, false);
});

test("locally managed agents keep their detail actions across catalog replacement and removal", () => {
  const {mergeLinuxAgents, findStoreCard} = require("../linux/agent-store");
  const packages = getReleases().filter(r => r.catalogOnly).map(r => ({
    id:r.id, name:r.name, modelTypes:["Text Generation"], screenshots:[], tags:[],
    platforms:[{name:"linux-x86-64", version:r.version, downloadBytes:123}],
  }));
  for (const release of getReleases(packages).filter(r => r.catalogOnly || r.linuxAgent === "learnharness")) {
    const inventory = [{catalogId:release.id}];
    const newer = {id:release.id, name:release.name, comingSoon:true, platforms:[{name:"linux-x64", version:"v2"}]};
    const withdrawn = {...newer, platforms:[{name:"linux-x64", version:release.version}]};
    for (const apps of [[newer], [withdrawn], []]) {
      const cards = mergeLinuxAgents(apps, () => true, [release], inventory);
      assert.equal(cards.length, 1);
      const detail = findStoreCard(cards, release.id, [release]);
      assert.equal(detail.linuxAgent, release.linuxAgent);
      assert.equal(detail.platforms[0].version, release.version ?? release.platforms[0].version);
      assert.equal(detail.catalogBacked, !!apps.length);
      assert.equal(detail.comingSoon, false);
    }
    assert.deepEqual(mergeLinuxAgents([newer], () => true, [release], []), [newer]);
    if (release.catalogOnly) assert.deepEqual(mergeLinuxAgents([], () => true, [release], []), []);
    const offered = {...newer,comingSoon:false};
    const displayed = (local, tasks) => mergeLinuxAgents([offered], () => true, [release], local, tasks, () => true)[0];
    assert.equal(displayed(inventory).platforms[0].version,"v2");
    for (const card of [displayed([{...inventory[0],installing:true}]),
      displayed(inventory,[{linuxAgent:release.linuxAgent,phase:"paused"}])]) {
      assert.equal(card.platforms[0].version,release.version ?? release.platforms[0].version);
    }
  }
});

test("installed badges match the detail action for desktop aliases and defer to native inventory for other cards", () => {
  const {linuxInstalled} = require("../linux/agent-store");
  const inventory = [{catalogId: "oh-my-pi"}];
  assert.equal(linuxInstalled(inventory, {linuxAgent:"oh-my-pi", id:"ohMyPi"}), true);
  assert.equal(linuxInstalled(inventory, {linuxAgent:"learnharness", id:"LearnHarness"}), false);
  assert.equal(linuxInstalled(inventory, {id:"ohMyPi"}), false);
});

test("a pending install does not earn an installed badge", () => {
  const {linuxInstalled} = require("../linux/agent-store");
  const app = {id:"learnharness", linuxAgent:"learnharness"};
  assert.equal(linuxInstalled([{catalogId:"learnharness", installing:true}], app), false);
});

test("a completed pull from before this download cannot keep a missing service checking forever", () => {
  const {linuxStalePull} = require("../linux/agent-store");
  const now = Date.now(), task = {view:{createdAt:now}};
  const old = {updatedAt:new Date(now - 86400000).toISOString()};
  assert.equal(linuxStalePull(task, old, [], undefined), true);
  assert.equal(linuxStalePull(task, {updatedAt:new Date(now).toISOString()}, [], undefined), false);
  assert.equal(linuxStalePull(task, old, undefined, undefined), false);
  assert.equal(linuxStalePull(task, old, [{}], {}), false);
  assert.equal(linuxStalePull({...task, stream:{}}, old, [], undefined), false);
  task.view.transferFailure = "download-failed";
  assert.equal(linuxStalePull(task, {updatedAt:NaN}, [], undefined), true);
});

test("a rolled-back Memmy service install remains available for retry", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-memmy-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const root = path.join(home, "application");
  const env = {...process.env, HOME:home, XDG_DATA_HOME:path.join(home,"data"), MEMMY_INSTALL_ROOT:root};
  const launcher = path.join(home, ".local/bin/memmy");
  fs.mkdirSync(path.dirname(launcher), {recursive:true});
  fs.writeFileSync(launcher, `#!/bin/sh\nMEMMY_INSTALL_ROOT=${root}\nexport MEMMY_LINUX_SYSTEMD_GATEWAY=1\n`, {mode:0o700});
  const script = path.resolve(__dirname, "../linux/agents.sh");
  const inventory = () => execFileSync("sh", [script, "inventory"], {env, encoding:"utf8"}).trim();
  assert.equal(inventory(), "");
  const app = path.join(root, "current/App/memmy-agent/dist/main.js");
  fs.mkdirSync(path.dirname(app), {recursive:true});
  fs.writeFileSync(app, "");
  assert.equal(inventory(), "memmy");
});

test("uninstall removes a managed agent from inventory and keeps its data and other agents", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-remove-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const env = {...process.env, HOME:home, XDG_DATA_HOME:path.join(home,"data")};
  const script = path.resolve(__dirname, "../linux/agents.sh");
  const run = (...args) => execFileSync("sh", [script, ...args], {env, encoding:"utf8"});
  for (const agent of getReleases().filter(app => ["learnharness", "coopanion"].includes(app.linuxAgent))) {
    const dir = path.join(env.XDG_DATA_HOME, "tiinyos/linux-agents", agent.linuxAgent, agent.platforms[0].version);
    fs.mkdirSync(dir, {recursive:true});
    fs.writeFileSync(path.join(dir, agent.linuxAgent + ".AppImage"), "", {mode:0o700});
    fs.writeFileSync(path.join(dir, "user-file"), "keep");
  }
  const before = run("inventory").trim().split("\n");
  assert.deepEqual(before, ["learnharness", "coopanion"]);
  run("uninstall", "learnharness");
  run("uninstall", "learnharness");
  assert.equal(run("inventory").trim(), "coopanion");
  const root = path.join(env.XDG_DATA_HOME, "tiinyos/linux-agents/learnharness");
  assert.equal(fs.readFileSync(path.join(root, fs.readdirSync(root)[0], "user-file"), "utf8"), "keep");
});

test("Get prepares and repairs the AppImage provider and Open works offline", async t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-provider-install-"));
  t.after(() => fs.rmSync(home, {recursive:true,force:true}));
  const integration = path.join(home,"integrations/appimage");
  fs.mkdirSync(integration,{recursive:true});
  const write = (name, value) => fs.writeFileSync(path.join(home,name),value,{mode:0o700});
  write("app",'#!/bin/sh\necho launched\n');
  write("configure.cjs", `const path=require('path'),os=require('os'),fs=require('fs');
    const folder=path.join(os.homedir(),'Library/Application Support');
    fs.writeFileSync(path.join(folder,'configured'),process.argv[2]);`);
  execFileSync("python3",["-m","zipfile","-c","driver.zip","configure.cjs"],{cwd:home});
  const digest = file => require("node:crypto").createHash("sha256").update(fs.readFileSync(path.join(home,file))).digest("hex");
  const script = fs.readFileSync(path.join(__dirname,"../linux/agents.sh"),"utf8");
  write("agents.sh",script.replace(/^(learnharness\|[^\n]+\|)[a-f0-9]{64}$/m,"$1"+digest("app")));
  const provider = fs.readFileSync(path.join(__dirname,"../linux/integrations/appimage/provider.py"),"utf8");
  write("integrations/appimage/provider.py",provider.replace(/DIGEST = "[a-f0-9]{64}"/,'DIGEST = "'+digest("driver.zip")+'"'));
  write("curl",`#!/bin/sh
while [ "$#" -gt 1 ]; do
  case "$1" in
    --output) cp "$HOME/app" "$2"; exit $? ;;
    -o) cp "$HOME/driver.zip" "$2"; exit $? ;;
  esac
  shift
done
exit 2
`);
  const env={...process.env,HOME:home,XDG_DATA_HOME:path.join(home,"data"),XDG_CONFIG_HOME:home,PATH:home+":"+process.env.PATH};
  const run=(action,extra={})=>execFileSync("sh",[path.join(home,"agents.sh"),action,"learnharness"],{env:{...env,...extra},stdio:"pipe",encoding:"utf8"});
  fs.renameSync(path.join(home,"driver.zip"),path.join(home,"saved.zip"));
  assert.throws(()=>run("install"));
  assert.throws(()=>run("installed"));
  fs.renameSync(path.join(home,"saved.zip"),path.join(home,"driver.zip"));
  run("install");
  const releaseDir = path.join(env.XDG_DATA_HOME,"tiinyos/linux-agents/learnharness",getReleases().find(app=>app.linuxAgent==="learnharness").platforms[0].version);
  const {spawn} = require("node:child_process");
  const {once} = require("node:events");
  fs.renameSync(path.join(home,"driver.zip"),path.join(integration,"provider.zip"));
  write("curl","#!/bin/sh\nexit 99\n"); // A packaged repair must work offline.
  for (const queued of [false,true]) {
    fs.rmSync(path.join(releaseDir,"provider-linux"),{recursive:true});
    const lock = queued && spawn("flock",[path.join(releaseDir,".install.lock"),"sh","-c","echo locked; cat >/dev/null"],{stdio:["pipe","pipe","ignore"]});
    if (lock) await once(lock.stdout,"data");
    const child=spawn("/bin/sh",[path.join(home,"agents.sh"),"install","learnharness"],{
      env:{...env,TIINY_STORE_CONTROL:"1"},stdio:["pipe","ignore","pipe"],detached:true,
    });
    const finished=once(child,"close");
    const phases=[];
    require("../linux/agent-store").superviseLinuxDownload(child,(_label,phase)=>{
      phases.push(phase);
      if (phase==="queued") lock.stdin.end();
    });
    const timer=setTimeout(()=>process.kill(-child.pid,"SIGKILL"),3000);
    try {
      assert.deepEqual(await finished,[0,null],"repair must acknowledge verification when the AppImage is already cached");
      assert.deepEqual(phases,queued?["queued","verifying","installing"]:["verifying","installing"]);
      assert.ok(fs.existsSync(path.join(releaseDir,"provider-linux/configure.cjs")));
    } finally {
      clearTimeout(timer);
      if (lock) lock.stdin.end();
    }
  }
  assert.equal(fs.existsSync(path.join(home,"configured")),false);
  assert.match(run("run",{TIINY_CLI_MODEL_ENDPOINT:"http://localhost/v1",TIINY_CLI_MODEL_KEY:"fixture"}),/launched/);
  assert.equal(fs.readFileSync(path.join(home,"configured"),"utf8"),"configure");
});

test("an AppImage opens in extraction mode when the host lacks a usable FUSE helper", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-fuse-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const bin = path.join(home,"bin");
  fs.mkdirSync(bin);
  for (const name of ["uname","awk","dirname","stat"])
    fs.symlinkSync(execFileSync("sh",["-c",'command -v "$1"',"_",name],{encoding:"utf8"}).trim(),path.join(bin,name));
  const script = path.join(__dirname,"../linux/agents.sh");
  const env = {HOME:home,XDG_DATA_HOME:home,PATH:bin};
  const release = getReleases().find(app=>app.linuxAgent==="zcode");
  const dir = path.join(home,"tiinyos/linux-agents/zcode",release.platforms[0].version);
  fs.mkdirSync(dir,{recursive:true});
  fs.writeFileSync(path.join(dir,"zcode.AppImage"),'#!/bin/sh\nprintf %s "${APPIMAGE_EXTRACT_AND_RUN:-mounted}"\n',{mode:0o700});
  const run = () => execFileSync("/bin/sh",[script,"run","zcode"],{env,encoding:"utf8"});
  assert.equal(run(),"1");
  fs.writeFileSync(path.join(bin,"fusermount3"),"#!/bin/sh\nexit 1\n",{mode:0o700});
  assert.equal(run(),"1");
});

test("Hermes uninstall is offered only for the launcher installed by the Store", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-hermes-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const bin = path.join(home, ".local/bin");
  fs.mkdirSync(bin, {recursive:true});
  const env = {...process.env, HOME:home, XDG_DATA_HOME:path.join(home, "data"), PATH:bin+":"+process.env.PATH};
  const entry = path.join(bin, "hermes");
  const installer = `#!/bin/sh
cat > "$HOME/.local/bin/hermes" <<'BIN'
#!/bin/sh
[ "$#" = 2 ] && [ "$1" = uninstall ] && [ "$2" = --yes ] || exit 9
rm -- "$0"
BIN
chmod 700 "$HOME/.local/bin/hermes"
`;
  const fixture = path.join(home, "installer.sh");
  fs.writeFileSync(fixture, installer);
  fs.writeFileSync(path.join(bin, "curl"), '#!/bin/sh\nwhile [ "$1" != --output ]; do shift; done\ncp "$HOME/installer.sh" "$2"\n', {mode:0o700});
  const hash = require("node:crypto").createHash("sha256").update(installer).digest("hex");
  const script = path.join(home, "agents.sh");
  const original = fs.readFileSync(path.join(__dirname, "../linux/agents.sh"), "utf8");
  fs.writeFileSync(script, original.replace(/^(hermes\|[^\n]+\|)[a-f0-9]{64}$/m, "$1"+hash));
  const run = (...args) => execFileSync("sh", [script, ...args], {env, encoding:"utf8", stdio:"pipe"}).trim();
  fs.writeFileSync(entry, "#!/bin/sh\nexit 0\n", {mode:0o700});
  assert.equal(run("inventory", "--actions"), "hermes");
  assert.throws(() => run("uninstall", "hermes"), /publisher/);
  run("install", "hermes");
  assert.equal(run("inventory", "--actions"), "hermes\tuninstall");
  fs.appendFileSync(entry, "# external replacement\n");
  assert.equal(run("inventory", "--actions"), "hermes");
  assert.throws(() => run("uninstall", "hermes"), /publisher/);
  run("install", "hermes");
  run("uninstall", "hermes");
  assert.equal(run("inventory", "--actions"), "");
});

test("Hermes switches profiles, rotates its model key and restores later user edits", t => {
  const integration = path.join(__dirname, "../.scratch/pack-stage/linux/integrations/hermes");
  if (!fs.existsSync(path.join(integration, "hermes-config.cjs"))) return t.skip("Build the desktop to test the publisher driver");
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-hermes-provider-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const bridge = path.join(home,"provider.cjs");
  fs.copyFileSync(path.join(__dirname,"../linux/integrations/hermes/provider.cjs"),bridge);
  for (const file of ["hermes-config.cjs","vendor"]) fs.symlinkSync(path.join(integration,file),path.join(home,file));
  const one=path.join(home,"first"), two=path.join(home,"second");
  for (const profile of [one,two]) {
    fs.mkdirSync(profile);
    fs.writeFileSync(path.join(profile,"config.yaml"),"model:\n  default: original\n");
    fs.writeFileSync(path.join(profile,".env"),"OTHER=before\n");
  }
  const run=(action,profile,key="key-1")=>execFileSync(process.execPath,[bridge,action,home],{stdio:"pipe",env:{
    HOME:home,HERMES_HOME:profile,TIINY_CLI_MODEL_ENDPOINT:"http://localhost/agent-model/v1",TIINY_CLI_MODEL_KEY:key,
  }});
  const read=(profile,file)=>fs.readFileSync(path.join(profile,file),"utf8");
  run("configure",one);
  run("configure",one,"key-2");
  assert.match(read(one,".env"),/TIINY_API_KEY="key-2"/);
  assert.ok(!read(one,".env").includes("key-1"));
  assert.equal(fs.statSync(path.join(one,".env")).mode & 0o777,0o600);
  run("configure",two);
  assert.equal(read(one,".env"),"OTHER=before\n");
  assert.match(read(one,"config.yaml"),/default: original/);
  fs.writeFileSync(path.join(two,".env"),read(two,".env").replace("OTHER=before","OTHER=after"));
  run("uninstall",one);
  assert.equal(read(two,".env"),"OTHER=after\n");
  assert.match(read(two,"config.yaml"),/default: original/);
  assert.ok(!fs.existsSync(path.join(home,"hermes-provider-home.json")));
});

test("Memmy uninstall protects replaced services and resumes after a failed systemd reload", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-memmy-remove-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const data = path.join(home, "data");
  const root = path.join(home, "memmy");
  const units = path.join(home, "units");
  const bin = path.join(home, ".local/bin");
  const dir = path.join(data, "tiinyos/linux-agents/memmy/1.3.1");
  for (const folder of [dir, units, bin]) fs.mkdirSync(folder, {recursive:true});
  const env = {...process.env, HOME:home, XDG_DATA_HOME:data, MEMMY_INSTALL_ROOT:root, MEMMY_SYSTEMD_USER_DIR:units, PATH:bin+":"+process.env.PATH};
  const originalData = path.join(home, "My 100% Data");
  fs.mkdirSync(originalData);
  env.MEMMY_MEMORY_DB = path.join(originalData, "memory.sqlite");
  const installer = path.join(home, "installer.sh");
  fs.writeFileSync(installer, `set -eu
test -z "\${ELECTRON_RUN_AS_NODE-}"
release="$MEMMY_INSTALL_ROOT/releases/$MEMMY_VERSION-123-456"
mkdir -p "$release/App/memmy-agent/dist"
touch "$release/App/memmy-agent/dist/main.js"
ln -s "$release" "$MEMMY_INSTALL_ROOT/current"
for app in memmy memmy-memory; do
  printf '#!/bin/sh\\n' > "$MEMMY_BIN_DIR/$app"
  chmod 700 "$MEMMY_BIN_DIR/$app"
done
for unit in memmy-gateway memmy-memory; do echo "$unit" > "$MEMMY_SYSTEMD_USER_DIR/$unit.service"; done
db=\${MEMMY_MEMORY_DB:-"$HOME/.memmy/memory-service/memory.sqlite"}
printf 'ExecStart="/example/node" "server.js" --db "%s"\n' "\${db//%/%%}" >> "$MEMMY_SYSTEMD_USER_DIR/memmy-memory.service"
`);
  fs.writeFileSync(path.join(bin, "systemctl"), `#!/bin/sh
case "$2" in
 show) echo "$MEMMY_SYSTEMD_USER_DIR/$5" ;;
 disable) echo disabled >> "$HOME/calls" ;;
 daemon-reload) test ! -f "$HOME/reload-fails" ;;
 *) exit 2 ;;
esac
`, {mode:0o700});
  // A desktop distribution may supply Electron without a system Node executable.
  for (const tool of ["sh","bash","awk","dirname","uname","mkdir","touch","ln","chmod","rm","mv","flock","stat","id","grep","mktemp","sha256sum"]) {
    fs.symlinkSync(execFileSync("sh",["-c",'command -v "$1"',"fixture",tool],{encoding:"utf8"}).trim(),path.join(bin,tool));
  }
  env.PATH = bin;
  env.TIINY_ELECTRON = process.env.TIINY_TEST_ELECTRON || process.execPath;
  delete env.TIINY_PROVIDER_NODE;
  const digest = require("node:crypto").createHash("sha256").update(fs.readFileSync(installer)).digest("hex");
  const script = path.join(home,"agents.sh");
  fs.writeFileSync(script,fs.readFileSync(path.join(__dirname,"../linux/agents.sh"),"utf8")
    .replace(/^(memmy\|[^\n]+\|)[a-f0-9]{64}/m,"$1"+digest));
  fs.symlinkSync(path.join(__dirname,"../linux/memmy.js"),path.join(home,"memmy.js"));
  const run = (command, args) => execFileSync(command, args, {env, encoding:"utf8", stdio:"pipe"}).trim();
  const install = () => {
    fs.writeFileSync(path.join(dir,".resume-"+digest),fs.readFileSync(installer),{mode:0o600});
    return run("sh",[script,"install","memmy"]);
  };
  const inventory = () => run("sh", [script, "inventory", "--actions"]);
  const uninstall = () => run("sh", [script, "uninstall", "memmy"]);
  install();
  install();
  assert.equal(inventory(), "memmy\tuninstall");
  const runtime = fs.realpathSync(path.join(root, "current"));
  const receipt = path.join(dir, "memmy-install.json");
  const currentRecord = JSON.parse(fs.readFileSync(receipt));
  assert.ok(currentRecord.dataPaths.includes(env.MEMMY_MEMORY_DB));
  delete env.MEMMY_MEMORY_DB;
  fs.rmdirSync(originalData);
  fs.symlinkSync(runtime, originalData);
  for (const legacy of [false, true]) {
    if (legacy) {
      const {dataPaths, ...oldRecord} = currentRecord;
      fs.writeFileSync(receipt, JSON.stringify(oldRecord));
    }
    assert.equal(inventory(), "memmy");
    assert.throws(uninstall, /data path/);
  }
  fs.unlinkSync(originalData);
  fs.mkdirSync(originalData);
  assert.equal(inventory(), "memmy\tuninstall");
  const movedWorkspace = path.join(home, "moved-workspace");
  fs.symlinkSync(path.join(root, "current"), movedWorkspace);
  const notes = path.join(runtime, "study-notes");
  fs.writeFileSync(notes, "keep my notes");
  env.MEMMY_AGENT_WORKSPACE = path.join(movedWorkspace, "study-notes");
  assert.equal(inventory(), "memmy", "offer Open only when removal would delete the workspace");
  assert.throws(uninstall, /data|workspace/i);
  assert.equal(fs.readFileSync(notes, "utf8"), "keep my notes");
  assert.ok(!fs.existsSync(path.join(home, "calls")), "uninstall stopped a service before checking its data");
  fs.renameSync(notes, path.join(home, "study-notes"));
  env.MEMMY_AGENT_WORKSPACE = path.join(home, "study-notes");
  assert.equal(inventory(), "memmy\tuninstall");
  const unit = path.join(units, "memmy-memory.service");
  const originalUnit = fs.readFileSync(unit);
  fs.appendFileSync(unit, "external changes\n");
  assert.equal(inventory(), "memmy");
  assert.throws(uninstall, /changed since the Store/);
  assert.ok(!fs.existsSync(path.join(home, "calls")));
  fs.writeFileSync(unit, originalUnit);
  const other = path.join(root, "releases/another-release");
  fs.mkdirSync(other);
  fs.writeFileSync(path.join(home, "reload-fails"), "");
  const marker = path.join(data, "tiinyos/linux-agents/.inventory-changed");
  fs.writeFileSync(marker, "");
  fs.utimesSync(marker, 1, 1);
  assert.throws(uninstall);
  assert.ok(fs.statSync(marker).mtimeMs > 1000, "wake an open Store after CLI removal fails");
  assert.equal(inventory(), "memmy\tfinish-uninstall");
  assert.equal(run("sh", [script, "inventory"]), "");
  assert.throws(() => run("sh", [script, "installed", "memmy"]));
  assert.throws(() => run("sh", [script, "run", "memmy"]), /uninstall/i);
  assert.throws(() => run("sh", [script, "install", "memmy"]), /uninstall/i);
  fs.unlinkSync(path.join(bin, "memmy"));
  assert.equal(inventory(), "memmy\tfinish-uninstall", "resume after the launcher was deleted");
  fs.writeFileSync(unit, "replacement unit");
  assert.equal(inventory(), "memmy\tuninstall-blocked");
  assert.throws(uninstall, /changed since the Store/);
  assert.equal(fs.readFileSync(unit, "utf8"), "replacement unit");
  fs.unlinkSync(unit);
  fs.unlinkSync(path.join(home, "reload-fails"));
  uninstall();
  assert.equal(inventory(), "");
  assert.ok(fs.existsSync(other));
  assert.equal(fs.readFileSync(path.join(home, "calls"), "utf8"), "disabled\n");
  uninstall();
  fs.rmdirSync(other);
  env.MEMMY_AGENT_WORKSPACE = path.join(root, "current", "my-workspace");
  install();
  assert.equal(inventory(), "memmy");
  assert.throws(uninstall, /publisher/);
});

test("a background fallback preserves the scoped display while Get validates the returned catalog", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const {adaptCatalogDisplay,adaptWebDownloads,adaptStoreGateway} = require("../linux/agent-store");
  const source = adaptCatalogDisplay(adaptWebDownloads(raw),"fixture-catalog");
  const section = (a,b) => source.slice(source.indexOf(a),source.indexOf(b,source.indexOf(a)));
  const gateway = desktopAsset(t, ["dist","main","vault-legacy-stream-types"]);
  const record = id => ({app:[{id}]});
  const parseAgentCatalog = raw => ({apps:raw.app.map(app=>({platforms:[],...app})),promotions:[]});
  const deps = {
    module:{}, require:()=>record("bundled"), node_crypto:require("node:crypto"),
    require_vault_legacy_stream_types:new Function("exports",adaptStoreGateway(gateway) + ";return exports;")({}),
    captureResourceAuthority:entry=>entry.session(),sameResourceAuthority:(a,b)=>a===b,
    deviceDisconnectTraceEnabled:()=>false,agentDisplayScope:id=>id,agentPublicArtworkScope:id=>id,agentArtworkUses:[],agentArtworkReferences:()=>({}),parseAgentCatalog,
  };
  const make = new Function(...Object.keys(deps),
    vendorModule(source,"pc-service-origin.ts") + vendorModule(source,"pc-service-urls.ts") +
    section("var agentCatalogLimits =", "function fields$12") +
    vendorModule(source,"agent-metadata-read.ts") +
    source.slice(source.lastIndexOf("function linuxPackagedCatalog()")) +
    ";return createAgentMetadataReadOwner;")(...Object.values(deps));
  let notifications = 0;
  deps.module.linuxCatalogChanged = () => { notifications++; };
  let authority = {id:"fixture", key:"test", generation:1, session:{}}, sourceHeader = "packaged", denied = false;
  const noProfile = make({
    entry:{read:()=>({page:"workspace",phase:"idle",targetGeneration:1}),session:()=>authority},
    pcServiceOrigin:"http://127.0.0.1:60000",fetch:()=>{throw Error("unexpected network read");},
  });
  t.after(()=>noProfile.close());
  const cold = await noProfile.readCatalog(new AbortController().signal, false, ()=>true, true);
  assert.equal(cold.value.apps[0].id,"bundled");
  assert.equal(cold.refresh,true);
  const writes = [], saved = Promise.withResolvers();
  let disk = saved.promise, deviceReply, publisherDelay, responseBody;
  const verified = [];
  const service = make({
    entry:{read:()=>({page:"workspace",phase:"idle",targetGeneration:1}),session:()=>authority,
      verifySession:session=>verified.push(session)},
    pcServiceOrigin:"http://127.0.0.1:60000",
    displayCache:{readCatalog:()=>disk,writeCatalog:(scope,value)=>writes.push([scope,value.apps[0].id]),invalidateCatalog:()=>{}},
    fetch:async url=>{
      if (deviceReply) return deviceReply.promise;
      if (publisherDelay) await publisherDelay.promise;
      const headers = {"Content-Type":"application/json","X-PC-Service-Response-Source":sourceHeader?"pc-service":"device-upstream"};
      if (sourceHeader) headers["X-Tiiny-Catalog-Source"]=sourceHeader;
      const response = new Response(responseBody ?? JSON.stringify(record(sourceHeader || "live")),{headers,status:denied || 200});
      Object.defineProperty(response,"url",{value:url,configurable:true});
      return response;
    },
  });
  t.after(()=>service.close());
  const read = (fresh, displayOnly=true) => service.readCatalog(new AbortController().signal,fresh,()=>true,displayOnly);
  const id = result => { assert.equal(result.ok,true,result.error); return result.value.apps[0].id; };
  const first = await Promise.race([read(false), new Promise(resolve => setImmediate(() => resolve(null)))]);
  assert.ok(first, "display waited for the unfinished profile read");
  assert.equal(id(first), "bundled");
  assert.equal(first.refresh, true);
  assert.equal(id(await read(true)),"packaged");
  const beforeSaved = notifications;
  saved.resolve(parseAgentCatalog(record("saved")));
  await saved.promise;
  assert.equal(id(await read(false)),"saved");
  assert.equal(notifications, beforeSaved + 1);
  assert.equal(id(await read(true)),"saved");
  assert.equal(id(await read(true,false)),"packaged");
  assert.deepEqual(writes,[]);
  sourceHeader = "snapshot";
  assert.equal(id(await read(true)),"saved","an expired public catalog displaced the saved device listing");
  assert.equal(id(await read(true,false)),"snapshot");
  sourceHeader = "publisher";
  const beforePublisher = notifications;
  // Another desktop consumer refreshes metadata while the Store is idle.
  t.mock.timers.enable({apis:["setTimeout"]});
  publisherDelay = Promise.withResolvers();
  const pending = service.read(new AbortController().signal, true, () => true);
  await new Promise(resolve => setImmediate(resolve));
  t.mock.timers.tick(64000); // Device nginx timeout followed by the publisher lookup.
  publisherDelay.resolve();
  assert.equal((await pending).ok, true, "catalog expired before the fallback response");
  publisherDelay = undefined;
  t.mock.timers.reset();
  assert.equal(notifications, beforePublisher + 1, "open Store missed the publisher update");
  assert.equal(id(await read(false)), "publisher");
  assert.equal(id(await read(true)), "publisher");
  assert.equal(notifications, beforePublisher + 1, "identical listings woke the Store again");
  sourceHeader = "snapshot";
  assert.equal(id(await read(true)), "publisher");
  sourceHeader = "";
  assert.equal(id(await read(true)),"live");
  sourceHeader = "publisher";
  assert.equal(id(await read(true)), "live");
  sourceHeader = "snapshot";
  assert.equal(id(await read(true)),"live");
  assert.equal(id(await read(true,false)),"snapshot");
  const current = await service.read(new AbortController().signal, false, () => true);
  assert.equal(service.capturePublication().grant, current);
  assert.ok(service.isLatest(service.capturePublication()));
  assert.equal(current.value.app[0].id, "snapshot");
  assert.equal(service.matchesLinuxHistory(raw => raw.app[0].id === "snapshot"), false);
  assert.equal(service.matchesLinuxHistory(raw => raw.app[0].id === "live"), true);
  assert.deepEqual(writes,[["fixture","live"]]);
  responseBody = "<html>Service unavailable</html>";
  assert.equal(id(await read(true)), "live");
  assert.equal((await read(true,false)).error, "invalid-response");
  responseBody = undefined;
  denied = 401;
  assert.equal((await read(true)).error,"unauthenticated");
  assert.equal((await read(true)).error,"unauthenticated");
  assert.deepEqual(verified, [authority.session]);
  denied = 403;
  assert.equal((await read(true)).error,"forbidden");
  assert.equal(verified.length,1);
  assert.equal((await read(false)).error,"forbidden");
  denied = false;
  authority = {id:"other",key:"other-test",generation:2};
  disk = Promise.resolve(undefined);
  assert.equal(id(await read(false)),"bundled");
  assert.ok(service.matchesLinuxHistory(() => false));
  assert.equal(id(await read(true)),"snapshot");
  sourceHeader = "packaged";
  assert.equal(id(await read(true)),"snapshot");
  const oldDisk = Promise.withResolvers();
  authority = {id:"retired",key:"test-retired",generation:3};
  disk = oldDisk.promise;
  assert.equal(id(await read(false)), "bundled");
  authority = {id:"selected",key:"test-selected",generation:4};
  disk = Promise.resolve(parseAgentCatalog(record("selected")));
  service.observeSession();
  await disk;
  oldDisk.resolve(parseAgentCatalog(record("retired")));
  await oldDisk.promise;
  assert.equal(id(await read(false)), "selected");
  authority = {id:"offline",key:"test-offline",generation:5};
  const offlineDisk = Promise.withResolvers();
  disk = offlineDisk.promise;
  deviceReply = Promise.withResolvers();
  assert.equal(id(await read(false)), "bundled");
  const refresh = read(true);
  offlineDisk.resolve(parseAgentCatalog(record("offline-saved")));
  await offlineDisk.promise;
  deviceReply.reject(Error("device connection lost"));
  assert.equal(id(await refresh), "offline-saved");
  assert.equal(id(await read(true)), "offline-saved");
  assert.equal((await read(true,false)).error, "unavailable");
  deviceReply = undefined;
  denied = 403;
  assert.equal((await read(true)).error, "forbidden");
  assert.equal((await read(false)).error, "forbidden");
});

test("a late saved catalog cannot overwrite a live reply or survive access loss", async t => {
  const source = desktopAsset(t, ["dist","renderer","assets","agent-artwork-source"]);
  if (!source) return;
  const adapted = require("../linux/agent-store").adaptCatalogController(source);
  const begin = adapted.indexOf("function me("), end = adapted.indexOf("function _e(e){return e.apps");
  assert.ok(begin >= 0 && end > begin);
  const events = new EventTarget();
  const changed = () => events.dispatchEvent(new Event("tiiny-linux:catalog-changed"));
  const create = new Function("window", adapted.slice(begin, end) + ";return ge;")(events);
  const bundled = {apps:["bundled"]}, saved = {apps:["saved"]}, live = {apps:["live"]};
  const reads = [];
  const owner = create({isCurrent:()=>true, subscribeVisibility:()=>()=>{}, read:(fresh, signal)=>{
    const pending = Promise.withResolvers();
    reads.push({fresh,signal,...pending});
    return pending.promise;
  }});
  const tick = () => new Promise(resolve=>setImmediate(resolve));
  owner.start();
  changed(); // Main published the saved catalog while the initial IPC reply was in flight.
  reads[0].resolve({ok:true,value:bundled,refresh:true});
  await tick();
  assert.deepEqual(reads.map(r=>r.fresh),[false,true,false]);
  changed();
  reads[3].resolve({ok:true,value:saved});
  await tick();
  reads[2].resolve({ok:true,value:bundled});
  await tick();
  assert.equal(owner.getSnapshot().catalog,saved, "older display reply replaced a newer one");
  changed();
  reads[1].resolve({ok:true,value:live});
  await tick();
  reads[4].resolve({ok:true,value:saved});
  await tick();
  assert.equal(owner.getSnapshot().catalog,live);
  owner.refresh();
  owner.setVisible(false);
  changed();
  assert.equal(reads.length,6);
  owner.setVisible(true);
  assert.deepEqual(reads.slice(5).map(r=>r.fresh),[true,true,false]);
  reads[7].resolve({ok:false,error:"forbidden"});
  await tick();
  assert.ok(owner.getSnapshot().retired);
  assert.ok(reads[6].signal.aborted);
  reads[6].resolve({ok:true,value:live});
  await tick();
  assert.equal(owner.getSnapshot().catalog,undefined);
});

function desktopAsset(t, parts) {
  const asar = process.env.TIINY_TEST_ASAR || path.join(os.homedir(), ".local/share/tiinyos/app/1.1.5/app.asar");
  if (!process.env.TIINY_TEST_ASAR && !fs.existsSync(asar)) {
    t.skip("Requires the TiinyOS 1.1.5 desktop package");
    return;
  }
  const bytes = fs.readFileSync(asar);
  const header = JSON.parse(bytes.toString("utf8", 16, 16 + bytes.readUInt32LE(12)));
  const asset = parts.reduce((node, name) => {
    const key = name in node.files ? name : bundleAsset(Object.keys(node.files), name);
    assert.ok(key, "Missing or ambiguous bundle asset " + name);
    return node.files[key];
  }, header);
  const start = 8 + bytes.readUInt32LE(4) + Number(asset.offset);
  return bytes.toString("utf8", start, start + asset.size);
}

// The bundler labels each module with its source path. Match the file name because modules move between packages.
function vendorModule(source, file) {
  const label = new RegExp("^// \\S*/" + file.replaceAll(".", "\\.") + "$", "m").exec(source);
  assert.ok(label, "Missing desktop module " + file);
  const body = source.slice(label.index + label[0].length);
  return body.slice(0, body.search(/^\/\/ (?:src|\.\.)\/\S+$/m));
}

function desktopMain(t) {
  const source = desktopAsset(t, ["dist","main","index.js"]);
  return source && require("../linux/agent-store").adaptWebDownloads(source);
}

test("the workspace preload waits for a slow catalog and TiinySound Get", async t => {
  const raw = desktopAsset(t, ["dist","preload","index.js"]);
  if (!raw) return;
  const root = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-preload-"));
  t.after(() => fs.rmSync(root,{recursive:true,force:true}));
  const asar = path.join(root,"app.asar");
  const preload = path.join(asar,"dist/preload/index.js");
  fs.mkdirSync(path.dirname(preload),{recursive:true});
  fs.writeFileSync(preload,raw);
  const main = require("../linux/agent-store").prepareStorePreload(asar, desktopMain(t));
  const file = path.join(root,"linux-store-preload.js");
  assert.ok(main.includes('preload: role === "workspace" ? '+JSON.stringify(file)));
  assert.equal(fs.readFileSync(preload,"utf8"),raw);
  t.mock.timers.enable({apis:["setTimeout"]});
  for (const [source, stock] of [[raw,true],[fs.readFileSync(file,"utf8"),false]]) {
    const create = new Function("require",source.slice(0,source.indexOf("// src/preload/index.ts"))+
      "\nreturn createDesktopBridge;")(() => ({}));
    const get = Promise.withResolvers(), catalog = Promise.withResolvers(), submitted = [];
    const bridge = create({invoke(channel) {
      if (channel.endsWith(":cancel")) return Promise.resolve({ok:true,value:true});
      submitted.push(channel);
      return channel.endsWith(":read") ? catalog.promise : get.promise;
    }},{},{windowRole:"workspace"});
    const scope = {authorityGeneration:1,targetGeneration:1};
    const read = bridge.api.agentCatalog.read({...scope,token:1,fresh:true});
    const command = bridge.api.webAgentDownloads.command({...scope,catalogId:"wa-tiinymusic",action:"get"});
    t.mock.timers.tick(64_000);
    catalog.resolve({ok:true,value:{ok:true,value:{apps:[],promotions:[],metadataBytes:2}}});
    get.resolve({ok:true,value:true});
    const [display,result] = await Promise.all([read,command]);
    assert.equal(display.ok,!stock);
    assert.deepEqual(result,stock ? {ok:false,error:"outcome-unknown"} : {ok:true,value:true});
    assert.deepEqual(submitted,["tiinyos:agent-catalog:read","tiinyos:web-agent-download:command"]);
    bridge.dispose();
  }
});

test("Model Store likes follow the effective reachable address after DHCP changes", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const source = require("../linux/workspace-reads").adaptWorkspaceReads(raw);
  const makeResolver = new Function("node_net","localUrl","readServiceJson",
    vendorModule(source,"pc-device-address.ts")+vendorModule(source,"model-store-like-device-origin.ts")+"\nreturn createModelStoreLikeDeviceOriginResolver;")(
    require("node:net"),(route,protocol,origin)=>origin+route,response=>response.json());
  const old="192.168.0.120", lan="192.168.0.165", usb="172.29.41.121";
  const device = {id:"fixture",local:false};
  const ep = (address,kind) => ({family:"ipv4",reachable:true,address,kind});
  const wifi = ep(old,"wifi"), responder = ep(lan,"other"), cable = ep(usb,"usb");
  const network = {device_id:device.id,local:false,reachable:true,device_ip:lan,ipv4:[lan,old,usb],endpoints:[wifi,cable,responder]};
  const local = {...network,local:true,device_ip:usb,ipv4:[usb,old,lan]};
  const list = {devices:[network],local_devices:[local],effective_device:{...network}};
  const resolver = makeResolver({pcServiceOrigin:"http://localhost",fetch:async url=>{
    assert.equal(url,"http://localhost/devices_list");
    return Response.json(list);
  }});
  const read = () => resolver({device},new AbortController().signal);
  assert.equal(await read(),"http://"+lan);
  responder.reachable = false;
  assert.equal(await read(),"http://"+old);
  responder.reachable = true;
  list.effective_device.device_ip = old;
  assert.equal(await read(),"http://"+old);
  list.effective_device = {...local};
  assert.equal(await read(),undefined);
  device.local = true;
  assert.equal(await read(),"http://"+usb);
  list.effective_device.device_id = "other";
  assert.equal(await read(),undefined);
});

test("Model Store shares a pending directory timeout and a manual retry can recover", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const src = require("../linux/workspace-reads").adaptWorkspaceReads(raw);
  const module = vendorModule(src,"model-store-source.ts");
  class ReadError extends Error { constructor(kind, status) { super(kind); this.kind=kind; this.httpStatus=status; } }
  const create = new Function("ModelReadError","decodeDesktopStoreDirectory","decodeDesktopStoreCategories",
    module + "\nreturn createDesktopStoreSource;")(ReadError,rows=>rows,rows=>rows);
  const first = Promise.withResolvers();
  let directories=0, categories=0;
  const transport = {
    storeDirectory:() => ++directories === 1 ? first.promise : ["recovered"],
    storeCategories:() => { categories++; throw new ReadError("unavailable",504); },
  };
  const source = create({transport,isCurrent:()=>true,isSourceCurrent:()=>true});
  const signal = new AbortController().signal;
  source.primeDirectory();
  const read = source.readDirectory(signal);
  first.reject(new ReadError("timeout"));
  assert.deepEqual(await read,{ok:false,reason:"timeout"});
  assert.equal(directories,1);
  assert.deepEqual(await source.readCategories(signal),{ok:false,reason:"unavailable"});
  assert.equal(categories,1);
  assert.deepEqual(await source.readDirectory(signal),{ok:true,value:["recovered"]});
  assert.equal(directories,2);
});

test("Model Store recovers a short startup gateway error for pages joining the prefetch", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const src = require("../linux/workspace-reads").adaptWorkspaceReads(raw);
  const module = vendorModule(src,"model-store-source.ts");
  class ReadError extends Error { constructor(kind) { super(kind); this.kind=kind; this.httpStatus=502; } }
  const create = new Function("ModelReadError","decodeDesktopStoreDirectory",module+"\nreturn createDesktopStoreSource;")(ReadError,rows=>rows);
  for (const retire of [false,true]) {
    let reads=0;
    const retrying = Promise.withResolvers();
    const source=create({isCurrent:()=>true,isSourceCurrent:()=>true,transport:{storeDirectory:async()=>{
      if (++reads===1) { retrying.resolve(); throw new ReadError("unavailable"); }
      return ["Recovered"];
    }}});
    source.primeDirectory();
    const read=source.readDirectory(new AbortController().signal);
    await retrying.promise;
    if (retire) source.retireReads();
    assert.deepEqual(await read,retire ? {ok:false,reason:"cancelled"} : {ok:true,value:["Recovered"]});
    await new Promise(resolve=>setTimeout(resolve,retire ? 280 : 0));
    assert.equal(reads,retire ? 1 : 2);
    source.retireReads();
  }
});

test("Model Store settles a page read replaced by a model-like refresh", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const src = require("../linux/workspace-reads").adaptWorkspaceReads(raw);
  const owner = src.slice(src.indexOf("// ../../packages/models/src/model-store-contract.ts"),
    src.indexOf("// ../../packages/models/src/model-store-presentation.ts"));
  const makeOwner = new Function(owner + "\nreturn createStoreReadOwner;")();
  for (const result of [{ok:false,reason:"unavailable"}, {ok:true,value:[]}]) {
    const page = makeOwner(), abandoned = Promise.withResolvers();
    const reads = [{ok:true,value:[{label:"Original"}]},result,abandoned.promise,result];
    page.setSource({profile:"desktop",isCurrent:()=>true,readDirectory:()=>reads.shift(),
      readCategories:async()=>({ok:true,value:[]})});
    const leave = page.activate();
    await new Promise(resolve=>setImmediate(resolve));
    const original = page.getSnapshot().directory;
    await page.refreshDirectory();
    assert.equal(page.getSnapshot().directory,original,"background refresh of a ready listing dropped the rows");
    leave();
    page.activate();
    assert.equal(page.getSnapshot().directory.status,"loading");
    await page.refreshDirectory();
    abandoned.resolve({ok:true,value:[{label:"Superseded"}]});
    await new Promise(resolve=>setImmediate(resolve));
    const snapshot = page.getSnapshot().directory;
    assert.equal(snapshot.status,result.ok ? "ready" : "unavailable");
    if (result.ok) assert.equal(snapshot.data.rows.length,0);
    else assert.equal(snapshot.data,original.data);
    page.close();
  }
});

test("Model Store revalidates abandoned reads when the page reopens after their freshness window", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const src = require("../linux/workspace-reads").adaptWorkspaceReads(raw);
  const owner = src.slice(src.indexOf("// ../../packages/models/src/model-store-contract.ts"),
    src.indexOf("// ../../packages/models/src/model-store-presentation.ts"));
  const module = vendorModule(src,"model-store-source.ts");
  let age = 0;
  const [makeOwner,makeSource] = new Function("ModelReadError","decodeDesktopStoreDirectory","decodeDesktopStoreCategories","performance",
    owner+module+"\nreturn [createStoreReadOwner,createDesktopStoreSource];")(Error,rows=>rows,rows=>rows,{now:()=>age});
  for (const [stale,empty] of [[false,false],[true,false],[false,true],[true,true]]) {
    let directories = 0, categories = 0;
    const first = Promise.withResolvers(), updated = Promise.withResolvers();
    const source = makeSource({isCurrent:()=>true,isSourceCurrent:()=>true,transport:{
      storeDirectory:()=>++directories === 1 ? first.promise : updated.promise,
      storeCategories:async()=>++categories === 1 && empty ? [] : [{type:"text",label:"Category "+categories}],
    }});
    const page = makeOwner();
    page.setSource(source);
    const leave = page.activate();
    leave();
    first.resolve([{label:"First"}]);
    await new Promise(resolve=>setImmediate(resolve));
    age += stale ? 600000 : 20;
    page.activate();
    await new Promise(resolve=>setImmediate(resolve));
    const snapshot = page.getSnapshot();
    const count = stale ? 2 : 1;
    assert.equal(directories,count);
    assert.equal(categories,count);
    assert.deepEqual(snapshot.categories.data.map(category=>category.label),empty && !stale ? [] : ["Category "+count]);
    assert.deepEqual(snapshot.directory.data?.rows.map(row=>row.data.label),["First"]);
    assert.equal(snapshot.directory.status,stale ? "loading" : "ready");
    if (stale) {
      updated.resolve([{label:"Current"}]);
      await new Promise(resolve=>setImmediate(resolve));
      assert.equal(page.getSnapshot().directory.status,"ready");
      assert.equal(page.getSnapshot().directory.data.rows[0].data.label,"Current");
    }
    page.close();
    source.retireReads();
  }
});

test("Model Store reuses a visited catalog until expiry or explicit invalidation", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const src = require("../linux/workspace-reads").adaptWorkspaceReads(raw);
  const module = vendorModule(src,"model-store-source.ts");
  let now=0, directories=0, categories=0, current=true;
  const create = new Function("ModelReadError","decodeDesktopStoreDirectory","decodeDesktopStoreCategories","performance",
    module+"\nreturn createDesktopStoreSource;")(Error,rows=>rows,rows=>rows,{now:()=>now});
  const source = create({isCurrent:()=>current,isSourceCurrent:()=>current,transport:{
    storeDirectory:async()=>["model "+ ++directories],
    storeCategories:async()=>{categories++;return [];},
  }});
  const read = async () => {
    const signal = new AbortController().signal;
    const result = await Promise.all([source.readDirectory(signal),source.readCategories(signal)]);
    assert.deepEqual(result,[{ok:true,value:["model "+directories]},{ok:true,value:[]}]);
  };
  try {
    await read();
    now=4800;
    await read();
    await read();
    assert.deepEqual([directories,categories],[1,1]);
    source.invalidateDirectoryRead();
    await read();
    assert.deepEqual([directories,categories],[2,1],"a catalog change must bypass a fresh result");
    now=5000;
    await read();
    assert.deepEqual([directories,categories],[2,2],"a revisit must not extend freshness");
    now=9800;
    await read();
    assert.deepEqual([directories,categories],[3,2]);
    current=false;
    assert.equal((await source.readDirectory(new AbortController().signal)).ok,false);
  } finally { source.retireReads(); }
});

test("Dashboard accepts the Store's public icon origins for Tiiny Image", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const src = require("../linux/workspace-reads").adaptWorkspaceReads(raw);
  const artwork = vendorModule(src,"dashboard-artwork.ts");
  const origins = vendorModule(src,"asset-origins.ts");
  const read = new Function("module", origins + "\nconst desktopAgentArtworkOrigin = agentAssetOrigins.internal;\n" +
    artwork + "\nreturn readDashboardArtwork;")({linuxDashboardArtwork:require("../linux/agent-store").bundledDashboardIcon});
  const icon = require("../pcsvr/store-catalog.json").app.find(app => app.app_id === "wa-tiinyvisuals").small_icon;
  const png = fs.readFileSync(path.join(__dirname, "../linux/agent-icons/tiiny-meeting.png"));
  const requests = [];
  const request = async (url, options) => {
    requests.push(url);
    assert.equal(options.redirect, "error");
    assert.equal(new Headers(options.headers).has("Authorization"), false);
    return new Response(png);
  };
  const signal = new AbortController().signal;
  assert.equal(await read(icon, request, signal, () => true), "data:image/png;base64," + png.toString("base64"));
  for (const other of ["https://example.org/icon.png", icon.replace("https:", "http:"), icon.replace("https://", "https://user@")]) {
    assert.equal(await read(other, request, signal, () => true), undefined);
  }
  const meeting = require("../pcsvr/store-catalog.json").app.find(app => app.app_id === "tiiny-meeting").small_icon;
  assert.match(await read(meeting, request, signal, () => true), /^data:image\/webp;base64,/);
  const expired = AbortSignal.abort();
  const fallback = await read(icon, request, expired, () => true);
  assert.match(fallback, /^data:image\/webp;base64,/);
  assert.equal(await read(icon, async () => { throw Error("CDN offline"); }, signal, () => true), fallback);
  assert.equal(await read(icon, async () => new Response("invalid image"), signal, () => true), fallback);
  let authorized = true;
  assert.equal(await read(icon, async () => { authorized = false; throw Error("session changed"); }, signal, () => authorized), undefined);
  assert.deepEqual(requests, [icon]);
});

test("Dashboard delivers weekly usage when agent statistics stall, then recovers on refresh", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const src = require("../linux/workspace-reads").adaptWorkspaceReads(raw);
  const host = vendorModule(src,"workspace-dashboard-host.ts");
  const handlers = new Map(), session = {authKey:"fixture",device:{id:"fixture",local:true}};
  const options = {
    readSession:()=>session,isWorkspace:()=>true,catalogOrigin:"http://catalog.invalid",
    ipcMain:{handle:(name,fn)=>handlers.set(name,fn),removeHandler:name=>handlers.delete(name)},
  };
  let stall=true, weeklyTotal=42, weeklyReads=0, agentRows=[], readArtwork;
  options.request = async (url,{signal}) => {
    if (url.includes("/metadata")) {
      await new Promise(resolve=>signal.addEventListener("abort",resolve,{once:true}));
      throw signal.reason;
    }
    if (url.includes("app_week_usage") && stall) {
      await new Promise(resolve=>signal.addEventListener("abort",resolve,{once:true}));
      throw signal.reason;
    }
    if (url.includes("app_week_usage")) return Response.json(agentRows);
    weeklyReads++;
    return Response.json([{total:weeklyTotal}]);
  };
  const date="2026-11-30";
  let now=0;
  const deps = {performance:{now:()=>now},dashboardChannel:"read",dashboardCancelChannel:"cancel",createDesktopHandler:x=>x,
    require_vault_legacy_stream_types:{desktopFailure:error=>({ok:false,error})},isDashboardDate:()=>true,reportingWeek:()=>date,
    isDashboardReadToken:()=>true,usageLimits:{bytes:4194304,timeoutMs:1000},parseWeeklyStatistics:v=>v,
    parseAgentStatistics:v=>v,parseDashboardSnapshot:v=>v,
    AbortSignal:{any:AbortSignal.any.bind(AbortSignal),timeout:ms=>AbortSignal.timeout(ms===5000 ? 10 : ms)}};
  const lookups = vendorModule(src,"dashboard-statistics.ts").replace(/^[^]*?(?=function findUsageDisplayApp\()/,"");
  deps.readDashboardArtwork = () => readArtwork();
  const create = new Function(...Object.keys(deps),lookups+host+"\nreturn createWorkspaceDashboardHost;")(...Object.values(deps));
  const dashboard=create(options), event={senderFrame:{}};
  try {
    const partial=await handlers.get("read")(event,date,false);
    assert.equal(partial.value.sections.week.status,"ready");
    assert.equal(partial.value.sections.agents.status,"failed");
    assert.equal(partial.value.week[0].total,42);
    stall=false;
    let fresh;
    handlers.get("read")(event,date,true).then(result=>{fresh=result});
    await new Promise(resolve=>setImmediate(resolve));
    assert.ok(fresh, "empty agent statistics waited for catalog metadata");
    assert.equal(fresh.value.sections.agents.status,"ready");
    const reads = weeklyReads;
    await handlers.get("read")(event,date,false);
    assert.equal(weeklyReads,reads,"a normal reopen reuses the fresh week");
    weeklyTotal=84;
    stall=true;
    const refresh = handlers.get("read")(event,date,true);
    const reopen = handlers.get("read")(event,date,false);
    for (const result of await Promise.all([refresh,reopen])) {
      assert.equal(result.value.week[0].total,84,"reopening during Refresh showed the superseded week");
      assert.equal(result.value.sections.agents.status,"failed");
    }
    assert.equal(weeklyReads,reads+1,"reopening duplicated the pending refresh");
    stall=false;
    const recovered = await handlers.get("read")(event,date,false);
    assert.equal(recovered.value.week[0].total,84);
    assert.equal(recovered.value.sections.agents.status,"ready");
    assert.equal(weeklyReads,reads+2,"a partial refresh was masked by the older complete week");
    const readWeek = async (week,refresh=false) => {
      const result = await handlers.get("read")(event,week,refresh);
      assert.equal(result.value.weekStart,week);
      return result.value.week[0].total;
    };
    const lastWeek="2026-11-23", earlier="2026-11-16";
    weeklyTotal=12;
    assert.equal(await readWeek(lastWeek),12);
    assert.equal(await readWeek(date),84);
    assert.equal(weeklyReads,reads+3,"switching back sent another request for fresh statistics");
    weeklyTotal=13;
    assert.equal(await readWeek(lastWeek,true),13);
    assert.equal(await readWeek(date),84,"refreshing one week discarded the other");
    weeklyTotal=7;
    await readWeek(earlier);
    assert.equal(await readWeek(date),7,"the oldest cached week was not evicted");
    now+=30000;
    weeklyTotal=99;
    assert.equal(await readWeek(date),99,"an expired snapshot was reused");
    await readWeek(lastWeek);
    session.authKey="rotated";
    weeklyTotal=1;
    assert.equal(await readWeek(date),1,"another account received the old totals");
    session.authKey="fixture";
    assert.equal(await readWeek(lastWeek),1,"the account switch retained the other week's totals");
    agentRows=[{name:"tiinymusic",total:12,models:[]}];
    const grant={ok:true,value:{app:[{app_id:"wa-tiinymusic",app_name:"TiinySound",icon:"https://files.tiinycdn.com/sound.png"}]}};
    let valid=true;
    options.metadata={scope:()=>({authorityGeneration:1,targetGeneration:2}),read:async()=>grant,isCurrent:r=>r===grant && valid};
    const image="data:image/png;base64,AAAA";
    readArtwork=async()=>image;
    const readAgents=async refresh=>(await handlers.get("read")(event,date,refresh)).value?.agents;
    assert.deepEqual(await readAgents(true),[{...agentRows[0],displayName:"TiinySound",icon:image}]);
    valid=false;
    assert.deepEqual(await readAgents(false),agentRows,"cached Dashboard labels outlived the catalog that supplied them");
    valid=true;
    readArtwork=async()=>{ valid=false; return image; };
    const retired=await handlers.get("read")(event,date,true);
    assert.equal(retired.value?.sections.agents.status,"ready","an artwork refresh discarded device usage");
    assert.equal(retired.value.week[0].total,1);
    assert.deepEqual(retired.value.agents,agentRows);
    valid=true;
    readArtwork=async()=>{ session.authKey="changed"; return image; };
    assert.equal((await handlers.get("read")(event,date,true)).error,"cancelled");
  } finally { dashboard.close(); }
});

test("My Agents saves mixed Linux and device preferences and rechecks installations before commit", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const {adaptSidebarPreferences, readLinuxInventory, linuxCatalogId} = require("../linux/agent-store");
  const source = adaptSidebarPreferences(raw);
  const between = (a,b) => source.slice(source.indexOf(a),source.indexOf(b,source.indexOf(a)));
  const gateway = desktopAsset(t, ["dist","main","vault-legacy-stream-types"]);
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-sidebar-"));
  t.after(() => fs.rmSync(home,{recursive:true,force:true}));
  const originalEnv = process.env;
  process.env = {...originalEnv, HOME:home, TIINY_USER_XDG_DATA_HOME:home};
  t.after(() => { process.env = originalEnv; });
  const version = getReleases().find(app => app.linuxAgent === "learnharness").platforms[0].version;
  const installed = path.join(home,"tiinyos","linux-agents","learnharness",version,"learnharness.AppImage");
  fs.mkdirSync(path.dirname(installed),{recursive:true});
  fs.writeFileSync(installed,"",{mode:0o700});
  const deps = {
    require_vault_legacy_stream_types:new Function("exports",gateway + ";return exports;")({}),
    node_fs_promises:fs.promises,node_path:path,node_crypto:require("node:crypto"),
    agentDownloads:{installedCatalogIds:()=>["wa-tiinymusic"]},nativeAgents:{installedCatalogIds:()=>[]},
    module:{linuxCatalogId,linuxInstalledIds:async()=>[...(await readLinuxInventory()).keys()].map(linuxCatalogId)},
  };
  const {store,inventory} = new Function(...Object.keys(deps),
    between("var myAgentsPreferenceChannels =", "// src/main/agents/my-agents-legacy-scratch.ts") +
    between("var maximumTransferBytes =", "// src/main/agents/my-agents-preference-ipc.ts") +
    "return {store:createMyAgentsPreferenceStore, inventory:({" +
    between("eligibility: async (scope) => {", "\n\t\t});\n\t\tagentArtwork") + "}).eligibility};")(...Object.values(deps));
  const userData = path.join(home,"preferences");
  const prefs = store(userData), current = () => true;
  const importedDir = path.join(home,"imported");
  fs.mkdirSync(importedDir);
  const oldIds = ["craft-anything","CraftAnything","tradingagents","oh-my-pi","LEARN-HARNESS","wa-tiinymusic"];
  fs.writeFileSync(path.join(importedDir,"my-agents-sidebar-import.json"),JSON.stringify({version:1,order:oldIds,hidden:["CraftAnything","wa-tiinymusic"]}));
  const imported = {order:["CraftAnything","tradingAgents","ohMyPi","LEARN-HARNESS","wa-tiinymusic"],hidden:["CraftAnything","wa-tiinymusic"]};
  assert.deepEqual(await store(importedDir).read(current),{ok:true,value:imported});
  fs.mkdirSync(userData);
  const file = path.join(userData,"my-agents-sidebar.json");
  const previous = {order:["learnharness","wa-tiinymusic","LearnHarness"],hidden:["learnharness"]};
  fs.writeFileSync(file,JSON.stringify({version:1,value:previous}));
  const draft = {order:["LearnHarness","wa-tiinymusic"],hidden:["LearnHarness"]};
  assert.deepEqual(await prefs.read(current),{ok:true,value:draft},"duplicate launcher and publisher IDs must preserve the saved position and visibility");
  assert.deepEqual(JSON.parse(fs.readFileSync(file)).value,previous,"opening the sidebar wrote the profile");
  assert.deepEqual(await prefs.save(draft,current,inventory),{ok:true,value:draft});
  assert.deepEqual(await store(userData).read(current),{ok:true,value:draft});
  const changed = {order:[...draft.order].reverse(),hidden:[]};
  deps.nativeAgents.installedCatalogIds = () => ["LearnHarness"];
  assert.deepEqual(await prefs.save(changed,current,inventory),{ok:true,value:changed});
  assert.deepEqual(await store(userData).read(current),{ok:true,value:changed});
  deps.nativeAgents.installedCatalogIds = () => [];
  let reads = 0;
  const disappearing = () => {
    if (++reads === 2) fs.unlinkSync(installed);
    return inventory();
  };
  assert.equal((await prefs.save(draft,current,disappearing)).error,"not-found");
  assert.deepEqual(await prefs.read(current),{ok:true,value:changed});
  deps.module.linuxInstalledIds = async () => undefined;
  assert.equal((await prefs.save(changed,current,inventory)).error,"service-unavailable");
  let valid = true;
  deps.module.linuxInstalledIds = async () => { valid = false; return draft.order; };
  assert.equal((await prefs.save(changed,()=>valid,inventory)).error,"not-allowed");
  assert.deepEqual(fs.readdirSync(userData),["my-agents-sidebar.json"]);
});

test("Linux Store details use the desktop size formatter and the catalog Like action", t => {
  const source = desktopAsset(t, ["dist","renderer","assets","agent-store-entry"]);
  if (!source) return;
  const {adaptStore} = require("../linux/agent-store");
  const patched = adaptStore(source, []);
  const start = patched.indexOf("function ze(");
  const end = patched.indexOf("var Be=", start);
  assert.ok(start >= 0 && end > start);
  const helpers = patched.slice(patched.indexOf("\nfunction useLinuxInventory("), patched.indexOf("\nconst linuxReleases="));
  const taskLookup = source.slice(source.indexOf("function Ne("), source.indexOf("function Pe("));
  const platforms = source.slice(source.indexOf("function ke("), source.indexOf("var G="));
  const operations = new Function("K", "Pe", "b", "Re", "H", "V", "se", "Le", "Me", "h", helpers + platforms + taskLookup + patched.slice(start,end) + ";return ze;")(
    {jsx:(_tag, props) => props, jsxs:(_tag, props) => props}, bytes => bytes && `formatted ${bytes}`, "button",
    () => ({actions: app => "native " + app.id}));
  const controls = operations({feedback:app => app.id}, undefined, "linux-x64");
  const app = {id:"LearnHarness", linuxAgent:"learnharness"};
  const meta = controls.identityMeta(app, {downloadBytes:12000});
  assert.deepEqual(meta, {className:"agent-store-download-size", children:"formatted 12000"});
  assert.equal(controls.identityMeta(app, {}).children, "Source installer");
  assert.equal(controls.feedback(app), null);
  assert.equal(controls.feedback({...app, catalogBacked:true}), app.id);
  const card = {id:"cline", linuxAgent:"cline", catalogBacked:true, platforms:[{name:"linux-x64"}]};
  const entry = {id:card.id, installed:{status:"present"}, canOpen:true};
  const state = {snapshot:{entries:[entry], tasks:[]}, pending:[]};
  const native = operations({feedback:app => app.id}, {state}, "linux-x64");
  Object.assign(entry,{availability:"available",version:"1.0"});
  assert.ok(native.nativeOffer(card,"1.0"));
  assert.equal(native.nativeOffer(card,"2.0"),false);
  assert.equal(native.actions(card, []), "native cline");
  assert.equal(native.feedback(card, []), null);
  const local = [{catalogId:"Cline"}];
  assert.equal(native.actions(card, local), "native cline");
  const removable = [{catalogId:"Cline", canUninstall:true}];
  const [open, uninstall] = native.actions(card, removable).children;
  assert.equal(open, "native cline");
  assert.equal(uninstall.children, "Uninstall launcher copy");
  assert.equal(uninstall["data-action"], "uninstall");
  assert.equal(uninstall["data-linux-agent"], "cline");
  entry.canOpen = false;
  assert.deepEqual(native.actions(card, removable).children, [open, uninstall],
    "disabling native Open hid the launcher copy's uninstall action");
  assert.equal(native.actions(card, local), "native cline");
  state.pending.push("entry:cline");
  assert.equal(native.actions(card, removable), "native cline");
  state.pending.pop();
  entry.installed.status = "absent";
  entry.canOpen = false;
  assert.equal(native.actions(card, local)["data-action"], "run");
  assert.equal(native.actions(card, [])["data-action"], "install");
  entry.canGet = true;
  assert.equal(native.actions(card, []), "native cline");
  assert.equal(native.actions(card, local)["data-action"], "run");
  entry.canGet = false;
  assert.equal(native.feedback(card, []), card.id);
  entry.recoveryRequired = true;
  assert.equal(native.actions(card, local), "native cline");
  delete entry.recoveryRequired;
  state.snapshot.tasks.push({agentId:card.id,phase:"paused"});
  assert.equal(native.actions(card, []), "native cline");
  assert.equal(native.actions(card, [{catalogId:"cline",installing:true}])["aria-busy"], true);
  state.snapshot.tasks[0].phase = "retired";
  assert.equal(native.actions(card, local)["data-action"], "run");
  assert.equal(native.actions(card, [])["data-action"], "install");
});

test("Cline Store Open publishes the scoped provider, model catalog and WebKit selection together", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const source = require("../linux/agent-store").adaptCliModel(raw);
  const section = (first,last) => source.slice(source.indexOf(first),source.indexOf(last,source.indexOf(first)));
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-cline-open-test-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const file = path.join(home,"custom settings","auth.json");
  fs.mkdirSync(path.dirname(file));
  const env = {HOME:home,CLINE_PROVIDER_SETTINGS_PATH:file};
  const frontend = require("../linux/integrations/cline/frontend");
  const existing = {settings:{provider:"existing",model:"personal"}};
  fs.writeFileSync(file,JSON.stringify({version:1,lastUsedProvider:"existing",providers:{existing}}));
  let apiKey = "first", idle = true;
  const open = new Function("require","linuxWorkspace","issueNativeAgentPcModelGrant","runningCline","require_rolldown_runtime","require_toml",
    'const module={},options={},node_path=require("node:path"),node_fs=require("node:fs"),node_fs_promises=node_fs.promises,nativeAgentContextWindow=131072;' +
    vendorModule(source,"cline-profile.ts") + vendorModule(source,"cline-profile-files.ts") +
    section("module.linuxClineOpen =", "module.linuxCliModel =") + "return module.linuxClineOpen;")(
    require,()=>({authority:{id:"device"},current:()=>true}),async (_scope, id)=>{
      assert.equal(id,"cline");
      return {connection:{endpoint:"http://localhost:60000/agent-model/v1",apiKey}};
    },()=>idle ? [] : [{executable:"cline-app"}],{__toESM:x=>x},()=>({}));
  const prepare = (finish=()=>frontend.initializeFromProvider(env,true)) =>
    open({},home,frontend.providerFile(env),()=>true,finish);
  assert.equal(await prepare(),true);
  const read = () => JSON.parse(fs.readFileSync(file));
  assert.equal(read().lastUsedProvider,"tiinyos");
  assert.deepEqual(read().providers.existing,existing);
  assert.equal(read().providers.tiinyos.settings.apiKey,"first");
  assert.equal(fs.statSync(file).mode & 0o077,0);
  const models = path.join(path.dirname(file),"models.json");
  assert.equal(JSON.parse(fs.readFileSync(models)).providers.tiinyos.models.default.id,"default");
  apiKey = "second";
  idle = false;
  await assert.rejects(prepare(),/cline-busy/);
  idle = true;
  assert.equal(await prepare(()=>false),false);
  assert.equal(read().providers.tiinyos.settings.apiKey,"first");
  assert.equal(await prepare(),true);
  assert.equal(read().providers.tiinyos.settings.apiKey,"second");
});

test("Agent Open only hands the model grant to the workspace that requested it", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const patched = require("../linux/agent-store").adaptCliModel(raw);
  const start = patched.indexOf("function linuxWorkspace(frame)");
  const end = patched.indexOf("\n    };", patched.indexOf("module.linuxCliModel =", start));
  assert.ok(start > 0 && end > start);
  const frame = {}, doc = {}, authority = {id:"device"};
  const state = {target:{id:"device"}, targetGeneration:1, page:"workspace", phase:"idle"};
  const options = {readWorkspaceFrame:()=>frame, metadata:{}, entry:{read:()=>state},
    native:{captureDocument:()=>doc, isCurrentDocumentCapability:d=>d===doc}};
  let receipt = Promise.withResolvers(), calls = 0, unauthorized;
  const session = new Function("options","captureResourceAuthority","sameResourceAuthority","issueNativeAgentPcModelGrant",
    "const module={}, closed=false;" + patched.slice(start,end+7) + ";return module;")(
      options, ()=>authority, Object.is, async request => {calls++; unauthorized = request.onUnauthorized; return receipt.promise;});
  const get = session.linuxCliModel;
  const publication = {grant:{ok:true, value:{v:1}}};
  options.metadata.read = async () => publication.grant;
  options.metadata.capturePublication = () => publication;
  options.metadata.isLatest = p => p === publication;
  options.metadata.matchesLinuxHistory = () => true;
  const check = new AbortController();
  assert.ok(await session.linuxInstallOffer(frame, raw => raw.v === 1, check.signal));
  options.metadata.read = async () => ({...publication.grant});
  assert.equal(await session.linuxInstallOffer(frame, () => true, check.signal), false);
  const read = Promise.withResolvers();
  options.metadata.read = () => read.promise;
  const pendingOffer = session.linuxInstallOffer(frame, () => true, check.signal);
  state.targetGeneration++;
  read.resolve(publication.grant);
  assert.equal(await pendingOffer, false);
  options.metadata.read = async signal => {
    assert.equal(signal, check.signal);
    check.abort();
    return publication.grant;
  };
  assert.equal(await session.linuxInstallOffer(frame, () => true, check.signal), false);
  assert.equal(await get("pi", {}), undefined);
  assert.equal(await get("other", frame), undefined);
  assert.equal(calls, 0);
  const connection = {endpoint:"fixture",apiKey:"model-only"};
  const checks = [];
  authority.session = {};
  options.entry.verifySession = bound => checks.push(bound);
  const retired = get("opencode", frame);
  state.targetGeneration++;
  unauthorized();
  assert.deepEqual(checks, []);
  receipt.resolve({connection});
  assert.equal(await retired, undefined);
  for (const id of ["pi","oh-my-pi","gauntlet","microagent","tradingagents","learnharness","genoffice","craft-anything"]) assert.equal(await get(id,frame), connection);
  unauthorized();
  assert.deepEqual(checks, [authority.session]);
  options.metadata.nativeCatalogStatus = () => "access-lost";
  assert.equal(await get("pi",frame), undefined);
  assert.equal(calls, 9);
  let handoffs = 0;
  assert.equal(await session.linuxMeetingHandoff(frame, () => true, () => { handoffs++; }), false);
  assert.equal(handoffs, 0);
});

test("a delayed device cancellation cannot remove a new Store download for the same agent", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const start = source.indexOf("async function applyStatus(");
  const end = source.indexOf("\n\tfunction scheduleRead(", start);
  assert.ok(start >= 0 && end > start);
  const catalogId = "wa-tiinymusic";
  const previous = {appId:"tiinymusic", view:{catalogId, phase:"failed", version:"latest"}};
  const retry = {view:{catalogId, phase:"checking"}};
  const active = {tasks:new Map([[catalogId, previous]]), controller:new AbortController()};
  const {promise, resolve} = Promise.withResolvers();
  const deps = {observeSession:()=>active, matchesWebAgentDownloadStatus:()=>true, installed:()=>promise,
    transfers:{forget:()=>assert.fail("forgot the retry")}, options:{publish:()=>assert.fail("published the obsolete status")}};
  const applyStatus = new Function(...Object.keys(deps), source.slice(start, end) + source.slice(source.lastIndexOf("\nfunction linuxPreviousPull(")) + ";return applyStatus;")(...Object.values(deps));
  const pending = applyStatus(active, previous, {status:"cancelled", resumable:false});
  active.tasks.set(catalogId, retry);
  resolve([]);
  assert.equal(await pending, false);
  assert.equal(active.tasks.get(catalogId), retry);

  const rejected = {view:{catalogId, phase:"failed", transferFailure:"download-failed", version:"latest", createdAt:Date.now()}};
  active.tasks.set(catalogId, rejected);
  Object.assign(deps, {reconcileDownloadInventory:()=>false, findWebAgentInstalledService:()=>undefined});
  const reconcile = new Function(...Object.keys(deps), source.slice(start, end) + source.slice(source.lastIndexOf("\nfunction linuxPreviousPull(")) + ";return applyStatus;")(...Object.values(deps));
  for (const status of ["downloading", "paused", "completed"]) {
    assert.equal(await reconcile(active, rejected, {status, updatedAt:new Date(0).toISOString()}, undefined, []), false);
    assert.equal(rejected.view.phase, "failed");
  }
});

test("a failed TiinyImage Get adopts its ready device installation on inventory refresh", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const ready = row => ["running","stopped","downloaded"].includes(row?.status);
  const create = new Function("isReadyWebAgentInstance","webAgentActiveReadMs",vendorModule(source,"web-agent-installed-inventory.ts")+";return createWebAgentInstalledInventory;")(ready,3000);
  const app = {id:"wa-tiinyvisuals"};
  const task = {attemptedDownload:true,view:{phase:"failed",version:"latest",catalogId:app.id,transferFailure:"download-failed"}};
  const active = {controller:new AbortController(), tasks:new Map([[app.id,task]]), installedCatalog:new Map([["tiinyvisuals",app]])};
  const instance = {serviceId:"tiinyvisuals",cloudAppId:"tiinyvisuals",cloudVersion:"v1.1.2",status:"running"};
  let rows, published;
  const inventory = create({installed:async()=>rows, current:a=>a===active, batch:(_a,fn)=>fn(),
    publishInstalled:(_a,_t,found)=>{published=found}, recoverTransfer:async()=>{}});
  const read = () => inventory.refresh(active,active.controller.signal,true);
  rows=[instance,{...instance,serviceId:"duplicate"}];
  await read();
  assert.equal(published,undefined);
  rows=[instance];
  task.installedServiceId="different-instance";
  await read();
  assert.equal(published,undefined);
  delete task.installedServiceId;
  await read();
  assert.equal(published,instance);
});

test("a failed TiinySound Get follows the active transfer when the device identifies it", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const section = (first,last) => source.slice(source.indexOf(first),source.indexOf(last, source.indexOf(first)));
  const create = new Function(section("function catalogIcons(", "function webAgentResourceContains(") +
    section("function isReadyWebAgentInstance(", "/** Starting is removable") +
    section("function restoreWebAgentTransferCheckpoint(", "// src/main/agents/web-agent-inventory-refresh.ts") +
    vendorModule(source,"web-agent-installed-inventory.ts") +
    ";return createWebAgentInstalledInventory;")();
  const app = {id:"wa-tiinymusic",name:"TiinySound",platforms:[{name:"web"}]};
  const failed = {getRejected:true,attemptedDownload:true,view:{catalogId:app.id,phase:"failed",version:"latest",transferFailure:"download-failed"}};
  const active = {tasks:new Map([[app.id,failed]]), installedCatalog:new Map([["tiinymusic",app]]), controller:new AbortController()};
  const instance = {serviceId:"tiinymusic-1",cloudAppId:"tiinymusic",cloudVersion:"v1.1.6",installedAt:500,status:"paused"};
  let rows, recovered;
  const project = new Function(section("function captureWebAgentDownloadProgress(", "function withdrawQueuedWebAgentResume(") +
    ";return projectWebAgentDownloadState;")();
  const deps = {
    observeSession:()=>active, reconnecting:{restore(){}}, readStatus:async()=>({status:"paused",serviceId:instance.serviceId,
      version:instance.cloudVersion,percent:37,resumable:true}), webAgentDownloadAppId:()=>"tiinymusic",
    update:(_active,task,changes)=>{task.view=project(task,changes)}, startQueuedResume:()=>false,
    reconcileDownloadInventory:()=>false,
  };
  const recover = new Function(...Object.keys(deps),
    section("async function recoverTransfer(", "async function checkUpdate(") +
    section("async function applyStatus(", "function scheduleRead(") +
    section("function matchesWebAgentDownloadStatus(", "function record$10(") +
    section("function retireTransferStream(", "function retireWebAgentStatusRead(") +
    section("function findWebAgentInstalledService(", "function browserHttpPort(") +
    ";return recoverTransfer;")(...Object.values(deps));
  const inventory = create({installed:async()=>rows,current:()=>true,batch:(_a,fn)=>fn(),isStarting:()=>false,
    recoverTransfer:async(a,task,services,signal)=>{
      recovered=task;
      if (services[0]?.status === "paused") await recover(a,task,services,signal);
    }});
  const refresh = () => inventory.refresh(active,active.controller.signal,true);
  for (rows of [undefined, [], [instance,{...instance,serviceId:"tiinymusic-2"}]]) {
    await refresh();
    assert.equal(active.tasks.get(app.id),failed);
    assert.equal(recovered,undefined,"unsent request triggered a status read with no unique device instance");
  }
  rows=[instance];
  failed.installedServiceId="different-instance";
  await refresh();
  assert.equal(recovered,undefined);
  delete failed.installedServiceId;
  for (const status of ["paused","downloading","starting","installing"]) {
    recovered=undefined;
    active.tasks.set(app.id,failed);
    rows=[{...instance,status}];
    await refresh();
    assert.ok(recovered && recovered !== failed,status);
    assert.equal(active.tasks.get(app.id),recovered);
    assert.equal(recovered.installedServiceId,instance.serviceId);
    assert.equal(recovered.view.version,instance.cloudVersion);
    if (status === "paused") {
      assert.equal(recovered.view.phase,"paused");
      assert.equal(recovered.view.percent,37);
      assert.equal(recovered.controlsAllowed,true);
    }
    if (status === "paused" || status === "downloading") assert.equal(recovered.view.createdAt,instance.installedAt);
  }
  // Get can fail after server acceptance but before the instance ID arrives.
  failed.getRejected = false;
  active.tasks.set(app.id,failed);
  rows=[instance];
  recovered=undefined;
  await refresh();
  assert.equal(recovered?.installedServiceId,instance.serviceId);
  assert.equal(recovered.view.phase,"paused");
  assert.equal(recovered.view.percent,37);

  // The failed stream can already have bound the service ID and version.
  failed.installedServiceId=instance.serviceId;
  failed.view.version=instance.cloudVersion;
  active.tasks.set(app.id,failed);
  await refresh();
  assert.equal(recovered.view.phase,"paused");
  assert.equal(recovered.view.transferFailure,undefined);
  assert.equal(recovered.view.percent,37);
});

test("Get distinguishes a retained device result from a fresh pull without delaying submission", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const app = {id:"wa-tiinymusic",platforms:[{name:"web"}]};
  const active = {controller:new AbortController(),tasks:new Map(),installedCatalog:new Map([["tiinymusic",app]])};
  const stamp = new Date(Date.now()-2000).toISOString().replace("Z","123456Z");
  const before = {status:"completed",updatedAt:stamp,percent:100};
  let statusRead, probeSignal, denied, submissions = 0, services = [];
  let allowed = true;
  let catalog = {ok:true,value:{apps:[app]}};
  const deps = {
    scoped:()=>active, observeSession:()=>active, webAgentDownloadAppId:()=>"tiinymusic", atWebAgentDownloadLimit:()=>false,
    options:{readCatalog:async()=>catalog}, inventory:{clearTimer(){},schedule(){}},
    require_vault_legacy_stream_types:{desktopFailure:error=>({ok:false,error})}, agentCatalogAccessLost:error=>error==="forbidden",
    deny:(_active,error)=>{denied=error},
    transport:{status:(_authority,_id,signal)=>{ probeSignal=signal; return statusRead; }},
    createWebAgentDownloadState:()=>({view:{catalogId:app.id,version:"latest",phase:"checking"}}),
    installed:async()=>typeof services === "function" ? services() : services, findWebAgentInstalledService:()=>undefined, isReadyWebAgentInstance:()=>false,
    probeRetainedWebAgentUserData:async()=>false, reconcileDownloadInventory:()=>false, matchesWebAgentDownloadStatus:()=>true, transfers:{forget(){}},
    start:(_active,task)=>{ submissions++; task.stream={}; task.attemptedDownload=true; task.view.createdAt=Date.now(); },
    update:(_active,task,changes)=>Object.assign(task.view,changes), isPausePhase:()=>false,
  };
  const slice = (a,b) => source.slice(source.indexOf(a),source.indexOf(b,source.indexOf(a)));
  const {command,applyStatus} = new Function(...Object.keys(deps),
    slice("async function command(input, allowed)", "function startQueuedResume(") +
    slice("async function applyStatus(", "function scheduleRead(") + source.slice(source.lastIndexOf("\nfunction linuxPreviousPull(")) +
    ";return {command,applyStatus};")(...Object.values(deps));
  const get = () => command({action:"get",catalogId:app.id},()=>allowed);
  statusRead=Promise.resolve(before);
  assert.ok((await get()).ok);
  const task=active.tasks.get(app.id);
  assert.equal(task.beforeGet,before);
  for (const services of [undefined, []]) {
    assert.equal(await applyStatus(active,task,before,undefined,services),true);
    assert.equal(task.view.phase,"checking");
  }
  task.stream=undefined;
  task.startUnconfirmed=true;
  assert.equal(await applyStatus(active,task,before,undefined,[]),true);
  assert.equal(await applyStatus(active,task,before,undefined,[]),false);
  assert.equal(task.view.phase,"failed");
  const {linuxStalePull}=require("../linux/agent-store");
  const fresh={...before,updatedAt:stamp.replace("123456Z","123457Z")};
  const skewed={...task,view:{createdAt:Date.now()+3600000}};
  assert.equal(linuxStalePull(skewed,fresh,[],undefined),false);
  assert.equal(linuxStalePull(skewed,{...before,status:"running"},[],undefined),false);
  const late=Promise.withResolvers();
  statusRead=late.promise;
  active.installedCatalog.clear();
  assert.ok((await get()).ok);
  assert.ok(probeSignal.aborted);
  late.resolve(before);
  await Promise.resolve();
  assert.equal(active.tasks.get(app.id).beforeGet,undefined);
  assert.equal(submissions,2);
  active.tasks.clear();
  for (const [reply,error] of [
    [{ok:false,error:"timeout"},"service-unavailable"], [{ok:true,value:{apps:[]}},"not-found"],
    [{ok:false,error:"cancelled"},"cancelled"], [{ok:false,error:"forbidden"},"not-allowed"],
  ]) {
    catalog = reply;
    assert.deepEqual(await get(),{ok:false,error});
    assert.equal(submissions,2);
  }
  assert.equal(denied,"forbidden");
  catalog = {ok:true,value:{apps:[app]}};
  services = undefined;
  assert.deepEqual(await get(),{ok:false,error:"unavailable"});
  assert.equal(active.tasks.size,0);
  services = () => { allowed=false; };
  assert.deepEqual(await get(),{ok:false,error:"cancelled"});
  allowed=true;
  services = () => { active.inventoryDenied=true; allowed=false; };
  assert.deepEqual(await get(),{ok:false,error:"not-allowed"});
  assert.equal(submissions,2);
  delete active.inventoryDenied;
  allowed=true;
  services=[];
  assert.ok((await get()).ok);
  assert.equal(submissions,3);
});

test("a rejected Get ignores device progress from another attempt and leaves retry available", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const between = (first,last) => source.slice(source.indexOf(first),source.indexOf(last,source.indexOf(first)));
  const active = {tasks:new Map(),controller:new AbortController()};
  const catalogId = "wa-tiinymusic";
  const task = {appId:"tiinymusic",view:{catalogId,phase:"checking"}};
  active.tasks.set(catalogId,task);
  let requests = 0, inventory = [];
  const notices = [], polls = [];
  const params = {
    observeSession:()=>active, module:{linuxDownloadFailure:(...detail)=>notices.push(detail)},
    createByteRateMeter:()=>()=>undefined, agentDownloadRateSampleMs:150, webAgentActiveReadMs:1000,
    streamOwnsWebAgentPull:()=>false, isCatalogOnlyWebAgentStartup:()=>false,
    setTimeout:fn=>{polls.push(fn);return polls.length;}, clearTimeout:id=>{polls[id-1]=undefined;},
    installed:async()=>inventory, sharedInventoryAgeMs:1000,
    publishInstalled:(_active,t,row)=>Object.assign(t.view,{phase:"installed",version:row.cloudVersion}),
    matchesWebAgentDownloadStatus:()=>true, webAgentDownloadAppId:()=>"tiinymusic",
    isReadyWebAgentInstance:row=>row?.status==="running",
    reconcileDownloadInventory:(_active,_task,row)=>!!row,
  };
  const {create, reconcile, scheduleRead} = new Function(...Object.keys(params),
    between("function findWebAgentInstalledService(", "function browserHttpPort(") +
    between("function createWebAgentTransferStream(", "// src/main/agents/web-agent-transfer-checkpoints.ts") +
    between("async function applyStatus(", "\n\tasync function restoreInstalled(") +
    source.slice(source.lastIndexOf("\nfunction linuxPreviousPull(")) +
    ";return {create:createWebAgentTransferStream, reconcile:applyStatus, scheduleRead};")(...Object.values(params));
  const start = create({observeSession:params.observeSession,scheduleRead,transfers:{forget(){}},
    installed:async (_signal,maxAge)=>{assert.equal(maxAge,0);return inventory;},
    publishInstalled:params.publishInstalled,
    update:(_active,t,change)=>Object.assign(t.view,change),
    transport:{async start(){requests++;return requests===2 ? "get-rejected" : "cloud-unavailable";}}});
  start(active,task,()=>true);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(task.view.phase,"failed");
  assert.deepEqual(notices,[[catalogId,task.view.createdAt,"cloud-unavailable"]]);
  assert.equal(polls.filter(Boolean).length,0);
  for (const services of [[],undefined]) {
    for (const status of ["downloading","paused","completed","cancelled"]) {
      assert.equal(await reconcile(active,task,{status,updatedAt:new Date().toISOString()},undefined,services),false);
      assert.equal(task.view.phase,"failed");
    }
  }
  assert.equal(await reconcile(active,task,undefined,undefined,[{cloudAppId:"tiinymusic",serviceId:"new-instance"}]),true);
  assert.equal(requests,1);
  const retry = {appId:task.appId,view:{catalogId,phase:"checking"}};
  active.tasks.set(catalogId,retry);
  start(active,retry,()=>true);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(requests,2);
  assert.equal(notices.length,1);
  assert.equal(retry.view.phase,"failed");
  assert.equal(polls.filter(Boolean).length,0);
  const accepted = {appId:task.appId,view:{catalogId,phase:"checking"}};
  active.tasks.set(catalogId,accepted);
  inventory=[{cloudAppId:"tiinymusic",status:"running",serviceId:"tiinymusic",cloudVersion:"v1.1.6"}];
  start(active,accepted,()=>true);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(accepted.view.phase,"installed");
  assert.equal(accepted.view.version,"v1.1.6");
  assert.equal(accepted.view.transferFailure,undefined);
  assert.equal(requests,3);
  for (const status of ["downloading","installing","paused","starting","updating"]) {
    const pending = {appId:task.appId,view:{catalogId,phase:"checking"}};
    active.tasks.set(catalogId,pending);
    inventory=[{...inventory[0],status}];
    start(active,pending,()=>true);
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(pending.view.phase,"checking",status);
    assert.equal(pending.view.transferFailure,undefined);
    assert.equal(pending.installedServiceId,"tiinymusic");
    assert.equal(pending.view.version,"v1.1.6");
    assert.equal(pending.controlsAllowed,false);
    assert.ok(pending.timer,"did not schedule transfer reconciliation");
    inventory=[{...inventory[0],status:"running"}];
    await polls[pending.timer-1]();
    assert.equal(pending.view.phase,"installed");
    assert.equal(pending.timer,undefined);
  }
  assert.equal(requests,8);
  assert.equal(notices.length,1,"a recovered Get retained the earlier cloud failure");
  const ambiguous = {appId:task.appId,view:{catalogId,phase:"checking"}};
  active.tasks.set(catalogId,ambiguous);
  inventory=[inventory[0],{...inventory[0],serviceId:"other-instance",status:"paused"}];
  start(active,ambiguous,()=>true);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(ambiguous.view.phase,"failed");
  assert.equal(ambiguous.installedServiceId,undefined);
  assert.equal(notices.length,2);
});

test("a TiinySound update stream error is reconciled against the installed instance and version", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const section = source.slice(source.indexOf("function createWebAgentTransferStream("),
    source.indexOf("// src/main/agents/web-agent-transfer-checkpoints.ts"));
  const between = (first,last) => source.slice(source.indexOf(first),source.indexOf(last,source.indexOf(first)));
  const create = new Function("createByteRateMeter", "agentDownloadRateSampleMs", "webAgentDownloadAppId",
    section + between("function findWebAgentInstalledService(", "function browserHttpPort(") +
    between("function isReadyWebAgentInstance(", "/** Starting is removable") +
    between("function matchesWebAgentUpdateInstance(", "/** Initial-download status") +
    ";return createWebAgentTransferStream;")(()=>()=>undefined, 150, ()=>"tiinymusic");
  const catalogId = "wa-tiinymusic";
  for (const [serviceId,cloudVersion,phase,available] of [
    ["music","v1.1.6","installed",undefined], ["music","v1.1.5","installed","v1.1.6"],
    ["other","v1.1.6","failed",undefined], ["music","v1.0.0","failed",undefined],
  ]) {
    const task = {appId:"tiinymusic",view:{catalogId,phase:"checking",version:"v1.1.6"},
      checkpoint:{serviceId:"music",targetVersion:"v1.1.6",previousVersion:"v1.1.5"}};
    const active = {tasks:new Map([[catalogId,task]]),controller:new AbortController()};
    const start = create({observeSession:()=>active,scheduleRead(){},transfers:{forget(){}},
      transport:{start:async()=>"failed"},
      installed:async (_signal,maxAge)=>{assert.equal(maxAge,0);return [{cloudAppId:"tiinymusic",serviceId,cloudVersion,status:"running"}];},
      publishInstalled:(_active,t,row)=>Object.assign(t.view,{phase:"installed",version:row.cloudVersion}),
      update:(_active,t,patch)=>Object.assign(t.view,patch)});
    start(active,task,()=>true);
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(task.view.phase,phase);
    if (phase === "installed") assert.equal(task.view.version,cloudVersion);
    assert.equal(task.view.availableVersion,available);
  }
  const checkpoint = {appId:"tiinymusic",serviceId:"music",previousVersion:"v1.1.5",targetVersion:"v1.1.6",installedAt:10,phase:"checking"};
  const instance = {cloudAppId:checkpoint.appId,serviceId:checkpoint.serviceId,cloudVersion:checkpoint.previousVersion,installedAt:10};
  for (const [row,expected] of [
    ...["downloading","paused","installing","updating","starting"].flatMap(status =>
      [checkpoint.previousVersion,checkpoint.targetVersion].map(cloudVersion=>[{...instance,status,cloudVersion},"checking"])),
    [{...instance,status:"updating",serviceId:"replacement"},"failed"],
    [{...instance,status:"updating",installedAt:20},"failed"],
    [{...instance,status:"updating",cloudVersion:"v0"},"failed"],
    [{...instance,status:"error"},"failed"],
  ]) {
    const task = {appId:checkpoint.appId,checkpoint,view:{catalogId,phase:"checking",version:checkpoint.targetVersion}};
    const active = {tasks:new Map([[catalogId,task]]),controller:new AbortController()};
    let requests=0;
    const start=create({observeSession:()=>active,scheduleRead(){},transfers:{forget(){}},
      transport:{start:async()=>{requests++;return "failed";}},installed:async()=>[row],
      retainUnconfirmedUpdate:(_active,t)=>{assert.equal(t.updateReadRequired,true);t.controlsAllowed=false;},
      update:(_active,t,change)=>Object.assign(t.view,change)});
    start(active,task,()=>true);
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(task.view.phase,expected,JSON.stringify(row));
    assert.equal(task.view.transferFailure,expected==="failed" ? "download-failed" : undefined);
    assert.equal(requests,1);
  }
});

test("Store controls follow a restored TiinySound update that already reports its target version", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const section = (first,last) => source.slice(source.indexOf(first),source.indexOf(last,source.indexOf(first)));
  const catalogId="wa-tiinymusic", appId="tiinymusic";
  const checkpoint={appId,serviceId:"music-instance",previousVersion:"v1.1.5",targetVersion:"v1.1.6",installedAt:10};
  const row={cloudAppId:appId,serviceId:checkpoint.serviceId,cloudVersion:checkpoint.targetVersion,installedAt:10};
  const active={tasks:new Map(),authority:{id:"device"},controller:new AbortController()};
  let rows, secondRead, controls, progress;
  const deps={scoped:()=>active,webAgentDownloadAppId:()=>appId,options:{},require_vault_legacy_stream_types:{desktopFailure:error=>({ok:false,error})},
    installed:async()=>{const result=rows; if(secondRead) rows=secondRead; return result;},
    readStatus:async()=>progress,transfers:{record(){}},checkpoints:undefined,scheduleRead(){},
    transport:{control:async(_authority,id,action,_signal,_current,serviceId)=>{controls.push([action,id,serviceId]);return "paused";},
      cancelUpdate:async(_authority,serviceId)=>{controls.push(["cancel",appId,serviceId]);return true;}},
    start:(_active,task,_current,action)=>controls.push([action,task.appId,task.checkpoint.serviceId]),
    update:(_active,task,fields)=>Object.assign(task.view,fields),recordUpdate(){},startQueuedResume:()=>false,
    publishInstalled:(_active,task,instance,_status,cancelled)=>Object.assign(task.view,{phase:"installed",version:instance.cloudVersion,availableVersion:cancelled?.version})};
  const command=new Function(...Object.keys(deps),
    section("async function command(input, allowed)", "function startQueuedResume(") +
    section("async function cancelTransfer(", "async function updateInstance(") +
    section("function matchesWebAgentUpdateInstance(", "// src/main/agents/web-agent-download-state.ts") +
    section("function isReadyWebAgentInstance(", "function browserHttpPort(") +
    section("function canPauseWebAgentTransfer(", "function isWebAgentSidebarMember(") +
    section("function withdrawQueuedWebAgentResume(", "function createWebAgentDownloadState(") +
    section("function retireTransferStream(", "function projectWebAgentDownloadState(") +
    ";return command;")(...Object.values(deps));
  for (const action of ["resume","pause","cancel"]) {
    const phase=action==="resume"?"paused":"downloading";
    const pending={...row,status:phase};
    for (const instance of [pending,{...pending,serviceId:"replacement"},{...pending,installedAt:20},{...pending,cloudVersion:"other"}]) {
      const task={appId,checkpoint,previousView:{version:checkpoint.previousVersion},controlsAllowed:true,updateReadRequired:true,
        view:{catalogId,phase,updating:true,controllable:true,version:checkpoint.targetVersion}};
      active.tasks.set(catalogId,task);
      controls=[];rows=[instance];secondRead=action==="cancel"?[{...row,status:"running",cloudVersion:checkpoint.previousVersion}]:undefined;
      progress={status:phase,serviceId:checkpoint.serviceId,version:checkpoint.targetVersion,resumable:true};
      const result=await command({action,catalogId},()=>true);
      assert.equal(result.ok,instance===pending,action+" with "+JSON.stringify(instance));
      assert.deepEqual(controls,instance===pending?[[action,appId,checkpoint.serviceId]]:[]);
      assert.equal(task.pending,false);
      if(action==="cancel" && result.ok) assert.equal(task.view.availableVersion,checkpoint.targetVersion);
    }
  }
  for (const changed of [{cloudVersion:"unrelated"}, {installedAt:20}]) {
    const task={appId,checkpoint,previousView:{version:checkpoint.previousVersion},controlsAllowed:true,
      view:{catalogId,phase:"downloading",updating:true,controllable:true,version:checkpoint.targetVersion}};
    active.tasks.set(catalogId,task);
    controls=[];rows=[{...row,status:"downloading"}];
    secondRead=[{...row,status:"running",cloudVersion:checkpoint.previousVersion,...changed}];
    const result=await command({action:"cancel",catalogId},()=>true);
    assert.equal(result.error,"outcome-unknown","an unrelated installation cannot confirm cancellation");
    assert.equal(task.view.phase,"downloading");
    assert.equal(controls.length,1);
  }
  const completed={appId,checkpoint,previousView:{version:checkpoint.previousVersion},controlsAllowed:true,
    view:{catalogId,phase:"downloading",updating:true,controllable:true,version:checkpoint.targetVersion}};
  active.tasks.set(catalogId,completed);
  controls=[];rows=[{...row,status:"running"}];secondRead=undefined;
  assert.ok((await command({action:"cancel",catalogId},()=>true)).ok);
  assert.deepEqual(controls,[]);
  assert.equal(completed.view.version,checkpoint.targetVersion);
  assert.equal(completed.view.phase,"installed");
});

test("a web agent Get enables pause only when the device reports transfer progress", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const start = source.indexOf("function createWebAgentTransferStream(");
  const end = source.indexOf("// src/main/agents/web-agent-transfer-checkpoints.ts", start);
  assert.ok(start >= 0 && end > start);
  const create = new Function("createByteRateMeter", "agentDownloadRateSampleMs", "isWebAgentInstallPhase",
    "webAgentTransferFields", "streamOwnsWebAgentPull", "isReadyWebAgentInstance", source.slice(start,end)+";return createWebAgentTransferStream;")(
    ()=>()=>undefined, 150, ()=>false, x=>x, ()=>false, ()=>false);
  const task = {appId:"tiinymusic", view:{catalogId:"wa-tiinymusic", phase:"checking"}};
  const active = {controller:new AbortController(),tasks:new Map([[task.view.catalogId,task]])};
  const outcome = Promise.withResolvers();
  let progress;
  const startTransfer = create({observeSession:()=>active, installed:async()=>undefined, scheduleRead(){}, recordUpdate(){},
    transfers:{forget(){}}, update:(_,task,patch)=>Object.assign(task.view,patch),
    transport:{start:(_a,_id,_v,_s,_valid,onProgress)=>{progress=onProgress;return outcome.promise}}});
  startTransfer(active, task, ()=>true);
  assert.equal(task.controlsAllowed,false);
  assert.equal(progress({phase:"download", percent:0}),true);
  assert.equal(task.controlsAllowed,true);
  outcome.resolve("failed");
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(task.view.phase,"failed");
  assert.equal(task.view.transferFailure,"download-failed");
});

test("web agent transfer requests target the device that authorized them", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const start = source.indexOf("// src/main/agents/web-agent-download-transport.ts");
  const end = source.indexOf("// src/main/agents/web-agent-checkpoint-store.ts", start);
  const make = new Function("require_vault_legacy_stream_types", "node_crypto", "guardedServiceUrl", "pcServiceResponse",
    source.slice(start,end)+";return createWebAgentDownloadTransport;")({
    createGatewayClient(platform, [op]) {
      const send = async () => {
        await platform.fetch("http://agent-services.api.tiiny"+op.path, {method:op.method});
        return {ok:true, value:"complete"};
      };
      return {enterScope:s=>s, close(){}, stream:send, request:send};
    },
  }, require("node:crypto"), (service,p,origin)=>origin+"/device-proxy/v1/services/"+service+p, response=>response);
  const authority = {id:"box-one", key:"test"}, calls = [];
  for (const origin of [undefined,"http://127.0.0.1:60000"]) {
    const transport = make(origin, async (url,init) => {
      calls.push({url, id:init.headers.get("X-Device-Id")});
      return new Response();
    });
    const sig = new AbortController().signal;
    await transport.status(authority,"tiinymusic",sig,()=>true);
    await transport.start(authority,"tiinymusic","latest",sig,()=>true,()=>true);
    const base = origin ? origin+"/device-proxy/v1/services/agent-services" : "http://agent-services.api.tiiny";
    assert.deepEqual(calls.splice(0), ["/tiinymusic/status","/stream"].map(suffix=>({
      id:origin?authority.id:null, url:base+"/api/services/download"+suffix,
    })));
  }
});

test("the workspace can dispatch a device-scoped Store request from its own document", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const section = (a,b) => source.slice(source.indexOf(a),source.indexOf(b,source.indexOf(a)));
  const hooks = {}, ipcMain = new (require("node:events").EventEmitter)();
  const webRequest = Object.fromEntries(["onBeforeSendHeaders","onHeadersReceived","onCompleted","onErrorOccurred"]
    .map(name => [name,(filter,callback) => { hooks[name] = {filter,callback}; }]));
  const context = {electron:{ipcMain,session:{defaultSession:{webRequest}}},node_crypto:require("node:crypto"),
    agentNetworkChannels:{request:"request",response:"response"},agentNetworkHeader:"X-Tiiny-Agent-Request",
    agentHeaders:[],taskHeaders:[],reservedHeaders:new Set(["authorization","x-device-id"]),
    webAgentUsagePath:"/api/services/resource-usage",chatNetworkSources:()=>[],isDeviceId:id=>id==="box"};
  const {createAgentNetwork,contentSecurityPolicy} = new Function(...Object.keys(context),
    vendorModule(source,"pc-service-origin.ts") + vendorModule(source,"pc-service-urls.ts") +
    section("var contentSecurityPolicy =", "/** Serve only") +
    section("function createAgentNetwork(", "function installWorkspaceNetwork(") +
    ";return {createAgentNetwork,contentSecurityPolicy};")(...Object.values(context));
  const origin = "http://127.0.0.1:60000", prefix = origin + "/device-proxy/v1/services/agent-services/";
  const connect = contentSecurityPolicy("nonce",origin).split("; ").find(s => s.startsWith("connect-src ")).split(" ");
  assert.deepEqual(connect.filter(url => url.includes("/device-proxy/")),[prefix]);
  const session = {device:{id:"box"},authKey:"test"}, frame = {url:"tiiny-app://desktop/",send(channel,message) {
    if (channel !== "request") return;
    const {id,url,headers,method} = message;
    assert.equal(new Headers(headers).has("authorization"),false);
    hooks.onBeforeSendHeaders.callback({url,method,frame,requestHeaders:Object.fromEntries(headers)}, reply => {
      assert.equal(reply.requestHeaders["X-Device-Id"],"box");
      assert.equal(reply.requestHeaders.Authorization,"Bearer test");
    });
    ipcMain.emit("response",{senderFrame:frame},{id,url,type:"headers",status:204});
  }};
  const network = createAgentNetwork({origin,frame:()=>frame,entry:{session:()=>session,read:()=>({authorityGeneration:1,targetGeneration:1})}});
  t.after(()=>network.close());
  assert.ok(hooks.onBeforeSendHeaders.filter.urls.includes(prefix + "*"));
  const url = prefix + "api/services/apps/metadata";
  const headers = {authorization:"Bearer test","x-device-id":"box"};
  assert.equal((await network.fetch(url,{headers})).status,204);
  for (const device of [undefined,"other"]) {
    const invalid = {authorization:headers.authorization};
    if (device) invalid["x-device-id"] = device;
    await assert.rejects(network.fetch(url,{headers:invalid}));
  }
});

test("TiinySound distinguishes a confirmed cloud error from an unconfirmed stream start", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const raw = desktopAsset(t, ["dist","main","vault-legacy-stream-types"]);
  const {adaptStoreGateway} = require("../linux/agent-store");
  const gateway = new Function("exports", adaptStoreGateway(raw) + ";return exports;")({});
  const section = (a, b) => source.slice(source.indexOf(a), source.indexOf(b, source.indexOf(a)));
  const create = new Function("require_vault_legacy_stream_types", "node_crypto",
    vendorModule(source,"pc-service-origin.ts") + vendorModule(source,"pc-service-urls.ts") +
    section("// src/main/agents/web-agent-download-transport.ts", "// src/main/agents/web-agent-checkpoint-store.ts") +
    ";return createWebAgentDownloadTransport;")(gateway, require("node:crypto"));

  const cloudError = '{"detail":"dependency failure: CloudUnavailable"}';
  let reply, requests = 0;
  const server = require("node:http").createServer((req, res) => {
    requests++;
    assert.equal(req.headers["x-device-id"], "fixture");
    assert.equal(req.method, reply.method ?? "POST");
    assert.equal(req.url, "/device-proxy/v1/services/agent-services/api/services/" + (reply.path ?? "download/stream"));
    res.setHeader("Content-Type", reply.framing === "sse" ? "text/event-stream" : reply.framing === "html" ? "text/html" : "application/json");
    res.setHeader("X-PC-Service-Response-Source", reply.source);
    res.statusCode = reply.status ?? (reply.framing === "sse" ? 200 : 502);
    if (reply.framing === "gzip") res.setHeader("Content-Encoding", "gzip");
    if (reply.framing === "chunked") res.flushHeaders();
    res.end(reply.framing === "gzip" ? require("node:zlib").gzipSync(reply.body) : reply.body);
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise(resolve => server.close(resolve)));
  const transport = create("http://127.0.0.1:" + server.address().port);
  for (const [framing, body, source, expected, status] of [
    ["fixed", cloudError, "device-upstream", "cloud-unavailable"],
    ["chunked", cloudError, "device-upstream", "cloud-unavailable"],
    ["html", "<h1>504 Gateway Time-out</h1>", "device-upstream", "start-unconfirmed", 504],
    ["fixed", '{"code":"DEVICE_UPSTREAM_TIMEOUT"}', "pc-service", "start-unconfirmed", 504],
    ["gzip", cloudError, "device-upstream", "cloud-unavailable"],
    ["chunked", cloudError, "pc-service", "failed"],
    ["fixed", '{"error":{"code":"DEVICE_UPSTREAM_CONNECT_FAILED"}}', "pc-service", "device-unreachable", 503],
    ["fixed", '{"error":{"code":"DEVICE_NOT_SELECTED"}}', "pc-service", "device-unreachable", 503],
    ["fixed", '{"error":{"code":"DEVICE_PROXY_BUSY"}}', "pc-service", "proxy-busy", 503],
    ["fixed", '{"error":{"code":"DEVICE_PROXY_BUSY"}}', "device-upstream", "failed", 503],
    ["fixed", '{"error":{"code":"DEVICE_UPSTREAM_UNAVAILABLE"}}', "pc-service", "start-unconfirmed", 502],
    ["fixed", '{"error":{"code":"DEVICE_UPSTREAM_UNAVAILABLE"}}', "device-upstream", "failed", 502],
    ["fixed", '{"error":{"code":"DEVICE_UPSTREAM_CONNECT_FAILED"}}', "device-upstream", "failed", 503],
    ["chunked", '{"detail":"another error"}', "device-upstream", "failed"],
    ...[400, 401, 403, 404, 422, 429].map(status =>
      ["fixed", '{"detail":"request rejected"}', "device-upstream", "get-rejected", status]),
    ["sse", 'event: progress\ndata: {"app_id":"tiinymusic","phase":"download"}\n\n', "device-upstream", "start-unconfirmed"],
    ["sse", 'event: progress\ndata: {"phase":"download"}\n\nevent: progress\ndata: {"data":{"downloaded_bytes":600}}\n\nevent: progress\ndata: {"data":{"percent":"42%"}}\n\nevent: done\ndata: {}\n\n', "device-upstream", "complete"],
    ["sse", 'event: progress\ndata: {"overall_progress":null,"data":{"downloaded_bytes":84,"total_bytes":200}}\n\nevent: done\ndata: {}\n\n', "device-upstream", "complete"],
    ["sse", ': heartbeat\n\nevent: progress\ndata: {"data":{"downloaded_bytes":84,"total_bytes":200}}\n\nevent: done\ndata: {}\n\n', "device-upstream", "complete"],
    ["sse", 'event: progress\ndata: {"app_id":"other","phase":"download"}\n\nevent: done\ndata: {}\n\n', "device-upstream", "start-unconfirmed"],
    ["sse", 'event: progress\ndata: {"percent":"142%","phase":"download"}\n\nevent: done\ndata: {}\n\n', "device-upstream", "start-unconfirmed"],
    ["sse", 'event: progress\ndata: {"overall_progress":42}\n\nevent: done\ndata: {}\n\n', "device-upstream", "complete"],
  ]) {
    reply = {framing, body, source, status};
    const progress = [];
    const result = await transport.start({id:"fixture",key:"test"}, "tiinymusic", "latest",
      new AbortController().signal, () => true, value => { progress.push(value.percent); return true; });
    assert.equal(result, expected, framing + " " + source);
    assert.deepEqual(progress, expected === "complete" ? [42] : []);
  }
  assert.equal(requests, 27);
  for (const action of ["get", "resume"]) {
    for (const [status, body, expected] of [
      [502, cloudError, undefined],
      [504, "Gateway Timeout", undefined],
      [200, 'event: error\ndata: {"success":false}\n\n', "failed"],
    ]) {
      reply = {status, body, framing:status === 200 ? "sse" : "fixed", source:"device-upstream",
        path:"music-instance/update/" + (action === "resume" ? "resume/" : "") + "stream"};
      assert.equal(await transport.start({id:"fixture",key:"test"}, "tiinymusic", "v2",
        new AbortController().signal, () => true, () => true, action, "music-instance"), expected, action + " " + status);
    }
  }
  assert.equal(requests, 33);
  for (const [percent, total, expected] of [[null,200,42],[null,0,undefined],[142,200,undefined],[0,200,0]]) {
    reply = {method:"GET",path:"download/tiinymusic/status",source:"device-upstream",status:200,
      body:JSON.stringify({app_id:"tiinymusic",requested_version:null,status:"running",resumable:true,
        overall_progress:percent,downloaded_bytes:84,total_bytes:total})};
    const status = await transport.status({id:"fixture",key:"test"}, "tiinymusic", new AbortController().signal, () => true);
    assert.equal(status?.percent,expected,"polled download progress");
  }
  for (const [fields, expected] of [
    [{overall_progress:"42%"}, 42],
    [{overall_progress:null, data:{pullProgress:" 42.5 "}}, 42.5],
    [{percent:0, downloaded_bytes:84, total_bytes:200}, 0],
    [{overall_progress:142, data:{pullProgress:42}}, undefined],
    [{overall_progress:"142%", data:{pullProgress:42}}, undefined],
  ]) {
    reply.body = JSON.stringify({app_id:"tiinymusic", requested_version:null, status:"running", resumable:true, ...fields});
    const status = await transport.status({id:"fixture",key:"test"}, "tiinymusic", new AbortController().signal, () => true);
    assert.equal(status?.percent, expected, JSON.stringify(fields));
  }
  const counts = {total_bytes:1000, data:{downloaded_bytes:84, total_bytes:200}};
  for (const reported of [undefined, 41]) {
    reply.body = JSON.stringify({app_id:"tiinymusic", requested_version:null, status:"running", resumable:true, overall_progress:reported, ...counts});
    const polled = await transport.status({id:"fixture",key:"test"}, "tiinymusic", new AbortController().signal, () => true);
    assert.deepEqual([polled?.percent, polled?.downloadedBytes, polled?.totalBytes], [reported ?? 42,84,200]);
  }
  reply = {framing:"sse", source:"device-upstream", body:"event: progress\ndata: " + JSON.stringify(counts) + "\n\nevent: done\ndata: {}\n\n"};
  const streamed = [];
  assert.equal(await transport.start({id:"fixture",key:"test"}, "tiinymusic", "latest", new AbortController().signal, () => true,
    value => { streamed.push([value.percent,value.downloadedBytes,value.totalBytes]); return true; }), "complete");
  assert.deepEqual(streamed, [[42,84,200]]);
  const stateOnly = {app_id:"tiinymusic", service_id:"music-instance", requested_version:null, resumable:false};
  for (const state of ["idle","cancelled","failed","error","completed"]) {
    reply = {method:"GET",path:"download/tiinymusic/status",source:"device-upstream",status:200,
      body:JSON.stringify({...stateOnly, status:state})};
    const status = await transport.status({id:"fixture",key:"test"}, "tiinymusic", new AbortController().signal, () => true);
    assert.equal(status?.status, state);
    assert.equal(status.serviceId, "music-instance");
    assert.equal(status.percent, undefined);
  }
  for (const fields of [{status:"running"}, {app_id:"other"}, {resumable:"false"}, {overall_progress:130},
    {data:{total_bytes:"bad"}}, {downloaded_bytes:3,total_bytes:2}, {requested_version:17}]) {
    reply.body = JSON.stringify({...stateOnly, status:"idle", ...fields});
    assert.equal(await transport.status({id:"fixture",key:"test"}, "tiinymusic", new AbortController().signal, () => true), undefined);
  }
});

test("startup publishes installed web agents while another transfer still needs status", async t => {
  const source=desktopMain(t);
  if (!source) return;
  const section=(start,end)=>source.slice(source.indexOf(start),source.indexOf(end,source.indexOf(start)));
  const listed=["one","two","three","tiinymusic"];
  const catalog=new Map(listed.map(id=>[id,{id:"wa-"+id,platforms:[{name:"web"}]}]));
  const rows=listed.map(id=>({cloudAppId:id,serviceId:id,cloudVersion:"v1",status:id==="tiinymusic"?"running":id==="three"?"updating":"paused"}));
  const sidebar=section("installedCatalogIds(scope) {\n\t\t\tconst active = scoped(scope);\n\t\t\tif (!active || !active.restored","\n\t\tread(scope)");
  for (const outcome of ["resolved","rejected","retired","replaced","changed"]) {
    const active={tasks:new Map(),authority:{id:"device"},controller:new AbortController(),installedCatalog:catalog};
    const slow=Promise.withResolvers(), started=Promise.withResolvers();
    const reads=[],retries=[],opened=[];
    const deps={currentSession:a=>a===active && !active.controller.signal.aborted,installed:async()=>rows,
      verifiedAfterDenial:new Set(),checkpoints:undefined,transfers:{load(){}},opener:{isStarting:()=>false,
        open:async request=>{opened.push(request.instance.serviceId);return {ok:true,value:true};}},
      installedInventory:{clearRetained(){}},inventory:{schedule(){},clearTimer(){}},batch:(_a,fn)=>fn(),
      options:{},resourceUsage:()=>({}),observeSession:()=>active,scoped:()=>active,webAgentDownloadAppId:id=>id.slice(3),publishInstalled:(_a,t)=>{t.view={...t.view,phase:"installed"};},
      recoverTransfer:async(_a,task)=>{reads.push(task.appId); if(task.appId==="one"){started.resolve();await slow.promise;}},
      scheduleRead:(_a,task)=>retries.push(task.appId)};
    const {restore,ids,command}=new Function(...Object.keys(deps),
      section("async function restoreInstalled(", "async function cancelTransfer(") +
      section("async function command(input, allowed)", "function startQueuedResume(") +
      section("function matchesInstalledWebAgentOpen(", "function createWebAgentInstanceOpener(") +
      section("function createWebAgentRestore(", "// src/main/agents/web-agent-download-owner") +
      section("function catalogIcons(", "function webAgentResourceContains(") +
      section("function restoreWebAgentTransferCheckpoint(", "// src/main/agents/web-agent-inventory-refresh") +
      section("function isReadyWebAgentInstance(", "function browserHttpPort(") +
      section("function canOpenWebAgent(", "function captureWebAgentDownloadProgress(") +
      "return {command,restore:createWebAgentRestore({current:currentSession,restoreInstalled,publishInitialSettlement(){}}),ids:({"+sidebar+"}).installedCatalogIds};")(...Object.values(deps));
    let settled=false;
    const startup=restore(active).then(()=>{settled=true;});
    await started.promise;
    await new Promise(resolve=>setImmediate(resolve));
    try {
      assert.equal(settled,true,"startup waits for unrelated status");
      assert.equal(active.initialRestoreSettled,true);
      assert.deepEqual(ids({}),["wa-three","wa-tiinymusic"]);
      assert.equal(active.tasks.get("wa-three").view.controllable,false);
      assert.deepEqual(reads,["one"],"startup launched duplicate or simultaneous status reads");
      // A foreground inventory refresh can also be waiting on another agent's status.
      active.installedRead={settled:slow.promise};
      const open=command({action:"open",catalogId:"wa-tiinymusic"},()=>true);
      await new Promise(resolve=>setImmediate(resolve));
      assert.deepEqual(opened,["tiinymusic"],"Open waited for the unrelated transfer");
      assert.ok((await open).ok);
      const next=active.tasks.get("wa-two");
      if(outcome==="retired") active.controller.abort();
      if(outcome==="replaced") active.tasks.set("wa-two",{...next});
      if(outcome==="changed") next.view={...next.view,phase:"installed"};
    } finally {
      if(outcome==="rejected") slow.reject(Error("device offline")); else slow.resolve();
      await startup;
      await new Promise(resolve=>setImmediate(resolve));
    }
    assert.deepEqual(reads,outcome==="retired"?["one"]:outcome==="changed"||outcome==="replaced"?["one","three"]:["one","two","three"]);
    assert.deepEqual(retries,outcome==="rejected"?["one"]:[]);
  }
});

test("uncertain agent updates poll until inventory settles and retire only their own checkpoint", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const between = (a,b) => source.slice(source.indexOf(a),source.indexOf(b,source.indexOf(a)));
  const directory = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-update-"));
  t.after(()=>fs.rmSync(directory,{force:true,recursive:true}));
  const active = {authority:{id:"fixture"}};
  const deps = {node_path:path,node_fs_promises:fs.promises,node_crypto:require("node:crypto"),
    observeSession:()=>active,isReadyWebAgentInstance:instance=>instance?.status === "running",
    transfers:{forget(){}},retireTransferStream(){},update:(_active,task,view)=>Object.assign(task.view,view),
    webAgentActiveReadMs:3000};
  const {reconcile,store,reopen} = new Function("dir",...Object.keys(deps),
    between("// src/main/agents/web-agent-checkpoint-store.ts","// src/main/agents/web-agent-download-state.ts") +
    between("function publishInstalled(","function bindUpdate(") +
    between("function webAgentTransferFields(", "function record$10(") +
    between("function retainUnconfirmedUpdate(","async function discoverUpdate(") +
    between("async function reconcileUpdate(","async function recoverTransfer(") +
    ";let instanceRevision=0;const reopen=()=>createWebAgentUpdateStore(dir),checkpoints=reopen();return {reconcile:reconcileUpdate,store:checkpoints,reopen};"
  )(directory,...Object.values(deps));
  const checkpoint = {appId:"tiinymusic",serviceId:"music-instance",previousVersion:"v1",targetVersion:"v2",phase:"checking",createdAt:1000};
  const instance = {cloudAppId:"tiinymusic",serviceId:"music-instance",cloudVersion:"v1",status:"running"};
  const other = {...checkpoint,appId:"tiinyvisuals",serviceId:"image-instance"};
  await store.write("fixture",other.appId,other);
  t.mock.timers.enable({apis:["Date"],now:10000});
  for (const installedTarget of [true,false]) {
    await store.write("fixture",checkpoint.appId,checkpoint);
    const task = {appId:checkpoint.appId,checkpoint,updateReadRequired:true,
      previousView:{version:"v1",createdAt:100,downloadedBytes:16,totalBytes:16},
      view:{phase:"checking",version:"v2",createdAt:checkpoint.createdAt,totalBytes:32}};
    const read = (status, row=instance) => reconcile(active,task,row,new AbortController().signal,()=>true,status);
    const completed = {serviceId:"music-instance",status:"completed",resumable:false};
    assert.equal(await read({status:"idle"}),true,"keep polling after an inconclusive read");
    assert.equal(await read(completed),true,"one legacy status can belong to the previous download");
    assert.equal(await read(completed),true,"duplicate observations in the same instant");
    t.mock.timers.tick(3000);
    assert.equal(await read({status:"idle"}),true);
    assert.equal(await read(completed),true,"intervening idle status resets the observation");
    assert.equal(task.checkpoint,checkpoint);
    t.mock.timers.tick(3000);
    assert.equal(await read(completed,installedTarget ? {...instance,cloudVersion:"v2"} : instance),false);
    assert.equal(task.view.phase,"installed");
    assert.equal(task.view.version,installedTarget ? "v2" : "v1");
    assert.equal(task.view.availableVersion,installedTarget ? undefined : "v2");
    assert.equal(task.view.createdAt,installedTarget ? checkpoint.createdAt : 100,"Recent Downloads attributed the update to the wrong installation");
    assert.equal(task.view.totalBytes,installedTarget ? 32 : 16);
    assert.equal(task.view.downloadedBytes,task.view.totalBytes);
    await store.drain();
    assert.deepEqual([...(await reopen().read("fixture")).keys()],[other.appId]);
  }
  // After restart, an installing version may be the first the Store sees.
  const app={id:"wa-tiinymusic",platforms:[]}, catalog=new Map([[checkpoint.appId,app]]);
  const row={...instance,status:"installing",cloudVersion:"v2"};
  const restored={authority:{id:"fixture"},tasks:new Map(),controller:new AbortController()};
  await store.write("fixture",checkpoint.appId,checkpoint);
  const restoreDeps={currentSession:value=>value===restored,installed:async()=>[row],verifiedAfterDenial:new Set(),
    checkpoints:reopen(),transfers:{load(){},forget(){}},batch:(_active,apply)=>apply(),webAgentDownloadAppId:()=>checkpoint.appId,
    installedInventory:{clearRetained(){}},inventory:{schedule(){}},opener:{isStarting:()=>false},
    update:(_active,task,changes)=>Object.assign(task.view,changes),isReadyWebAgentInstance:()=>false,
    recoverTransfer:(_owner,task,rows,signal)=>reconcile(active,task,rows[0],signal,()=>true,
      {serviceId:checkpoint.serviceId,version:"v2",status:"installing",percent:92})};
  const restore = new Function(...Object.keys(restoreDeps),
    between("async function restoreInstalled(", "async function controlInstance(") +
    between("function bindUpdate(", "function retainUnconfirmedUpdate(") +
    between("function catalogIcons(", "function webAgentResourceContains(") +
    between("function findWebAgentInstalledService(", "function browserHttpPort(") +
    between("function matchesWebAgentUpdateInstance(", "/** Initial-download status") + ";return restoreInstalled;")(...Object.values(restoreDeps));
  await restore(restored,catalog);
  const resumed=restored.tasks.get(app.id);
  assert.equal(resumed.view.updating,true);
  assert.equal(resumed.view.phase,"installing");
  assert.equal(resumed.view.percent,92);
  assert.equal(resumed.view.createdAt,checkpoint.createdAt);
  assert.equal(await reconcile(active,resumed,{...row,status:"running"},restored.controller.signal,()=>true),false);
  assert.equal(resumed.view.phase,"installed");
  assert.equal(resumed.view.version,"v2");
  await store.drain();
  assert.deepEqual([...(await reopen().read("fixture")).keys()],[other.appId]);
});

test("Linux Store reconciles an unanswered Get without issuing a second download", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const between = (start, end) => source.slice(source.indexOf(start), source.indexOf(end, source.indexOf(start)));
  const gateway = require("../linux/agent-store").adaptStoreGateway(desktopAsset(t, ["dist","main","vault-legacy-stream-types"]));
  const transportSource = between("// src/main/agents/web-agent-download-transport.ts", "// src/main/agents/web-agent-checkpoint-store.ts");
  const transferSource = between("function createWebAgentTransferStream(", "// src/main/agents/web-agent-transfer-checkpoints.ts");
  const reconcileSource = between("async function applyStatus(", "\n\tfunction scheduleRead(");
  const active = {authority:{id:"fixture",key:"test"}, tasks:new Map()};
  const task = {appId:"tiinymusic", view:{catalogId:"wa-tiinymusic",phase:"checking"}};
  active.tasks.set(task.view.catalogId, task);
  let requests = 0;
  let deviceState = "idle";
  const params = {
    require_vault_legacy_stream_types:new Function("exports", gateway + ";return exports;")({}),
    node_crypto:require("node:crypto"), createByteRateMeter:()=>()=>undefined, agentDownloadRateSampleMs:150,
    observeSession:()=>active, streamOwnsWebAgentPull:()=>false, isPausePhase:()=>false,
    transfers:{forget(){}}, scheduleRead(){}, reconcileDownloadInventory:()=>false,
    isReadyWebAgentInstance:()=>false, findWebAgentInstalledService:()=>undefined,
    update:(_active,task,changes)=>Object.assign(task.view,changes),
    fetch:async (url,init)=>{
      if (init.method === "GET") {
        const response = Response.json({app_id:task.appId,status:deviceState,resumable:false,requested_version:null},
          {headers:{"X-PC-Service-Response-Source":"device-upstream"}});
        Object.defineProperty(response, "url", {value:url,configurable:true});
        return response;
      }
      requests++;
      assert.equal(init.method,"POST");
      return new Promise((_resolve,reject)=>init.signal.addEventListener("abort",()=>reject(init.signal.reason),{once:true}));
    },
  };
  const {start, transport, reconcile} = new Function(...Object.keys(params),
    vendorModule(source,"pc-service-origin.ts") + vendorModule(source,"pc-service-urls.ts") +
    transportSource + transferSource + reconcileSource + source.slice(source.lastIndexOf("\nfunction linuxPreviousPull(")) + `
    const transport = createWebAgentDownloadTransport(pcServiceOrigin,fetch);
    return {transport,start:createWebAgentTransferStream({transport,
      observeSession,update,scheduleRead,transfers}), reconcile:applyStatus};`)(...Object.values(params));
  t.mock.timers.enable({apis:["setTimeout"]});
  const flush = () => new Promise(resolve=>setImmediate(resolve));
  start(active,task,()=>true);
  await flush();
  t.mock.timers.tick(30_000);
  await flush();
  assert.equal(task.view.phase,"downloading");
  t.mock.timers.tick(15_000);
  await flush();
  assert.equal(task.stream,undefined);
  assert.equal(task.startUnconfirmed,true);
  assert.equal(task.view.phase,"checking");
  const poll = async () => {
    const status = await transport.status(active.authority,task.appId,new AbortController().signal,()=>true);
    assert.equal(status?.status, deviceState);
    return status;
  };
  assert.equal(await reconcile(active,task,await poll(),undefined,[]),true);
  assert.equal(await reconcile(active,task,undefined,undefined,[]),true);
  const previousPaused = {status:"paused", resumable:true, updatedAt:new Date(task.view.createdAt - 86400000).toISOString()};
  assert.equal(await reconcile(active,task,previousPaused,undefined,[]),true);
  assert.equal(task.startUnconfirmed,true);
  assert.equal(task.controlsAllowed,false);
  assert.equal(task.view.phase,"checking");
  assert.equal(await reconcile(active,task,await poll(),undefined,[]),false);
  assert.equal(task.view.phase,"failed");
  assert.equal(task.view.transferFailure,"download-failed");
  assert.equal(active.tasks.get(task.view.catalogId),task);
  const interrupted = {appId:task.appId,attemptedDownload:true,
    view:{catalogId:task.view.catalogId,phase:"downloading",percent:38,downloadedBytes:76,totalBytes:200}};
  active.tasks.set(interrupted.view.catalogId, interrupted);
  deviceState = "failed";
  assert.equal(await reconcile(active,interrupted,await poll(),undefined,[]),false);
  assert.equal(interrupted.view.phase, "failed");
  assert.equal(interrupted.view.percent, 38);
  assert.equal(interrupted.view.downloadedBytes, 76);
  assert.equal(requests,1);
});

test("a timed-out Get reads progress alongside inventory and retires the poll on installation", async t => {
  const source = desktopMain(t);
  if (!source) return;
  const start = source.indexOf("function scheduleRead(active, task,");
  const end = source.indexOf("\n\tasync function restoreInstalled(", start);
  const task = {startUnconfirmed:true, view:{catalogId:"wa-tiinymusic", phase:"checking", version:"latest"}};
  const active = {controller:new AbortController(), tasks:new Map([[task.view.catalogId,task]])};
  let timer, poll, reconciled, installed;
  let inventory = Promise.withResolvers(), status = Promise.withResolvers();
  const deps = {
    observeSession:()=>active, sharedInventoryAgeMs:1000, webAgentActiveReadMs:3000,
    isPausePhase:()=>false, streamOwnsWebAgentPull:()=>false, isCatalogOnlyWebAgentStartup:()=>false,
    installed:()=>inventory.promise, readStatus:(_a,_t,signal)=>{poll=signal;return status.promise;},
    findWebAgentInstalledService:(_id,rows)=>rows[0], isReadyWebAgentInstance:row=>row?.ready,
    publishInstalled:(_a,_t,instance)=>{installed=instance;}, reconcileDownloadInventory:()=>false,
    applyStatus:(_a,_t,result,_current,rows)=>{reconciled={result,rows};return true;},
    setTimeout:fn=>{timer=fn;return 1;}, update:(_a,_t,view)=>Object.assign(task.view,view),
  };
  const schedule = new Function(...Object.keys(deps), source.slice(start,end)+";return scheduleRead;")(...Object.values(deps));
  schedule(active,task);
  const progress = timer();
  assert.ok(poll, "status waited for inventory");
  status.resolve({status:"downloading",percent:31});
  inventory.resolve([]);
  await progress;
  assert.equal(reconciled.result.percent,31);
  assert.deepEqual(reconciled.rows,[]);
  status=Promise.withResolvers();
  inventory=Promise.withResolvers();
  const done=timer();
  const instance={ready:true,serviceId:"music",cloudVersion:"1.0"};
  inventory.resolve([instance]);
  await done;
  assert.equal(installed,instance);
  assert.equal(poll.aborted,true, "confirmed installation left a status request running");
  assert.equal(task.timer,undefined);
  status.resolve({status:"idle"});
  assert.equal(reconciled.result.percent,31);
});

test("refreshing launcher inventory retires only completed downloads that were removed or replaced", async () => {
  const {createLinuxDownloads,agents,linuxCatalogId} = require("../linux/agent-store");
  const localDownloads = createLinuxDownloads(()=>{}), agentOperations = new Map();
  const main = fs.readFileSync(path.resolve(__dirname,"../linux/main.js"),"utf8");
  const pending = [];
  let inventory;
  new Function("ipcMain","linuxAgentWindow","localDownloads","readLinuxInventory","agentOperations","linuxCatalogId","linuxAgentLabels",
    main.slice(main.indexOf("let inventoryRevision ="),main.indexOf('ipcMain.on("tiiny-linux:agents-launch"')))(
    {handle:(_,fn)=>{inventory=fn;}},()=>true,localDownloads,()=>{const read=Promise.withResolvers();pending.push(read);return read.promise;},
    agentOperations,linuxCatalogId,agents);
  const ready=(name,id)=>localDownloads.update(name,{id,installIdentity:id},"Installed","ready");
  ready("learnharness","original");
  ready("tiiny-studio","studio");
  ready("craft-anything","craft");
  localDownloads.update("pi",{id:"pull"},"Downloading…","downloading");
  const failedRead=inventory({});
  pending.shift().resolve(undefined);
  assert.equal(await failedRead,null);
  assert.equal(localDownloads.snapshot().tasks.length,4);
  const oldRead=inventory({});
  ready("learnharness","new");
  pending.shift().resolve(new Map([["craft-anything",{identity:"replacement",action:"uninstall"}]]));
  await oldRead;
  assert.equal(localDownloads.get("learnharness").id,"new","late scan retired a newer completion");
  assert.equal(localDownloads.get("tiiny-studio"),undefined);
  assert.equal(localDownloads.get("craft-anything"),undefined);
  assert.equal(localDownloads.get("pi").phase,"downloading");
  const nextRead=inventory({});
  pending.shift().resolve(new Map([["learnharness",{identity:"new",action:"uninstall"}]]));
  assert.equal((await nextRead)[0].catalogId,"LearnHarness");
  assert.equal(localDownloads.get("learnharness").unread,true);
  const stale=inventory({}), fresh=inventory({});
  const [staleResult,freshResult]=pending.splice(0);
  freshResult.resolve(new Map([["learnharness",{identity:"new",action:"uninstall"}]]));
  await fresh;
  staleResult.resolve(new Map());
  await stale;
  assert.equal(localDownloads.get("learnharness").id,"new","an older scan overruled a confirmed installation");
});

function catalogInstallFixture(spawnChild, environment = {}, launcherDir = "/fixture") {
  const {createLinuxDownloads} = require("../linux/agent-store");
  const jobs = new Map();
  const downloads = createLinuxDownloads(()=>{});
  const checks = [], errors = [];
  let launch;
  const owner = {focused:true, destroyed:false, isFocused(){ return this.focused; }, isDestroyed(){ return this.destroyed; }};
  const children = [];
  const main = fs.readFileSync(path.resolve(__dirname,"../linux/main.js"),"utf8");
  const start = main.indexOf('ipcMain.on("tiiny-linux:agents-launch"');
  const refreshStart = main.indexOf("async function refreshPausedDownloads(");
  const refreshSource = main.slice(refreshStart,main.indexOf("ipcMain.handle(",refreshStart));
  const app = new (require("node:events").EventEmitter)();
  app.isReady = () => true;
  const quitHook = main.slice(main.indexOf('app.on("before-quit"'), main.indexOf("const localDownloads ="));
  const source = quitHook + refreshSource + main.slice(start,main.indexOf("const vendorMain =",start)) + "\nrefreshPausedDownloads;";
  const load = key => key === "./store-catalog.json" ? {} : require(key.startsWith("./") ? "../linux/" + key.slice(2) : key);
  load.cache = {vendor:{linuxInstallOffer(_frame,_matches,signal) {
    const result = Promise.withResolvers();
    checks.push({signal,result});
    return result.promise;
  }, linuxCliModel() {
    const result = Promise.withResolvers();
    checks.push({result});
    return result.promise;
  }}};
  const refreshPaused = require("node:vm").runInNewContext(source, {
    ipcMain:{on:(_channel,fn)=>{launch=fn;}}, linuxAgentWindow:()=>owner, linuxAgentLabels:require("../linux/agent-store").agents,
    isTerminalAgent:require("../linux/agent-store").isTerminalAgent,
    agentOperations:jobs, localDownloads:downloads, notifyAgentInventory(){}, vendorMain:"vendor", require:load,
    __dirname:launcherDir,path,INTEGRATIONS:"/fixture",agentEnvironment:()=>({...environment}),process,
    readLinuxInventory: require("node:vm").runInNewContext("("+require("../linux/agent-store").readLinuxInventory.toString()+")",{
      require,__dirname:launcherDir,path,agents:require("../linux/agent-store").agents,
      process:{env:{...environment,TIINY_USER_XDG_DATA_HOME:environment.XDG_DATA_HOME}},
    }),
    childProcess:{execFile(_sh,args,opts,done){
      if (launcherDir !== "/fixture") return require("node:child_process").execFile(_sh,args,opts,done);
      children.push({args,opts}); done(null,"");
    },spawn(_sh,args,opts) {
      if (spawnChild) {
        const child = spawnChild(opts);
        children.push({child,args:[...args],opts});
        return child;
      }
      const child = new (require("node:events").EventEmitter)();
      child.stderr = new (require("node:stream").PassThrough)();
      child.stdio = [null,null,child.stderr,new (require("node:stream").PassThrough)()];
      child.unref = ()=>{};
      children.push({child,args:[...args],opts});
      return child;
    }},
    superviseLinuxDownload:(child,publish,progress)=>child.stdin
      ? require("../linux/agent-store").superviseLinuxDownload(child,publish,progress) : {cancelled:false},app,
    AbortController, dialog:{showErrorBox:(_title,message)=>errors.push(message)},
  });
  return {launch, owner, downloads, checks, errors, jobs, children, refreshPaused, app, vendor:load.cache.vendor};
}

test("Cline refocuses its own live window only for the same model connection", async () => {
  const {launch,children,errors,vendor} = catalogInstallFixture();
  const connection = {endpoint:"http://fixture/v1",apiKey:"scoped"};
  let busy = false;
  vendor.linuxClineOpen = async (_frame,_home,_file,focused,_finish,alreadyOpen) => {
    if (!focused()) return false;
    if (!alreadyOpen(connection) && busy) throw Error("cline-busy");
    return true;
  };
  async function open() {
    const result = launch({},"run","cline");
    await new Promise(resolve=>setImmediate(resolve));
    const last = children.at(-1);
    if (last.child) {
      last.child.exitCode = last.child.signalCode = null;
      last.child.stdio[3].write(".");
      assert.ok(!JSON.stringify([last.args,last.opts.env]).includes('"scoped"'));
    }
    await result;
    return last.child;
  }
  const first = await open();
  assert.ok(first);
  busy = true;
  assert.ok(await open());
  connection.apiKey = "rotated";
  assert.equal(await open(),undefined);
  assert.match(errors.at(-1),/already running/);
  connection.apiKey = "scoped";
  first.exitCode = 0;
  assert.equal(await open(),undefined);
  busy = false;
  assert.ok(await open());
});

for (const [agent,endpoint,key] of [
  ["oh-my-pi","TIINY_PI_MODEL_ENDPOINT","TIINY_CLI_MODEL_KEY"],
  ["microagent","MICROAGENT_BASE_URL","MICROAGENT_API_KEY"],
  ["tradingagents","TRADINGAGENTS_BASE_URL","TRADINGAGENTS_MODEL_API_KEY"],
]) test(`${agent} Open passes the scoped model connection to its terminal`, async () => {
  const {launch,checks,children,errors} = catalogInstallFixture();
  const opened = launch({}, "run", agent);
  assert.equal(checks.length,1);
  checks[0].result.resolve({endpoint:"http://fixture/agent-model/v1",apiKey:"test-model-key"});
  await opened;
  assert.deepEqual(errors,[]);
  assert.equal(children.length,1);
  assert.equal(children[0].args.at(-1),agent);
  assert.ok(!children[0].args.includes("test-model-key"));
  assert.equal(children[0].opts.env[endpoint],"http://fixture/agent-model/v1");
  assert.equal(children[0].opts.env[key],"test-model-key");
  if (agent === "microagent") assert.equal(children[0].opts.env.MICROAGENT_MODEL,"default");
  if (agent === "tradingagents") assert.equal(children[0].opts.env.TRADINGAGENTS_MODEL,"default");
});

test("Goose Store Open selects the scoped model without changing the user's provider files", async t => {
  const home=fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-goose-model-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const config=path.join(home,"Goose");
  fs.mkdirSync(config);
  const settings=path.join(config,"settings.json");
  const original='{"theme":"dark"}';
  fs.writeFileSync(settings,original);
  const environment={XDG_CONFIG_HOME:home,OPENAI_API_KEY:"personal",OPENAI_HOST:"https://original.example",OPENAI_CUSTOM_HEADERS:"private=header"};
  const {launch,checks,children,errors}=catalogInstallFixture(undefined,environment);
  const connection={endpoint:"http://fixture/agent-model/v1",apiKey:"scoped-test"};
  async function open() {
    const opened=launch({},"run","goose");
    checks.at(-1).result.resolve(connection);
    await new Promise(resolve=>setImmediate(resolve));
    return {opened};
  }
  const {opened}=await open();
  const [{child,args,opts}]=children;
  child.stdio[3].write(".");
  await opened;
  assert.equal(opts.env.OPENAI_HOST,"http://fixture/agent-model");
  assert.equal(opts.env.OPENAI_BASE_PATH,"v1/chat/completions");
  assert.equal(opts.env.OPENAI_BASE_URL,connection.endpoint);
  assert.equal(opts.env.OPENAI_API_KEY,connection.apiKey);
  assert.equal(opts.env.OPENAI_CUSTOM_HEADERS,undefined);
  assert.equal(opts.env.GOOSE_PROVIDER,"openai");
  assert.equal(opts.env.GOOSE_MODEL,"default");
  assert.match(args.at(-1),/^--tiiny-model-connection=[a-f0-9]{64}$/);
  assert.ok(!args.includes(connection.apiKey));
  assert.equal(fs.readFileSync(settings,"utf8"),original);
  assert.equal(environment.OPENAI_API_KEY,"personal");

  const lock=path.join(config,"SingletonLock");
  const running=require("node:child_process").spawn(process.execPath,["-e",
    'process.title="Goose "+process.argv[1]; process.stdout.write("ready"); process.stdin.resume()', "--", args.at(-1)],
    {stdio:["pipe","pipe","ignore"]});
  const exited=require("node:events").once(running,"close");
  try {
    await require("node:events").once(running.stdout,"data");
    fs.symlinkSync(os.hostname()+"-"+running.pid,lock);
    const {prepareGoose}=require("../linux/integrations/goose/provider.cjs");
    assert.equal(prepareGoose({...environment},connection),args.at(-1));
    assert.throws(()=>prepareGoose({...environment},{...connection,apiKey:"different"}),/Quit the open Goose/);
  } finally { running.stdin.end(); await exited; }
  fs.unlinkSync(lock);
  fs.symlinkSync(os.hostname()+"-"+process.pid,lock);
  await (await open()).opened;
  assert.match(errors.at(-1),/Quit the open Goose/);
  fs.unlinkSync(lock);
  fs.writeFileSync(settings,'{"externalGoosed":{"enabled":true,"url":"https://remote.example"}}');
  await (await open()).opened;
  assert.match(errors.at(-1),/external backend/);
  assert.equal(children.length,1);
});

test("Hermes Open requires a current model grant before starting the desktop", async () => {
  const {launch,checks,children,errors} = catalogInstallFixture();
  const denied = launch({}, "run", "hermes");
  checks[0].result.resolve(undefined);
  await denied;
  assert.match(errors[0], /could not authorize/i);
  assert.equal(children.length,0);
  const opened = launch({}, "run", "hermes");
  checks[1].result.resolve({endpoint:"http://fixture/agent-model/v1",apiKey:"scoped-key"});
  await new Promise(resolve=>setImmediate(resolve));
  const [{child,args,opts}] = children;
  assert.deepEqual(args.slice(-3),["run","hermes","desktop"]);
  assert.equal(opts.env.TIINY_CLI_MODEL_ENDPOINT,"http://fixture/agent-model/v1");
  assert.equal(opts.env.TIINY_CLI_MODEL_KEY,"scoped-key");
  assert.ok(!args.includes("scoped-key"));
  child.stdio[3].write(".");
  await opened;
});

test("terminal Open confirms a brokered command and rejects failed or late launches", async t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-terminal-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const runtime=path.join(home,"runtime");
  fs.mkdirSync(runtime,{mode:0o700});
  const terminal=path.join(home,"terminal with spaces");
  const result=path.join(home,"result");
  const helper=path.resolve(__dirname,"../linux/integrations/common/terminal.sh");
  const env={...process.env,TERMINAL:terminal,XDG_RUNTIME_DIR:runtime,PATH:home+":"+process.env.PATH};
  const open=()=>require("node:util").promisify(require("node:child_process").execFile)("/bin/sh",[
    "-c",'. "$1"; shift; run_in_terminal "$@"',"_",helper,
    "/bin/sh","-c",'printf %s "$1" > "$2"',"_","a $literal with spaces",result,
  ],{env});
  const writeTerminal=body=>fs.writeFileSync(terminal,"#!/bin/sh\n"+body,{mode:0o700});
  writeTerminal("exit 23");
  await assert.rejects(open(),error=>error.code===1 && error.stderr.includes("status 23"));
  assert.deepEqual(fs.readdirSync(runtime),[]);

  writeTerminal('test "$1" = -e || exit 41\nshift\n(/bin/sleep 0.15; exec "$@") &');
  await open();
  for (let i=0;i<50 && !fs.existsSync(result);i++) await new Promise(resolve=>setTimeout(resolve,10));
  assert.equal(fs.readFileSync(result,"utf8"),"a $literal with spaces");
  fs.unlinkSync(result);

  // Advance the poll quickly while the broker holds the command until after the timeout.
  fs.writeFileSync(path.join(home,"sleep"),"#!/bin/sh\nexit 0",{mode:0o700});
  const release=path.join(home,"release"), retired=path.join(home,"retired");
  Object.assign(env,{RELEASE:release,RETIRED:retired});
  writeTerminal('shift\n(while [ ! -f "$RELEASE" ]; do /bin/sleep 0.02; done; "$@"; echo "$?" > "$RETIRED") &');
  try {
    await assert.rejects(open(),error=>error.code===1 && error.stderr.includes("did not confirm startup"));
  } finally {
    fs.writeFileSync(release,"");
    for (let i=0;i<100 && !fs.existsSync(retired);i++) await new Promise(resolve=>setTimeout(resolve,10));
  }
  assert.equal(fs.readFileSync(retired,"utf8").trim(),"1");
  assert.equal(fs.existsSync(result),false);
  assert.deepEqual(fs.readdirSync(runtime),[]);
});

test("Open starts one launcher and releases the button when preparation finishes or fails", async () => {
  const {launch,owner,checks,jobs,children,errors,downloads} = catalogInstallFixture();
  const name = "learnharness";
  const pending = launch({}, "run", name);
  await launch({}, "run", name);
  await launch({}, "uninstall", name);
  assert.equal(checks.length,1);
  assert.equal(jobs.get(name).action,"run");
  checks[0].result.resolve({endpoint:"http://localhost",apiKey:"test"});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(children.length,1);
  assert.equal(children[0].opts.env.TIINY_STORE_OPEN,"1");
  assert.ok(jobs.has(name));
  children[0].child.stdio[3].write(".");
  await pending;
  assert.equal(jobs.size,0);
  const again = launch({},"run",name);
  children[0].child.emit("close",0,null);
  assert.ok(jobs.has(name),"an older window closed during a new launch");
  checks[1].result.resolve(undefined);
  await again;
  assert.equal(jobs.size,0);
  assert.equal(errors.length,1);
  const lostFocus = launch({},"run",name);
  owner.focused = false;
  checks[2].result.resolve({endpoint:"http://localhost",apiKey:"test"});
  await lostFocus;
  assert.equal(jobs.size,0);
  assert.equal(children.length,1);
  assert.deepEqual(downloads.snapshot().tasks,[]);
});

test("Open reports a dead desktop app while its helper still holds the launch pipes", async t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-launch-exit-"));
  const release = path.join(home,"release-helper");
  const {launch,errors,jobs,children} = catalogInstallFixture(opts => require("node:child_process").spawn("/bin/sh", [
    "-c", 'while [ ! -f "$1" ]; do sleep 0.05; done &\nprintf "renderer stopped\\n" >&2\nkill -KILL "$$"', "agent", release,
  ], opts));
  const opened = launch({},"run","coopanion");
  const child = children[0].child;
  const closed = new Promise(resolve => child.once("close",resolve));
  t.after(async () => {
    fs.writeFileSync(release,"");
    await closed;
    fs.rmSync(home,{recursive:true,force:true});
  });
  await new Promise(resolve => child.once("exit",resolve));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(jobs.size,0,"Open still waits for an inherited pipe");
  assert.deepEqual(errors,["Stopped by SIGKILL.\n\nrenderer stopped"]);
  assert.equal(child.stdio[3].destroyed,false);
  fs.writeFileSync(release,"");
  await Promise.all([opened,closed]);
  assert.equal(errors.length,1);
});

test("Open distinguishes spawn errors, failed exits and normal desktop shutdown", async () => {
  for (const [code,signal,message] of [[0,null], [null,"SIGTERM"], [7,null,"Exited with status 7."], [null,"SIGABRT","Stopped by SIGABRT."]]) {
    const {launch,errors,children} = catalogInstallFixture();
    const opened = launch({},"run","coopanion");
    children[0].child.stdio[3].write(".");
    await opened;
    children[0].child.emit("exit",code,signal);
    children[0].child.emit("close",code,signal);
    assert.deepEqual(errors,message ? [message] : []);
  }
  const {launch,errors,children,jobs} = catalogInstallFixture();
  const opened = launch({},"run","coopanion");
  children[0].child.emit("error",new Error("Could not start launcher"));
  await opened;
  children[0].child.emit("close",-2,null);
  assert.equal(jobs.size,0);
  assert.deepEqual(errors,["Could not start launcher"]);
});

test("catalog-confirmed Get can finish after focus moves to another window", async () => {
  const {launch,owner,downloads,checks,errors,jobs,children} = catalogInstallFixture();
  owner.focused = false;
  await launch({},"install","pi");
  assert.equal(checks.length,0);
  owner.focused = true;
  const pending = launch({},"install","pi");
  owner.focused = false;
  checks[0].result.resolve(true);
  await pending;
  assert.equal(children.length,1,"approved background download should start");
  assert.deepEqual(children[0].args,["/fixture/agents.sh","install","pi"]);
  children[0].child.emit("close",0,null);
  assert.equal(downloads.snapshot().tasks[0].phase,"ready");
  assert.equal(jobs.size,0);

  owner.focused = true;
  const departed = launch({},"install","pi");
  owner.destroyed = true;
  checks[1].result.resolve(true);
  await departed;
  assert.equal(children.length,1);
  assert.equal(downloads.snapshot().tasks.length,0);
  assert.deepEqual(errors,[]);
});

test("cancelling a Store catalog check releases Get before a late response or retry", async () => {
  const {launch,downloads,checks,errors,jobs} = catalogInstallFixture();
  const first = launch({},"install","pi");
  const previous = downloads.snapshot().tasks[0];
  assert.equal(previous.status,"Checking catalog…");
  assert.ok(previous.canCancel);
  await launch({},"cancel","pi",previous.id);
  assert.ok(checks[0].signal.aborted);
  assert.equal(downloads.snapshot().tasks.length,0);
  const second = launch({},"install","pi");
  const current = downloads.snapshot().tasks[0];
  await launch({},"cancel","pi",previous.id);
  assert.equal(checks[1].signal.aborted,false);
  checks[0].result.resolve(true);
  await first;
  assert.equal(jobs.get("pi").id,current.id);
  await launch({},"cancel","pi",current.id);
  checks[1].result.resolve(false);
  await second;
  assert.equal(jobs.size,0);
  assert.deepEqual(errors,[]);
});

test("a paused catalog package rechecks the offer and only cancels its own saved bytes", async t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-pause-offer-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const linux = path.resolve(__dirname,"../linux");
  const [,version,digest] = fs.readFileSync(path.join(linux,"agents.sh"),"utf8").match(/^pi\|([^|]+)\|tar\|[^|]+\|([a-f0-9]{64})$/m);
  const dir = path.join(home,"tiinyos/linux-agents/pi",version);
  fs.mkdirSync(dir,{recursive:true});
  const part = path.join(dir,".resume-"+digest), receipt = path.join(dir,".paused-"+digest);
  const first = require("node:crypto").randomUUID(), second = require("node:crypto").randomUUID();
  fs.writeFileSync(path.join(dir,".install.lock"),"");
  fs.writeFileSync(part,"saved",{mode:0o600});
  fs.writeFileSync(receipt,first+"\n35\n",{mode:0o600});
  const store = catalogInstallFixture(undefined,{...process.env,HOME:home,XDG_DATA_HOME:home},linux);
  await store.refreshPaused();
  fs.writeFileSync(receipt,second+"\n40\n");
  await store.launch({},"cancel","pi",first);
  assert.equal(store.downloads.get("pi").id,second);
  assert.equal(fs.readFileSync(part,"utf8"),"saved");
  const denied = store.launch({},"resume","pi",second);
  assert.equal(store.downloads.get("pi").progress,40,"checking the catalog lost saved download progress");
  store.checks[0].result.resolve(false);
  await denied;
  await store.refreshPaused();
  assert.equal(store.downloads.get("pi").phase,"paused");
  assert.match(store.downloads.get("pi").status,/confirm.*catalog/i);
  assert.equal(store.downloads.get("pi").id,second);
  assert.equal(store.downloads.get("pi").progress,40);
  const pending = store.launch({},"resume","pi",second);
  await store.launch({},"cancel","pi",store.downloads.get("pi").id);
  assert.ok(store.checks[1].signal.aborted);
  store.checks[1].result.resolve(true);
  await pending;
  assert.equal(store.children.length,0);
  assert.equal(store.downloads.get("pi"),undefined);
  assert.equal(fs.existsSync(part),false);
  assert.equal(fs.existsSync(receipt),false);
});

test("a desktop download releases its lock after Cancel, client exit or network failure and can retry", async t => {
  const {spawn} = require("node:child_process");
  const {superviseLinuxDownload} = require("../linux/agent-store");
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-download-"));
  t.after(() => fs.rmSync(home,{recursive:true, force:true}));
  const payload = "#!/bin/sh\necho ready\n";
  const digest = require("node:crypto").createHash("sha256").update(payload).digest("hex");
  const script = path.join(home, "agents.sh");
  const origin = fs.readFileSync(path.resolve(__dirname,"../linux/agents.sh"), "utf8");
  fs.writeFileSync(script, origin.replace(/^(tradingagents\|[^\n]+\|)[a-f0-9]{64}$/m,"$1"+digest));
  fs.writeFileSync(path.join(home,"release"),payload);
  fs.writeFileSync(path.join(home,"curl"),`#!/bin/sh
while [ "$1" != --output ]; do shift; done
if [ "$DOWNLOAD_OUTCOME" = wait-resume ]; then printf 'waiting-for-range\\n' >&2; exec sleep 30; fi
printf partial > "$2"
printf '\\r## 25.0%%\\r' >&2
case "$DOWNLOAD_OUTCOME" in
  cancel|disconnect|killed) exec sleep 30 ;;
  failed) exit 22 ;;
  corrupt) exit 0 ;;
esac
cp "$HOME/release" "$2"
`,{mode:0o700});
  const env = {...process.env,HOME:home,XDG_DATA_HOME:path.join(home,"data"),PATH:home+":"+process.env.PATH,
    TIINY_STORE_CONTROL:"1",TIINY_STORE_PROGRESS:"1"};
  const version = execFileSync("sh",[script,"list"], {env,encoding:"utf8"}).split("\n")
    .find(line=>line.startsWith("tradingagents\t")).split("\t")[1];
  const dir = path.join(env.XDG_DATA_HOME,"tiinyos/linux-agents/tradingagents",version);
  const entry = path.join(dir,"tradingagents");
  fs.mkdirSync(dir,{recursive:true});
  fs.writeFileSync(entry,"previous installation",{mode:0o700});
  const lock = path.join(dir,".install.lock");
  const holder = spawn("flock",["-x",lock,"sh","-c","echo locked; cat >/dev/null"],{stdio:["pipe","pipe","inherit"]});
  const released = require("node:events").once(holder,"close");
  await require("node:events").once(holder.stdout,"data");
  try {
    for (const action of ["cancel", "disconnect", "installed"]) {
      const waiting = spawn("sh",[script,"install","tradingagents"],{env,detached:true,stdio:["pipe","ignore","pipe"]});
      const finished = require("node:events").once(waiting,"close");
      const timeout = setTimeout(()=>process.kill(-waiting.pid,"SIGKILL"),2000);
      const labels = [];
      const transfer = superviseLinuxDownload(waiting,(label,phase)=>{
        labels.push(label);
        if (phase === "queued") {
          if (action === "cancel") transfer.cancel();
          else if (action === "disconnect") waiting.stdin.end();
          else {
            fs.writeFileSync(entry,payload);
            holder.stdin.end();
          }
        }
      });
      try {
        const [code,signal] = await finished;
        assert.deepEqual(labels,action === "cancel" ? ["Waiting for another installation…","Cancelling…"] : ["Waiting for another installation…"]);
        assert.notEqual(signal,"SIGKILL");
        if (action === "disconnect") assert.equal(code,130);
        if (action === "installed") assert.equal(code,0);
        assert.equal(transfer.cancelled,action === "cancel");
        if (action !== "installed") assert.equal(holder.exitCode,null);
        assert.equal(fs.readFileSync(entry,"utf8"),action === "installed" ? payload : "previous installation");
      } finally { clearTimeout(timeout); }
    }
  } finally {
    holder.stdin.end();
    await released;
  }
  fs.writeFileSync(entry,"previous installation");
  const partials = () => fs.readdirSync(dir).filter(f=>/^\.download\.[a-zA-Z0-9]{8}$/.test(f) && !fs.lstatSync(path.join(dir,f)).isSymbolicLink());
  fs.symlinkSync(entry,path.join(dir,".download.abcdefgh"));
  for (const outcome of ["cancel","disconnect","failed","corrupt","killed","success"]) {
    const taskId = ["disconnect","killed"].includes(outcome) ? "" : require("node:crypto").randomUUID();
    const child = spawn("/bin/sh",[script,"install","tradingagents"],{detached:true,env:{...env,DOWNLOAD_OUTCOME:outcome,TIINY_STORE_TASK_ID:taskId},
      stdio:["pipe","ignore","pipe"]});
    const finished = require("node:events").once(child,"close");
    const seen = [];
    const transfer = superviseLinuxDownload(child, label=>{
      seen.push(label);
      if (label === "Downloading 25%" && outcome === "cancel") transfer.cancel();
      if (label === "Downloading 25%" && outcome === "disconnect") child.stdin.end();
      if (label === "Downloading 25%" && outcome === "killed") process.kill(-child.pid,"SIGKILL");
      if (label === "Verifying…") transfer.cancel();
    });
    let stalled = false;
    const timer = setTimeout(()=>{
      stalled = true;
      process.kill(-child.pid, "SIGTERM");
    },2000);
    let code, signal;
    try { [code,signal] = await finished; }
    finally { clearTimeout(timer); }
    assert.equal(stalled,false,outcome + " left the installer or transfer running");
    assert.ok(seen.includes("Downloading 25%"));
    assert.equal(transfer.cancellable,false);
    assert.equal(transfer.cancelled,outcome === "cancel");
    assert.equal(seen.includes("Cancelling…"),outcome === "cancel");
    assert.equal(code === 0 && signal === null,outcome === "success");
    if (outcome === "failed") assert.equal(code,22);
    if (outcome === "corrupt") assert.equal(code,1);
    if (outcome === "disconnect") assert.equal(code,130);
    assert.equal(partials().length,outcome === "killed" ? 1 : 0);
    assert.equal(fs.existsSync(path.join(dir,".resume-"+digest)),outcome === "killed");
    assert.equal(fs.existsSync(path.join(dir,".paused-"+digest)),false,outcome+" left a stale pause");
    assert.equal(fs.readlinkSync(path.join(dir,".download.abcdefgh")),entry);
    execFileSync("flock",["-n",lock,"true"]);
    assert.equal(fs.readFileSync(entry,"utf8"),outcome === "success"?payload:"previous installation");
  }
  assert.equal(execFileSync("sh",[script,"run","tradingagents"],{env,encoding:"utf8"}).trim(),"ready");
  execFileSync("sh",[script,"uninstall","tradingagents"],{env});
  assert.equal(fs.existsSync(entry),false);

  let outcome;
  const store = catalogInstallFixture(opts => {
    if (outcome === "spawn") throw new Error("Could not start launcher");
    return spawn("/bin/sh",[script,"install","tradingagents"],{...opts,env:{...env,DOWNLOAD_OUTCOME:outcome}});
  },env,home);
  store.vendor.linuxDownloadDevice = () => "device-one";
  for (const [result,status] of [["spawn","Couldn’t start the installer"],["failed","Download failed"],
    ["corrupt","Package verification failed"],["success","Installed"]]) {
    outcome = result;
    await store.launch({},"install","tradingagents");
    if (result !== "spawn") await require("node:events").once(store.children.at(-1).child,"close");
    for (let i=0;store.jobs.size && i<100;i++) await new Promise(resolve=>setTimeout(resolve,5));
    assert.equal(store.jobs.size,0,"Retry must be available after "+result);
    if (result === "success") {
      const expected = execFileSync("sh",[script,"inventory","--details"],{env,encoding:"utf8"}).trim().split("\t")[2];
      assert.ok(expected);
      assert.equal(store.downloads.get("tradingagents").installIdentity,expected);
      assert.equal(store.downloads.get("tradingagents").deviceId,"device-one");
    }
    assert.deepEqual(store.downloads.snapshot().tasks.map(t=>[t.phase,t.status]),[[result === "success" ? "ready" : "failed",status]]);
  }
  assert.equal(fs.readFileSync(entry,"utf8"),payload);
  execFileSync("sh",[script,"uninstall","tradingagents"],{env});
  const desktop = () => catalogInstallFixture(opts => spawn("/bin/sh",[script,"install","tradingagents"],
    {...opts,env:{...opts.env,DOWNLOAD_OUTCOME:outcome}}),env,home);
  let current = desktop();
  for (const stop of ["pause","quit","disconnect","SIGKILL","SIGTERM"]) {
    outcome = "cancel";
    await current.launch({},"install","tradingagents");
    const child = current.children.at(-1).child;
    t.after(()=>{if (child.exitCode === null && child.signalCode === null) process.kill(-child.pid,"SIGKILL");});
    const finished = require("node:events").once(child,"close");
    for await (const chunk of child.stderr.iterator({destroyOnReturn:false})) {
      if (chunk.toString().includes("25.0%")) break;
    }
    const id = current.downloads.get("tradingagents").id;
    assert.equal(execFileSync("sh",[script,"paused"],{env,encoding:"utf8"}),"","a live transfer appeared as paused");
    await current.launch({},"pause","tradingagents","another-transfer");
    assert.equal(current.downloads.get("tradingagents").phase,"downloading");
    if (stop === "quit") current.app.emit("before-quit");
    else if (stop === "pause") await current.launch({},"pause","tradingagents",id);
    else if (stop === "disconnect") child.stdin.end();
    else process.kill(-child.pid,stop);
    const ended = await finished;
    const manual = stop === "pause" || stop === "quit";
    if (manual || stop === "disconnect") assert.deepEqual(ended,[75,null]);
    for (let i=0; current.jobs.size && i<100; i++) await new Promise(resolve=>setTimeout(resolve,5));
    assert.equal(current.downloads.get("tradingagents").phase,"paused");
    assert.equal(current.downloads.get("tradingagents").progress,25);
    assert.deepEqual(current.errors,[]);
    execFileSync("flock",["-n",lock,"true"]);
    assert.equal(fs.readFileSync(path.join(dir,".resume-"+digest),"utf8"),"partial");
    current = desktop();
    await current.refreshPaused();
    assert.equal(current.downloads.get("tradingagents").id,id,"reopened desktop restores the paused attempt");
    assert.equal(current.downloads.get("tradingagents").progress,manual ? 25 : undefined);
    for (const stale of ["resume","cancel"]) await current.launch({},stale,"tradingagents","another-transfer");
    assert.equal(current.downloads.get("tradingagents").phase,"paused");
    if (stop === "quit") {
      outcome = "wait-resume";
      await current.launch({},"resume","tradingagents",id);
      const retry = current.children.at(-1).child;
      t.after(()=>{if (retry.exitCode === null && retry.signalCode === null) process.kill(-retry.pid,"SIGKILL");});
      const closed = require("node:events").once(retry,"close");
      for await (const chunk of retry.stderr.iterator({destroyOnReturn:false})) {
        if (chunk.toString().includes("waiting-for-range")) break;
      }
      const resumed = current.downloads.get("tradingagents");
      assert.equal(resumed.progress,25,"waiting for the range reply cleared the percentage");
      retry.stdin.end();
      assert.deepEqual(await closed,[75,null]);
      current = desktop();
      await current.refreshPaused();
      assert.equal(current.downloads.get("tradingagents").id,resumed.id);
      assert.equal(current.downloads.get("tradingagents").progress,25,"reopening lost the previous checkpoint");
    }
    outcome = "success";
    const cancel = stop === "pause" || stop === "SIGKILL";
    await current.launch({},cancel ? "cancel" : "resume","tradingagents",current.downloads.get("tradingagents").id);
    if (!cancel) {
      assert.deepEqual(await require("node:events").once(current.children.at(-1).child,"close"),[0,null]);
      assert.equal(fs.readFileSync(entry,"utf8"),payload);
      assert.equal(current.downloads.get("tradingagents").phase,"ready");
    } else {
      assert.equal(current.downloads.get("tradingagents"),undefined);
      assert.equal(fs.existsSync(entry),false);
      assert.equal(partials().length,0,"cancelling after restart left a download temporary file");
    }
    assert.deepEqual(current.errors,[]);
    assert.equal(fs.existsSync(path.join(dir,".resume-"+digest)),false);
    assert.equal(execFileSync("sh",[script,"paused"],{env,encoding:"utf8"}),"");
    if (!cancel) execFileSync("sh",[script,"uninstall","tradingagents"],{env});
  }
});

test("package retry resumes a real HTTPS transfer and verifies the assembled release", async t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-range-"));
  t.after(()=>fs.rmSync(home,{force:true,recursive:true}));
  const key = path.join(home,"key.pem"), cert = path.join(home,"cert.pem");
  execFileSync("openssl",["req","-x509","-newkey","rsa:2048","-nodes","-keyout",key,"-out",cert,"-days","1",
    "-subj","/CN=localhost","-addext","subjectAltName=IP:127.0.0.1"],{stdio:"ignore"});
  const payload = Buffer.alloc(150000,65), cut = 60413;
  const digest = require("node:crypto").createHash("sha256").update(payload).digest("hex");
  const ranges = [];
  let mode;
  const server = require("node:https").createServer({key:fs.readFileSync(key),cert:fs.readFileSync(cert)},(req,res)=>{
    const range = req.headers.range;
    ranges.push(range);
    res.setHeader("Connection","close");
    if (mode === "unavailable") { res.writeHead(503); res.end(); return; }
    if (range && mode !== "ignored") {
      assert.equal(range,"bytes="+cut+"-");
      res.writeHead(206,{"Content-Range":`bytes ${cut}-${payload.length-1}/${payload.length}`,"Content-Length":payload.length-cut});
      res.end(payload.subarray(cut));
    } else {
      res.writeHead(200,{"Content-Length":payload.length});
      res.end(mode === "interrupt" ? payload.subarray(0,cut) : payload);
    }
  });
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  t.after(()=>new Promise(resolve=>server.close(resolve)));
  const origin = fs.readFileSync(path.join(__dirname,"../linux/agents.sh"),"utf8");
  const script = path.join(home,"agents.sh");
  fs.writeFileSync(script,origin.replace(/^(tradingagents\|[^|]+\|binary\|).*$/m,"$1https://127.0.0.1:"+server.address().port+"/release|"+digest));
  const env = {...process.env,HOME:home,XDG_DATA_HOME:home,CURL_CA_BUNDLE:cert,NO_PROXY:"127.0.0.1",no_proxy:"127.0.0.1",TIINY_STORE_PROGRESS:"1"};
  const run = action=>require("node:util").promisify(require("node:child_process").execFile)("sh",[script,action,"tradingagents"],{env});
  const version = getReleases().find(r=>r.linuxAgent==="tradingagents").platforms[0].version;
  const dir = path.join(home,"tiinyos/linux-agents/tradingagents",version), part = path.join(dir,".resume-"+digest);
  const desktop = () => catalogInstallFixture(opts => require("node:child_process").spawn("sh",[script,"install","tradingagents"],opts),env,home);
  let store = desktop();
  async function download(action, id) {
    await store.launch({},action,"tradingagents",id);
    const child = store.children.at(-1).child;
    await require("node:events").once(child,"close");
    for (let i=0;store.jobs.size && i<100;i++) await new Promise(resolve=>setTimeout(resolve,5));
    assert.equal(store.jobs.size,0);
    return store.downloads.get("tradingagents");
  }
  mode = "interrupt";
  const interrupted = await download("install");
  assert.equal(interrupted.phase,"paused");
  assert.match(interrupted.status,/interrupted/i);
  assert.ok(interrupted.canResume && interrupted.canCancel);
  store = desktop();
  await store.refreshPaused();
  assert.equal(store.downloads.get("tradingagents")?.id,interrupted.id);
  mode = "unavailable";
  const unavailable = await download("resume",interrupted.id);
  assert.equal(unavailable.phase,"paused");
  assert.deepEqual(fs.readFileSync(part),payload.subarray(0,cut));
  mode = "range";
  assert.equal((await download("resume",unavailable.id)).phase,"ready");
  assert.deepEqual(ranges,[undefined,"bytes="+cut+"-","bytes="+cut+"-"]);
  assert.deepEqual(fs.readFileSync(path.join(dir,"tradingagents")),payload);
  await run("uninstall");
  mode = "unavailable";
  assert.equal((await download("install")).phase,"failed","a response with no saved bytes cannot resume");
  assert.ok(!fs.existsSync(part));
  for (const retry of ["range","ignored","corrupt-prefix","uninstall"]) {
    ranges.length = 0;
    mode = "interrupt";
    await assert.rejects(run("install"),{code:18});
    assert.deepEqual(fs.readFileSync(part),payload.subarray(0,cut));
    assert.equal(fs.existsSync(path.join(dir,"tradingagents")),false);
    if (retry !== "uninstall") {
      mode = "unavailable";
      await assert.rejects(run("install"),{code:22});
      assert.deepEqual(fs.readFileSync(part),payload.subarray(0,cut));
      if (retry === "corrupt-prefix") fs.writeFileSync(part,Buffer.alloc(cut,66));
      mode = retry;
      const {stderr} = await run("install");
      assert.match(stderr,/tiiny-download-resume/);
      const fallback = retry !== "range";
      assert.equal(stderr.includes("tiiny-download-restart"),fallback);
      assert.deepEqual(ranges,[undefined,"bytes="+cut+"-","bytes="+cut+"-",...(fallback?[undefined]:[])]);
      assert.deepEqual(fs.readFileSync(path.join(dir,"tradingagents")),payload);
    }
    await run("uninstall");
    assert.equal(fs.existsSync(part),false);
  }
  fs.symlinkSync(script,part);
  await assert.rejects(run("install"),/Unexpected file in the saved download/);
  assert.equal(fs.readlinkSync(part),script);
});

test("retry and uninstall reclaim interrupted extraction directories", t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-extract-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const bin = path.join(home, "bin");
  fs.mkdirSync(bin);
  const env = {...process.env, HOME:home, XDG_DATA_HOME:path.join(home, "data"), PATH:bin+":"+process.env.PATH};
  const original = fs.readFileSync(path.resolve(__dirname, "../linux/agents.sh"), "utf8");
  const archive = path.join(home, "agent.tgz");
  fs.writeFileSync(path.join(home, "opencode"), "#!/bin/sh\necho ready\n", {mode:0o700});
  execFileSync("tar", ["-czf", archive, "-C", home, "opencode"]);
  const digest = require("node:crypto").createHash("sha256").update(fs.readFileSync(archive)).digest("hex");
  const script = path.join(home, "agents.sh");
  fs.writeFileSync(script, original.replace(/^(opencode\|[^\n]+\|)[a-f0-9]{64}$/m, "$1"+digest));
  fs.mkdirSync(path.join(home,"integrations/tiiny-meeting"),{recursive:true});
  fs.copyFileSync(path.join(__dirname,"../linux/integrations/tiiny-meeting/SHA256SUMS"),path.join(home,"integrations/tiiny-meeting/SHA256SUMS"));
  fs.writeFileSync(path.join(bin, "curl"), `#!/bin/sh
while [ "$1" != --output ]; do shift; done
cp "$HOME/agent.tgz" "$2"
case "$3" in *TiinyMeeting*) kill -KILL "$PPID";; esac
`, {mode:0o700});
  const tar = path.join(bin, "tar");
  fs.writeFileSync(tar, '#!/bin/sh\ntouch "$4/partial"\nkill -KILL "$PPID"\n', {mode:0o700});
  const run = (...args) => execFileSync("sh", [script, ...args], {env, encoding:"utf8", stdio:"pipe"}).trim();
  for (const agent of ["opencode", "tiiny-meeting"]) {
    assert.throws(() => run("install", agent), e => e.signal === "SIGKILL");
    const version = run("list").split("\n").find(line => line.startsWith(agent+"\t")).split("\t")[1];
    const dir = path.join(env.XDG_DATA_HOME, "tiinyos/linux-agents", agent, version);
    const [staging] = fs.readdirSync(dir).filter(name => /^\.unpack\.[a-zA-Z0-9]{8}$/.test(name));
    assert.ok(staging);
    fs.symlinkSync(bin, path.join(dir, staging, "link"));
    fs.symlinkSync(bin, path.join(dir, ".unpack.12345678"));
    if (agent === "opencode") {
      fs.unlinkSync(tar);
      const target = path.join(dir, "package");
      fs.mkdirSync(target);
      fs.writeFileSync(path.join(target, "damaged"), "original");
      // Fail at publication, after the new archive has been extracted and verified.
      const mv = path.join(bin, "mv");
      for (const interrupt of ["exit 1", 'kill -KILL "$PPID"; exit 1']) {
        fs.writeFileSync(mv, '#!/bin/sh\ncase "$3" in */.unpack.????????/package) ' + interrupt +
          ';; esac\nexec /usr/bin/mv "$@"\n', {mode:0o700});
        assert.throws(() => run("install", agent));
        assert.equal(run("inventory"), "");
        if (interrupt.startsWith("kill")) {
          fs.renameSync(archive, archive + ".offline");
          assert.throws(() => run("install", agent));
          fs.renameSync(archive + ".offline", archive);
        }
        assert.equal(fs.readFileSync(path.join(target, "damaged"), "utf8"), "original");
      }
      fs.unlinkSync(mv);
      run("install", agent);
      assert.equal(run("run", agent), "ready");
    } else run("uninstall", agent);
    assert.equal(fs.existsSync(path.join(dir, staging)), false);
    assert.equal(fs.readlinkSync(path.join(dir, ".unpack.12345678")), bin);
    assert.ok(fs.existsSync(path.join(bin, "curl")));
  }
});

test("the shipped network notice confirms and presents Linux VPN and proxy evidence", {timeout:15000}, async t => {
  const source = desktopAsset(t,["dist","main","index.js"]);
  if (!source) return;
  const {spawn} = require("node:child_process");
  const home = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-network-observer-"));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const helper = path.join(home,"observer");
  execFileSync("go",["build","-o",helper,"./cmd/network-observer"],{cwd:path.resolve(__dirname,"../pcsvr")});
  const settings = path.join(home,"kioslaverc");
  fs.writeFileSync(settings,"0\n");
  fs.writeFileSync(path.join(home,"kreadconfig6"),`#!/bin/sh
case "$6" in
  ProxyType) IFS= read -r mode < "$XDG_CONFIG_HOME/kioslaverc"; echo "$mode";;
  socksProxy) echo 'socks://fixture.invalid 1080';;
esac
`,{mode:0o700});
  fs.writeFileSync(path.join(home,"nmcli"),`#!/bin/sh
[ "$1" = monitor ] && exit 0
IFS= read -r mode < "$XDG_CONFIG_HOME/kioslaverc"
[ "$mode" != 1 ] || echo 'vpn:activated:fixture'
`,{mode:0o700});
  const env = {PATH:home,HOME:home,TIINY_ASAR:"test",XDG_CURRENT_DESKTOP:"KDE",XDG_CONFIG_HOME:"/unused",
    TIINY_USER_XDG_CONFIG_HOME:home};
  const start = source.indexOf("// src/main/network-risk/evidence.ts");
  const end = source.indexOf("// src/main/network-risk/host.ts",start);
  assert.ok(start !== -1 && end > start);
  const {NativeNetworkRiskObserver,NetworkRiskService} = new Function("node_fs","node_child_process",
    source.slice(start,end) + "\nreturn {NativeNetworkRiskObserver,NetworkRiskService}")(
    fs,{spawn:(exe,args,opts)=>spawn(exe,args,{...opts,env})});
  const observer = new NativeNetworkRiskObserver(helper, msg=>assert.fail(msg));
  const candidate = Promise.withResolvers();
  const service = new NetworkRiskService({observer,getActiveTarget:()=>"workspace",
    publish:(_target,notice)=>{if(notice) candidate.resolve(notice);}});
  t.after(()=>service.pause());
  const first = Promise.withResolvers();
  const snapshot = observer.snapshot.bind(observer);
  observer.snapshot = async () => {
    const result = await snapshot();
    first.resolve(result);
    return result;
  };
  service.setTarget("workspace");
  const initial = await first.promise;
  assert.equal(initial.vpn.state,"not_detected");
  assert.equal(initial.proxy.state,"not_detected");
  assert.equal(service.getCandidate("workspace"),null);
  fs.writeFileSync(settings,"1\n");
  const notice = await candidate.promise;
  const ticket = await service.claim("workspace",notice.revision);
  assert.equal(service.present("workspace",notice.revision,ticket.ticket)?.kind,"vpn-and-proxy");
  assert.equal(observer.child,null);
});

test("Meeting model and ASR sockets require a current handoff from its own main frame", () => {
  const file = path.join(__dirname, "../linux/integrations/tiiny-meeting/sockets.cjs");
  let register;
  const sockets = {};
  new Function("exports","require",fs.readFileSync(file,"utf8"))(sockets,
    name => name === "electron" ? {ipcMain:{on:(_channel, handler) => {register=handler;}}} : require(name));
  const frame = {url:"file:///fixture/index.html"};
  const contents = {mainFrame:frame};
  const event = {sender:contents, senderFrame:frame};
  sockets.register(frame.url, () => ({webContents:contents}));
  const root = "ws://127.0.0.1:60000";
  const reserve = (url, key) => {
    register(event, url, key);
    return event.returnValue;
  };
  const admit = (url, sender = frame) => {
    const requestHeaders = {Origin:"file://"};
    sockets.admit({url,webContents:contents,frame:sender,requestHeaders,resourceType:"webSocket"}, "Origin");
    return requestHeaders;
  };
  for (const path of ["/api/v1/models/running/ws","/v1/asr/listen?language=en","/v1/asr/recognize/ws"]) {
    const url = root + path;
    sockets.bind("fixture",sockets.digest("one"));
    assert.equal(reserve(url,"wrong"),false);
    assert.equal(reserve(root + "/services/auth/api/v1/connect/ws","one"),false);
    assert.equal(reserve(url,"one"),true);
    assert.deepEqual(admit(url,{}),{Origin:"file://"});
    assert.deepEqual(admit(url),{"X-Device-Id":"fixture"});
    assert.deepEqual(admit(url),{Origin:"file://"});
    assert.equal(reserve(url,"one"),true);
    sockets.bind("fixture",sockets.digest("one"));
    assert.deepEqual(admit(url),{"X-Device-Id":"fixture"});
    assert.equal(reserve(url,"one"),true);
    sockets.bind("other",sockets.digest("two"));
    assert.deepEqual(admit(url),{Origin:"file://"});
  }
});

test("Linux version gates use the catalog and the selected device service version", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const source = require("../linux/agent-store").adaptCliModel(raw);
  const start = source.indexOf("module.linuxVersionWarning =");
  const end = source.indexOf("module.linuxMeetingHandoff =", start);
  const versionCode = raw.slice(raw.indexOf("function version$8("), raw.indexOf("/** One Main-owned catalog observation"));
  const catalog = {apps:[{id:"LearnHarness",minimumVersions:{app:"1.0.2",service:"0.1.36"}}]};
  let service = "0.1.35";
  const options = {metadata:{capturePublication:()=>undefined},versions:()=>({app:"1.1.5",service})};
  const check = new Function("options","parseAgentCatalog","linuxWorkspace","module",
    versionCode + source.slice(start,end) + "return module.linuxVersionWarning;")(options, x=>x, ()=>({authority:{}}), {linuxCatalogId:require("../linux/agent-store").linuxCatalogId});
  assert.match(check("learnharness", {}, catalog), /0\.1\.36/);
  assert.match(check("hermes", {}, {apps:[{...catalog.apps[0],id:"HermesAgent"}]}), /0\.1\.36/);
  service = undefined;
  assert.match(check("learnharness", {}, catalog), /verify/);
  service = "0.1.61";
  assert.equal(check("learnharness", {}, catalog), undefined);
});

test("bundle assets follow hash changes and reject ambiguous chunks", () => {
  const files = ["index-other-abcdefgh.js", "index-New_1234.js", "index-New_1234.css"];
  assert.equal(bundleAsset(files, "index"), "index-New_1234.js");
  assert.equal(bundleAsset([...files, "index-12345678.js"], "index"), undefined);
  assert.equal(bundleAsset(["welcome-device-12345678.png"], "welcome-device", ".png"), "welcome-device-12345678.png");
});

test("setup refresh reconnects after service restart and coalesces device changes", async () => {
  const source = fs.readFileSync(path.join(__dirname, "../linux/main.js"), "utf8");
  const jobs = new Map();
  const sockets = [];
  let calls = 0, resume;
  const context = {
    app:{whenReady:()=>Promise.resolve()},
    require:()=>({powerMonitor:{on:(_,fn)=>{resume=fn;}}}),
    WebSocket:class { constructor(){sockets.push(this);} send(data){this.sent=data;} },
    sendAgentEvent(){}, refreshPlugins(){}, SETUP_POLL_MS:3000,
    pollSetup:async()=>{calls++;},
    setTimeout(fn,delay){jobs.set(fn,delay);return fn;},
    clearTimeout(fn){jobs.delete(fn);},
  };
  require("node:vm").runInNewContext(source.slice(source.lastIndexOf("app.whenReady().then(")),context);
  await Promise.resolve();
  const event = name=>sockets.at(-1).onmessage({data:JSON.stringify({event:name})});
  event("heartbeat");
  assert.equal(JSON.parse(sockets[0].sent).event,"ping");
  assert.equal(calls,0);
  event("connection");
  event("device_selected");
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls,1);
  assert.deepEqual([...jobs.values()],[0]);
  sockets[0].onclose();
  const retry = [...jobs.keys()].find(fn=>jobs.get(fn)===1000);
  retry();
  assert.equal(sockets.length,2);
  resume();
  assert.equal(calls,2);
});

test("the sidebar opens the Plugin Store and the model badge shares a row with the name", t => {
  const index = desktopAsset(t, ["dist","renderer","assets","index"]);
  if (!index) return;
  const {adaptSidebar} = require("../linux/agent-store");
  const catalog = require("../pcsvr/store-catalog.json");
  const jsx = (type,props) => ({type,...props});
  const patched = adaptSidebar(index,catalog);
  const start = patched.indexOf('(0,Y.jsxs)("button",{className:"workspace-nav-row"');
  const end = patched.indexOf(",(0,Y.jsx)(mO,{label:Z.text(`dashboard`)",start);
  assert.ok(patched.slice(0,start).endsWith("_(`store`)}}),"),"the row does not follow Model Store");
  const icon = /const linuxPluginIcon=(".*?");/.exec(patched)[1];
  const row = new Function("Y","Mo","return " + patched.slice(start,end).replace("linuxPluginIcon",icon))({jsx,jsxs:jsx},"icon");
  assert.equal(row["data-linux-plugins"],"");
  assert.equal(row.children[1].children,"Plugin Store");
  assert.doesNotMatch(row.children[0].src,/["\\\s]/,"the icon breaks out of url()");
  assert.match(decodeURIComponent(row.children[0].src),/^data:image\/svg\+xml,<svg /);
  assert.match(patched,/dataset\.linuxPluginEntry="sidebar"/);

  const warn = t.mock.method(console,"warn",()=>{});
  const changed = adaptSidebar(index.replace("label:Z.text(`dashboard`),icon:g===","label:Z.text(`board`),icon:g==="),catalog);
  assert.equal(warn.mock.callCount(),1);
  assert.doesNotMatch(changed,/linuxPluginEntry/);
  assert.match(changed,/useLinuxSidebar\(/);

  const badges = require("../linux/model-store.js").adaptBadges(index);
  const heading = badges.indexOf('(0,Y.jsxs)("div",{style:{display:"flex"');
  const tail = "linuxModelBadge((t.kind===`discover`?t.row:n)?.data)]})";
  const block = new Function("Y","linuxModelBadge","t","n","j","dx","return " + badges.slice(heading,badges.indexOf(tail,heading)+tail.length))(
    {jsx,jsxs:jsx},data=>"badge of "+data,{kind:"discover",row:{data:"row"}},{},"id",()=>"Name");
  assert.deepEqual([block.children[0].type,block.children[0].children,block.children[1]],["h2","Name","badge of row"]);
});

test("Model Store overlay uses TiinyOS validation and preserves device variants", async t => {
  const raw = desktopAsset(t, ["dist","main","index.js"]);
  if (!raw) return;
  const overlay = require("../linux/model-store.js");
  const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-models-")), "model-store.json");
  t.after(()=>fs.rmSync(path.dirname(file), {recursive:true,force:true}));
  const custom = {id:"local/demo",name:"Local demo",type:"Custom",context_window:4096,capabilities:["tools"]};
  fs.writeFileSync(file, JSON.stringify({models:[custom,{...custom,id:"existing"}],
    overrides:[{id:"existing",name:"Edited",description:"Local notes"}]}));
  const previous = process.env.TIINY_MODEL_STORE;
  process.env.TIINY_MODEL_STORE = file;
  let sources;
  const linuxModelStore = overlay.load(rows => { sources = new Map(rows); });
  const patched = overlay.adaptBadges(desktopAsset(t, ["dist","renderer","assets","index"]));
  const badge = new Function("Y","window",patched.slice(patched.lastIndexOf("function linuxModelBadge(")) +
    ";return linuxModelBadge;")({jsx:(_,props)=>props},{tiinyLinuxModelSource:id=>sources.get(id)});
  if (previous === undefined) delete process.env.TIINY_MODEL_STORE;
  else process.env.TIINY_MODEL_STORE = previous;
  const source = overlay.adapt(require("../linux/workspace-reads").adaptWorkspaceReads(raw));
  const section = (a,b) => source.slice(source.indexOf(a),source.indexOf(b,source.indexOf(a)));
  const api = new Function("module","ModelReadError",
    section("var storeReadLimits =", "// ../../packages/models/src/model-download-settlement.ts") +
    vendorModule(source,"model-store-source.ts") +
    ";return {createDesktopStoreSource,decodeDesktopStoreDirectory,projectDesktopStoreCategoryOptions};")({linuxModelStore},Error);
  const original = {id:"existing",name:"Stock",desc:"Stock notes",tags:[{id:"variant",tag_name:"Default"}]};
  for (const input of [[original],{data:[original],object:"list"},{models:[original]}]) {
    const owner = api.createDesktopStoreSource({transport:{storeDirectory:()=>input},isCurrent:()=>true});
    const result = await owner.readDirectory(new AbortController().signal);
    assert.equal(result.ok,true);
    const stock = result.value[0];
    const bundled = result.value.find(row=>row.label==="Qwen4-35B-A3B-Uncensored");
    const local = result.value.find(row=>row.label===custom.name);
    assert.equal(bundled,undefined);
    assert.equal(badge(stock).children,"Tiiny, personal edit");
    assert.equal(badge(local).children,"Personal");
    assert.equal(stock.label,"Edited");
    assert.equal(stock.description.text,"Local notes");
    assert.equal(stock.tags.values[0].targetId,"variant");
    assert.equal(original.name,"Stock");
    assert.equal(result.value.filter(row=>row.label===custom.name).length,1);
    assert.equal(local.contextWindow,"4096");
    assert.equal(local.tags,undefined);
    const filters = api.projectDesktopStoreCategoryOptions({categories:{},directory:{data:{rows:result.value.map(data=>({data}))}}});
    assert.ok(filters.options.some(choice=>choice.filter.value===custom.type));
  }
  const vendor = {id:"vendor",hf_repo_id:"OpenUncensored/Qwen4-35B-A3B-Uncensored",name:"Vendor"};
  const merged = linuxModelStore([vendor],api.decodeDesktopStoreDirectory);
  assert.deepEqual(merged.raw.filter(row=>row.hf_repo_id===vendor.hf_repo_id),[vendor]);
  assert.equal(badge(merged.canonical[0]).children,"Tiiny");
  assert.equal(linuxModelStore([],()=>undefined),undefined);
  assert.throws(()=>overlay.validate({models:[custom,custom]}),/unique/);
  assert.throws(()=>overlay.validate({models:[{...custom,tags:[]}]}),/tags/);
  assert.throws(()=>overlay.validate({overrides:[{id:"existing",model_id:"new"}]}),/model_id/);
});

test("store refresh preserves pinned installers and the last valid pair of overlays", async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-refresh-"));
  const old = process.env.TIINY_DATA_DIR;
  process.env.TIINY_DATA_DIR = root;
  t.after(() => {
    if (old === undefined) delete process.env.TIINY_DATA_DIR;
    else process.env.TIINY_DATA_DIR = old;
    fs.rmSync(root,{recursive:true,force:true});
  });
  const {refresh,cached} = require("../linux/store-refresh");
  const base = require("../linux/agent-details.json").gauntlet;
  const agents = {gauntlet:{...base, description:"Fresh notes",platform:{...base.platform,version:"unexpected"}}};
  const models = {models:[{id:"fresh",name:"Fresh",type:"Text"}]};
  await refresh(async name => name === "agent-details" ? agents : models);
  const release = require("../linux/agent-store").getReleases().find(row=>row.linuxAgent==="gauntlet");
  assert.equal(release.description,"Fresh notes");
  assert.equal(release.platforms[0].version,base.version);
  const merge = require("../linux/model-store.js").load();
  assert.ok(merge([],rows=>rows).raw.some(row=>row.id==="fresh"));
  agents.gauntlet.description = "Partial update";
  await assert.rejects(refresh(async name => name === "agent-details" ? agents : {models:[{}]}),/unique id/);
  assert.equal(cached().agents.gauntlet.description,"Fresh notes");
  assert.deepEqual(cached().models,models);
});
