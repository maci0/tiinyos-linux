import { AdditiveBlending, BufferAttribute, BufferGeometry, GLSL3, type IUniform, Points, RawShaderMaterial } from "three";
import { FINISH, HEAD, NOISE, WORLD } from "./glsl.ts";
import { BOX_LIGHT } from "./snow.ts";

const VERT = /* glsl */ `
${HEAD}
in vec4 aSeed;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;
uniform vec4 uView;       // slope bounds of the frame: left, right, bottom, top
uniform vec2 uFrame;
uniform float uGust;      // metres of air pushed toward the camera
uniform float uFocus;
out vec3 vColor;
out float vAlpha;
${NOISE}
${WORLD}
${BOX_LIGHT}
void main() {
  float depth = 0.42 / (1.0 - pow(aSeed.z, 0.55) * 0.975);
  // Slower when near the ground haze, a slow sway each flake keeps to itself.
  vec3 wind = vec3(0.055, -0.115 * (0.65 + 0.7 * aSeed.w), 0.0) * uTime;
  wind.x += 0.020 * sin(uTime * (0.5 + aSeed.w) + aSeed.x * 40.0);
  wind.x += uGust * 0.25 * (aSeed.x - 0.5);
  wind.y += uGust * 0.16 * aSeed.w;
  depth = max(depth - uGust * 0.35 * depth, 0.30);
  vec2 size = vec2(uView.y - uView.x, uView.w - uView.z) * 1.15;
  vec2 s = fract(aSeed.xy + wind.xy / depth / size) * size + uView.xz - size * 0.065;
  vec3 world = vec3(uCam.x + s.x * depth, uCam.y + s.y * depth, uCam.z - depth);
  gl_Position = projectionMatrix * viewMatrix * vec4(world, 1.0);

  float grain = mix(0.0005, 0.0011, aSeed.w * aSeed.w);
  float blur = abs(1.0 / depth - 1.0 / uFocus) * 0.0010;
  float px = uFrame.y / 900.0;
  float r = (grain / depth + blur) / uStep * px;
  float drawn = max(r * 1.25, 1.1);
  gl_PointSize = 2.0 * drawn + 1.0;
  float ground = smoothstep(0.0, 0.05, world.y);
  vAlpha = ground * min(1.0, 1.6 * r * r / (drawn * drawn)) * mix(1.0, 0.10, clamp(blur / (grain / depth + blur), 0.0, 1.0)) * mix(0.60, 0.34, aSeed.z);

  float g = sdBar(s) / uMon.z;
  // Fewer lights where the page sets its text, away from the bar.
  vAlpha *= mix(0.45, 1.0, exp(-g * 0.45));
  vColor = mix(vec3(0.26, 0.42, 0.50), vec3(0.05, 0.095, 0.12), uNight);
  vColor += uBar * (WARM * (0.95 / (1.0 + g * g * 3.5)) + CORE * 0.9 * exp(-g * 3.5));
  vColor += ledLight(world, vec3(0.0, 0.0, -1.0)) * 0.9;
}
`;

const FRAG = /* glsl */ `
${HEAD}
in vec3 vColor;
in float vAlpha;
layout(location = 0) out vec4 outColor;
${FINISH}
void main() {
  vec2 p = gl_PointCoord * 2.0 - 1.0;
  float d = dot(p, p);
  float a = exp(-d * 2.6) * (1.0 - d) * 1.25 * vAlpha;
  if (a < 0.004) discard;
  outColor = vec4(finish(vColor), a);
}
`;

export function snowfall(count: number, uniforms: Record<string, IUniform>): Points<BufferGeometry, RawShaderMaterial> {
  // mulberry32 with a fixed seed, so stills and video repeat exactly.
  let state = 0x9e3779b9;
  const seed = Float32Array.from({ length: count * 4 }, () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), state | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  });
  const g = new BufferGeometry();
  g.setAttribute("aSeed", new BufferAttribute(seed, 4));
  g.setDrawRange(0, count);
  const material = new RawShaderMaterial({
    glslVersion: GLSL3, vertexShader: VERT, fragmentShader: FRAG, uniforms,
    transparent: true, depthWrite: false, blending: AdditiveBlending,
  });
  const points = new Points(g, material);
  points.frustumCulled = false;
  points.renderOrder = 20;
  return points;
}
