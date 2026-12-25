import { need } from "./dom.ts";

/** The picker is CSS over its radio buttons. A pick can fold up a long article above it, so the new name is brought back into view. */
export function agents(): void {
  need(".index").addEventListener("change", ({ target }) => {
    if (target instanceof HTMLInputElement) target.closest("label")?.scrollIntoView({ block: "nearest", behavior: "instant" });
  });
}
