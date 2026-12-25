import { createScene } from "../src/scene.ts";

/** Seconds. The plug seats at PLUG; the light takes 2.5 s to reach the big mark. */
const PLUG = 5;
const TITLE_OUT = 10.6;
const STORE = 11;
const STATUS = 14.6;
const API = 18;
const NIGHT = 21.375;
const END = 26;
const COMMAND = "tiinyos status";

const clamp = (x: number) => Math.min(Math.max(x, 0), 1);
/** 0 to 1 over `length` seconds from `start`, fast then settling. */
const settle = (t: number, start: number, length = 1.1) => 1 - (1 - clamp((t - start) / length)) ** 4;
const fade = (t: number, start: number, length = 0.5) => clamp((t - start) / length);

function part(selector: string): HTMLElement {
  const found = document.querySelector<HTMLElement>(selector);
  if (found === null) throw new Error(`no ${selector}`);
  return found;
}

function set(selector: string, opacity: number, transform = "none"): void {
  const { style } = part(selector);
  style.opacity = String(opacity);
  style.transform = transform;
  style.visibility = opacity > 0 ? "visible" : "hidden";
}

const canvas = document.querySelector<HTMLCanvasElement>("#scene");
if (canvas === null) throw new Error("no canvas");
const scene = await createScene({ canvas, reducedMotion: false, onConnect: () => {}, onDisconnect: () => {} });
await document.fonts.ready;

function heading(t: number, still: boolean): void {
  const out = still ? 0 : fade(t, TITLE_OUT);
  const lines = document.querySelectorAll<HTMLElement>("#title b");
  lines.forEach((line, i) => {
    line.style.transform = `translateY(${still ? 0 : (1 - settle(t, 0.7 + i * 0.14)) * 115}%)`;
  });
  set("#title", 1 - out);
  set("#logo", still ? 1 : fade(t, 1.6) - out);
  set("#unofficial", still ? 1 : fade(t, 1.9) - out);
}

/** A section between two cuts: its heading, then its picture. */
function beat(t: number, name: string, from: number, to: number): number {
  const out = fade(t, to - 0.35, 0.35);
  set(name, t >= from && t < to ? 1 - out : 0);
  const head = settle(t, from + 0.1);
  set(`${name} h2`, head, `translateY(${(1 - head) * 40}px)`);
  return settle(t, from + 0.3, 1.3);
}

function film(t: number): void {
  heading(t, false);
  const night = t >= NIGHT;
  scene.setView(night ? "night" : "field", night ? 0.25 : 0);
  scene.seek(t, PLUG);

  const dim = night ? 0 : 0.62 * fade(t, STORE - 0.3, 0.9) + 0.2 * fade(t, API - 0.2);
  const cut = Math.max(0.45 * (1 - fade(t, 0, 0.9)), night ? 1 - fade(t, NIGHT, 0.9) : fade(t, NIGHT - 0.35, 0.35));
  set("#dusk", Math.max(dim, cut));

  const store = beat(t, "#store", STORE, STATUS);
  set("#store img", store, `translateX(${(1 - store) * 220 - (t - STORE) * 14}px)`);

  const panel = beat(t, "#status", STATUS, API);
  set(".terminal", panel, `translateY(${(1 - panel) * 160}px)`);
  part("#typed").textContent = COMMAND.slice(0, Math.floor(clamp((t - STATUS - 0.55) / 0.7) * COMMAND.length));
  set("#answer", t > STATUS + 1.4 ? 1 : 0);

  beat(t, "#api", API, NIGHT);
  document.querySelectorAll<HTMLElement>("#api p").forEach((line, i) => {
    const shown = settle(t, API + 0.3 + i * 0.16);
    line.style.opacity = String(shown);
    line.style.transform = `translateX(${(1 - shown) * 120}px)`;
  });

  set("#end", fade(t, NIGHT + 0.7, 0.8));
}

/** One moment of the hero with its title, laid out for the class on <body>. */
function still(t: number, connected: boolean): void {
  for (const name of ["#dusk", "#store", "#status", "#api", "#end"]) set(name, 0);
  heading(t, true);
  scene.seek(t, connected ? PLUG : null);
}

declare global {
  interface Window {
    film: { frame(t: number): void; still(t: number, connected: boolean): void; layout(name: string): void; length: number };
  }
}
window.film = {
  length: END,
  frame: film,
  still,
  layout: (name) => {
    document.body.className = name;
    scene.resize();
  },
};
document.documentElement.dataset.ready = "";
