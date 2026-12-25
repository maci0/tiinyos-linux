/** Where the camera stands and where the frame puts things, per orientation and view. */
export interface Shot {
  readonly key: "wide" | "tall" | "night-wide" | "night-tall";
  /** Frame height in slope units, 2 tan(fov / 2). */
  readonly span: number;
  /** Camera height above the snow and distance to the box along z, metres. */
  readonly height: number;
  readonly distance: number;
  /** Lateral slope of the box seen from the camera; fixed so the baked snow never moves. */
  readonly boxSlope: number;
  /** Lateral slope toward the giant bar the snow's shadows are baked for. */
  readonly sunSlope: number;
  readonly boxX: number;
  readonly horizon: number;
  readonly stemsX: number;
  /** Top of the giant bar above the horizon, in frame heights. */
  readonly rise: number;
  readonly pitch: number;
  readonly plug: readonly [number, number];
  /** Heading of the plug at rest, radians from the frame's right toward the horizon. */
  readonly plugHeading: number;
  readonly anchor: readonly [number, number];
}

const LANDSCAPE = 1.05;

const WIDE: Shot = {
  key: "wide", span: 0.62, height: 0.143, distance: 0.96, boxSlope: 0.06, sunSlope: 0.1, boxX: 0.66, horizon: 0.56,
  stemsX: 0.7, rise: 0.43, pitch: 0, plug: [0.46, 0.86], plugHeading: 0.95, anchor: [-0.1, 0.9],
};
const TALL: Shot = {
  key: "tall", span: 0.6, height: 0.1, distance: 1.38, boxSlope: 0.05, sunSlope: 0.017, boxX: 0.62, horizon: 0.72,
  stemsX: 0.5, rise: 0.178, pitch: 0, plug: [0.28, 0.9], plugHeading: 0.42, anchor: [-0.95, 0.97],
};
const NIGHT_WIDE: Shot = {
  key: "night-wide", span: 0.72, height: 0.34, distance: 3, boxSlope: 0, sunSlope: 0, boxX: 0.5, horizon: 0.64,
  stemsX: 0.5, rise: 0.56, pitch: 0.2, plug: [0, 2], plugHeading: 0, anchor: [0, 2],
};
const NIGHT_TALL: Shot = {
  ...NIGHT_WIDE, key: "night-tall", span: 0.9, horizon: 0.6, rise: 0.26, pitch: 0.12,
};

export function shotFor(view: "field" | "night", aspect: number): Shot {
  const wide = aspect >= LANDSCAPE;
  if (view === "night") return wide ? NIGHT_WIDE : NIGHT_TALL;
  return wide ? WIDE : TALL;
}
