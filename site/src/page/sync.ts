import { readFileSync, writeFileSync } from "node:fs";
import { refresh } from "./blocks.ts";
import { facts } from "./facts.ts";

/** Brings the generated parts of index.html up to date. Run from site/: bun src/page/sync.ts */
const page = new URL("../../index.html", import.meta.url);
writeFileSync(page, refresh(readFileSync(page, "utf8"), facts()));
