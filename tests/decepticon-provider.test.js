const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {configure, containerBase, renderEnv} = require("../linux/integrations/decepticon/provider.cjs");
const ENDPOINT = "http://localhost:60000/agent-model/v1";
const KEY = "tiiny-model-key-0123456789";

function withHome(t) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-decepticon-"));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  return home;
}

function readEnv(home) {
  return Object.fromEntries(fs.readFileSync(path.join(home, ".env"), "utf8").split("\n")
    .filter(line => line && !line.trimStart().startsWith("#") && line.includes("="))
    .map(line => [line.slice(0, line.indexOf("=")).trim(), line.slice(line.indexOf("=") + 1).trim()]));
}

test("the custom OpenAI provider carries the grant and reaches the host from Docker", t => {
  const home = withHome(t);
  process.env.DECEPTICON_HOME = home;
  t.after(() => delete process.env.DECEPTICON_HOME);
  assert.equal(configure(ENDPOINT, KEY), true);
  const env = readEnv(home);
  assert.equal(env.CUSTOM_OPENAI_API_BASE, "http://host.docker.internal:60000/agent-model/v1");
  assert.equal(env.CUSTOM_OPENAI_API_KEY, KEY);
  assert.equal(env.CUSTOM_OPENAI_MODEL, "default");
  assert.equal(env.DECEPTICON_LITELLM_MODELS, "custom/default");
  assert.equal(env.DECEPTICON_AUTH_PRIORITY, "custom_openai_api");
  assert.equal(env.DECEPTICON_MODEL_PROFILE, "eco");
  assert.match(env.LITELLM_MASTER_KEY, /^sk-[0-9a-f]{64}$/);
  assert.notEqual(env.LITELLM_MASTER_KEY, "sk-decepticon-master");
  assert.match(env.POSTGRES_PASSWORD, /^[0-9a-f]{48}$/);
  assert.equal(fs.statSync(path.join(home, ".env")).mode & 0o777, 0o600);
  assert.ok(fs.existsSync(path.join(home, ".tiiny-managed")));
});

test("re-opening keeps the service secrets and refreshes the endpoint", t => {
  const home = withHome(t);
  process.env.DECEPTICON_HOME = home;
  t.after(() => delete process.env.DECEPTICON_HOME);
  configure(ENDPOINT, KEY);
  const first = readEnv(home);
  assert.equal(configure("http://127.0.0.1:61000/agent-model/v1", "second-key-0123456789"), true);
  const second = readEnv(home);
  assert.equal(second.LITELLM_MASTER_KEY, first.LITELLM_MASTER_KEY);
  assert.equal(second.POSTGRES_PASSWORD, first.POSTGRES_PASSWORD);
  assert.equal(second.CUSTOM_OPENAI_API_BASE, "http://host.docker.internal:61000/agent-model/v1");
  assert.equal(second.CUSTOM_OPENAI_API_KEY, "second-key-0123456789");
});

test("a manual onboard .env is left untouched", t => {
  const home = withHome(t);
  process.env.DECEPTICON_HOME = home;
  t.after(() => delete process.env.DECEPTICON_HOME);
  const manual = "LITELLM_MASTER_KEY=sk-manual\nANTHROPIC_API_KEY=sk-real\n";
  fs.writeFileSync(path.join(home, ".env"), manual);
  assert.equal(configure(ENDPOINT, KEY), false);
  assert.equal(fs.readFileSync(path.join(home, ".env"), "utf8"), manual);
});

test("renderEnv overlays values onto the template and appends unmatched keys", () => {
  const rendered = renderEnv("# A=old\nB=keep\n", {A:"new", C:"added"});
  assert.match(rendered, /^A=new$/m);
  assert.match(rendered, /^B=keep$/m);
  assert.match(rendered, /^C=added$/m);
});

test("containerBase only rewrites loopback hosts", () => {
  assert.equal(containerBase("http://localhost:7/v1"), "http://host.docker.internal:7/v1");
  assert.equal(containerBase("http://127.0.0.1:7/v1"), "http://host.docker.internal:7/v1");
  assert.equal(containerBase("http://192.168.1.5:7/v1"), "http://192.168.1.5:7/v1");
});
