import { readFileSync } from "node:fs";
import { refresh } from "./blocks.ts";
import { facts } from "./facts.ts";
import recorded from "./terminal.json";

/** Bun macros: these run while bundling, and their return value is inlined. */

export interface TerminalFacts {
  values: Record<string, string>;
  agents: [name: string, version: string][];
}

/** Fails the build when index.html is behind the repository, so a stale version cannot ship. */
export function terminalFacts(): TerminalFacts {
  const data = facts();
  const html = readFileSync(new URL("../../index.html", import.meta.url), "utf8");
  if (refresh(html, data) !== html) throw new Error("index.html is out of date. Run: bun src/page/sync.ts");
  const listed = [...recorded["agents list"].wide.matchAll(/\{agent:([a-z-]+)\}/g)].map(([, id]) => id);
  if (listed.join() !== data.rows.map(([id]) => id).join())
    throw new Error("terminal.json lists other agents. Run: bun src/page/capture.ts");
  return {
    values: data.values,
    agents: data.rows,
  };
}
