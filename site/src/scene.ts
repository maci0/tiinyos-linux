import { Stage } from "./scene/stage.ts";

/** Camera poses: the hero's blue-hour field and the footer's night field. */
export type View = "field" | "night";

export interface SceneOptions {
  canvas: HTMLCanvasElement;
  /** Skip the flight, shake and drift; state changes cut directly to their end pose. */
  reducedMotion: boolean;
  /** The plug seated, by drag or by connect(). */
  onConnect: () => void;
  onDisconnect: () => void;
}

export interface Scene {
  readonly connected: boolean;
  connect(): void;
  disconnect(): void;
  /** progress runs 0 to 1 as the view scrolls through the viewport. */
  setView(view: View, progress: number): void;
  /** Stop the frame loop while no canvas pixel is on screen. */
  setVisible(visible: boolean): void;
  resize(): void;
  /** Render one deterministic frame at seconds since load, for stills and video. */
  seek(seconds: number, connectAt: number | null): void;
  dispose(): void;
}

/**
 * Builds the world and shows its first frame. Rejects without WebGL 2 on a GPU or without float render
 * targets; keep the poster image in that case.
 */
export async function createScene(options: SceneOptions): Promise<Scene> {
  return Stage.build(options);
}
