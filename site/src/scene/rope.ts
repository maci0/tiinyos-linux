import type { Vector3 } from "three";

const STEP = 1 / 120;
const GRAVITY = 9.81;
const ROUNDS = 18;
/** Below this speed a point resting on snow stays put, metres per second. */
const STICK = 0.018;
/** Points over which the cable climbs from the snow to the plug. */
const RISE = 5;

export type Ground = (x: number, z: number) => number;

/**
 * A cable as points at fixed spacing (verlet), ending in a stiff plug: the last two points are the plug's
 * tail and tip. Runs in fixed steps only, so the same calls always give the same shape.
 */
export class Rope {
  readonly count: number;
  readonly x: Float64Array;
  readonly y: Float64Array;
  readonly z: Float64Array;
  /** True when nothing moved during the last step. */
  asleep = false;
  /** While true the plug's two points are placed by hold() and the simulation leaves them alone. */
  held = false;
  private readonly px: Float64Array;
  private readonly py: Float64Array;
  private readonly pz: Float64Array;
  private readonly gap: number;
  /** Where the cable lay at the start: x, y, z after settling. */
  private home: readonly [Float64Array, Float64Array, Float64Array] | null = null;

  constructor(
    path: readonly Vector3[], private readonly plug: number, private readonly radius: number,
    private readonly plugRadius: number, private readonly ground: Ground,
  ) {
    this.count = path.length;
    this.x = Float64Array.from(path, (p) => p.x);
    this.y = Float64Array.from(path, (p) => p.y);
    this.z = Float64Array.from(path, (p) => p.z);
    // The path gives the plan; heights are where the cable rests, so its length holds no slack that would buckle.
    for (let i = 0; i < this.count; i++) this.y[i] = ground(this.x[i] ?? 0, this.z[i] ?? 0) + this.lift(i);
    this.px = this.x.slice();
    this.py = this.y.slice();
    this.pz = this.z.slice();
    let length = 0;
    for (let i = 1; i < path.length - 1; i++) length += this.between(i - 1, i);
    this.gap = length / (path.length - 2);
  }

  get tail(): number { return this.count - 2; }
  get tip(): number { return this.count - 1; }

  read(i: number, out: Vector3): Vector3 {
    return out.set(this.x[i] ?? 0, this.y[i] ?? 0, this.z[i] ?? 0);
  }

  /** Places the plug: tip position and the unit direction it points in. */
  hold(tip: Vector3, forward: Vector3): void {
    this.place(this.tip, tip.x, tip.y, tip.z);
    this.place(this.tail, tip.x - forward.x * this.plug, tip.y - forward.y * this.plug, tip.z - forward.z * this.plug);
    this.asleep = false;
  }

  step(): void {
    const { x, y, z, px, py, pz, count } = this;
    const last = this.held ? this.tail : count;
    let moving = false;
    for (let i = 1; i < last; i++) {
      const rest = this.ground(x[i] ?? 0, z[i] ?? 0) + this.lift(i);
      const down = (y[i] ?? 0) <= rest + 0.0004;
      let vx = (x[i] ?? 0) - (px[i] ?? 0);
      let vy = (y[i] ?? 0) - (py[i] ?? 0);
      let vz = (z[i] ?? 0) - (pz[i] ?? 0);
      if (down) {
        // Snow grips: slow points stop, fast ones plough.
        const grip = Math.hypot(vx, vz) < STICK * STEP ? 0 : 0.80;
        vx *= grip;
        vz *= grip;
        vy = Math.min(vy, 0) * 0.2;
      } else {
        vx *= 0.992;
        vy *= 0.992;
        vz *= 0.992;
      }
      px[i] = x[i] ?? 0;
      py[i] = y[i] ?? 0;
      pz[i] = z[i] ?? 0;
      x[i] = (x[i] ?? 0) + vx;
      y[i] = (y[i] ?? 0) + vy - GRAVITY * STEP * STEP;
      z[i] = (z[i] ?? 0) + vz;
    }
    for (let k = 0; k < ROUNDS; k++) {
      for (let i = 1; i < this.tail; i++) this.pull(i - 1, i, this.gap, 1);
      this.pull(this.tail - 1, this.tail, this.gap, 1);
      if (!this.held) this.pull(this.tail, this.tip, this.plug, 1);
      // Bending stiffness: a USB cable keeps wide curves and leaves the plug straight.
      for (let i = 2; i < this.tail; i++) this.pull(i - 2, i, this.gap * 1.995, 0.5);
      for (let i = 4; i < this.tail; i++) this.pull(i - 4, i, this.gap * 3.95, 0.25);
      // It never folds: no bend tighter than a thumb, and none right behind the plug.
      for (let i = 7; i < this.tail; i++) this.pull(i - 7, i, this.gap * 7 * 0.90, 0.5, true);
      for (let j = 3; j <= 9; j += 2) this.pull(this.tail - j, this.tip, this.plug + this.gap * j * 0.93, 0.5, true);
      this.pull(this.tail - 1, this.tip, this.plug + this.gap * 0.995, 0.9);
      for (let i = 1; i < last; i++) {
        const rest = this.ground(x[i] ?? 0, z[i] ?? 0) + this.lift(i);
        if ((y[i] ?? 0) < rest) y[i] = rest;
      }
    }
    for (let i = 1; i < last; i++) {
      // Snow holds what the cable's stiffness alone would only creep, once the resting shape is found.
      const rest = this.ground(x[i] ?? 0, z[i] ?? 0) + this.lift(i);
      if (this.home !== null && (y[i] ?? 0) <= rest + 0.0004 && Math.hypot((x[i] ?? 0) - (px[i] ?? 0), (z[i] ?? 0) - (pz[i] ?? 0)) < STICK * STEP) {
        x[i] = px[i] ?? 0;
        z[i] = pz[i] ?? 0;
      }
      const d = Math.abs((x[i] ?? 0) - (px[i] ?? 0)) + Math.abs((y[i] ?? 0) - (py[i] ?? 0)) + Math.abs((z[i] ?? 0) - (pz[i] ?? 0));
      if (d > 2e-6) moving = true;
    }
    this.asleep = !moving && !this.held;
  }

  /**
   * Lets the cable find its shape while the plug stays where the path put it, and remembers that as the resting
   * shape. Yields after every step.
   */
  *settle(steps: number): Generator<void, void> {
    this.held = true;
    for (let i = 0; i < steps; i++) {
      this.step();
      yield;
    }
    this.held = false;
    this.home = [this.x.slice(), this.y.slice(), this.z.slice()];
    this.rest();
  }

  /** Lies still until something moves the plug. */
  rest(): void {
    this.stop();
    this.asleep = true;
  }

  /** Slides the cable toward its resting shape by a share of the way. */
  recall(share: number): void {
    if (this.home === null) return;
    const [hx, hy, hz] = this.home;
    for (let i = 1; i < this.tail; i++) {
      this.x[i] = (this.x[i] ?? 0) + ((hx[i] ?? 0) - (this.x[i] ?? 0)) * share;
      this.y[i] = (this.y[i] ?? 0) + ((hy[i] ?? 0) - (this.y[i] ?? 0)) * share;
      this.z[i] = (this.z[i] ?? 0) + ((hz[i] ?? 0) - (this.z[i] ?? 0)) * share;
    }
    this.stop();
  }

  /** Forgets speed, for cuts. */
  stop(): void {
    this.px.set(this.x);
    this.py.set(this.y);
    this.pz.set(this.z);
  }

  /** Height at which point i rests: the cable sinks in a little, the plug lies on top, the last stretch rises to it. */
  lift(i: number): number {
    const low = this.radius * 0.45;
    const t = Math.min(Math.max((i - this.tail + RISE) / RISE, 0), 1);
    return low + (this.plugRadius * 0.8 - low) * t * t * (3 - 2 * t);
  }

  private between(a: number, b: number): number {
    return Math.hypot((this.x[a] ?? 0) - (this.x[b] ?? 0), (this.y[a] ?? 0) - (this.y[b] ?? 0), (this.z[a] ?? 0) - (this.z[b] ?? 0));
  }

  private fixed(i: number): boolean {
    return i === 0 || (this.held && i >= this.tail);
  }

  /** Moves two points toward a distance; with apart set, only when they are closer than that. */
  private pull(a: number, b: number, want: number, stiffness: number, apart = false): void {
    const { x, y, z } = this;
    const dx = (x[b] ?? 0) - (x[a] ?? 0);
    const dy = (y[b] ?? 0) - (y[a] ?? 0);
    const dz = (z[b] ?? 0) - (z[a] ?? 0);
    const d = Math.hypot(dx, dy, dz) || 1e-9;
    if (apart && d >= want) return;
    const wa = this.fixed(a) ? 0 : 1;
    const wb = this.fixed(b) ? 0 : 1;
    if (wa + wb === 0) return;
    const k = (stiffness * (d - want)) / d / (wa + wb);
    x[a] = (x[a] ?? 0) + dx * k * wa;
    y[a] = (y[a] ?? 0) + dy * k * wa;
    z[a] = (z[a] ?? 0) + dz * k * wa;
    x[b] = (x[b] ?? 0) - dx * k * wb;
    y[b] = (y[b] ?? 0) - dy * k * wb;
    z[b] = (z[b] ?? 0) - dz * k * wb;
  }

  private place(i: number, x: number, y: number, z: number): void {
    this.px[i] = this.x[i] ?? 0;
    this.py[i] = this.y[i] ?? 0;
    this.pz[i] = this.z[i] ?? 0;
    this.x[i] = x;
    this.y[i] = y;
    this.z[i] = z;
  }
}

export { STEP };
