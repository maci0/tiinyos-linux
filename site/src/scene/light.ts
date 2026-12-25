/** The state of the light, all 0 when disconnected. */
export interface Light {
  /** LED on the box. */
  led: number;
  /** Pulse under the snow: position from the box (0) to the stems (1), and strength. */
  pulseAt: number;
  pulse: number;
  /** Glow the pulse leaves behind. */
  trail: number;
  /** Height the light has climbed inside the stems, 0 to 1, and its strength. */
  climbAt: number;
  climb: number;
  /** The two dots over the stems, and how far they have stretched into one bar. */
  dots: number;
  merge: number;
  /** Light the bar casts on the world. */
  bar: number;
  /** Front of the warm light crossing the field: 0 at the horizon, 1 past the camera. */
  flood: number;
  /** Dimming of the dusk while the pulse is on its way. */
  hush: number;
  /** Air pushed toward the camera by the ignition, metres. */
  gust: number;
  shake: number;
  /** How far the camera has stepped toward the light. */
  near: number;
}

export const DARK: Readonly<Light> = {
  led: 0, pulseAt: 0, pulse: 0, trail: 0, climbAt: 0, climb: 0, dots: 0, merge: 0, bar: 0, flood: 0, hush: 0, gust: 0, shake: 0, near: 0,
};

/** Seconds after seating at which nothing but idle motion remains. */
export const SETTLED = 9;
const FADE = 1.1;

const PULSE_START = 0.52;
const PULSE_END = 1.62;
const CLIMB_END = 2.12;
const IGNITE = 2.5;

function ramp(t: number, a: number, b: number): number {
  const x = Math.min(Math.max((t - a) / (b - a), 0), 1);
  return x * x * (3 - 2 * x);
}

function flicker(t: number): number {
  // Three short strikes, then it holds.
  if (t < 0.1) return 0;
  if (t < 0.145) return 0.75;
  if (t < 0.21) return 0.06;
  if (t < 0.255) return 1;
  if (t < 0.33) return 0.18;
  return 0.85 + 0.15 * ramp(t, 0.33, 0.6);
}

/** Light at t seconds after the plug seats. */
export function lightAt(t: number): Light {
  if (t <= 0) return { ...DARK };
  const run = Math.min(Math.max((t - PULSE_START) / (PULSE_END - PULSE_START), 0), 1);
  const climb = Math.min(Math.max((t - PULSE_END + 0.04) / (CLIMB_END - PULSE_END), 0), 1);
  const since = t - IGNITE;
  const flash = since > 0 ? 0.55 * Math.exp(-since * 2.6) : 0;
  return {
    led: flicker(t),
    pulseAt: run ** 1.35,
    pulse: ramp(t, PULSE_START - 0.08, PULSE_START + 0.12) * (1 - ramp(t, PULSE_END - 0.02, PULSE_END + 0.35)),
    trail: ramp(t, PULSE_START, PULSE_START + 0.3) * (0.16 + 0.84 * (1 - ramp(t, 1.5, 3.4))),
    climbAt: climb ** 0.8,
    climb: ramp(t, PULSE_END - 0.05, PULSE_END + 0.1) * (1 - 0.8 * ramp(t, IGNITE, IGNITE + 1)),
    dots: ramp(t, CLIMB_END - 0.06, CLIMB_END + 0.1),
    merge: ramp(t, CLIMB_END + 0.08, IGNITE - 0.02) ** 1.6,
    bar: ramp(t, CLIMB_END - 0.05, CLIMB_END + 0.12) * 0.1 + ramp(t, IGNITE - 0.05, IGNITE + 0.22) * 0.9 + flash,
    flood: ramp(t, IGNITE - 0.02, IGNITE + 1.05),
    hush: ramp(t, 0.25, 1.3) * (1 - ramp(t, IGNITE - 0.04, IGNITE + 0.5)),
    gust: since > 0 ? 0.55 * (1 - Math.exp(-Math.max(since - 0.15, 0) * 1.3)) : 0,
    shake: since > 0 ? Math.exp(-since * 5) * ramp(since, 0, 0.05) : 0,
    near: ramp(t, 1.4, 7),
  };
}

/** The light t seconds after the plug left, starting from what was lit then: far things go first. */
export function fadeLight(from: Readonly<Light>, t: number): Light {
  const gone = (a: number, b: number): number => 1 - ramp(t, a, b);
  return {
    ...from,
    led: t < 0.05 ? from.led : 0,
    pulse: from.pulse * gone(0, 0.2),
    trail: from.trail * gone(0.05, 0.5),
    climb: from.climb * gone(0.1, 0.55),
    // The bar parts into its dots while they still glow.
    dots: from.dots * gone(0.2, 0.95),
    merge: from.merge * gone(0.04, 0.72),
    bar: from.bar * gone(0.06, 0.62),
    flood: from.flood,
    hush: from.hush * gone(0, 0.5),
    shake: 0,
    near: from.near * gone(0, FADE),
  };
}

export function fadeDone(t: number): boolean {
  return t > FADE;
}

/** The brighter of two states, so reconnecting during a fade never jumps. */
export function brighter(a: Light, b: Light): Light {
  const warm = a.bar > b.bar ? a : b;
  return {
    led: Math.max(a.led, b.led),
    pulseAt: a.pulseAt,
    pulse: a.pulse,
    trail: Math.max(a.trail, b.trail),
    climbAt: Math.max(a.climbAt, b.climb > 0.02 ? b.climbAt : 0),
    climb: Math.max(a.climb, b.climb),
    dots: Math.max(a.dots, b.dots),
    merge: Math.max(a.merge, b.merge),
    bar: Math.max(a.bar, b.bar),
    flood: warm.flood,
    hush: Math.max(a.hush, b.hush),
    gust: a.gust,
    shake: a.shake,
    near: Math.max(a.near, b.near),
  };
}
