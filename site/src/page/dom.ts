/** The one element the page cannot work without; its absence is a build mistake. */
export function need<T extends Element>(selector: string, from: ParentNode = document): T {
  const found = from.querySelector<T>(selector);
  if (!found) throw new Error(`Missing element: ${selector}`);
  return found;
}

/** Speaks to screen readers without moving focus. */
export function announce(message: string): void {
  need("#announce").textContent = message;
}
