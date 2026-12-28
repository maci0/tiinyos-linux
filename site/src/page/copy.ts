import { announce } from "./dom.ts";

const icon = (button: Element, name: "copy" | "done"): void =>
  button.querySelector("use")?.setAttribute("href", `#i-${name}`);

const timers = new WeakMap<HTMLButtonElement, ReturnType<typeof setTimeout>>();

/** Copies data-copy, data-copy-target text, or the command beside the button. */
export function copyButtons(): void {
  document.addEventListener("click", async (event) => {
    const button = event.target instanceof Element ? event.target.closest<HTMLButtonElement>(".copy") : null;
    if (!button) return;
    const target = button.dataset.copyTarget ? document.querySelector(button.dataset.copyTarget) : null;
    const command = target ?? button.parentElement?.querySelector("code");
    try {
      await navigator.clipboard.writeText(button.dataset.copy ?? command?.textContent?.trimEnd() ?? "");
    } catch {
      // No clipboard permission: select the text so the visitor can copy it.
      if (command) getSelection()?.selectAllChildren(command);
      announce("The browser blocked copying. The text is selected instead.");
      return;
    }
    icon(button, "done");
    button.classList.add("copied");
    clearTimeout(timers.get(button));
    timers.set(
      button,
      setTimeout(() => {
        icon(button, "copy");
        button.classList.remove("copied");
      }, 1800),
    );
    announce("Copied");
  });
}
