import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

/** Everything the page states that another file in the repository already decides. */

const root = new URL("../../../", import.meta.url);
const read = (path: string): string => readFileSync(new URL(path, root), "utf8");

function find(path: string, pattern: RegExp): string[] {
  const match = pattern.exec(read(path));
  if (!match) throw new Error(`${path} no longer matches ${pattern}; update site/src/page/facts.ts`);
  return match.slice(1).map((group) => group.replace(/\s+/g, " "));
}
const one = (path: string, pattern: RegExp): string => find(path, pattern)[0] ?? "";
const megabytes = (bytes: number): string => String(Math.round(bytes / 1e6));

export interface Agent {
  id: string;
  name: string;
  version: string;
  terminal: boolean;
  /** Also installs on the Tiiny itself. */
  box: boolean;
  partial: boolean;
  description: string;
  needs: string;
  license: string;
  download: string;
  /** Path below linux/agent-previews. */
  preview: string;
}

interface Details {
  description: string;
  previews: string[];
  platform: { license: string; downloadBytes?: number };
}
interface CatalogApp {
  app_id: string;
  header_pictures: string[];
  platforms: { license: string }[];
}

/** Megabytes no file here records; set by hand at release. The published tiinyos asset, and Electron's linux-x64 zip. */
const sizes = { "launcher-mb": "39", "electron-mb": "124" };

/** Agents the Store lists itself: its text describes the macOS and Windows builds, so Linux wording lives here. */
const storeText: Record<string, string> = {
  "tiiny-meeting":
    "Record a meeting, get a transcript as people speak, then let a model on your Tiiny write the minutes.",
  opencode:
    "Work with a coding agent from the terminal. It reads the project, edits files, runs commands, and switches between planning and building.",
  pi: "A minimal terminal coding agent you extend with skills, themes and extensions. Session history is a tree you can branch.",
  goose:
    "A general-purpose agent for code, research, writing and data work. It takes more tools through the Model Context Protocol.",
  cline:
    "A coding agent in its own window. Point it at a folder; it keeps checkpoints, so any step can be rewound.",
};

/** Requirements and limits recorded in docs/agent-store.md. */
const needs: Record<string, string> = {
  "tiiny-meeting":
    "Partial support. Importing audio or video needs FFmpeg. Transcripts and minutes were checked on a physical Tiiny with version 1.1.2, not with this one.",
  hermes: "Partial support. An earlier release completed a chat on a physical Tiiny; this one only with a simulated endpoint.",
  cline: "Needs WebKitGTK 4.1 from your distribution.",
  memmy: "Installing needs Node.js and npm.",
  "tiiny-studio": "Asks for the Tiiny address and API key on first launch.",
};
const partial = new Set(["tiiny-meeting", "hermes"]);
const box = new Set(["microagent", "gauntlet"]);

/** Name and version as `tiinyos agents list` prints them, with any size columns after. */
const listing = (): string[][] =>
  execFileSync("sh", [fileURLToPath(new URL("linux/agents.sh", root)), "list", "--store"], { encoding: "utf8" })
    .trim()
    .split("\n")
    .map((row) => row.split("\t"));

function agents(rows: string[][]): Agent[] {
  const { agents: names, isTerminalAgent } = createRequire(import.meta.url)("../../../linux/agent-store.js") as {
    agents: Record<string, string[]>;
    isTerminalAgent: (id: string) => boolean;
  };
  const details = JSON.parse(read("linux/agent-details.json")) as Record<string, Details>;
  const catalog = (JSON.parse(read("pcsvr/store-catalog.json")) as { app: CatalogApp[] }).app;
  return rows.map(([id = "", version = "", , total]) => {
    const own = details[id];
    const store = catalog.find((app) => app.app_id === id);
    const picture = store?.header_pictures[0];
    const preview = own
      ? `${own.previews[0]}.webp`
      : `catalog-${createHash("sha256")
          .update(picture ?? "")
          .digest("hex")}.webp`;
    const description = own?.description ?? storeText[id];
    const name = names[id]?.[0];
    if (!name || !description) throw new Error(`Agent ${id} has no name or description for the site`);
    if (!existsSync(new URL(`linux/agent-previews/${preview}`, root))) throw new Error(`Agent ${id} has no preview`);
    const bytes = Number(total) || own?.platform.downloadBytes;
    if (bytes && bytes < 5e5) throw new Error(`Agent ${id} lists a ${bytes}-byte download, likely only its installer`);
    return {
      id,
      name,
      version: version.replace(/^v/, ""),
      terminal: isTerminalAgent(id),
      box: box.has(id),
      partial: partial.has(id),
      // The box command is printed with its own copy button.
      description: description.replace(/ To install on the box, run .*$/, ""),
      needs: needs[id] ?? "",
      license: own?.platform.license ?? store?.platforms[0]?.license ?? "",
      download: bytes ? `${megabytes(bytes)} MB` : "",
      preview,
    };
  });
}

function compatibility(): string[][] {
  const section = read("README.md").split("### Compatibility")[1]?.split("\n## ")[0] ?? "";
  const rows = section
    .split("\n")
    .filter((line) => line.startsWith("| ") && !line.startsWith("| ---"))
    .map((line) =>
      line
        .slice(1, -1)
        .split("|")
        .map((cell) => cell.trim()),
    );
  if (rows.length < 2 || rows.some((row) => row.length !== 3))
    throw new Error("README.md compatibility table changed shape");
  return rows;
}

export function facts() {
  const checked = find(
    "docs/how-it-works.md",
    /TiinyOS (\S+) launches under Xvfb[\s\S]*?; (\S+) also ran\s+on KDE Wayland\. Earlier hardware checks used (\S+) \/ box OS ([\d.]+\d)/,
  );
  const rows = listing();
  return {
    rows: rows.map(([name = "", version = ""]): [string, string] => [name, version.replace(/^v/, "")]),
    values: {
      ...sizes,
      launcher: one("repackage/cli.go", /const version = "([^"]+)"/),
      desktop: one("fetch/main.go", /version: "([\d.]+)",\s+url:\s+"https:\/\/files\.tiinycdn\.com/),
      "desktop-mb": megabytes(Number(one("fetch/main.go", /size:\s+(\d+),/))),
      electron: one("fetch/runtimecheck/runtime.go", /const Version = "([^"]+)"/),
      "usb-address": one("docs/how-it-works.md", /USB is `([\d.]+)`/),
      "ran-xvfb": checked[0] ?? "",
      "ran-wayland": checked[1] ?? "",
      "ran-hardware": checked[2] ?? "",
      "ran-box": checked[3] ?? "",
    } as Record<string, string>,
    agents: agents(rows),
    compatibility: compatibility(),
    wordmark: one("docs/logo-light.svg", /<g transform="translate\(130 79\) scale\(0\.066\)">([\s\S]*)<\/g>\s*<\/svg>/),
  };
}
export type Facts = ReturnType<typeof facts>;
