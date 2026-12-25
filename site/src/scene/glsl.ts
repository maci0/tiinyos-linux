/** Integer hashes, so every GPU bakes the same snowfield and the posters line up with the live frame. */
export const NOISE = /* glsl */ `
uvec2 pcg(uvec2 v) {
  v = v * 1664525u + 1013904223u;
  v.x += v.y * 1664525u; v.y += v.x * 1664525u;
  v ^= v >> 16u;
  v.x += v.y * 1664525u; v.y += v.x * 1664525u;
  v ^= v >> 16u;
  return v;
}
vec2 hash2(ivec2 p) { return vec2(pcg(uvec2(p))) * (1.0 / 4294967295.0); }
float gdot(ivec2 i, vec2 f) { return dot(hash2(i) * 2.0 - 1.0, f); }
float gnoise(vec2 p) {
  vec2 fl = floor(p);
  ivec2 i = ivec2(fl);
  vec2 f = p - fl;
  vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  return 1.45 * mix(
    mix(gdot(i, f), gdot(i + ivec2(1, 0), f - vec2(1, 0)), u.x),
    mix(gdot(i + ivec2(0, 1), f - vec2(0, 1)), gdot(i + ivec2(1, 1), f - vec2(1, 1)), u.x), u.y);
}
`;

export const HEAD = /* glsl */ `
precision highp float;
precision highp int;
precision highp sampler2D;
`;

/**
 * The shared world: sky, haze, the giant bar's light and the display transform.
 * Directions are written as slopes (x, y) / -z, because the stems stand along -z.
 */
export const WORLD = /* glsl */ `
uniform vec3 uCam;
uniform vec4 uMon;    // giant bar in slopes: centre x, centre y, half length, radius
uniform float uNight;
uniform float uBar;   // light of the giant bar, 0 to about 1.5 at ignition
uniform float uHush;  // how far the dusk holds its breath before the bar strikes
uniform float uTime;
uniform float uGap;   // from the bar's middle to the inner cap centre of either dot, as a slope; 0 once they are one
uniform float uStep;  // slope covered by one design pixel (frame height / 900)

const vec3 AMBER = vec3(1.0, 0.434, 0.042);   // --light
const vec3 CORE = vec3(1.0, 0.896, 0.716);    // --light-core
const vec3 WARM = vec3(1.0, 0.60, 0.235);     // the light once snow has scattered it

/** Distance to the bar, or to its two dots while they are apart. */
float sdBar(vec2 s) {
  vec2 q = abs(s - uMon.xy);
  q.x -= clamp(q.x, uGap, uMon.z);
  return max(length(q) - uMon.w, 0.0);
}

/** Slope of the bar's light as the snow is shaded: lower than it hangs, for long shadows. */
float sunRise() { return clamp(uMon.y * 0.66, 0.135, 0.18); }

vec3 skyBase(vec2 s) {
  float e = max(s.y, 0.0);
  float a = s.x - uMon.x;
  // The afterglow and the lit haze keep their size relative to the stems.
  float wide = a * a / (uMon.z * uMon.z);
  float high = e / uMon.y;
  vec3 low = mix(vec3(0.026, 0.092, 0.132), vec3(0.0085, 0.034, 0.053), uNight);
  vec3 mid = mix(vec3(0.0145, 0.060, 0.090), vec3(0.0030, 0.0135, 0.0225), uNight);
  vec3 top = mix(vec3(0.0042, 0.0205, 0.0330), vec3(0.0009, 0.0042, 0.0078), uNight);
  vec3 c = mix(low, mid, 1.0 - exp(-e * 7.0));
  c = mix(c, top, smoothstep(0.02, 0.46, e));
  float side = exp(-wide * mix(0.16, 0.05, uNight));
  c += side * exp(-high * 2.0) * mix(vec3(0.115, 0.245, 0.300), vec3(0.006, 0.022, 0.032), uNight) * (1.0 - 0.72 * min(uBar, 1.0));
  c *= 1.0 - 0.24 * uHush;
  // Once lit, the bar's light also hangs in the low haze and outshines the dusk there.
  float glow = uBar * exp(-high * mix(2.7, 3.4, uNight)) * exp(-wide * mix(0.28, 0.20, uNight));
  return c * (1.0 - 0.62 * min(glow, 1.0)) + glow * mix(vec3(0.740, 0.340, 0.085), vec3(0.190, 0.098, 0.036), uNight);
}

/** The sky with uneven ice haze lying on the horizon. Needs NOISE. */
vec3 skyHaze(vec2 s) {
  float wisp = gnoise(vec2(s.x * 5.0 + uTime * 0.0012, s.y * 34.0)) * 0.5 + gnoise(vec2(s.x * 13.0 - uTime * 0.002, s.y * 70.0)) * 0.25;
  return skyBase(s) * (1.0 + 0.11 * wisp * exp(-abs(s.y) * 9.0));
}

/** Light of the giant bar scattered by the air between it and the eye. */
vec3 veil(vec2 s) {
  float g = sdBar(s) / uMon.z;
  float near = exp(-g * 5.2);
  float wide = 1.0 / (1.0 + g * g * 6.5);
  return uBar * (AMBER * near * 0.56 + vec3(1.0, 0.43, 0.13) * wide * wide * 0.052);
}

/** Adds the scattered light, which also outshines what lies behind it. */
vec3 bathe(vec3 c, vec3 air) { return c * (1.0 - 0.6 * min(air.r * 2.0, 1.0)) + air; }
`;

/** Soft shoulder, sRGB and a dither that hides banding in the dark sky. Fragment shaders only. */
export const FINISH = /* glsl */ `
vec3 finish(vec3 c) {
  c = max(c, 0.0);
  // The shoulder works on the brightest channel, so amber stays amber, then lets very bright light go pale.
  float m = max(max(c.r, c.g), max(c.b, 1e-4));
  float t = min(m, 0.55) + 0.45 * (1.0 - exp(-max(m - 0.55, 0.0) / 0.45));
  c = mix(c * (t / m), vec3(t), 0.55 * smoothstep(1.2, 5.0, m));
  c = mix(c * 12.92, 1.055 * pow(max(c, 1e-5), vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c));
  float n = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
  return c + (n - 0.5) / 255.0;
}
`;
