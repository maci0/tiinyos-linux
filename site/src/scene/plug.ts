import { type Matrix4, Vector3 } from "three";
import { PLUG, PLUG_LENGTH, type Props } from "./props.ts";
import type { Ground, Rope } from "./rope.ts";

/** Seconds the plug takes to reach the port when nobody carries it. */
export const FLIGHT = 1.4;
const SNAP = 0.27;
const RETURN = 1.15;
/** Share of a flight spent lining up; the rest is the push into the port. */
const LINE_UP = 0.84;
const STANDOFF = 0.015;
/** Share of a return spent backing straight out of the port. */
const BACK_OUT = 0.16;
const UP = new Vector3(0, 1, 0);

type Mode = "free" | "drag" | "fly" | "seated" | "back";

function clamp01(x: number): number {
  return Math.min(Math.max(x, 0), 1);
}

function smooth(x: number): number {
  const t = clamp01(x);
  return t * t * t * (t * (t * 6 - 15) + 10);
}

/** Moves the plug: loose on the snow, carried, flying, seated. */
export class Plug {
  readonly tip = new Vector3();
  readonly forward = new Vector3(1, 0, 0);
  /** Where a carried plug should be. */
  readonly target = new Vector3();
  /** How far a hand pulls on the seated plug, 0 to 1. */
  strain = 0;
  /** True while the pose changes. */
  moving = true;
  /** True when the pose changed since it was last drawn. */
  stale = true;
  mode: Mode = "free";
  private clock = 0;
  private strained = 0;
  private duration = FLIGHT;
  private outward = 0;
  private readonly fromTip = new Vector3();
  private readonly fromForward = new Vector3();
  private readonly homeTip = new Vector3();
  private readonly homeForward = new Vector3();
  private readonly seat: Vector3;
  private readonly ready: Vector3;
  private readonly inward: Vector3;
  private readonly a = new Vector3();
  private readonly b = new Vector3();
  private readonly c = new Vector3();

  constructor(
    private readonly rope: Rope, private readonly props: Props, private readonly ground: Ground,
    private readonly onSeat: () => void,
  ) {
    this.inward = props.out.clone().negate();
    this.seat = props.port.clone().addScaledVector(this.inward, PLUG.shell - 0.0004);
    this.ready = props.port.clone().addScaledVector(props.out, STANDOFF);
    this.followRope();
    this.homeTip.copy(this.tip);
    this.homeForward.copy(this.forward);
  }

  /** Seconds since nobody holds the plug. */
  get looseFor(): number { return this.mode === "free" ? this.clock : 0; }
  get seated(): boolean { return this.mode === "seated"; }

  carry(): void {
    this.mode = "drag";
    this.target.copy(this.tip);
    this.rope.held = true;
  }

  release(): void {
    if (this.mode !== "drag") return;
    this.clock = 0;
    this.mode = "free";
    this.rope.held = false;
  }

  fly(duration = FLIGHT): void {
    if (this.mode === "fly" || this.mode === "seated") return;
    this.mode = "fly";
    this.depart(duration);
  }

  /** The port pulls the plug in from nearby. */
  snap(): void { this.fly(SNAP + this.tip.distanceTo(this.ready)); }

  /** Leaves the port and goes back to where it lay. */
  leave(): void {
    if (this.mode === "free" || this.mode === "back") return;
    this.mode = "back";
    this.depart(RETURN);
    this.outward = PLUG.shell + STANDOFF;
    this.props.nudge(0);
  }

  /** Slides back to where it lay, from wherever it fell. */
  goHome(): void {
    this.mode = "back";
    this.depart(RETURN);
    // Skip the part of the return that backs out of the port.
    this.clock = RETURN * BACK_OUT;
    this.outward = 0;
  }

  /** Cuts to the seated or resting pose without a flight. */
  cut(seated: boolean): void {
    this.mode = seated ? "seated" : "free";
    this.clock = 1e3;
    this.tip.copy(seated ? this.seat : this.homeTip);
    this.forward.copy(seated ? this.inward : this.homeForward);
    this.rope.held = true;
    this.rope.hold(this.tip, this.forward);
    if (seated) {
      for (let i = 0; i < 240; i++) this.rope.step();
      this.rope.stop();
    } else {
      this.rope.recall(1);
      this.rope.held = false;
      this.rope.rest();
    }
    this.props.nudge(0);
    this.stale = true;
  }

  /** Moves the plug by dt seconds; the rope follows in its own fixed steps. */
  move(dt: number): void {
    this.clock += dt;
    const { mode, tip, forward } = this;
    if (mode === "free") return;
    if (mode === "drag") this.drag(dt);
    else if (mode === "fly") {
      if (this.clock >= this.duration) {
        this.mode = "seated";
        this.clock -= this.duration;
        this.onSeat();
        this.settleIn();
      } else this.approach();
    } else if (mode === "seated") this.settleIn();
    else this.retreat();
    if (this.mode !== "free") this.rope.hold(tip, forward);
  }

  /** One fixed step of the cable. */
  step(): void {
    const { rope } = this;
    if (this.mode === "free" && rope.asleep) {
      this.moving = false;
      return;
    }
    rope.step();
    this.moving = this.mode !== "seated" || this.clock < 4 || this.strain !== this.strained;
    this.strained = this.strain;
    this.stale ||= this.moving;
    if (this.mode === "back") {
      const u = clamp01((this.clock / this.duration - 0.35) / 0.65);
      if (u > 0) rope.recall(0.02 + 0.16 * u * u);
    }
    if (this.mode === "free") this.followRope();
  }

  /** The plug's model matrix, for drawing. */
  pose(out: Matrix4): void {
    this.stale = false;
    const align = this.mode === "free" || this.mode === "drag" ? 0 : smooth(1 - this.tip.distanceTo(this.seat) / 0.09);
    this.b.copy(UP).lerp(this.props.up, align);
    this.c.crossVectors(this.forward, this.b).normalize();
    this.b.crossVectors(this.c, this.forward).normalize();
    out.makeBasis(this.forward, this.b, this.c).setPosition(this.tip);
  }

  private depart(duration: number): void {
    this.clock = 0;
    this.duration = duration;
    this.fromTip.copy(this.tip);
    this.fromForward.copy(this.forward);
    this.rope.held = true;
    this.strain = 0;
  }

  private approach(): void {
    const u = this.clock / this.duration;
    const quick = this.duration < FLIGHT;
    if (u < LINE_UP) {
      const t = smooth(u / LINE_UP);
      const height = quick ? 0.004 : 0.055;
      this.a.copy(this.fromTip).addScaledVector(UP, height).addScaledVector(this.fromForward, quick ? 0.004 : 0.03);
      this.b.copy(this.ready).addScaledVector(this.props.out, quick ? 0.008 : 0.05);
      this.curve(t);
      this.forward.copy(this.fromForward).lerp(this.inward, smooth(u / (LINE_UP * 0.86))).normalize();
    } else {
      const t = (u - LINE_UP) / (1 - LINE_UP);
      this.tip.copy(this.ready).lerp(this.seat, t * t * (1.6 - 0.6 * t));
      this.forward.copy(this.inward);
    }
  }

  private settleIn(): void {
    const t = this.clock;
    // The box takes the push first, then both ring down together.
    const push = t < 1 ? 0.0021 * Math.exp(-t * 17) * Math.sin(t * 58) : 0;
    const back = t < 1 ? 0.0010 * Math.exp(-t * 21) * Math.sin(t * 74) : 0;
    this.props.nudge(push);
    const pulled = this.strain * this.strain * 0.0035;
    this.tip.copy(this.seat).addScaledVector(this.props.out, back - push + pulled);
    this.forward.copy(this.inward);
  }

  private retreat(): void {
    const u = clamp01(this.clock / this.duration);
    if (u < BACK_OUT) {
      const t = u / BACK_OUT;
      this.tip.copy(this.fromTip).addScaledVector(this.props.out, this.outward * t * (2 - t));
      return;
    }
    const start = this.c.copy(this.fromTip).addScaledVector(this.props.out, this.outward);
    const t = smooth((u - BACK_OUT) / (1 - BACK_OUT));
    this.a.copy(start).addScaledVector(this.props.out, this.outward * 2).addScaledVector(UP, 0.022);
    this.b.copy(this.homeTip).addScaledVector(UP, 0.030);
    const s = 1 - t;
    this.tip.copy(start).multiplyScalar(s * s * s)
      .addScaledVector(this.a, 3 * s * s * t).addScaledVector(this.b, 3 * s * t * t).addScaledVector(this.homeTip, t * t * t);
    this.forward.copy(this.fromForward).lerp(this.homeForward, t).normalize();
    if (u >= 1) {
      this.mode = "free";
      this.rope.hold(this.homeTip, this.homeForward);
      this.rope.recall(1);
      this.rope.held = false;
      this.rope.rest();
      this.stale = true;
    }
  }

  /** Cubic from the departure point through a and b to the port's threshold. */
  private curve(t: number): void {
    const s = 1 - t;
    this.tip.copy(this.fromTip).multiplyScalar(s * s * s)
      .addScaledVector(this.a, 3 * s * s * t).addScaledVector(this.b, 3 * s * t * t).addScaledVector(this.ready, t * t * t);
  }

  private drag(dt: number): void {
    const { tip, forward, target } = this;
    const before = this.a.copy(tip);
    tip.lerp(target, 1 - Math.exp(-dt * 24));
    const far = tip.distanceTo(this.ready);
    const near = 1 - smooth((far - 0.035) / 0.16);
    // Away from the port the plug points where the hand goes, nose slightly up.
    const want = this.b.subVectors(this.ready, tip).setY(0).normalize();
    want.addScaledVector(this.c.subVectors(tip, before), 5).setY(want.y + 0.16).normalize();
    want.lerp(this.inward, near).normalize();
    forward.lerp(want, 1 - Math.exp(-dt * 13)).normalize();
    const floor = Math.max(
      this.ground(tip.x, tip.z), this.ground(tip.x - forward.x * PLUG_LENGTH, tip.z - forward.z * PLUG_LENGTH) + forward.y * PLUG_LENGTH,
    ) + PLUG.radius * 0.9;
    if (tip.y < floor) tip.y = floor;
  }

  private followRope(): void {
    this.rope.read(this.rope.tip, this.tip);
    this.rope.read(this.rope.tail, this.a);
    this.forward.subVectors(this.tip, this.a).normalize();
  }
}
