const test = require("node:test");
const assert = require("node:assert/strict");
const {EventEmitter} = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const linux = path.resolve(__dirname, "../linux");
const main = fs.readFileSync(path.join(linux, "main.js"), "utf8");
const block = main.slice(main.indexOf("const PLUGIN_ACTIONS ="), main.lastIndexOf("app.whenReady().then("));

// Runs main.js's Plugin Store code against a fake window. shown collects show() calls.
function pluginStore({env = {}, dir = linux, device, execFile} = {}) {
  const shown = [], opened = [], app = new EventEmitter();
  const host = {focused:true, isFocused() { return this.focused; }};
  const win = Object.assign(new EventEmitter(), {
    focused:true, closed:false,
    isFocused() { return this.focused; }, isDestroyed() { return this.closed; }, focus() { opened.push("focus"); },
    close() { this.closed = true; this.emit("closed"); },
    webContents:Object.assign(new EventEmitter(), {
      executeJavaScript(code) { new Function("show", code)((...args) => shown.push(args)); return Promise.resolve(); },
    }),
  });
  let open;
  const childProcess = execFile ? {execFile} : require("node:child_process");
  const api = new Function("require", "process", "app", "ipcMain", "linuxAgentWindow", "openPanel", "getJSON", "agentEnvironment",
    "childProcess", "fs", "path", "INTEGRATIONS", "__dirname",
    block + ";return {readPluginStatus,pluginTarget,PLUGIN_ACTIONS};")(
    require, {env}, app, {on:(channel, fn) => { assert.equal(channel, "tiiny-linux:plugins"); open = fn; }},
    event => event.trusted ? host : undefined,
    (file, _query, options) => { opened.push([file, options.title]); win.closed = false; return win; },
    async () => { if (device instanceof Error) throw device; return {effective_device:device}; },
    base => ({...base}), childProcess, fs, path, path.join(linux, "integrations"), dir);
  return {...api, open:event => open(event), host, win, shown, opened, app,
    act:action => win.webContents.emit("did-navigate-in-page", {}, "file:///plugins.html#" + action)};
}

const box = {device_id:"a", device_name:"Tiiny Pocket", device_ip:"192.168.1.20", reachable:true, usb:false, interface:"wlan0",
  endpoints:[{address:"192.168.1.20", kind:"wifi"}]};

test("the Plugin Store opens once, from a focused desktop window, and runs only its own actions", async () => {
  const runs = [];
  const execFile = (_file, args, _options, done) => { runs.push(args.at(-2)); done(null, "", ""); };
  const store = pluginStore({device:box, execFile, env:{XDG_RUNTIME_DIR:os.tmpdir()}});
  store.open({});
  store.host.focused = false;
  store.open({trusted:true});
  assert.deepEqual(store.opened, []);
  store.host.focused = true;
  store.open({trusted:true});
  store.open({trusted:true});
  assert.deepEqual(store.opened, [["plugins.html", "Plugin Store"], "focus"]);
  await new Promise(setImmediate);
  assert.deepEqual(store.shown.at(-1), [{id:"a", name:"Tiiny Pocket", address:"192.168.1.20", route:"wifi"}, null, null]);
  for (const action of ["", "setup", "status;id", "stop-tailscale%20x", "../pocket"]) store.act(action);
  store.win.focused = false;
  store.act("stop-tailscale");
  assert.deepEqual(runs, []);
  store.win.focused = true;
  store.act("status");
  store.act("stop-tailscale");
  assert.deepEqual(runs, ["status"], "a second terminal opened before the first one was up");
  await new Promise(setImmediate);
  assert.deepEqual(store.shown.at(-1)[1], {action:"status", phase:"open"});
  store.app.emit("will-quit");
  store.act("close");
  store.open({trusted:true});
  assert.equal(store.opened.length, 3);
});

test("the page offers exactly the actions main.js accepts and loads nothing", () => {
  const page = fs.readFileSync(path.join(linux, "plugins.html"), "utf8");
  const offered = [...page.matchAll(/<button[^>]*data-action="([^"]+)"/g)].map(match => match[1]);
  assert.deepEqual(new Set(offered), pluginStore().PLUGIN_ACTIONS);
  // Naming an element after an action would move focus there when the button is pressed.
  for (const action of offered) assert.ok(!page.includes(`id="${action}"`), action);
  assert.match(page, /default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'/);
  assert.doesNotMatch(page, /innerHTML|insertAdjacentHTML|https?:/);
});

test("plugin actions run linux/plugins/pocket in a terminal and report how it ended", {timeout:60000}, async t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny plugins-"));
  t.after(() => fs.rmSync(dir, {recursive:true, force:true}));
  const run = path.join(dir, "run");
  fs.mkdirSync(run);
  fs.mkdirSync(path.join(dir, "plugins"));
  fs.writeFileSync(path.join(dir, "plugins/pocket"), `#!/bin/sh
echo "$1" >>"${dir}/calls"
case $1 in
  status) printf 'Tailscale daemon running\\r\\nzerotier-one\\r\\nenabled\\r\\nactive\\r\\nztabc   UNKNOWN   10.1.2.3/24 \\r\\n' ;;
  stop-zerotier) exit 1 ;;
  zerotier) kill -HUP $PPID ;;
esac
`, {mode:0o755});
  fs.writeFileSync(path.join(dir, "terminal"), '#!/bin/sh\nshift\nexec "$@" </dev/null >/dev/null\n', {mode:0o755});
  const store = pluginStore({dir, device:box, env:{PATH:process.env.PATH, TERMINAL:path.join(dir, "terminal"), XDG_RUNTIME_DIR:run}});
  store.open({trusted:true});
  const finish = async action => {
    store.shown.length = 0;
    store.act(action);
    for (;;) {
      const last = store.shown.find(([, state]) => state && !["opening", "open"].includes(state.phase));
      if (last) return last;
      await new Promise(resolve => setTimeout(resolve, 20));
    }
  };
  const [, checked, status] = await finish("status");
  assert.equal(checked.phase, "done");
  assert.deepEqual([status.tailscale, status.zerotier], [{state:"idle", text:"Running, no address"}, {state:"on", text:"On", address:"10.1.2.3"}]);
  assert.ok(status.time);
  const [, started, stale] = await finish("tailscale");
  assert.equal(started.phase, "done");
  assert.equal(stale, null, "a change left the earlier status on screen");
  assert.equal((await finish("stop-zerotier"))[1].phase, "failed");
  assert.equal((await finish("zerotier"))[1].phase, "closed");
  assert.deepEqual(fs.readFileSync(path.join(dir, "calls"), "utf8").trim().split("\n"), ["status", "tailscale", "stop-zerotier", "zerotier"]);
  assert.deepEqual(fs.readdirSync(run).filter(name => name.startsWith("tiinyos-plugin-")), []);
});

test("a missing terminal is reported in the window", async () => {
  const store = pluginStore({device:box, env:{XDG_RUNTIME_DIR:os.tmpdir()},
    execFile:(_file, _args, _options, done) => done(Object.assign(Error("exit 1"), {stderr:"No terminal found\n"}))});
  store.open({trusted:true});
  store.act("tailscale");
  await new Promise(setImmediate);
  assert.ok(store.shown.some(([, run]) => run?.phase === "failed" && run.detail === "No terminal found"));
});

test("plugin status repeats only what Pocket printed", () => {
  const {readPluginStatus} = pluginStore();
  const read = (...lines) => readPluginStatus(lines.join("\r\n") + "\r\n");
  assert.equal(readPluginStatus(""), null);
  assert.equal(read("ssh: connect to host 127.0.0.1 port 60022: Connection refused"), null);
  assert.deepEqual(read("Tailscale daemon unavailable", "zerotier-one", "not-found", "inactive"),
    {tailscale:{state:"off", text:"Off"}, zerotier:{state:"missing", text:"Not installed"}});
  assert.deepEqual(read("Tailscale daemon running", "zerotier-one", "disabled", "inactive", "tailscale0  UNKNOWN  100.101.102.103/32 fd7a::1/128"),
    {tailscale:{state:"on", text:"On", address:"100.101.102.103"}, zerotier:{state:"off", text:"Off"}});
  assert.deepEqual(read("Tailscale daemon running", "zerotier-one", "enabled", "failed").zerotier, {state:"stuck", text:"Enabled, not running"});
});

test("the page offers what each plugin state leaves to do", () => {
  const page = fs.readFileSync(path.join(linux, "plugins.html"), "utf8");
  const offer = new Function("return " + /const OFFER = (\{[\s\S]*?\n  \});/.exec(page)[1])();
  const {readPluginStatus} = pluginStore();
  const tailscale = ["Tailscale daemon running", "Tailscale daemon unavailable"];
  const units = [["not-found", "inactive"], ["disabled", "inactive"], ["enabled", "failed"], ["enabled", "active"]];
  for (const daemon of tailscale) for (const unit of units) for (const up of [[], ["tailscale0 UNKNOWN 100.101.102.103/32", "ztabc UNKNOWN 10.1.2.3/24"]]) {
    const status = readPluginStatus([daemon, "zerotier-one", ...unit, ...up].join("\n"));
    for (const [plugin, {state}] of Object.entries(status)) assert.ok(offer[plugin][state]?.some(Boolean), `${plugin} ${state}`);
  }
  assert.deepEqual(offer.tailscale.on, ["", "Disconnect"]);
  for (const plugin of ["tailscale", "zerotier"]) {
    assert.ok(offer[plugin].unknown.every(Boolean), "an unchecked plugin must offer both");
    assert.equal(offer[plugin].off[1], "", "a stopped plugin offers to stop");
  }
});

test("the Plugin Store names the route this session uses", async () => {
  const route = async (device, env) => (await pluginStore({device, env}).pluginTarget());
  assert.equal((await route({...box, usb:true})).route, "usb");
  assert.equal((await route({...box, device_ip:"100.101.102.9"})).route, "tailscale");
  assert.equal((await route({...box, device_ip:"100.20.1.1", interface:"vpn"})).route, "vpn");
  assert.equal((await route({...box, endpoints:undefined, interface:undefined})).route, "other");
  assert.equal(await route({...box, reachable:false}), null);
  assert.equal(await route(null), null);
  assert.deepEqual(await route(Error("offline")), {unanswered:true});
  assert.deepEqual(await route(box, {POCKET_HOST:"ada@10.0.0.2", POCKET_PORT:"22"}), {host:"ada@10.0.0.2, port 22"});
});

test("only a person opens the Plugin Store, and its own button appears without the sidebar row", () => {
  const source = fs.readFileSync(path.join(linux, "agents-preload.js"), "utf8");
  function page({pathname = "/", entry, controls = []} = {}) {
    const sent = [], added = [], listeners = {};
    let check;
    const button = {dataset:{}, style:{}, getBoundingClientRect:() => ({left:10, right:110, top:10, bottom:42})};
    require("node:vm").runInNewContext(source, {
      process:{isMainFrame:true}, location:{protocol:"tiiny-app:", hostname:"desktop", pathname}, console, Event, CustomEvent,
      require:() => ({contextBridge:{exposeInMainWorld() {}},
        ipcRenderer:{on() {}, invoke:() => Promise.resolve([]), send:(...args) => sent.push(args[0])}}),
      window:{addEventListener:(name, fn) => { listeners[name] = fn; }, dispatchEvent() {}},
      setInterval:fn => { check = fn; },
      document:{
        addEventListener:(name, fn) => { listeners[name] = fn; }, documentElement:{dataset:{linuxPluginEntry:entry}},
        createElement:() => button, body:{append:element => added.push(element)},
        querySelectorAll:() => [button, ...controls],
      },
    });
    listeners.DOMContentLoaded();
    return {sent, added, listeners, button, check:() => check()};
  }
  const key = {ctrlKey:true, shiftKey:true, code:"KeyP", preventDefault() {}};
  const row = {closest:selector => selector === "[data-linux-plugins]" ? {} : null};
  const app = page({entry:"sidebar"});
  assert.deepEqual(app.added, []);
  app.listeners.click({target:row, isTrusted:false});
  app.listeners.keydown({...key, isTrusted:false});
  assert.deepEqual(app.sent, []);
  app.listeners.click({target:row, isTrusted:true});
  app.listeners.keydown({...key, isTrusted:true});
  assert.deepEqual(app.sent, ["tiiny-linux:plugins", "tiiny-linux:plugins"]);

  assert.deepEqual(page({pathname:"/floating.html"}).added, []);
  // A small control that lies wholly inside the button.
  const small = {shown:true, checkVisibility() { return this.shown; }, getBoundingClientRect:() => ({left:70, right:80, top:20, bottom:30})};
  const beside = {checkVisibility:() => true, getBoundingClientRect:() => ({left:110, right:140, top:10, bottom:42})};
  const fallback = page({controls:[beside, small]});
  assert.equal(fallback.added.length, 1);
  fallback.check();
  assert.equal(fallback.button.style.visibility, "hidden", "the button covers a control");
  small.shown = false;
  fallback.check();
  assert.equal(fallback.button.style.visibility, "visible");
});
