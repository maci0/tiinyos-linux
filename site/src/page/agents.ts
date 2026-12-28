import { announce, need } from "./dom.ts";

type Scope = "all" | "terminal" | "window";

/** Agent index: keeps the active item in view, plus instant category filtering and text search. */
export function agents(): void {
  const index = need<HTMLElement>(".index");
  const groups = [...index.querySelectorAll<HTMLUListElement>("ul")];
  const items = groups.flatMap((list) => {
    const scope: Scope = list.getAttribute("aria-labelledby") === "in-terminal" ? "terminal" : "window";
    return [...list.children]
      .filter((node): node is HTMLLIElement => node instanceof HTMLLIElement)
      .map((li) => {
        const input = need<HTMLInputElement>('input[type="radio"]', li);
        const searchable = `${li.querySelector(".name")?.textContent ?? ""} ${li.querySelector("article")?.textContent ?? ""}`.toLowerCase();
        return { li, list, input, scope, searchable };
      });
  });

  index.addEventListener("change", ({ target }) => {
    if (target instanceof HTMLInputElement) target.closest("label")?.scrollIntoView({ block: "nearest", behavior: "instant" });
  });

  const bar = document.querySelector<HTMLElement>(".agent-tools");
  const search = document.querySelector<HTMLInputElement>("#agent-filter");
  const empty = document.querySelector<HTMLElement>(".agent-empty");
  if (!bar || !search || !empty) return;

  const tabs = [...bar.querySelectorAll<HTMLButtonElement>("[data-scope]")];
  const counts = {
    all: items.length,
    terminal: items.filter((item) => item.scope === "terminal").length,
    window: items.filter((item) => item.scope === "window").length,
  };
  for (const tab of tabs) {
    const key = tab.dataset.scope as Scope;
    const count = tab.querySelector("span");
    if (count && key in counts) count.textContent = String(counts[key]);
  }

  let scope: Scope = "all";

  const apply = (speak = false): void => {
    const query = search.value.trim().toLowerCase();
    let visible = 0;
    let firstVisible: HTMLInputElement | null = null;
    let checkedVisible = false;

    for (const item of items) {
      const ok = (scope === "all" || item.scope === scope) && (!query || item.searchable.includes(query));
      item.li.hidden = !ok;
      if (ok) {
        visible += 1;
        firstVisible ??= item.input;
        if (item.input.checked) checkedVisible = true;
      }
    }

    for (const list of groups) {
      const hasAny = [...list.children].some((child) => child instanceof HTMLElement && !child.hidden);
      const heading = list.previousElementSibling;
      list.hidden = !hasAny;
      if (heading instanceof HTMLHeadingElement) heading.hidden = !hasAny;
    }

    if (!checkedVisible && firstVisible) firstVisible.checked = true;
    empty.hidden = visible > 0;
    index.classList.toggle("is-empty", visible === 0);
    if (speak) announce(visible ? `Showing ${visible} ${visible === 1 ? "agent" : "agents"}.` : "No matching agents.");
  };

  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      const next = (tab.dataset.scope as Scope) || "all";
      if (next === scope) return;
      scope = next;
      for (const candidate of tabs) candidate.setAttribute("aria-pressed", String(candidate === tab));
      apply(true);
    });
  }

  search.addEventListener("input", () => apply(false));
  search.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && search.value) {
      event.preventDefault();
      search.value = "";
      apply(true);
    }
  });
  empty.querySelector<HTMLButtonElement>("[data-clear-filter]")?.addEventListener("click", () => {
    scope = "all";
    search.value = "";
    for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.scope === "all"));
    apply(true);
    search.focus();
  });
}
