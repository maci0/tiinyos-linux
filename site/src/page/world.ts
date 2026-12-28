import type { Scene } from "../scene.ts";
import { announce, need } from "./dom.ts";

const root = document.documentElement;
const still = matchMedia("(prefers-reduced-motion: reduce)");

/** Milliseconds the paused scene runs: for one frame, until the plug has seated and the light has settled, while it is held. */
const FRAME = 60;
const SEATED = 7000;
const HELD = 60_000;

const part = (value: number): number => Math.min(1, Math.max(0, value));

/** The visitor has asked the browser to save data. Where WebGL is missing, the scene itself says so and the poster stays. */
function savesData(): boolean {
  const { connection } = navigator as Navigator & { connection?: { saveData?: boolean } };
  return connection?.saveData === true;
}

/** Owns the connection: the buttons, the header light, the posters and the 3D scene all show it. */
export function world(changed: (linked: boolean) => void): void {
  const canvas = need<HTMLCanvasElement>("#scene");
  const hero = need<HTMLElement>(".hero");
  const night = need<HTMLElement>(".night");
  const copy = need<HTMLElement>(".hero-copy");
  const fog = need<HTMLElement>(".page > .fog");
  const dusk = need<HTMLElement>(".night > .fog");
  const ground = header();
  const paused = motion(() => run(FRAME));
  const buttons = document.querySelectorAll<HTMLButtonElement>("[data-plug]");
  let scene: Scene | null = null;
  let linked = false;

  const show = (on: boolean): void => {
    if (on === linked) return;
    linked = on;
    root.classList.toggle("linked", on);
    for (const label of document.querySelectorAll("[data-plug-label]")) label.textContent = on ? "Unplug" : "Plug it in";
    need("[data-light]").textContent = on ? "on" : "off";
    changed(on);
    announce(on ? "Connected. The light is on." : "Unplugged. The light is off.");
  };

  let rest: ReturnType<typeof setTimeout> | undefined;
  let until = 0;
  /** Paused, the scene is a held frame; whatever the visitor does lets it run for as long as that takes to show. */
  const run = (milliseconds: number): void => {
    scene?.setVisible(seen.size > 0);
    until = Math.max(until, performance.now() + milliseconds);
    clearTimeout(rest);
    if (paused()) rest = setTimeout(() => scene?.setVisible(false), until - performance.now());
  };

  for (const button of buttons)
    button.addEventListener("click", () => {
      if (!scene) return show(!linked);
      run(SEATED);
      if (scene.connected) scene.disconnect();
      else scene.connect();
    });
  canvas.addEventListener("pointerdown", () => run(HELD));
  for (const end of ["pointerup", "pointercancel"])
    canvas.addEventListener(end, () => {
      until = 0;
      run(SEATED);
    });

  const track = (): void => {
    const height = innerHeight;
    const { bottom } = hero.getBoundingClientRect();
    const foot = night.getBoundingClientRect();
    if (bottom > 0) {
      const gone = part((height - bottom) / height);
      fog.style.setProperty("--leave", String(part(gone * 2.4)));
      copy.style.setProperty("--scrolled", `${Math.max(0, scrollY)}px`);
      scene?.setView("field", gone);
    } else if (foot.top < height) {
      const come = part((height - foot.top) / foot.height);
      dusk.style.setProperty("--arrive", String(part(1.45 - come * 1.6)));
      scene?.setView("night", come);
    }
    ground();
  };

  const seen = new Set<Element>();
  const windows = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      if (isIntersecting) seen.add(target);
      else seen.delete(target);
    }
    run(FRAME);
    track();
  });
  windows.observe(hero);
  windows.observe(night);

  let queued = false;
  addEventListener(
    "scroll",
    () => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => {
        queued = false;
        if (seen.size && paused()) run(FRAME);
        track();
      });
    },
    { passive: true },
  );
  addEventListener("resize", () => {
    scene?.resize();
    track();
  });

  const build = async (): Promise<void> => {
    scene?.dispose();
    scene = null;
    try {
      const { createScene } = await import("../scene.ts");
      scene = await createScene({
        canvas,
        reducedMotion: still.matches,
        onConnect: () => show(true),
        onDisconnect: () => show(false),
      });
    } catch (reason) {
      root.classList.remove("live");
      console.warn("The 3D scene did not start, the still picture stays.", reason);
      return;
    }
    if (linked) scene.connect();
    run(FRAME);
    track();
    root.classList.add("live");
  };

  track();
  if (!savesData()) {
    // Two frames in, the poster and the copy have been painted.
    requestAnimationFrame(() => requestAnimationFrame(() => void build()));
    still.addEventListener("change", () => void build());
  }
}

/** The pause button. The choice lasts for the visit: the history entry keeps it, so nothing is stored. */
function motion(changed: () => void): () => boolean {
  const button = need<HTMLButtonElement>(".motion");
  let paused = history.state?.paused === true;
  const show = (): void => {
    root.classList.toggle("still", paused);
    need("span", button).textContent = paused ? "Resume motion" : "Pause motion";
  };
  const keep = (): void => history.replaceState({ paused }, "");
  button.addEventListener("click", () => {
    paused = !paused;
    show();
    keep();
    changed();
  });
  // A link within the page starts an entry of its own.
  addEventListener("hashchange", keep);
  show();
  return () => paused;
}

/** Returns the function that gives the header the colors and the current link of whatever lies under it now. */
function header(): () => void {
  const bar = need<HTMLElement>(".top");
  const fog = need(".page > .fog");
  const page = need(".page");
  const shell = need(".shell");
  const night = need(".night");
  const navLinks = [...bar.querySelectorAll<HTMLAnchorElement>('nav a[href^="#"]')];
  const sections = navLinks
    .map((link) => {
      const id = link.getAttribute("href")?.slice(1) ?? "";
      const target = id ? document.getElementById(id) : null;
      return target ? { link, target } : null;
    })
    .filter((entry): entry is { link: HTMLAnchorElement; target: HTMLElement } => entry !== null);

  const under = (): string => {
    const height = bar.offsetHeight;
    // Above the text: a clear header waits until the last of the snow has passed it.
    const line = height * 0.28;
    if (night.getBoundingClientRect().top <= line) return "night";
    const dark = shell.getBoundingClientRect();
    if (dark.top <= line && dark.bottom > line) return "shell";
    if (page.getBoundingClientRect().top <= height) return "snow";
    // White text still reads on the thin upper part of the fog.
    const { top, height: depth } = fog.getBoundingClientRect();
    return top + depth * 0.15 <= height * 0.66 ? "fog" : "field";
  };

  let active: HTMLAnchorElement | null = null;
  return () => {
    bar.dataset.ground = under();
    const cutoff = bar.offsetHeight + innerHeight * 0.26;
    let next: HTMLAnchorElement | null = null;
    for (const { link, target } of sections) {
      if (target.getBoundingClientRect().top <= cutoff) next = link;
    }
    if (night.getBoundingClientRect().top <= cutoff) next = null;
    if (next !== active) {
      active?.removeAttribute("aria-current");
      next?.setAttribute("aria-current", "location");
      active = next;
    }
  };
}
