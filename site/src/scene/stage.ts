import {
  BufferGeometry, Camera, Group, type IUniform, Matrix4, Mesh, Scene as World, Vector2, Vector3, Vector4, WebGLRenderer,
} from "three";
import type { Scene, SceneOptions, View } from "../scene.ts";
import { Cable } from "./cable.ts";
import { type Shot, shotFor } from "./layout.ts";
import { brighter, DARK, fadeDone, fadeLight, type Light, lightAt, SETTLED } from "./light.ts";
import { DOT_OUT, Monument, reachOf, STEM_DISTANCE } from "./monument.ts";
import { FLIGHT, Plug } from "./plug.ts";
import { BOX_HALF, PLUG, PLUG_LENGTH, Props } from "./props.ts";
import { Rope, STEP } from "./rope.ts";
import { finish, nextTask, pacer } from "./slices.ts";
import { snowMesh } from "./snow.ts";
import { snowfall } from "./snowfall.ts";
import { type FieldPlacement, Terrain } from "./terrain.ts";

const MAX_DPR = 1.75;
/** Resolution steps taken when frames run long, as factors of the capped pixel ratio. */
const QUALITY = [1, 0.82, 0.68, 0.56, 0.46];
const SLOW_FRAME = 0.0205;
const NEAR = 0.05;
const FAR = 9000;
const ROPE_POINTS = 58;
const FLAKES = 700;
/** Cable length as a multiple of the straight way from its start to the port. */
const SLACK = 1.07;
const GRAB_MOUSE = 30;
const GRAB_TOUCH = 48;
/** Distances on screen, in frame heights. */
const MAGNET = 0.082;
const REARM = 0.12;
const PULL = 0.055;
const FADE_STILL = 0.4;

const FIELD: FieldPlacement = { boxPlan: Props.plan(), patchX: -0.42, patchZ: 0.32, patchSize: 1.7 };

interface Shared {
  [name: string]: IUniform;
  uCam: IUniform<Vector3>;
  uMon: IUniform<Vector4>;
  uNight: IUniform<number>;
  uBar: IUniform<number>;
  uHush: IUniform<number>;
  uTime: IUniform<number>;
  uGap: IUniform<number>;
  uStep: IUniform<number>;
  uLed: IUniform<number>;
  uFlood: IUniform<number>;
  uFrame: IUniform<Vector2>;
  uBoxHalf: IUniform<Vector3>;
  uPulse: IUniform<Vector4>;
  uBoxSlope: IUniform<number>;
  uFlat: IUniform<number>;
  uGust: IUniform<number>;
  uFocus: IUniform<number>;
  uView: IUniform<Vector4>;
}

export class Stage implements Scene {
  private readonly canvas: HTMLCanvasElement;
  private readonly world = new World();
  private readonly camera = new Camera();
  private readonly near = new Group();
  private readonly uniforms: Shared;
  private readonly home = new Vector2();
  private readonly mon = new Vector4();
  private readonly ray: IUniform<Matrix4> = { value: new Matrix4() };
  private readonly field: Terrain;
  private readonly night: Terrain;
  private readonly fieldSnow: ReturnType<typeof snowMesh>;
  private readonly nightSnow: ReturnType<typeof snowMesh>;
  private readonly props: Props;
  private readonly monument: Monument;
  private readonly flakes: ReturnType<typeof snowfall>;
  private readonly abort = new AbortController();
  private cable: Cable | null = null;
  private rope: Rope | null = null;
  private plug: Plug | null = null;
  private ropeKey = "";
  /** The cable's skin and contact map are out of date although the plug lies still. */
  private skinDue = true;

  private shot: Shot;
  private view: View = "field";
  private progress = 0;
  private time = 0;
  private owed = 0;
  private last = 0;
  private frame = 0;
  private visible = true;
  private frozen = false;
  private lost = false;
  private quality = 0;
  private size = "";
  private slow = 0;
  private counted = 0;

  /** Seconds since the plug seated, or null; the light before it left keeps fading in embers. */
  private lit: number | null = null;
  private embers: Light = { ...DARK };
  private fading = 10;
  private glow: Light = { ...DARK };
  /** Share of the finished light shown when motion is reduced. */
  private still = 0;

  private pointer: number | null = null;
  private armed = true;
  private pulling = false;
  private readonly grabAt = new Vector2();
  private readonly hand = new Vector2();
  private readonly lean = new Vector2();
  private readonly leanTo = new Vector2();
  private sought = -1;
  private soughtConnect: number | null = null;

  /** Builds a stage and shows its first frame, in tasks short enough to keep the page responsive. */
  static async build(options: SceneOptions): Promise<Stage> {
    const { canvas } = options;
    // Evaluating this module has already used up the task it was loaded in.
    await nextTask();
    const context = canvas.getContext("webgl2", {
      antialias: true, alpha: false, depth: true, stencil: false, powerPreference: "high-performance", failIfMajorPerformanceCaveat: true,
    });
    if (context === null) throw new Error("No WebGL 2 on a GPU");
    // The first question to a new context waits until the GPU process has set it up; let that happen meanwhile.
    await nextTask();
    if (software(context)) throw new Error("WebGL runs in software here");
    const renderer = new WebGLRenderer({ canvas, context });
    await nextTask();
    const stage = new Stage(options, renderer);
    await nextTask();
    await stage.start();
    return stage;
  }

  private constructor(private readonly options: SceneOptions, private readonly renderer: WebGLRenderer) {
    this.canvas = options.canvas;
    this.renderer.autoClear = true;
    this.renderer.info.autoReset = true;
    this.shot = shotFor("field", this.aspect);

    this.uniforms = {
      uCam: { value: new Vector3() }, uMon: { value: this.mon }, uNight: { value: 0 }, uBar: { value: 0 }, uHush: { value: 0 }, uTime: { value: 0 },
      uGap: { value: 0 }, uStep: { value: 0 }, uLed: { value: 0 }, uFlood: { value: 0 }, uFrame: { value: new Vector2() }, uBoxHalf: { value: BOX_HALF },
      uPulse: { value: new Vector4() }, uBoxSlope: { value: 0 }, uFlat: { value: 1 }, uGust: { value: 0 },
      uFocus: { value: 1 }, uView: { value: new Vector4() },
    };
    const small = Math.min(screen.width, screen.height) < 700;
    this.field = new Terrain(this.renderer, small ? [1024, 1536] : [1536, 2048], small ? [180, 380] : [260, 460]);
    this.night = new Terrain(this.renderer, small ? [768, 1024] : [1280, 1280], [200, 280]);
    const terrain = { uHome: this.field.uniforms.uHome, uWarp: this.field.uniforms.uWarp, uHeight: this.field.uniforms.uHeight, uRelief: this.field.uniforms.uRelief };
    this.props = new Props({ ...this.uniforms, ...terrain });
    const shared = { ...this.uniforms, uBoxInv: this.props.boxInverse };
    this.cable = new Cable({ ...this.uniforms, ...terrain }, this.field, this.props, ROPE_POINTS);
    this.fieldSnow = snowMesh(this.field, { ...shared, uProps: { value: 1 }, uContact: this.cable.contact, uContactRect: this.cable.rect });
    this.nightSnow = snowMesh(this.night, { ...shared, uProps: { value: 0 }, uContact: this.cable.contact, uContactRect: this.cable.rect });
    this.cable.rect.value.set(FIELD.patchX - FIELD.patchSize * 0.32, FIELD.patchZ - FIELD.patchSize * 0.32, FIELD.patchSize * 0.64, FIELD.patchSize * 0.64);
    this.monument = new Monument(this.uniforms, this.ray);
    this.flakes = snowfall(FLAKES, shared);
    this.near.add(this.props.box, this.props.plug, this.cable.mesh, this.fieldSnow);
    this.world.add(this.near, this.nightSnow, this.monument.group, this.monument.sky, this.flakes);
    this.world.matrixWorldAutoUpdate = true;
    this.camera.matrixAutoUpdate = false;
  }

  private async start(): Promise<void> {
    // The driver compiles in the background, but only until something is drawn with an unfinished program.
    const kit = new Group();
    for (const m of [...this.field.materials, ...(this.cable?.materials ?? [])]) kit.add(new Mesh(new BufferGeometry(), m));
    this.world.add(kit);
    await this.renderer.compileAsync(this.world, this.camera);
    this.world.remove(kit);
    await this.field.prepare(...this.coverage("field"));
    const pause = pacer();
    for (const _ of this.laying(this.shot)) await pause();
    this.fit();
    this.aim();
    this.pour();
    await pause();
    this.skin();
    // The first use of a program or buffer waits for the driver: one part at a time, still behind the poster.
    for (const part of [...this.near.children, this.monument.group, this.monument.sky, this.flakes]) {
      this.renderer.render(part, this.camera);
      await pause();
    }
    this.resize();
    this.listen();
    this.wake();
    // The first look at the night view would otherwise bake it in the middle of a scroll.
    this.night.prepare(...this.coverage("night")).catch(() => this.night.forget());
  }

  get connected(): boolean {
    return this.lit !== null;
  }

  connect(): void {
    if (this.plug === null || this.plug.seated || this.plug.mode === "fly") return;
    this.letGo();
    if (this.options.reducedMotion || this.view === "night") {
      this.plug.cut(true);
      this.seat();
    } else this.plug.fly();
    this.wake();
  }

  disconnect(): void {
    if (this.plug === null) return;
    this.letGo();
    if (this.options.reducedMotion || this.view === "night") this.plug.cut(false);
    else this.plug.leave();
    this.unseat();
    this.wake();
  }

  setView(view: View, progress: number): void {
    const p = Math.min(Math.max(progress, 0), 1);
    if (view === this.view && p === this.progress) return;
    const turned = view !== this.view;
    this.view = view;
    this.progress = p;
    if (turned) {
      this.letGo();
      this.place();
    }
    this.wake();
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    this.frozen = false;
    if (visible) this.wake();
    else this.sleep();
  }

  resize(): void {
    this.fit();
    if (this.frame === 0 && !this.lost) this.draw();
  }

  private fit(): void {
    const w = Math.max(this.canvas.clientWidth, 1);
    const h = Math.max(this.canvas.clientHeight, 1);
    const ratio = Math.min(devicePixelRatio || 1, MAX_DPR) * (QUALITY[this.quality] ?? 1);
    // Setting even the same size makes the browser allocate the canvas anew.
    const size = `${w} ${h} ${ratio}`;
    if (size !== this.size) this.renderer.setDrawingBufferSize(w, h, ratio);
    this.size = size;
    this.place();
  }

  seek(seconds: number, connectAt: number | null): void {
    this.sleep();
    this.frozen = true;
    const step = Math.round(seconds / STEP);
    if (step < this.sought || connectAt !== this.soughtConnect || this.sought < 0) {
      this.sought = 0;
      this.soughtConnect = connectAt;
      this.time = 0;
      this.lit = null;
      this.embers = { ...DARK };
      this.lean.set(0, 0);
      this.leanTo.set(0, 0);
      this.props.nudge(0);
      this.ropeKey = "";
      // Stills and video get the full resolution, whatever the live loop settled on.
      this.quality = 0;
      this.resize();
      this.layCable(shotFor("field", this.aspect));
    }
    const launch = connectAt === null ? Number.POSITIVE_INFINITY : Math.round((connectAt - FLIGHT) / STEP);
    while (this.sought < step) {
      if (this.sought === Math.max(launch, 0)) this.plug?.fly();
      this.sought++;
      this.tick(STEP);
      this.plug?.step();
    }
    this.draw();
  }

  dispose(): void {
    this.sleep();
    this.abort.abort();
    this.field.dispose();
    this.night.dispose();
    this.fieldSnow.material.dispose();
    this.nightSnow.material.dispose();
    this.cable?.dispose();
    this.props.dispose();
    this.monument.dispose();
    this.flakes.geometry.dispose();
    this.flakes.material.dispose();
    // The canvas keeps its context, and the next renderer on it expects default state.
    this.renderer.resetState();
    this.renderer.dispose();
    this.canvas.style.cursor = "";
  }

  private get aspect(): number {
    return Math.max(this.canvas.clientWidth, 1) / Math.max(this.canvas.clientHeight, 1);
  }

  // Frame loop

  private wake(): void {
    if (this.frame !== 0 || !this.visible || document.hidden || this.frozen || this.lost || this.abort.signal.aborted) return;
    this.last = 0;
    this.counted = 0;
    this.slow = 0;
    this.frame = requestAnimationFrame(this.loop);
  }

  private sleep(): void {
    if (this.frame !== 0) cancelAnimationFrame(this.frame);
    this.frame = 0;
  }

  private readonly loop = (now: number): void => {
    const real = this.last === 0 ? 1 / 60 : (now - this.last) / 1000;
    this.last = now;
    const dt = Math.min(real, 0.05);
    this.adapt(real);
    this.tick(dt);
    this.owed = Math.min(this.owed + dt, STEP * 8);
    while (this.owed >= STEP) {
      this.owed -= STEP;
      this.plug?.step();
    }
    this.draw();
    const idle = this.options.reducedMotion && this.pointer === null && this.plug?.moving !== true && this.still === (this.lit === null ? 0 : 1);
    this.frame = idle ? 0 : requestAnimationFrame(this.loop);
  };

  /** Lowers the resolution when frames run long, two steps at once when far off. Never raises it, so it cannot oscillate. */
  private adapt(gap: number): void {
    const real = Math.min(gap, 0.25);
    this.counted++;
    // The first frames after a wake carry uploads and compilation.
    if (this.counted < 12) return;
    this.slow = Math.max(0, this.slow + (real > SLOW_FRAME ? real : -0.010));
    if (this.slow > 0.5 && this.quality < QUALITY.length - 1) {
      this.quality = Math.min(this.quality + (real > 0.028 ? 2 : 1), QUALITY.length - 1);
      this.slow = 0;
      this.counted = 0;
      this.resize();
    }
  }

  private tick(dt: number): void {
    if (!this.options.reducedMotion) this.time += dt;
    const ease = 1 - Math.exp(-dt * 2.2);
    this.lean.lerp(this.leanTo, ease);
    this.steer();
    this.plug?.move(dt);
    if (this.plug !== null && this.plug.looseFor > 0.9 && this.strayed(this.plug.tip)) this.plug.goHome();
    if (this.lit !== null) this.lit += dt;
    this.fading += dt;
    if (this.options.reducedMotion) {
      const goal = this.lit === null ? 0 : 1;
      this.still += Math.min(Math.max(goal - this.still, -dt / FADE_STILL), dt / FADE_STILL);
    }
  }

  // Light

  private seat(): void {
    this.lit = 0;
    this.pulling = false;
    this.options.onConnect();
  }

  private unseat(): void {
    if (this.lit === null) return;
    this.embers = this.light();
    this.fading = 0;
    this.lit = null;
    this.options.onDisconnect();
  }

  private light(): Light {
    if (this.options.reducedMotion) {
      const end = lightAt(SETTLED);
      const k = this.still;
      return {
        ...end, led: end.led * k, trail: end.trail * k, climb: end.climb * k, dots: end.dots * k, bar: end.bar * k, gust: 0,
        merge: k > 0 ? end.merge : 0,
      };
    }
    const on = this.lit === null ? { ...DARK } : lightAt(this.lit);
    return fadeDone(this.fading) ? on : brighter(on, fadeLight(this.embers, this.fading));
  }

  // Composition

  /** Lays the world out for the current view and size. */
  private place(): void {
    const aspect = this.aspect;
    const shot = shotFor(this.view, aspect);
    this.shot = shot;
    const width = aspect * shot.span;
    const vanish = shot.boxX - shot.boxSlope / width;
    const night = this.view === "night";
    this.home.set(-shot.boxSlope * shot.distance, shot.distance);
    (night ? this.night : this.field).cover(...this.coverage(this.view));

    const foot = Math.tan(shot.pitch);
    const top = Math.tan(Math.atan(shot.rise * shot.span - foot) + shot.pitch);
    const unit = top / 156;
    this.mon.set((shot.stemsX - vanish) * width, 139 * unit, 50 * unit, 17 * unit);
    const scale = unit * STEM_DISTANCE;
    this.monument.group.position.set(this.home.x + this.mon.x * STEM_DISTANCE, 0, this.home.y - STEM_DISTANCE);
    this.monument.group.scale.setScalar(scale);

    this.near.visible = !night;
    this.nightSnow.visible = night;
    this.flakes.geometry.setDrawRange(0, Math.round(FLAKES * Math.min(aspect / 1.7, 1)));
    this.uniforms.uStep.value = shot.span / 900;
    this.uniforms.uNight.value = night ? 1 : 0;
    this.uniforms.uFlat.value = night ? 0 : 1;
    this.uniforms.uBoxSlope.value = shot.boxSlope;
    if (!night) this.layCable(shot);
  }

  /** What a view's terrain has to cover at the present aspect. */
  private coverage(view: View): Parameters<Terrain["cover"]> {
    const shot = shotFor(view, this.aspect);
    const width = this.aspect * shot.span;
    const vanish = shot.boxX - shot.boxSlope / width;
    const night = view === "night";
    // The pitched night camera sees a little wider near the ground than its slopes suggest.
    const slack = night ? 1.25 : 1;
    const home = new Vector2(-shot.boxSlope * shot.distance, shot.distance);
    return [shot, home, -vanish * width * slack, (1 - vanish) * width * slack, night ? null : FIELD];
  }

  private layCable(shot: Shot): void { finish(this.laying(shot)); }

  /** Lays the cable from off screen to the plug's resting place, once per shot and aspect. */
  private *laying(shot: Shot): Generator<void, void> {
    const key = `${shot.key} ${this.aspect.toFixed(2)}`;
    if (key === this.ropeKey) return;
    this.ropeKey = key;
    const ground = (x: number, z: number): number => this.field.heightAt(x, z);
    const bed = (x: number, z: number): number => this.field.bedAt(x, z);
    const tip = this.onSnow(shot, shot.plug[0], shot.plug[1]);
    const start = this.onSnow(shot, shot.anchor[0], shot.anchor[1]);
    const aim = new Vector3(Math.cos(shot.plugHeading), 0, -Math.sin(shot.plugHeading));
    const tail = tip.clone().addScaledVector(aim, -PLUG_LENGTH);
    const reach = tail.distanceTo(start);
    const b = tail.clone().addScaledVector(aim, -reach * 0.60);
    const a = start.clone().add(new Vector3(reach * 0.62, 0, -reach * 0.50));
    // Slack enough to reach the port with room to lift, laid as a bend near the start of the cable.
    const need = SLACK * start.distanceTo(this.props.port);
    let bend = 0;
    const lay = (t: number, p: Vector3): void => {
      const s = 1 - t;
      p.copy(start).multiplyScalar(s * s * s).addScaledVector(a, 3 * s * s * t).addScaledVector(b, 3 * s * t * t).addScaledVector(tail, t * t * t);
      p.z -= bend * Math.sin(Math.PI * Math.min(t / 0.86, 1)) ** 2;
      p.y = bed(p.x, p.z);
    };
    let path = evenly(lay, ROPE_POINTS - 1);
    while (lengthOf(path) < need && bend < 0.5) {
      bend += 0.01;
      path = evenly(lay, ROPE_POINTS - 1);
      yield;
    }
    path.push(tip);
    this.rope = new Rope(path, PLUG_LENGTH, PLUG.cable, PLUG.radius, bed);
    yield* this.rope.settle(300);
    this.plug = new Plug(this.rope, this.props, ground, () => this.seat());
    if (this.connected) this.plug.cut(true);
    this.skinDue = true;
  }

  /** The point of the snow seen at a frame position. */
  private onSnow(shot: Shot, fx: number, fy: number): Vector3 {
    const width = this.aspect * shot.span;
    const vanish = shot.boxX - shot.boxSlope / width;
    const depth = shot.height / ((fy - shot.horizon) * shot.span);
    return new Vector3(-shot.boxSlope * shot.distance + (fx - vanish) * width * depth, 0, shot.distance - depth);
  }

  // Drawing

  private draw(): void {
    if (this.lost) return;
    this.glow = this.light();
    this.aim();
    this.pour();
    this.skin();
    this.renderer.render(this.world, this.camera);
  }

  /** Brings the plug, the cable's skin and the contact map up to date. */
  private skin(): void {
    const { plug, rope, cable } = this;
    if (plug !== null && rope !== null && cable !== null && this.near.visible && (plug.stale || this.skinDue)) {
      this.skinDue = false;
      plug.pose(this.props.plug.matrix);
      this.props.plug.matrixWorldNeedsUpdate = true;
      cable.update(rope, this.renderer);
    }
  }

  private aim(): void {
    const { shot, camera, progress: p } = this;
    const width = this.aspect * shot.span;
    const vanish = shot.boxX - shot.boxSlope / width;
    const t = this.options.reducedMotion ? 0 : this.time;
    const night = this.view === "night";
    const reach = shot.distance / 1.1;
    const x = this.home.x + reach * (this.lean.x * 0.016 + 0.0045 * Math.sin(t * 0.11));
    const y = shot.height + reach * (this.lean.y * 0.006 + 0.0018 * Math.sin(t * 0.083)) + (night ? -0.045 * p : 0.055 * p) * reach;
    // A slow step forward as the light arrives.
    const drawn = night || this.options.reducedMotion ? 0 : 0.022 * this.glow.near;
    const z = this.home.y - reach * (night ? 0.22 * p : 0.07 * p + drawn);
    const pitch = night ? shot.pitch + (p - 0.5) * 0.05 : 0;
    const foot = Math.tan(pitch) / shot.span;
    const rumble = this.options.reducedMotion ? 0 : this.glow.shake;
    const sx = vanish + rumble * 0.0011 * Math.sin(t * 71);
    const sy = (night ? shot.horizon - foot : shot.horizon - 0.05 * p) + rumble * 0.0016 * Math.sin(t * 83 + 1);
    const k = shot.span * NEAR;
    camera.projectionMatrix.makePerspective(-sx * k * this.aspect, (1 - sx) * k * this.aspect, sy * k, (sy - 1) * k, NEAR, FAR);
    camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();
    camera.matrix.makeRotationX(pitch).setPosition(x, y, z);
    camera.matrixWorldNeedsUpdate = true;
    camera.updateMatrixWorld(true);
    this.uniforms.uCam.value.set(x, y, z);
    // The sky needs directions only.
    this.ray.value.makeRotationX(pitch).multiply(camera.projectionMatrixInverse);
    this.uniforms.uView.value.set(-vanish * width, (1 - vanish) * width, (shot.horizon - 1) * shot.span, shot.horizon * shot.span + (night ? 0.1 : 0));
    this.uniforms.uFocus.value = shot.distance;
  }

  private pour(): void {
    const g = this.glow;
    this.uniforms.uTime.value = this.time;
    this.uniforms.uLed.value = g.led;
    this.uniforms.uBar.value = g.bar;
    this.uniforms.uHush.value = g.hush;
    this.uniforms.uFlood.value = g.flood;
    this.uniforms.uGust.value = g.gust;
    this.uniforms.uPulse.value.set(g.pulseAt, g.pulse, g.trail, 0);
    this.monument.uniforms.uClimb.value = [g.climbAt, g.climb];
    const reach = reachOf(g.merge);
    this.monument.uniforms.uTube.value.set(g.dots, reach, g.bar, g.flood);
    this.monument.uniforms.uSeam.value = this.options.reducedMotion ? this.still : 1;
    this.uniforms.uGap.value = (Math.max(reach, 0) / DOT_OUT) * this.mon.z;
    this.renderer.getDrawingBufferSize(this.uniforms.uFrame.value);
  }

  // Hand

  private listen(): void {
    const { signal } = this.abort;
    const { canvas } = this;
    canvas.style.touchAction = "pan-y";
    canvas.addEventListener("pointerdown", this.down, { signal });
    canvas.addEventListener("pointermove", this.drag, { signal });
    canvas.addEventListener("pointerup", this.up, { signal });
    canvas.addEventListener("pointercancel", this.up, { signal });
    canvas.addEventListener("lostpointercapture", this.up, { signal });
    // Cancelling touchstart is what keeps the page from scrolling while the plug is carried; elsewhere it scrolls.
    canvas.addEventListener("touchstart", (e) => {
      const t = e.changedTouches[0];
      if (t !== undefined && e.touches.length === 1 && this.near.visible && this.reach(t.clientX, t.clientY) < GRAB_TOUCH) e.preventDefault();
    }, { signal, passive: false });
    addEventListener("pointermove", (e) => {
      if (e.pointerType !== "mouse" || this.options.reducedMotion) return;
      this.leanTo.set((e.clientX / innerWidth) * 2 - 1, 1 - (e.clientY / innerHeight) * 2);
    }, { signal, passive: true });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.sleep();
      else this.wake();
    }, { signal });
    canvas.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      this.lost = true;
      this.sleep();
    }, { signal });
    canvas.addEventListener("webglcontextrestored", () => {
      this.lost = false;
      this.skinDue = true;
      this.field.forget();
      this.night.forget();
      this.place();
      this.draw();
      this.wake();
    }, { signal });
  }

  private readonly down = (e: PointerEvent): void => {
    if (this.plug === null || !this.near.visible || this.pointer !== null || !e.isPrimary || e.button !== 0) return;
    if (this.reach(e.clientX, e.clientY) > (e.pointerType === "mouse" ? GRAB_MOUSE : GRAB_TOUCH)) return;
    e.preventDefault();
    this.pointer = e.pointerId;
    this.canvas.setPointerCapture(e.pointerId);
    this.canvas.style.cursor = "grabbing";
    this.locate(e, this.hand);
    if (this.plug.seated || this.plug.mode === "fly") {
      this.pulling = this.plug.seated;
      this.grabAt.copy(this.hand);
      if (!this.pulling) this.letGo();
    } else this.pickUp();
    this.wake();
  };

  private readonly drag = (e: PointerEvent): void => {
    if (this.pointer === null) {
      if (e.pointerType === "mouse") {
        this.canvas.style.cursor = this.near.visible && this.reach(e.clientX, e.clientY) < GRAB_MOUSE ? "grab" : "";
      }
      return;
    }
    if (e.pointerId === this.pointer) this.locate(e, this.hand);
  };

  private readonly up = (e: PointerEvent): void => {
    if (e.pointerId !== this.pointer) return;
    // A quick flick that ends at the port counts, even if the plug is still catching up.
    const caught = e.type === "pointerup" && this.plug?.mode === "drag" && this.armed && this.gap() < MAGNET * 1.1;
    this.letGo();
    if (caught) this.plug?.snap();
  };

  private letGo(): void {
    if (this.pointer !== null && this.canvas.hasPointerCapture(this.pointer)) {
      const id = this.pointer;
      this.pointer = null;
      this.canvas.releasePointerCapture(id);
    }
    this.pointer = null;
    this.pulling = false;
    this.canvas.style.cursor = "";
    if (this.plug !== null) this.plug.strain = 0;
    this.plug?.release();
  }

  private pickUp(): void {
    if (this.plug === null) return;
    this.plug.carry();
    // Keep the plug where it is under the hand instead of jumping its tip to the pointer.
    this.grabAt.copy(this.toFrame(this.plug.tip, new Vector2())).sub(this.hand);
  }

  /** Applies the hand to the plug: carries it, lets the port pull it in, or strains a seated one until it gives. */
  private steer(): void {
    const { plug, pointer } = this;
    if (plug === null || pointer === null) return;
    if (this.pulling) {
      const away = this.apart(this.hand, this.grabAt);
      plug.strain = Math.min(away / PULL, 1);
      if (away > PULL) {
        this.pulling = false;
        this.armed = false;
        this.unseat();
        this.props.nudge(0);
        this.pickUp();
      }
      return;
    }
    if (plug.mode !== "drag") return;
    const gap = this.gap();
    if (gap > REARM) this.armed = true;
    this.carryTo(this.aimed(), plug.target);
    if (!this.armed) return;
    const lead = this.props.port.clone().addScaledVector(this.props.out, 0.02);
    const pullIn = 1 - Math.min(Math.max((gap - MAGNET) / MAGNET, 0), 1);
    plug.target.lerp(lead, pullIn * pullIn * 0.55);
    if (gap < MAGNET && plug.tip.distanceTo(lead) < 0.075) {
      this.release();
      plug.snap();
    }
  }

  /** Frame position the hand asks for; the plug never goes past the port, so overshooting still finds it. */
  private aimed(): Vector2 {
    const want = this.hand.clone().add(this.grabAt);
    want.x = Math.min(want.x, this.toFrame(this.props.port, new Vector2()).x + 0.01);
    return want;
  }

  private gap(): number {
    return this.apart(this.aimed(), this.toFrame(this.props.port, new Vector2()));
  }

  private release(): void {
    if (this.pointer !== null && this.canvas.hasPointerCapture(this.pointer)) this.canvas.releasePointerCapture(this.pointer);
    this.pointer = null;
    this.canvas.style.cursor = "";
  }

  /**
   * The world point for a frame position. Depth follows the frame's x between the resting plug and the port,
   * so the hand meets both exactly; below the snow it slides toward the camera instead.
   */
  private carryTo(f: Vector2, out: Vector3): void {
    const { shot } = this;
    const width = this.aspect * shot.span;
    const vanish = shot.boxX - shot.boxSlope / width;
    const cam = this.uniforms.uCam.value;
    const mouth = this.toFrame(this.props.port, new Vector2());
    const d0 = shot.height / ((shot.plug[1] - shot.horizon) * shot.span);
    const d1 = cam.z - this.props.port.z;
    const t = Math.min(Math.max((f.x - shot.plug[0]) / (mouth.x - shot.plug[0]), -1.1), 1.02);
    let depth = d0 + (d1 - d0) * t;
    const sx = (f.x - vanish) * width;
    const sy = (shot.horizon - f.y) * shot.span;
    for (let i = 0; i < 2 && sy < 0; i++) {
      const floor = this.field.heightAt(cam.x + sx * depth, cam.z - depth) + PLUG.radius;
      depth = Math.max(Math.min(depth, (cam.y - floor) / -sy), 0.45);
    }
    out.set(cam.x + sx * depth, Math.min(cam.y + sy * depth, 0.24), cam.z - depth);
  }

  /** Distance between two frame positions in frame heights. */
  private apart(a: Vector2, b: Vector2): number {
    return Math.hypot((a.x - b.x) * this.aspect, a.y - b.y);
  }

  /** Frame position (0 to 1 from the top left on both axes) of a world point. */
  private toFrame(p: Vector3, out: Vector2): Vector2 {
    const v = p.clone().applyMatrix4(this.camera.matrixWorldInverse).applyMatrix4(this.camera.projectionMatrix);
    return out.set(v.x * 0.5 + 0.5, 0.5 - v.y * 0.5);
  }

  /** True when the plug came to rest where nobody could pick it up again. */
  private strayed(tip: Vector3): boolean {
    if (!this.near.visible) return false;
    const f = this.toFrame(tip, new Vector2());
    return f.x < 0.09 || f.x > 0.96 || f.y > 0.97;
  }

  private locate(e: PointerEvent, out: Vector2): void {
    const r = this.canvas.getBoundingClientRect();
    out.set((e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
  }

  /** CSS pixels from a client position to the plug's body. */
  private reach(x: number, y: number): number {
    const { plug } = this;
    if (plug === null) return Number.POSITIVE_INFINITY;
    const r = this.canvas.getBoundingClientRect();
    const a = this.toFrame(plug.tip, new Vector2());
    const b = this.toFrame(plug.tip.clone().addScaledVector(plug.forward, -PLUG_LENGTH), new Vector2());
    const size = new Vector2(r.width, r.height);
    const origin = new Vector2(r.left, r.top);
    a.multiply(size).add(origin);
    b.multiply(size).add(origin);
    const d = b.clone().sub(a);
    const q = new Vector2(x, y);
    const t = Math.min(Math.max(q.clone().sub(a).dot(d) / Math.max(d.lengthSq(), 1e-6), 0), 1);
    return q.distanceTo(a.addScaledVector(d, t));
  }
}

/** Browsers may run WebGL on the CPU without saying so through failIfMajorPerformanceCaveat. It takes about half a second per frame. */
function software(gl: WebGLRenderingContext | WebGL2RenderingContext): boolean {
  const info = gl.getExtension("WEBGL_debug_renderer_info");
  return /swiftshader|llvmpipe|softpipe|basic render/i.test(String(gl.getParameter(info?.UNMASKED_RENDERER_WEBGL ?? gl.RENDERER)));
}

function lengthOf(path: readonly Vector3[]): number {
  return path.reduce((sum, p, i) => sum + p.distanceTo(path[Math.max(i - 1, 0)] ?? p), 0);
}

/** Points at equal distances along a curve given on 0 to 1. */
function evenly(curve: (t: number, out: Vector3) => void, count: number): Vector3[] {
  const fine = Array.from({ length: 400 }, (_, i) => {
    const p = new Vector3();
    curve(i / 399, p);
    return p;
  });
  const at: number[] = [0];
  for (let i = 1; i < fine.length; i++) at.push((at[i - 1] ?? 0) + (fine[i]?.distanceTo(fine[i - 1] ?? new Vector3()) ?? 0));
  const total = at[at.length - 1] ?? 0;
  let k = 0;
  return Array.from({ length: count }, (_, i) => {
    const want = (i / (count - 1)) * total;
    while (k < fine.length - 2 && (at[k + 1] ?? 0) < want) k++;
    const from = at[k] ?? 0;
    const span = (at[k + 1] ?? 0) - from || 1;
    return (fine[k] ?? new Vector3()).clone().lerp(fine[k + 1] ?? new Vector3(), Math.min((want - from) / span, 1));
  });
}
