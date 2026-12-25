import { announce, need } from "./dom.ts";

/** The section is a CSS state machine over its checkboxes; this only speaks the result. */
export function routes(): void {
  const section = need("#routes");
  const current = (): string =>
    [...section.querySelectorAll<HTMLElement>("[data-route]")].find((route) => getComputedStyle(route).visibility === "visible")?.querySelector("h3")
      ?.textContent ?? "";
  let last = current();
  // Traffic nobody can see costs nothing.
  new IntersectionObserver(([entry]) => section.classList.toggle("moving", entry?.isIntersecting)).observe(section);
  section.addEventListener("change", () => {
    const next = current();
    if (next !== last) announce(next);
    last = next;
  });
}
