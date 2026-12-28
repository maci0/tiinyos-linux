/** Opens agent screenshots and the desktop window at full size. On a phone they already are. */
export function lightbox(): void {
  if (matchMedia("(max-width: 52rem)").matches) return;
  const targets = document.querySelectorAll<HTMLElement>(".shot, .window");
  if (!targets.length) return;

  const dialog = document.createElement("dialog");
  dialog.className = "lightbox";
  dialog.setAttribute("aria-label", "Image preview");
  dialog.innerHTML = `<img alt=""><button class="lightbox-close" type="button" aria-label="Close preview"><svg aria-hidden="true"><use href="#i-close"/></svg></button>`;
  document.body.append(dialog);

  const picture = dialog.querySelector<HTMLImageElement>("img");
  const closeButton = dialog.querySelector<HTMLButtonElement>(".lightbox-close");
  if (!picture || !closeButton) return;

  let opener: HTMLElement | null = null;

  const open = (container: HTMLElement): void => {
    const img = container.querySelector<HTMLImageElement>("img");
    if (!img) return;
    opener = container;
    picture.src = img.currentSrc || img.src;
    picture.alt = img.alt;
    dialog.dataset.dark = container.dataset.agent === "hermes" ? "true" : "";
    dialog.showModal();
    closeButton.focus();
  };

  for (const container of targets) {
    container.tabIndex = 0;
    container.setAttribute("role", "button");
    const label = container.closest("article")?.getAttribute("aria-label");
    container.setAttribute("aria-label", label ? `Enlarge ${label} screenshot` : "Enlarge desktop screenshot");
    container.addEventListener("click", () => open(container));
    container.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      open(container);
    });
  }

  closeButton.addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener("close", () => {
    opener?.focus();
    opener = null;
  });
}
