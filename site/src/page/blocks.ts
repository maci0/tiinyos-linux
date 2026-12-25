import type { Agent, Facts } from "./facts.ts";
import recorded from "./terminal.json";

/** The parts of index.html that come from other files, by the name in their "from repo" comments. */

const escapes: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
const text = (value: string): string =>
  value.replace(/[&<>"]/g, (character) => escapes[character] ?? character).replaceAll("'", "’");
const code = (value: string): string => value.replace(/[&<>"]/g, (character) => escapes[character] ?? character);

const command = (value: string, label: string): string =>
  `<div class="cmd"><pre><code><span class="line">${code(value)}</span></code></pre><button class="copy" type="button" aria-label="${label}"><svg aria-hidden="true"><use href="#i-copy"/></svg></button></div>`;

function agent(item: Agent, checked: boolean): string {
  const rows = [
    ["Version", item.version],
    ["Runs", item.box ? "In your terminal, or on the Tiiny over SSH" : item.terminal ? "In your terminal" : "In its own window"],
    ["License", item.license],
    ["Download", item.download],
  ].filter(([, value]) => value);
  return `<li>
<label><input type="radio" name="agent" value="${item.id}"${checked ? " checked" : ""}><img src="../linux/agent-icons/${item.id}.png" width="48" height="48" alt="" loading="lazy" decoding="async"><span class="name">${text(item.name)}</span>${item.partial ? '<span class="partial">partial support</span>' : ""}</label>
<article aria-label="${text(item.name)}"><div>
<div class="shot" data-agent="${item.id}"><img src="../linux/agent-previews/${item.preview}" width="1280" height="800" alt="${text(item.name)} on its Agent Store page" loading="lazy" decoding="async"></div>
<p>${text(item.description)}</p>
${item.needs ? `<p class="needs">${text(item.needs)}</p>\n` : ""}<dl>${rows.map(([key, value]) => `<div><dt>${key}</dt><dd>${text(value ?? "")}</dd></div>`).join("")}</dl>
${command(`tiinyos agents install ${item.id}`, `Copy the ${text(item.name)} install command`)}${item.box ? `\n${command(`tiinyos agents device install ${item.id}`, `Copy the command that installs ${text(item.name)} on the Tiiny`)}` : ""}
</div></article>
</li>`;
}

function agentList(items: Agent[]): string {
  const group = (id: string, title: string, members: Agent[]): string =>
    `<h3 id="${id}">${title}</h3>\n<ul aria-labelledby="${id}">\n${members.map((item) => agent(item, item.id === "opencode")).join("\n")}\n</ul>`;
  return [
    group("in-terminal", "In your terminal", items.filter((item) => item.terminal)),
    group("in-window", "In a window", items.filter((item) => !item.terminal)),
  ].join("\n");
}

function compatibility([head = [], ...rows]: string[][]): string {
  const row = ([first = "", ...rest]: string[]): string =>
    `<tr><th scope="row">${text(first)}</th>${rest.map((cell) => `<td>${text(cell)}</td>`).join("")}</tr>`;
  return `<thead><tr>${head.map((cell) => `<th scope="col">${text(cell)}</th>`).join("")}</tr></thead>\n<tbody>\n${rows.map(row).join("\n")}\n</tbody>`;
}

const esc = "\u001b[";
const styles: Record<string, string> = { "1": "bold", "2": "quiet", "1;31": "fault", "38;2;255;176;58": "light" };

/** Recorded terminal output as HTML: one block per line, colors as classes, and the mark's block characters as filled cells. */
export const lines = (value: string): string =>
  value
    .split("\n")
    .map((line) => {
      const [start = "", ...runs] = line.split(esc);
      const styled = runs.map((run) => {
        const [, style = "", rest = ""] = /^([\d;]*)m(.*)$/.exec(run) ?? [];
        return styles[style] && rest ? `<span class="${styles[style]}">${cells(rest)}</span>` : cells(rest);
      });
      return `<span>${cells(start) + styled.join("") || " "}</span>`;
    })
    .join("");

/** SUSE Mono has no block characters. The mark's top row, two dots or one bar, is also told in words. */
const cells = (value: string): string =>
  code(value)
    .replace(/▀[▀ ]*▀/, (row) => `<span class="sr">The light is ${row.includes(" ") ? "off" : "on"}.</span>${row}`)
    .replace(/▀+|█+/g, (run) => `<i${run[0] === "▀" ? ' class="half"' : ""} style="--n:${run.length}"></i>`);

/** Puts the current versions into recorded output: {launcher}, and {agent:pi} for a padded column. */
export function fill(value: string, values: Record<string, string>, agents: [name: string, version: string][]): string {
  const column = Math.max(...agents.map(([, version]) => version.length)) + 3;
  return value
    .replace(/\{agent:([a-z-]+)\}/g, (whole, id: string) => {
      const version = agents.find(([name]) => name === id)?.[1];
      return version ? `${esc}2m${version}${esc}0m${" ".repeat(column - version.length)}` : whole;
    })
    .replace(/\{([a-z-]+)\}/g, (whole, key: string) => values[key] ?? whole);
}

export function blocks({ agents, compatibility: table, rows, values, wordmark }: Facts): Record<string, string> {
  // The link light is two dots until the page is connected, so the mark's own bar is drawn by CSS.
  const letters = wordmark
    .replace(/<rect [^>]*\/>/, '<rect class="dot" x="677" y="-700" height="126" rx="63"/><rect class="dot" x="970" y="-700" width="140" height="126" rx="63"/>')
    .replaceAll(/ fill="#[0-9a-f]{6}"/g, "");
  return {
    agents: agentList(agents),
    compatibility: compatibility(table),
    transcript: `<code>${lines(fill(recorded.status.wide, values, rows))}</code>`,
    wordmark: `<svg viewBox="130 31 400 62" width="174" height="27" aria-hidden="true"><g transform="translate(130 79) scale(.066)">${letters}</g></svg>`,
  };
}

/** index.html with every generated block and data-fact span brought up to date. */
export function refresh(html: string, data: Facts): string {
  let page = html;
  for (const [name, block] of Object.entries(blocks(data))) {
    const between = new RegExp(`(<!-- from repo: ${name} -->)[\\s\\S]*?(<!-- end ${name} -->)`);
    if (!between.test(page)) throw new Error(`index.html has no ${name} block`);
    page = page.replace(between, (_, start: string, end: string) => `${start}\n${block}\n${end}`);
  }
  const values: Record<string, string> = { ...data.values, "agent-count": String(data.agents.length) };
  const known = (key: string): string => {
    const value = values[key];
    if (!value) throw new Error(`index.html asks for an unknown fact: ${key}`);
    return value;
  };
  return page
    .replace(/One \d+ MB file/g, `One ${known("launcher-mb")} MB file`)
    .replace(/(data-mb="([^"]+)" style="--mb: )\d+/g, (_, start: string, key: string) => start + known(key))
    .replace(/(<(\w+) data-fact="([^"]+)">)[^<]*(<\/\2>)/g, (_, open: string, _tag, key: string, close: string) => open + known(key) + close);
}
