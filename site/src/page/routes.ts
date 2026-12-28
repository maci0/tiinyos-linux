import { announce, need } from "./dom.ts";

/** The section is a CSS state machine over its checkboxes; this only speaks the result. */
export function routes(): void {
  const section = need("#routes");
  // In order of preference. The readouts fade, so what is visible lags behind the boxes.
  const links = [...section.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
  const current = (): string => need(`[data-route="${links.find((link) => link.checked)?.name ?? "none"}"] h3`, section).textContent ?? "";
  let last = current();
  // Traffic nobody can see costs nothing.
  new IntersectionObserver(([entry]) => section.classList.toggle("moving", entry?.isIntersecting)).observe(section);
  const speak = (): void => {
    const next = current();
    if (next !== last) announce(next);
    last = next;
  };
  section.addEventListener("change", speak);
  need("[data-restore-links]", section).addEventListener("click", () => {
    for (const link of links) link.checked = true;
    // The button goes away with the readout it sits in.
    links[0]?.focus({ preventScroll: true });
    speak();
  });
}
