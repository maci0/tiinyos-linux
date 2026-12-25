import {
  BufferAttribute, BufferGeometry, GLSL3, HalfFloatType, type IUniform, LinearFilter, LinearMipmapLinearFilter, Mesh,
  NearestFilter, OrthographicCamera, PlaneGeometry, RawShaderMaterial, RepeatWrapping, RGBAFormat, FloatType, Scene, Vector2, Vector4,
  WebGLRenderTarget, type WebGLRenderer,
} from "three";
import { HEAD, NOISE } from "./glsl.ts";
import type { Shot } from "./layout.ts";
import { finish } from "./slices.ts";

/** Nearest depth the baked snow covers, as a fraction of the camera distance to the box. */
const NEAR = 0.26;
/** Extra lateral slope baked beyond the frame, so small resizes and camera moves need no new bake. */
const SIDE_MARGIN = 0.12;
const PATCH = 160;
/** Strips the height is baked in, so a slow GPU can show other things in between. */
const STRIPS = 6;

/**
 * Bake coordinates: u is the lateral slope from the camera's home position, v = 1 - sqrt(near / depth).
 * One texel then covers about one pixel from the foreground to the horizon.
 */
const WARP = /* glsl */ `
uniform vec2 uHome;    // world x, z of the camera home position
uniform vec4 uWarp;    // near depth, lateral slope at u = 0, lateral slope range, camera home height
vec2 warpToWorld(vec2 uv) {
  float k = 1.0 - uv.y;
  float depth = uWarp.x / (k * k);
  return uHome + depth * vec2(uWarp.y + uv.x * uWarp.z, -1.0);
}
vec2 worldToWarp(vec2 p) {
  float depth = max(uHome.y - p.y, uWarp.x * 0.5);
  return vec2(((p.x - uHome.x) / depth - uWarp.y) / uWarp.z, 1.0 - sqrt(uWarp.x / depth));
}
`;

const QUAD_VERT = /* glsl */ `
in vec3 position;
out vec2 vUv;
void main() { vUv = position.xy * 0.5 + 0.5; gl_Position = vec4(position.xy, 0.0, 1.0); }
`;

/**
 * Snow height in metres: wind-carved ridges from 5 cm to 300 m, crusts that broke off in ledges, ripples,
 * the drift around the box and one line of small tracks. Stored as a coarse and a fine part, because a
 * half float alone is too coarse for smooth normals.
 */
const HEIGHT_FRAG = /* glsl */ `
${HEAD}
in vec2 vUv;
layout(location = 0) out vec4 outColor;
uniform vec4 uPatch;     // centre x, z and size of a local patch; size 0 bakes the whole field
uniform vec2 uOrigin;    // offset of this view in the noise field
uniform float uProps;    // 1 where the box and the tracks are
uniform mat3 uBoxPlan;   // world x, z to box plan coordinates
${WARP}
${NOISE}

const mat2 WIND = mat2(0.940, -0.342, 0.342, 0.940);

/**
 * One scale of sastrugi: long tongues lying along the wind, a slow back and a steep face cut on the near side.
 * Every ridge has its own strength along its length, so crests come and go.
 */
float carve(vec2 q, float lam, float seed) {
  vec2 s = q / lam;
  float bend = gnoise(s * vec2(0.16, 0.42) + seed) * 1.15 + gnoise(s * vec2(0.45, 0.9) + seed * 1.7) * 0.34;
  float t = s.y + bend + 0.10 * gnoise(s * vec2(1.3, 2.6) + seed * 2.3);
  float id = floor(t);
  float f = t - id;
  vec2 r = hash2(ivec2(int(id), int(seed * 10.0)));
  float strength = smoothstep(-0.30, 0.55, gnoise(vec2(s.x * 0.23 + r.x * 60.0, id * 5.17 + seed)));
  float crest = 0.70 + 0.14 * r.y;
  float back = f / crest;
  float face = (f - crest) / (1.0 - crest);
  float shape = f < crest ? back * back * (1.35 - 0.35 * back) : (1.0 - face) * (1.0 - face) * (1.0 + 1.2 * face);
  return shape * strength;
}

float sdSeg(vec2 p, vec2 a, vec2 b) {
  vec2 d = b - a;
  return length(p - a - d * clamp(dot(p - a, d) / dot(d, d), 0.0, 1.0));
}

float tracks(vec2 p) {
  // From the right edge of the near snow, past the back of the box, away toward the stems.
  vec2 a = vec2(0.42, 0.10), dir = normalize(vec2(-0.24, -1.0));
  vec2 side = vec2(-dir.y, dir.x);
  vec2 l = vec2(dot(p - a, dir), dot(p - a, side));
  l.y += 0.035 * sin(l.x * 2.3) + 0.018 * sin(l.x * 5.1 + 1.0);
  if (l.x < -0.6 || l.x > 14.0 || abs(l.y) > 0.09) return 0.0;
  float stride = 0.062;
  float id = floor(l.x / stride);
  float foot = mod(id, 2.0) * 2.0 - 1.0;
  vec2 c = vec2((id + 0.5) * stride, foot * 0.013) + (hash2(ivec2(int(id), 77)) - 0.5) * vec2(0.012, 0.006);
  vec2 q = l - c;
  q.y *= foot;
  float d = sdSeg(q, vec2(-0.006, 0.0), vec2(0.012, 0.0));
  d = min(d, sdSeg(q, vec2(-0.005, 0.0), vec2(0.008, 0.008)));
  d = min(d, sdSeg(q, vec2(-0.005, 0.0), vec2(0.008, -0.008)));
  return -0.0026 * smoothstep(0.0052, 0.0008, d);
}

float height(vec2 p, float px) {
  vec2 q = WIND * (p + uOrigin);
  float away = length(p - uHome);
  float h = 0.0;
  float lam = 420.0;
  for (int i = 0; i < 12; i++) {
    float keep = smoothstep(2.5, 7.0, lam / px);
    if (keep <= 0.0) break;
    // Waves longer than the viewing distance would bury the camera, so they grow in with distance.
    float far = smoothstep(0.5, 5.0, away / lam);
    float amp = lam * mix(0.070, 0.0055, smoothstep(0.4, 8.0, lam));
    h += keep * far * amp * (carve(q, lam, float(i) * 3.7 + 1.3) - 0.22);
    lam *= 0.47;
  }
  // Slow swell, and the skin: faint wind ripples and scoured patches.
  h += 0.010 * gnoise(q / vec2(1.9, 0.8) + 2.0) * smoothstep(0.2, 1.2, away);
  float near = 1.0 - smoothstep(4.0, 16.0, away);
  float skin = gnoise(q / vec2(0.55, 0.21) + 5.0);
  h += near * 0.0016 * gnoise(q / vec2(0.16, 0.045)) * smoothstep(-0.2, 0.5, skin);
  h += near * 0.00055 * gnoise(vec2(q.x / 0.022 + gnoise(q / 0.09) * 0.9, q.y / 0.10)) * smoothstep(0.0, 0.5, -skin);

  if (uProps > 0.5) {
    vec2 b = (uBoxPlan * vec3(p, 1.0)).xy;
    vec2 e = abs(b) - vec2(0.071, 0.040) + 0.012;
    float d = length(max(e, 0.0)) + min(max(e.x, e.y), 0.0) - 0.012;
    float calm = 1.0 - smoothstep(0.015, 0.17, d);
    h = mix(h, h * 0.30, calm);
    // Snow piled on the sheltered right rear corner, a shallow scour at the left where the port is.
    float shelter = smoothstep(0.0, 0.12, b.x - b.y * 0.9);
    float wob = 0.75 + 0.45 * gnoise(p / 0.045 + 3.0) + 0.2 * gnoise(p / 0.018);
    float bank = exp(-pow(max(d, 0.0) / 0.040, 1.35));
    h += bank * (0.0030 + 0.0215 * shelter * wob);
    h -= 0.0030 * exp(-pow((d - 0.006) / 0.012, 2.0)) * (1.0 - shelter) * wob;
    h += tracks(p);
  }
  return h;
}

void main() {
  vec2 p; float px;
  if (uPatch.z > 0.0) {
    p = uPatch.xy + (vUv - 0.5) * uPatch.z;
    px = uPatch.z / ${PATCH}.0 * 0.6;
  } else {
    p = warpToWorld(vUv);
    vec2 g = fwidth(p);
    px = min(max(g.x, 1e-4), max(g.y, 1e-4)) * 0.55 + max(g.x, g.y) * 0.25;
  }
  float h = height(p, px);
  float coarse = floor(h * 32.0) / 32.0;
  outColor = vec4(coarse, h - coarse, 0.0, 1.0);
}
`;

/** Surface slopes, how high the relief stands toward the giant bar (for shadows), and sky occlusion. */
const RELIEF_FRAG = /* glsl */ `
${HEAD}
in vec2 vUv;
layout(location = 0) out vec4 outColor;
uniform sampler2D uHeight;
uniform vec2 uTexel;
uniform float uSunSlope;
${WARP}
float at(vec2 uv) { vec4 t = texture(uHeight, uv); return t.x + t.y; }
void main() {
  float k = 1.0 - vUv.y;
  float depth = uWarp.x / (k * k);
  float slope = uWarp.y + vUv.x * uWarp.z;
  float h = at(vUv);
  float hu = (at(vUv + vec2(uTexel.x, 0.0)) - at(vUv - vec2(uTexel.x, 0.0))) / (2.0 * uTexel.x * uWarp.z);
  float hv = (at(vUv + vec2(0.0, uTexel.y)) - at(vUv - vec2(0.0, uTexel.y))) / (2.0 * uTexel.y);
  float gx = hu / depth;
  float gz = slope * gx - hv * k * k * k / (2.0 * uWarp.x);

  vec2 p = warpToWorld(vUv);
  float rise = -1.0;
  float s = depth * 0.0035;
  for (int i = 0; i < 26; i++) {
    vec2 uv = worldToWarp(p + s * vec2(uSunSlope, -1.0));
    if (uv.x < 0.0 || uv.x > 1.0 || uv.y > 0.985) break;
    rise = max(rise, (at(uv) - h) / s);
    s *= 1.27;
  }
  float open = 0.0;
  for (int i = 0; i < 12; i++) {
    float a = float(i) * 2.39996;
    float r = depth * (i < 6 ? 0.010 : 0.034);
    vec2 uv = clamp(worldToWarp(p + r * vec2(cos(a), sin(a))), 0.0, 1.0);
    open += clamp((at(uv) - h) / r, -0.05, 0.9);
  }
  outColor = vec4(gx, gz, rise, exp(-2.6 * max(open / 12.0, 0.0)));
}
`;

const GRAIN_SIZE = 256;

/** Tiling slopes of clumped snow grains (x, y, centred on 0.5) and loose specks (z). */
const GRAIN_FRAG = /* glsl */ `
${HEAD}
in vec2 vUv;
layout(location = 0) out vec4 outColor;
${NOISE.replace("hash2(ivec2 p) {", "hash2(ivec2 p) { p &= PERIOD - 1;").replace("float gdot", "\nfloat gdot")}
void main() {
  vec2 e = vec2(1.0 / ${GRAIN_SIZE}.0, 0.0);
  outColor = vec4(0.5);
  vec2 g = vec2(0.0);
  float amp = 1.0;
  for (int i = 0; i < 3; i++) {
    PERIOD = 24 << i;
    float k = float(PERIOD);
    g += amp * vec2(gnoise((vUv + e.xy) * k) - gnoise((vUv - e.xy) * k), gnoise((vUv + e.yx) * k) - gnoise((vUv - e.yx) * k)) / (2.0 * e.x * k);
    amp *= 0.8;
  }
  PERIOD = 1024;
  vec2 speck = hash2(ivec2(gl_FragCoord.xy));
  outColor = vec4(clamp(0.5 + g * 0.22, 0.0, 1.0), 0.5 * (speck.x + speck.y), 1.0);
}
`.replace("uvec2 pcg", "int PERIOD = 1;\nuvec2 pcg");

export const TERRAIN_LOOKUP = /* glsl */ `
uniform sampler2D uHeight;
uniform sampler2D uRelief;
${WARP}
`;

export interface TerrainUniforms {
  [name: string]: IUniform;
  uHeight: IUniform;
  uRelief: IUniform;
  uGrain: IUniform;
  uHome: IUniform<Vector2>;
  uWarp: IUniform<Vector4>;
}

interface Baking {
  uPatch: IUniform<Vector4>;
  uOrigin: IUniform<Vector2>;
  uProps: IUniform<number>;
  uBoxPlan: IUniform<readonly number[]>;
}

export interface FieldPlacement {
  readonly boxPlan: readonly number[];
  readonly patchX: number;
  readonly patchZ: number;
  readonly patchSize: number;
}

/** The baked snow of one view. */
export class Terrain {
  readonly uniforms: TerrainUniforms;
  /** Empty until the first bake. */
  readonly geometry = new BufferGeometry();
  private readonly height: WebGLRenderTarget;
  private readonly relief: WebGLRenderTarget;
  private readonly grain: WebGLRenderTarget;
  private readonly heightMaterial: RawShaderMaterial;
  private readonly baking: Baking;
  private readonly reliefMaterial: RawShaderMaterial;
  private readonly grainMaterial: RawShaderMaterial;
  private readonly quad = new Mesh(new PlaneGeometry(2, 2));
  private readonly stage = new Scene();
  private readonly eye = new OrthographicCamera(-1, 1, 1, -1, 0, 1);
  /** Snow height over the patch, and the same smoothed over a few centimetres. */
  private ground = new Float32Array(0);
  private bed = new Float32Array(0);
  private placement: FieldPlacement | null = null;
  private left = 0;
  private right = 0;
  private key = "";
  /** Passes of the present bake still to run. */
  private rest: Iterator<void> | null = null;

  constructor(private readonly renderer: WebGLRenderer, size: readonly [number, number], private readonly grid: readonly [number, number]) {
    const [w, h] = size;
    this.height = new WebGLRenderTarget(w, h, {
      type: HalfFloatType, format: RGBAFormat, depthBuffer: false, minFilter: LinearFilter, magFilter: LinearFilter,
    });
    this.relief = new WebGLRenderTarget(w, h, {
      type: HalfFloatType, format: RGBAFormat, depthBuffer: false, generateMipmaps: true,
      minFilter: LinearMipmapLinearFilter, magFilter: LinearFilter,
    });
    this.grain = new WebGLRenderTarget(GRAIN_SIZE, GRAIN_SIZE, {
      format: RGBAFormat, depthBuffer: false, generateMipmaps: true, wrapS: RepeatWrapping, wrapT: RepeatWrapping,
      minFilter: LinearMipmapLinearFilter, magFilter: LinearFilter, anisotropy: 4,
    });
    this.uniforms = {
      uHeight: { value: this.height.texture },
      uRelief: { value: this.relief.texture },
      uGrain: { value: this.grain.texture },
      uHome: { value: new Vector2() },
      uWarp: { value: new Vector4() },
    };
    const shared = { uHome: this.uniforms.uHome, uWarp: this.uniforms.uWarp };
    this.baking = {
      uPatch: { value: new Vector4() }, uOrigin: { value: new Vector2() }, uProps: { value: 0 },
      uBoxPlan: { value: [1, 0, 0, 0, 1, 0, 0, 0, 1] },
    };
    this.heightMaterial = new RawShaderMaterial({
      glslVersion: GLSL3, vertexShader: QUAD_VERT, fragmentShader: HEIGHT_FRAG, depthTest: false, depthWrite: false,
      uniforms: { ...shared, ...this.baking },
    });
    this.reliefMaterial = new RawShaderMaterial({
      glslVersion: GLSL3, vertexShader: QUAD_VERT, fragmentShader: RELIEF_FRAG, depthTest: false, depthWrite: false,
      uniforms: { ...shared, uHeight: this.uniforms.uHeight, uTexel: { value: new Vector2(1 / w, 1 / h) }, uSunSlope: { value: 0 } },
    });
    this.grainMaterial = new RawShaderMaterial({
      glslVersion: GLSL3, vertexShader: QUAD_VERT, fragmentShader: GRAIN_FRAG, depthTest: false, depthWrite: false,
    });
    this.quad.frustumCulled = false;
    this.stage.add(this.quad);
  }

  /** The materials baking needs, to compile ahead. */
  get materials(): readonly RawShaderMaterial[] { return [this.heightMaterial, this.reliefMaterial, this.grainMaterial]; }

  /** Bakes the field for a shot unless the current bake already covers it. */
  cover(shot: Shot, home: Vector2, left: number, right: number, placement: FieldPlacement | null): void {
    if (this.frame(shot, home, left, right, placement)) {
      if (placement !== null) {
        const target = this.drawPatch(placement);
        const out = patchBuffer(target);
        this.renderer.readRenderTargetPixels(target, 0, 0, PATCH, PATCH, out);
        this.survey(target, out);
      }
      this.rest = this.passes();
    }
    if (this.rest !== null) finish(this.rest);
    this.rest = null;
  }

  /** The same without blocking: waits for the GPU between passes. cover() may cut in and finish the rest. */
  async prepare(shot: Shot, home: Vector2, left: number, right: number, placement: FieldPlacement | null): Promise<void> {
    if (!this.frame(shot, home, left, right, placement)) return;
    if (placement !== null) {
      const target = this.drawPatch(placement);
      const out = patchBuffer(target);
      await this.renderer.readRenderTargetPixelsAsync(target, 0, 0, PATCH, PATCH, out);
      this.survey(target, out);
    }
    const work = this.passes();
    this.rest = work;
    const pixel = new Uint16Array(4);
    while (this.rest === work && work.next().done !== true) {
      await this.renderer.readRenderTargetPixelsAsync(this.height, 0, 0, 1, 1, pixel);
    }
    if (this.rest === work) this.rest = null;
  }

  /** Drops the bake, for example after a lost context, which empties render targets. */
  forget(): void {
    this.key = "";
    this.rest = null;
  }

  /** Points the bake at a shot; false when the present one already covers it. */
  private frame(shot: Shot, home: Vector2, left: number, right: number, placement: FieldPlacement | null): boolean {
    if (this.key === shot.key && left >= this.left && right <= this.right) return false;
    this.key = shot.key;
    this.left = left - SIDE_MARGIN;
    this.right = right + SIDE_MARGIN;
    this.placement = placement;
    this.uniforms.uHome.value.copy(home);
    this.uniforms.uWarp.value.set(NEAR * shot.distance, this.left, this.right - this.left, shot.height);
    const sun = this.reliefMaterial.uniforms.uSunSlope;
    if (sun !== undefined) sun.value = shot.sunSlope;
    const { uOrigin, uProps, uBoxPlan } = this.baking;
    uProps.value = placement === null ? 0 : 1;
    uOrigin.value.set(placement === null ? 214 : 0, placement === null ? -1830 : 0);
    if (placement !== null) uBoxPlan.value = placement.boxPlan;
    return true;
  }

  private *passes(): Generator<void, void> {
    this.baking.uPatch.value.set(0, 0, 0, 0);
    const { height } = this;
    height.scissorTest = true;
    for (let i = 0; i < STRIPS; i++) {
      const from = Math.round((height.height * i) / STRIPS);
      height.scissor.set(0, from, height.width, Math.round((height.height * (i + 1)) / STRIPS) - from);
      this.draw(this.heightMaterial, height);
      yield;
    }
    if (this.geometry.index === null) yield* fillGrid(this.geometry, this.grid[0], this.grid[1]);
    this.draw(this.reliefMaterial, this.relief);
    yield;
    this.draw(this.grainMaterial, this.grain);
  }

  /** Snow height, bilinear, from the patch read back at bake time. */
  heightAt(x: number, z: number): number { return this.sample(this.ground, x, z); }

  /** The height a stiff cable follows: it bridges small bumps. */
  bedAt(x: number, z: number): number { return Math.max(this.sample(this.bed, x, z), this.heightAt(x, z) - 0.0012); }

  private sample(map: Float32Array, x: number, z: number): number {
    const p = this.placement;
    if (p === null) return 0;
    const u = Math.min(Math.max(((x - p.patchX) / p.patchSize + 0.5) * PATCH - 0.5, 0), PATCH - 1.001);
    const v = Math.min(Math.max(((z - p.patchZ) / p.patchSize + 0.5) * PATCH - 0.5, 0), PATCH - 1.001);
    const k = Math.floor(v) * PATCH + Math.floor(u);
    const fu = u % 1;
    const fv = v % 1;
    const near = (map[k] ?? 0) * (1 - fu) + (map[k + 1] ?? 0) * fu;
    const far = (map[k + PATCH] ?? 0) * (1 - fu) + (map[k + PATCH + 1] ?? 0) * fu;
    return near * (1 - fv) + far * fv;
  }

  dispose(): void {
    this.rest = null;
    this.height.dispose();
    this.relief.dispose();
    this.grain.dispose();
    this.grainMaterial.dispose();
    this.heightMaterial.dispose();
    this.reliefMaterial.dispose();
    this.quad.geometry.dispose();
    this.geometry.dispose();
  }

  /** Renders the heights around the box on their own, for the CPU to read. */
  private drawPatch(placement: FieldPlacement): WebGLRenderTarget {
    const target = new WebGLRenderTarget(PATCH, PATCH, {
      type: this.renderer.extensions.has("EXT_color_buffer_float") ? FloatType : HalfFloatType,
      format: RGBAFormat, depthBuffer: false, minFilter: NearestFilter, magFilter: NearestFilter,
    });
    this.baking.uPatch.value.set(placement.patchX, placement.patchZ, placement.patchSize, 0);
    this.draw(this.heightMaterial, target);
    return target;
  }

  /** Takes over the heights read from a patch, which is no longer needed then. */
  private survey(target: WebGLRenderTarget, out: Float32Array | Uint16Array): void {
    target.dispose();
    const at = (i: number): number => (out instanceof Uint16Array ? fromHalf(out[i] ?? 0) : (out[i] ?? 0));
    this.ground = Float32Array.from({ length: PATCH * PATCH }, (_, i) => at(i * 4) + at(i * 4 + 1));
    this.bed = blur(blur(this.ground, 1), PATCH);
  }

  private draw(material: RawShaderMaterial, target: WebGLRenderTarget): void {
    this.quad.material = material;
    this.renderer.setRenderTarget(target);
    this.renderer.render(this.stage, this.eye);
    this.renderer.setRenderTarget(null);
  }
}

function patchBuffer(target: WebGLRenderTarget): Float32Array | Uint16Array {
  const length = PATCH * PATCH * 4;
  return target.texture.type === FloatType ? new Float32Array(length) : new Uint16Array(length);
}

/** Two box passes along one axis of the patch. */
function blur(map: Float32Array, stride: number): Float32Array<ArrayBuffer> {
  const reach = 3;
  let from = Float32Array.from(map);
  for (let pass = 0; pass < 2; pass++) {
    const out = new Float32Array(from.length);
    for (let i = 0; i < from.length; i++) {
      const along = stride === 1 ? i % PATCH : Math.floor(i / PATCH);
      let sum = 0;
      for (let k = -reach; k <= reach; k++) sum += from[i + (Math.min(Math.max(along + k, 0), PATCH - 1) - along) * stride] ?? 0;
      out[i] = sum / (reach * 2 + 1);
    }
    from = out;
  }
  return from;
}

function fromHalf(h: number): number {
  const sign = h & 0x8000 ? -1 : 1;
  const exp = (h >> 10) & 31;
  const frac = h & 1023;
  return exp === 0 ? sign * frac * 2 ** -24 : sign * (1 + frac / 1024) * 2 ** (exp - 15);
}

/** A grid in bake coordinates, nearest rows first so hidden slopes fail the depth test early. */
function* fillGrid(g: BufferGeometry, cols: number, rows: number): Generator<void, void> {
  const uv = new Float32Array((cols + 1) * (rows + 1) * 2);
  const index = new Uint32Array(cols * rows * 6);
  let k = 0;
  let n = 0;
  for (let j = 0; j <= rows; j++) {
    for (let i = 0; i <= cols; i++) {
      uv[k++] = i / cols;
      uv[k++] = (j / rows) * 0.9905;
      if (j === rows || i === cols) continue;
      const a = j * (cols + 1) + i;
      const b = a + cols + 1;
      index[n++] = a; index[n++] = a + 1; index[n++] = b;
      index[n++] = b; index[n++] = a + 1; index[n++] = b + 1;
    }
    if (j % 120 === 119) yield;
  }
  g.setAttribute("aUv", new BufferAttribute(uv, 2));
  g.setIndex(new BufferAttribute(index, 1));
}
