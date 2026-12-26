import { createScene } from "../src/scene.ts";

/** The second at which the plug seats. The light takes 2.5 s more to reach the big mark. */
const PLUG = 5;

const canvas = document.querySelector<HTMLCanvasElement>("#scene");
if (canvas === null) throw new Error("no canvas");
const scene = await createScene({ canvas, reducedMotion: false, onConnect: () => {}, onDisconnect: () => {} });
await document.fonts.ready;

declare global {
  interface Window {
    film: { still(t: number, connected: boolean): void; layout(name: string): void };
  }
}
window.film = {
  still: (t, connected) => scene.seek(t, connected ? PLUG : null),
  layout: (name) => {
    document.body.className = name;
    scene.resize();
  },
};
document.documentElement.dataset.ready = "";
