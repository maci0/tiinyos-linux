import { GLSL3, type IUniform, Mesh, RawShaderMaterial } from "three";
import { FINISH, HEAD, NOISE, WORLD } from "./glsl.ts";
import { type Terrain, TERRAIN_LOOKUP } from "./terrain.ts";

const VERT = /* glsl */ `
precision highp sampler2D;
in vec2 aUv;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;
// Centroid: far rows are hundreds of metres apart, and samples off the triangle would land behind the camera.
centroid out vec2 vUv;
centroid out vec3 vWorld;
${TERRAIN_LOOKUP}
void main() {
  vUv = aUv;
  vec2 p = warpToWorld(aUv);
  vec4 h = textureLod(uHeight, aUv, 0.0);
  vWorld = vec3(p.x, h.x + h.y, p.y);
  gl_Position = projectionMatrix * viewMatrix * vec4(vWorld, 1.0);
}
`;

/** How the box and its LED light or shade a point of snow. Box space is metres, centred on the box. */
export const BOX_LIGHT = /* glsl */ `
uniform mat4 uBoxInv;
uniform vec3 uBoxHalf;
uniform float uLed;
const vec3 LED_AT = vec3(0.0, 0.0022, 0.040);
const float LED_HALF = 0.021;

vec3 ledLight(vec3 world, vec3 n) {
  vec3 p = (uBoxInv * vec4(world, 1.0)).xyz;
  vec3 q = LED_AT; q.x = clamp(p.x, -LED_HALF, LED_HALF);
  vec3 d = q - p;
  float r2 = dot(d, d);
  float r = sqrt(r2);
  vec3 l = d / r;
  float front = smoothstep(-0.12, 0.7, -l.z);
  float lam = clamp((dot(mat3(uBoxInv) * n, l) + 0.35) / 1.35, 0.0, 1.0);
  float e = front * lam * 0.00125 / (r2 + 0.00022);
  float bleed = front * 0.05 * exp(-r * 21.0);
  return uLed * (WARM * e + AMBER * bleed);
}

/** 1 in the open, 0 behind the box, for light from direction l; w widens the penumbra. */
float boxShadow(vec3 world, vec3 l, float w) {
  vec3 ro = (uBoxInv * vec4(world, 1.0)).xyz;
  vec3 rd = mat3(uBoxInv) * l;
  vec3 m = 1.0 / (rd + vec3(1e-5));
  vec3 n = m * ro;
  vec3 k = abs(m) * (uBoxHalf - 0.003);
  vec3 t1 = -n - k, t2 = -n + k;
  float tN = max(max(t1.x, t1.y), t1.z);
  float tF = min(min(t2.x, t2.y), t2.z);
  if (tF < 0.0) return 1.0;
  float t = max(tN > tF ? 0.5 * (tN + tF) : tN, 0.0);
  float gap = (tN - tF) / max(length(m) * 0.35, 0.5);
  return smoothstep(-0.0015 - w * t * 0.4, 0.0015 + w * t, gap);
}
`;

const FRAG = /* glsl */ `
${HEAD}
centroid in vec2 vUv;
centroid in vec3 vWorld;
layout(location = 0) out vec4 outColor;
uniform vec4 uPulse;       // position, strength, trail
uniform float uFlood;
uniform float uBoxSlope;
uniform float uProps;
uniform float uFlat;       // how much the lowest rows fade to plain snow
uniform vec2 uFrame;       // drawing buffer size
uniform sampler2D uContact;
uniform vec4 uContactRect; // min x, min z, size x, size z
uniform sampler2D uGrain;
${NOISE}
${WORLD}
${FINISH}
${TERRAIN_LOOKUP}
${BOX_LIGHT}

/** One crystal per cell of a screen-like grid fixed to the snow, lit when its facet mirrors h. */
float glint(vec2 c, float cell, vec3 h, float open) {
  vec2 g = c / cell;
  vec2 fl = floor(g);
  uvec2 raw = pcg(uvec2(ivec2(fl)));
  vec2 r = vec2(raw & 0xffffu) / 65535.0;
  vec2 o = (g - fl - 0.2 - r * 0.6) * cell / max(uStep * 0.62, 0.72 * uStep * 900.0 / uFrame.y);
  float near = dot(o, o);
  if (near > 7.0) return 0.0;
  float spot = exp(-near);
  vec2 t = vec2(raw >> 16u) / 65535.0;
  vec3 n = normalize(vec3((t.x - 0.5) * open, 1.0, (t.y - 0.5) * open));
  float a = dot(n, h);
  return spot * smoothstep(0.988, 0.9995, a) * (0.35 + 1.6 * r.x * r.y);
}

void main() {
  float depth = max(uHome.y - vWorld.z, 0.01);
  float slope = (vWorld.x - uHome.x) / depth;
  vec3 toEye = uCam - vWorld;
  float dist = length(toEye);
  vec3 v = toEye / dist;
  vec2 s = -toEye.xy / max(toEye.z, 0.01);

  float low = uFlat * smoothstep(0.13, 0.0, gl_FragCoord.y / uFrame.y);
  vec4 r = texture(uRelief, vUv, low * 4.0);
  vec2 g = r.xy;
  float grainy = 1.0 - smoothstep(0.8, 5.0, dist);
  vec2 g1 = texture(uGrain, vWorld.xz * 5.3).xy - 0.5;
  vec2 g2 = texture(uGrain, vWorld.zx * 17.9 + 0.31).xy - 0.5;
  g += (g1 * 0.13 + g2.yx * 0.20) * grainy;
  g *= 1.0 - low * 0.8;
  vec3 n = normalize(vec3(-g.x, 1.0, -g.y));
  float ao = mix(r.w, 1.0, low * 0.7);

  float contact = 0.0, cableShade = 1.0;
  float box = 1.0, boxAo = 1.0;
  vec3 led = vec3(0.0);
  float rise = sunRise();
  vec3 sun = normalize(vec3(uMon.x, rise, -1.0));
  if (uProps > 0.5) {
    vec2 cuv = (vWorld.xz - uContactRect.xy) / uContactRect.zw;
    if (all(greaterThan(cuv, vec2(0.0))) && all(lessThan(cuv, vec2(1.0)))) {
      contact = textureLod(uContact, cuv, 2.6).x * 0.62 + textureLod(uContact, cuv, 4.2).x * 0.7;
      cableShade = 1.0 - textureLod(uContact, cuv, 1.1).y;
    }
    vec3 bp = (uBoxInv * vec4(vWorld, 1.0)).xyz;
    vec3 e = abs(bp) - uBoxHalf;
    float bd = length(max(e, 0.0));
    if (bd < 0.6) {
      boxAo = 1.0 - 0.62 * exp(-bd * 55.0) - 0.20 * exp(-bd * 14.0);
      box = boxShadow(vWorld + n * 0.001, sun, 0.10);
      if (uLed > 0.0) led = ledLight(vWorld, n);
    }
  }
  float shut = clamp(1.0 - contact, 0.0, 1.0) * boxAo;

  // Blue hour: open sky above, a paler band where the sun went down.
  vec3 key = normalize(vec3(uMon.x + 0.12, 0.34, -1.0));
  float kd = clamp((dot(n, key) + 0.10) / 1.10, 0.0, 1.0);
  float ks = smoothstep(-0.10, 0.16, 0.30 - r.z);
  vec3 dusk = vec3(0.034, 0.088, 0.125) * (0.45 + 0.55 * n.y) * ao * mix(0.4, 1.0, shut);
  float lane = exp(-(s.x - uMon.x) * (s.x - uMon.x) / 0.16);
  dusk += mix(vec3(0.330, 0.590, 0.700), vec3(0.560, 0.840, 0.950), lane) * kd * mix(0.18, 1.0, ks) * mix(0.55, 1.0, ao) * mix(0.45, 1.0, shut);
  // Light that entered the snow leaves blue, mostly out of hollows and shaded faces.
  dusk += vec3(0.002, 0.030, 0.058) * (1.0 - ks) * (1.2 - ao);
  // The pale band mirrored at a grazing angle.
  float sheen = pow(1.0 - clamp(dot(n, v), 0.0, 1.0), 6.0);
  dusk += sheen * lane * ks * vec3(0.040, 0.075, 0.090);
  dusk *= mix(vec3(1.0), vec3(0.095, 0.145, 0.180), uNight) * (1.0 - 0.24 * uHush);
  // Individual grains, as brightness, on the picture plane of the camera's home so they stay round.
  vec2 grid = vec2(slope, (uWarp.w - vWorld.y) / depth);
  float grit = 1.0 + (texture(uGrain, mat2(0.80, 0.60, -0.60, 0.80) * grid / (uStep * 300.0)).z - 0.5) * 0.26 * (1.0 - low) * (1.0 - smoothstep(1.0, 6.0, dist));
  vec3 c = dusk * vec3(0.93, 0.96, 0.98) * grit;

  // The giant bar, once its light has crossed the field.
  float near = 1.0 / (1.0 + depth * 0.9);
  float reach = smoothstep(near * 1.5 - 0.20, near * 1.5 + 0.04, uFlood);
  // Brightest in the lane below the bar; the far left stays quiet for the page's text.
  float side = (s.x - uMon.x) / 0.42;
  float power = uBar * reach * (0.34 + 0.66 * exp(-side * side));
  // At night the near field stays dark enough for the footer's text.
  power *= mix(1.0, 0.85 * exp(-max(-s.y, 0.0) * 33.0), uNight);
  if (power > 0.001) {
    float lit = smoothstep(-0.030, 0.050, rise - r.z);
    float shade = lit * box * cableShade;
    float nd = dot(n, sun);
    vec3 wrap = clamp((nd + vec3(0.16, 0.09, 0.04)) / vec3(1.16, 1.09, 1.04), 0.0, 1.0);
    vec3 through = mix(vec3(1.0, 0.42, 0.16), vec3(1.0), shade);
    float ahead = pow(clamp(dot(-v, sun), 0.0, 1.0), 10.0);
    c *= mix(1.0, mix(0.68, 0.34, shade), min(uBar * reach, 1.0) * (1.0 - uNight));
    vec3 gold = mix(vec3(1.0, 0.56, 0.17), vec3(1.0, 0.78, 0.44), smoothstep(0.1, 0.6, nd));
    gold = mix(gold, vec3(1.0, 0.82, 0.58), uNight);
    c += power * gold * wrap * through * shade * mix(0.6, 1.0, ao) * (2.05 + 1.2 * ahead) * grit;
    c += power * vec3(0.018, 0.012, 0.010) * ao * shut;
  }

  if (uProps > 0.5) {
    c += led * mix(0.25, 1.0, clamp(1.0 - contact, 0.0, 1.0)) * mix(0.55, 1.0, ao);

    // The pulse and what it leaves: light under the snow, brightest where the cover is thin.
    float at = 1.0 - (uHome.y / depth);
    if (at > -0.06 && uPulse.y + uPulse.z > 0.001) {
      float k = clamp(at, 0.0, 1.0);
      float path = mix(uBoxSlope, uMon.x, k) + 0.030 * sin(k * 9.5) * (1.0 - k) * k * 2.6;
      float off = abs(slope - path);
      float w = mix(0.0150, 0.0035, k);
      float line = exp(-off * off / (w * w));
      float wide = exp(-off / (w * 4.2));
      float cover = clamp(0.55 + 2.2 * r.z + 0.4 * ao, 0.25, 1.3);
      float d = uPulse.x - at;
      float tail = d > 0.0 ? exp(-d * 6.5) : exp(d * 75.0);
      float head = exp(-d * d / 0.0022);
      float start = smoothstep(-0.06, 0.01, at);
      vec3 inner = mix(AMBER, CORE, clamp(line * (tail * 0.6 + head), 0.0, 1.0));
      c += start * uPulse.y * (inner * line * cover * (tail * 1.1 + head * 1.4) + AMBER * wide * (tail * 0.35 + head * 0.55));
      float passed = smoothstep(-0.01, 0.05, d);
      c += start * uPulse.z * passed * AMBER * (line * cover * 0.32 + wide * 0.07);
    }
  }

  // Crystals.
  float open = 1.0 - low;
  if (dist < 40.0 && open > 0.01) {
    float sparse = 1.0 - smoothstep(4.0, 40.0, dist);
    vec3 hk = normalize(v + key);
    float cool = glint(grid, uStep * 9.0, hk, 1.6) * 0.55 + glint(grid + 3.1, uStep * 5.0, hk, 2.2) * 0.30;
    c += cool * sparse * ks * mix(1.0, 0.35, uNight) * vec3(0.55, 0.78, 0.88) * open;
  }
  if (power > 0.001 && open > 0.01) {
    vec3 hs = normalize(v + sun);
    float hot = glint(grid + 7.7, uStep * 6.5, hs, 1.5) + 0.7 * glint(grid + 1.3, uStep * 4.0, hs, 1.9) + 1.6 * glint(grid + 4.9, uStep * 21.0, hs, 0.9);
    c += hot * power * box * cableShade * smoothstep(-0.06, 0.02, rise - r.z) * vec3(1.0, 0.84, 0.56) * 2.6 * open;
  }

  // Drifting ice haze hugs the ground: by the eye's angle to the horizon, so the far field melts into the sky.
  float dip = max(-s.y, 0.0) / (900.0 * uStep);
  float haze = 0.0;
  if (dip < 0.25) {
    float bank = gnoise(vec2(s.x * 3.0 + uTime * 0.012, dip * 30.0)) * 0.5 + 0.5;
    haze = clamp(exp(-dip * mix(26.0, 18.0, bank)) + 0.10 * exp(-dip * 7.0), 0.0, 1.0);
    // A bank of mist over the far left keeps that part of the field quiet behind the page's text.
    float left = smoothstep(0.07, 0.21, uMon.x - s.x) * uFlat;
    haze = max(haze, left * 0.94 * exp(-pow(dip / mix(0.072, 0.092, bank), 5.0)));
    c = mix(c, skyBase(vec2(s.x, 0.0)), haze);
  }
  c = bathe(c, veil(s) * mix(0.30, 1.0, haze));

  if (uFlat > 0.0) c = mix(c, mix(vec3(0.44, 0.61, 0.69), vec3(0.80, 0.70, 0.56), min(power, 1.0) * 0.6), low * 0.55);
  outColor = vec4(finish(c), 1.0);
}
`;

export function snowMesh(terrain: Terrain, uniforms: Record<string, IUniform>): Mesh<Terrain["geometry"], RawShaderMaterial> {
  const material = new RawShaderMaterial({
    glslVersion: GLSL3, vertexShader: VERT, fragmentShader: FRAG, uniforms: { ...uniforms, ...terrain.uniforms },
  });
  const mesh = new Mesh(terrain.geometry, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 1;
  return mesh;
}
