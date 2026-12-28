import { fill, lines } from "./blocks.ts";
import { announce, need } from "./dom.ts";
import { terminalFacts } from "./repo.ts" with { type: "macro" };
import recorded from "./terminal.json";

const { values, agents } = terminalFacts();
const answers: Record<string, { code: number; wide: string; narrow?: string }> = recorded;
const small = matchMedia("(max-width: 52rem)");

interface Answer {
  text: string;
  /** Exit code, or null when the page answers instead of the program. */
  code: number | null;
}

const reply = (text: string): Answer => ({ text, code: null });

/** Commands tiinyos has but this page holds no recording of. */
const unrecorded = /^(agents|completion|desktop|doctor|help|models|pin|rollback|schema|status|stores|support|unpin|update)\b/;

const aliases: Record<string, string> = {
  "-h": "--help",
  help: "--help",
  "-V": "--version",
  version: "--version",
  agents: "agents --help",
  "agents -h": "agents --help",
  "help agents": "agents --help",
};

/** What tiinyos prints for this line, with the box connected or not. */
export function answer(input: string, linked: boolean): Answer {
  const words = input
    .trim()
    .replace(/^(\$\s*)?(\.\/)?(tiinyos\b)?/, "")
    .trim()
    .split(/\s+/);
  const line = words.join(" ");
  const command = aliases[line] ?? line;

  if (command === "") return reply("Without a command, tiinyos opens the desktop. That part needs your computer.");

  const [group, action, name] = words.filter((word) => word !== "--dry-run");
  if (group === "agents" && action === "install") {
    if (!name) return reply("Name an agent, for example: agents install gauntlet --dry-run");
    if (!agents.some(([known]) => known === name)) return record("agents install nope", name);
    if (words.includes("--dry-run")) return record("agents install NAME --dry-run", name);
    return reply(`A web page cannot install ${name}. Run this on your computer, or add --dry-run to see the preview here.`);
  }
  const connected = `${command}, connected`;
  if (linked && answers[connected]) return record(connected);
  if (answers[command] && command !== "nope") return record(command);
  if (unrecorded.test(command))
    return reply(`This page has no recording of “${line}”. It can answer status, doctor, update --check, agents list, agents install NAME --dry-run, --version and --help.`);
  return record("nope", line.split(" ")[0]);
}

function record(command: string, name = ""): Answer {
  const found = answers[command];
  if (!found) throw new Error(`terminal.json has no ${command}`);
  const text = fill((small.matches && found.narrow) || found.wide, values, agents);
  return { text: text.replace("{name}", name).replace('"nope"', JSON.stringify(name)), code: found.code };
}

/** Returns the function that tells the terminal whether the box is connected. */
export function terminal(): (linked: boolean) => void {
  const form = need<HTMLFormElement>(".prompt");
  const input = need<HTMLInputElement>("#command");
  const ghost = document.querySelector<HTMLElement>(".prompt-ghost");
  const region = need<HTMLElement>(".answer");
  const output = need("code", region);
  const status = need(".exit");
  const past: string[] = [];
  let position = 0;
  let shown = input.value;
  let connected = false;

  const suggestions = [
    "status",
    "doctor",
    "update --check",
    "agents list",
    "agents install gauntlet --dry-run",
    ...agents.map(([name]) => `agents install ${name} --dry-run`),
    "--version",
    "--help",
  ];

  const completionFor = (raw: string): string => {
    const trimmed = raw.trimStart();
    if (!trimmed) return "";
    const lower = trimmed.toLowerCase();
    const hit = suggestions.find((item) => item.toLowerCase().startsWith(lower) && item.length > trimmed.length);
    return hit ? raw + hit.slice(trimmed.length) : "";
  };

  const syncGhost = (): void => {
    if (!ghost) return;
    const match = completionFor(input.value);
    ghost.textContent = match;
  };

  const below = (): boolean => region.scrollTop + region.clientHeight < region.scrollHeight - 2;
  const fade = (): unknown => region.classList.toggle("more", below());
  region.addEventListener("scroll", fade, { passive: true });

  const show = (): void => {
    const { text, code } = answer(shown, connected);
    output.innerHTML = lines(text);
    region.classList.toggle("reply", code === null);
    status.textContent = code === null ? "" : `Exit code ${code}`;
    status.classList.toggle("nonzero", code !== null && code !== 0);
    region.scrollTop = 0;
    // Reachable by keyboard only when there is something to scroll.
    region.tabIndex = below() ? 0 : -1;
    fade();
  };

  /** Short answers whole; of a long one only its length, to be read at will. */
  const summary = (): string => {
    const said = [...output.children].map((line) => line.textContent?.trim() ?? "").filter(Boolean);
    const told = said.length > 3 ? `${shown} answers with ${said.length} lines.` : said.join(" ");
    return `${told} ${status.textContent}`.trim();
  };

  const run = (line: string): void => {
    shown = line;
    show();
    for (const pick of document.querySelectorAll<HTMLElement>("[data-run]"))
      if (pick.dataset.run === line) pick.setAttribute("aria-current", "true");
      else pick.removeAttribute("aria-current");
    if (line && past.at(-1) !== line) past.push(line);
    position = past.length;
  };

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    run(input.value.trim());
    syncGhost();
    announce(summary());
    input.select();
  });
  input.addEventListener("input", syncGhost);
  input.addEventListener("keydown", (event) => {
    if ((event.key === "Tab" && !event.shiftKey) || (event.key === "ArrowRight" && input.selectionStart === input.value.length && input.selectionEnd === input.value.length)) {
      const match = completionFor(input.value);
      if (match) {
        event.preventDefault();
        input.value = match;
        syncGhost();
        return;
      }
    }
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    const next = position + (event.key === "ArrowUp" ? -1 : 1);
    if (next < 0 || next > past.length) return;
    event.preventDefault();
    position = next;
    input.value = past[next] ?? "";
    syncGhost();
  });
  need(".picks").addEventListener("click", (event) => {
    const line = event.target instanceof Element ? event.target.closest<HTMLElement>("[data-run]")?.dataset.run : undefined;
    if (!line) return;
    input.value = line;
    syncGhost();
    run(line);
    announce(summary());
  });
  small.addEventListener("change", show);
  syncGhost();
  run(input.value);

  return (linked) => {
    connected = linked;
    show();
  };
}
