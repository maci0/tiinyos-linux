import { announce } from "./dom.ts";

const icon = (button: Element, name: "copy" | "done"): void =>
  button.querySelector("use")?.setAttribute("href", `#i-${name}`);

/** Copies data-copy, or the command beside the button. */
export function copyButtons(): void {
  document.addEventListener("click", async (event) => {
    const button = event.target instanceof Element ? event.target.closest<HTMLButtonElement>(".copy") : null;
    if (!button) return;
    const command = button.parentElement?.querySelector("code");
    try {
      await navigator.clipboard.writeText(button.dataset.copy ?? command?.textContent ?? "");
    } catch {
      // No clipboard permission: select the text so the visitor can copy it.
      if (command) getSelection()?.selectAllChildren(command);
      announce("The browser blocked copying. The text is selected instead.");
      return;
    }
    icon(button, "done");
    announce("Copied");
    setTimeout(() => icon(button, "copy"), 1800);
  });
}
