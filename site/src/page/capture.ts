import { spawnSync } from "node:child_process";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { facts } from "./facts.ts";

/**
 * Records terminal.json from dist/tiinyos in a pseudo-terminal. Run from site/: bun src/page/capture.ts
 *
 * Most commands run in an empty home. The "connected" ones run in private namespaces against a home with
 * placeholder desktop files, a stub PC service and a USB link that reports Tiiny as its maker.
 */

export interface Recording {
  code: number;
  /** Output at 80 columns, colors included. */
  wide: string;
  /** Output at 40 columns, where it differs by more than a wrapped line. */
  narrow?: string;
}

const fresh = ["status", "doctor", "update --check", "agents list", "agents --help", "agents install NAME --dry-run", "agents install nope", "nope", "--version", "--help"];
const connected = ["status", "doctor"];

const { values, rows } = facts();
const binary = fileURLToPath(new URL("../../../dist/tiinyos", import.meta.url));
const esc = "\u001b";

function run(command: string, columns: number, home: string, sysfs?: string): { text: string; code: number } {
  const program = `stty cols ${columns} rows 60; exec "$TIINYOS" ${command.replace("NAME", "gauntlet")}`;
  const terminal = ["script", "-qec", program, "/dev/null"];
  const inside = `ip link set lo up; mount --bind "$SYSFS" /sys/class/net; "$BUN" "$SELF" stub & service=$!
until "$BUN" -e 'await fetch("http://127.0.0.1:60000/status")' 2>/dev/null; do sleep 0.1; done
"$@"; code=$?; kill $service; exit $code`;
  const [file = "", ...args] = sysfs ? ["unshare", "-Urnm", "sh", "-c", inside, "sh", ...terminal] : terminal;
  const result = spawnSync(file, args, {
    encoding: "utf8",
    env: {
      HOME: home,
      PATH: "/usr/bin:/bin",
      LANG: "C.UTF-8",
      TERM: "xterm-256color",
      COLORTERM: "truecolor",
      TIINYOS: binary,
      SYSFS: sysfs ?? "",
      BUN: process.execPath,
      SELF: fileURLToPath(new URL(import.meta.url)),
    },
    timeout: 60_000,
  });
  // 1 is a failed launcher; 4 is an update check that could not reach GitHub or Tiiny.
  if (result.status === null || result.status === 1 || result.status === 4)
    throw new Error(`tiinyos ${command} failed: ${result.stdout}${result.stderr}`);
  return { text: result.stdout.replaceAll("\r\n", "\n"), code: result.status };
}

/** Versions are stored by name, so a release does not date the recording. */
function undated(output: string, command: string): string {
  let text = output;
  if (command.includes("NAME")) text = text.replace("gauntlet", "{name}");
  if (command === "agents list")
    for (const [id, version] of rows)
      text = text.replace(new RegExp(`(^ *${id} +)${esc}\\[2m${version}${esc}\\[0m *`, "m"), `$1{agent:${id}}`);
  for (const key of ["launcher", "electron", "desktop"]) text = text.replaceAll(values[key] ?? "", `{${key}}`);
  // The program indents what it lays out by two columns.
  return text.replace(/^\n+|\n+$/g, "").replace(/^ {2}/gm, "");
}

function record(command: string, home: string, sysfs?: string): Recording {
  const wide = run(command, 80, home, sysfs);
  // Below 50 columns the program leaves out the mark, which still fits a phone while connected.
  const narrow = run(command, sysfs && command === "status" ? 50 : 40, home, sysfs);
  const recording: Recording = { code: wide.code, wide: undated(wide.text, command) };
  const small = undated(narrow.text, command);
  if (!command.startsWith("agents install") && small !== recording.wide) recording.narrow = small;
  return recording;
}

function installed(home: string): void {
  const app = `${home}/.local/share/tiinyos/app`;
  const electron = `${app}/electron-${values.electron}`;
  for (const directory of [`${app}/${values.desktop}`, electron, `${home}/.local/share/tiinyos/data`]) mkdirSync(directory, { recursive: true });
  symlinkSync(values.desktop ?? "", `${app}/current`);
  for (const name of ["electron", "chrome_crashpad_handler", "libffmpeg.so", "icudtl.dat", "resources.pak", "v8_context_snapshot.bin", "snapshot_blob.bin"]) {
    writeFileSync(`${electron}/${name}`, "placeholder");
    chmodSync(`${electron}/${name}`, 0o755);
  }
  writeFileSync(`${app}/${values.desktop}/app.asar`, "placeholder");
}

function usbLink(directory: string): void {
  mkdirSync(`${directory}/usb/interface`, { recursive: true });
  writeFileSync(`${directory}/usb/manufacturer`, "Tiiny\n");
  mkdirSync(`${directory}/lo`);
  symlinkSync("../usb/interface", `${directory}/lo/device`);
}

if (process.argv[2] === "stub") {
  const status = { service_status: "running", version: { version: "0.1.62" }, dns: { running: true }, ssh_proxy: { running: true } };
  const devices = { effective_device: { device_ip: values["usb-address"], usb: true, local: true } };
  createServer((request, response) => response.end(JSON.stringify(request.url === "/status" ? status : devices))).listen(60_000, "127.0.0.1");
} else {
  const scratch = mkdtempSync(`${tmpdir()}/tiinyos-capture-`);
  const [empty, full, sysfs] = [`${scratch}/empty`, `${scratch}/full`, `${scratch}/net`];
  mkdirSync(empty);
  installed(full);
  usbLink(sysfs);
  const recorded: Record<string, Recording> = {};
  try {
    for (const command of fresh) recorded[command] = record(command, empty);
    for (const command of connected) recorded[`${command}, connected`] = record(command, full, sysfs);
  } finally {
    rmSync(scratch, { recursive: true });
  }
  writeFileSync(new URL("terminal.json", import.meta.url), `${JSON.stringify(recorded, null, 2)}\n`);
}
