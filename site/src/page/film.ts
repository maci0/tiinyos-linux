import { announce, need } from "./dom.ts";

/** The poster shows one button. The browser's controls appear once the film has started. */
export function film(): void {
  const screen = need<HTMLElement>(".screen");
  const video = need<HTMLVideoElement>("video", screen);
  const button = need<HTMLButtonElement>(".play", screen);
  video.controls = false;
  screen.addEventListener("click", (event) => {
    if (button.hidden) return;
    event.preventDefault();
    button.hidden = true;
    video.controls = true;
    video.focus();
    video.play().catch((reason: unknown) => {
      console.warn("The film did not start.", reason);
      announce("The film did not start. The player has its own play button.");
    });
  });
  // Back to the poster.
  video.addEventListener("ended", () => video.load());
}
