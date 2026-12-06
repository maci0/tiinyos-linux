"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const addon = require("../linux/local-log-files");

test("state writes persist and reject stale receipts and symlinks", async (t) => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-test-"));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const name = "appearance.json";
  const temporary = name + ".1.1.tmp";
  const { root, targets } = await addon.inspectState(directory);
  const expected = { root, target: targets[name].identity };
  const result = await addon.replaceState(directory, name, temporary, '{"theme":"dark"}', expected);
  assert.equal(result.publication, "published");
  const saved = (await addon.inspectState(directory)).targets[name];
  assert.equal(saved.contents, '{"theme":"dark"}');
  assert.deepEqual(saved.identity, result.published);
  assert.equal((await addon.replaceState(directory, name, temporary, '{}', expected)).reason, "identity-conflict");

  const outside = path.join(directory, "outside");
  fs.writeFileSync(outside, "keep");
  fs.unlinkSync(path.join(directory, name));
  fs.symlinkSync(outside, path.join(directory, name));
  assert.equal((await addon.inspectState(directory)).targets[name].kind, "unsafe");
  assert.equal((await addon.replaceState(directory, name, temporary, '{}', { root, target: saved.identity })).reason, "identity-conflict");
  assert.equal(fs.readFileSync(outside, "utf8"), "keep");
});

test("logs use the pinned directory and reject stale receipts", async (t) => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "tiiny-test-"));
  const fd = fs.openSync(directory, fs.constants.O_DIRECTORY);
  t.after(() => {
    fs.closeSync(fd);
    fs.rmSync(directory, { recursive: true, force: true });
  });
  const name = "tiiny-log-1234567890123-" + "a".repeat(32) + ".jsonl";
  await addon.append(fd, name, "{}\n", "");
  const [first] = await addon.scan(fd);
  await addon.append(fd, name, "{}\n", first.identity);
  await assert.rejects(addon.remove(fd, name, ".tiiny-log-retire", first.identity), /changed/);
  const [current] = await addon.scan(fd);
  assert.equal(current.bytes, 6);
  await addon.remove(fd, name, ".tiiny-log-retire", current.identity);
  assert.deepEqual(await addon.scan(fd), []);
});
