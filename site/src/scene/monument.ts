import { type BufferGeometry, GLSL3, Group, type IUniform, Mesh, PlaneGeometry, RawShaderMaterial, Vector4 } from "three";
import { Shape, type Tint } from "./geometry.ts";
import { FINISH, HEAD, NOISE, WORLD } from "./glsl.ts";

/** The stems stand this far away; everything about them is laid out in slopes, so only haze depends on it. */
export const STEM_DISTANCE = 3000;

const SKY_VERT = /* glsl */ `
in vec3 position;
uniform mat4 uRay;   // clip space to world direction
out vec3 vDir;
void main() {
  vec4 a = uRay * vec4(position.xy, 1.0, 1.0);
  vDir = a.xyz / a.w;
  gl_Position = vec4(position.xy, 1.0, 1.0);
}
`;

const SKY_FRAG = /* glsl */ `
${HEAD}
in vec3 vDir;
layout(location = 0) out vec4 outColor;
${NOISE}
${WORLD}
${FINISH}
void main() {
  vec3 d = normalize(vDir);
  float ahead = max(-d.z, 0.02);
  vec2 s = d.xy / ahead;
  vec3 c = skyHaze(s);

  // Stars high up only, on a grid of directions.
  vec2 g = vec2(atan(d.x, -d.z), asin(clamp(d.y, -1.0, 1.0))) * mix(62.0, 78.0, uNight);
  vec2 cell = floor(g);
  vec2 r = hash2(ivec2(cell) + 4096);
  vec2 r2 = hash2(ivec2(cell) + 9001);
  float px = uStep * mix(62.0, 78.0, uNight);
  float dist = length(g - cell - 0.2 - r * 0.6) / px;
  float mag = pow(r2.x, 7.0);
  float star = exp(-dist * dist * mix(1.9, 0.75, mag)) * mag * step(0.45, r2.y);
  float high = mix(smoothstep(0.20, 0.42, s.y) * 0.30, smoothstep(0.03, 0.34, s.y), uNight);
  c += star * high * vec3(0.62, 0.80, 0.95) * (1.0 - 0.75 * clamp(uBar * exp(-sdBar(s) / uMon.z * 1.4), 0.0, 1.0));

  c = bathe(c, veil(s));
  outColor = vec4(finish(c), 1.0);
}
`;

/** Half the distance between the stems' axes, in the mark's units. */
const STEM_X = 45;
/** From the mark's middle to a dot's inner and outer cap centre, in the mark's units. */
const DOT_IN = 40;
export const DOT_OUT = 50;

/** Where the inner cap centres are: apart at rest, past the middle once the dots are one bar. */
export function reachOf(merge: number): number { return DOT_IN - 48 * merge; }

const STEM_VERT = /* glsl */ `
#define STEM_X ${STEM_X}.0
#define DOT_IN ${DOT_IN}.0
in vec3 position;
in vec3 normal;
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;
uniform vec3 uCam;
uniform float uBarPart;
uniform vec4 uTube;
out vec3 vPos;
out vec3 vNor;
out vec3 vWorld;
void main() {
  float side = sign(position.x);
  vPos = position;
  // The dots stretch by their inner caps, which end up inside each other's body.
  if (uBarPart > 0.5 && abs(position.x) < STEM_X) vPos.x -= side * (DOT_IN - uTube.y);
  vNor = normalize(mat3(modelMatrix) * normal);
  vec4 w = modelMatrix * vec4(vPos, 1.0);
  // Depth runs along the line of sight through each part's axis: no side ever shows, and both stems keep the
  // mark's outline wherever the frame puts them.
  vec3 axis = (modelMatrix * vec4(side * STEM_X * mix(1.0, clamp(uTube.y / DOT_IN, 0.0, 1.0), uBarPart), 0.0, 0.0, 1.0)).xyz;
  w.x += (axis.x - uCam.x) / (axis.z - uCam.z) * (w.z - axis.z);
  vWorld = w.xyz;
  gl_Position = projectionMatrix * viewMatrix * w;
}
`;

// Model space is the brand mark's: one unit per icon unit, y up from the foot of the stems, x = 0 between them.
const STEM_FRAG = /* glsl */ `
${HEAD}
in vec3 vPos;
in vec3 vNor;
in vec3 vWorld;
layout(location = 0) out vec4 outColor;
uniform vec2 uClimb;    // height reached 0..1, strength
uniform float uBarPart; // 1 for the bar
uniform vec4 uTube;     // heat of the dots, their inner cap centres from the middle, light, flood
uniform float uSeam;    // opacity of the bar between the dots, for cross-fades without motion
${NOISE}
${WORLD}
${FINISH}
void main() {
  vec3 n = normalize(vNor);
  vec3 v = vWorld - uCam;
  vec2 s = v.xy / max(-v.z, 1.0);
  vec3 air = skyHaze(s);
  float y = vPos.y / 100.0;
  vec3 c;
  float haze;
  if (uBarPart < 0.5) {
    // Stems: pale mineral, one side turned from the afterglow.
    float face = clamp(0.5 + 0.5 * dot(n, normalize(vec3(0.75, 0.25, 0.6))), 0.0, 1.0);
    vec3 cold = mix(vec3(0.040, 0.108, 0.145), vec3(0.150, 0.275, 0.335), face * face);
    cold *= mix(1.0, 0.22, uNight);
    cold *= (1.0 - 0.2 * uHush) * (0.93 + 0.07 * gnoise(vec2(vPos.x * 0.03, vPos.y * 0.22 + 3.0)));
    // Light falls from the bar down the faces, as in the mark: warm at the top, snow white, then cool.
    float drop = clamp((100.0 - vPos.y) / 100.0, 0.0, 1.2);
    float lit = uTube.z * smoothstep(0.0, 0.30, uTube.w * 5.0 - drop * 0.8);
    vec3 warm = mix(vec3(1.0, 0.80, 0.52) * 1.75, vec3(0.95, 0.84, 0.68) * 1.05, smoothstep(0.0, 0.38, drop));
    warm = mix(warm, vec3(0.66, 0.52, 0.38) * 0.78, smoothstep(0.25, 1.0, drop));
    warm *= 1.0 - 0.55 * uNight * smoothstep(0.1, 0.9, drop);
    warm *= mix(0.62, 1.0, face) + 0.5 * smoothstep(0.3, 1.0, n.y);
    warm *= mix(vec3(1.0, 0.55, 0.22), vec3(1.0), smoothstep(0.1, 0.9, lit));
    c = mix(cold, warm, clamp(lit, 0.0, 1.0)) + warm * max(lit - 1.0, 0.0);
    // The pulse climbing inside.
    float head = uClimb.x;
    float below = head - y;
    float core = exp(-pow((abs(abs(vPos.x) - 45.0)) / 13.0, 2.0));
    float rise = smoothstep(-0.02, 0.03, below) * (0.20 + 1.6 * exp(-max(below, 0.0) * 5.0));
    rise += 0.25 * exp(-abs(below) * 14.0);
    c += uClimb.y * rise * (0.25 + 0.75 * core) * WARM * 0.9;
    // Kilometres of air: thick at the foot, thin at the top.
    float drift = gnoise(vec2(vPos.x * 0.016 + uTime * 0.004 + vPos.z * 0.01, vPos.y * 0.06)) * 0.6 + gnoise(vec2(vPos.x * 0.05 - uTime * 0.006, vPos.y * 0.15 + 9.0)) * 0.3;
    haze = 0.24 + 0.76 * exp(-max(y - 0.10 + drift * 0.10, 0.0) * 3.4);
    haze = clamp(haze - uNight * 0.20 * smoothstep(0.15, 0.6, y), 0.0, 1.0);
    c = mix(c, air, haze);
    c = bathe(c, veil(s) * mix(0.45, 1.0, haze));
  } else {
    // Two dots of dark glass, one over each stem, that light, stretch and become one bar.
    float rim = pow(1.0 - abs(dot(n, normalize(-v))), 2.0);
    float top = clamp(n.y, 0.0, 1.0);
    vec3 cold = vec3(0.010, 0.033, 0.046) + vec3(0.10, 0.20, 0.25) * (top * top * 0.8 + rim * 0.25);
    // Against the night sky dark glass would vanish; there it catches a little light instead, like the stems.
    cold = mix(cold, vec3(0.0165, 0.0365, 0.0460) + vec3(0.024, 0.055, 0.070) * (top * top * 0.6 + rim * 0.35), uNight);
    haze = mix(0.24, 0.20, uNight);
    c = mix(cold, air, haze);
    float x = abs(vPos.x);
    // The rims facing each other melt away just before they touch.
    float inner = max(uTube.y - x, 0.0) * smoothstep(6.0, 30.0, uTube.y);
    float mid = length(vec2(max(max(x - ${DOT_OUT}.0, inner), 0.0), vPos.y - 139.0)) / 17.0;
    // Weak light is ember red-orange, full light runs white in the middle.
    float heat = uTube.x;
    vec3 fire = mix(CORE * 2.6, AMBER * 1.15, smoothstep(0.30, 0.95, mid)) * (0.75 + 0.35 * uTube.z);
    fire = mix(vec3(0.62, 0.17, 0.012), fire, smoothstep(0.25, 1.0, heat)) * smoothstep(0.0, 0.5, heat);
    c = mix(c, fire, smoothstep(0.0, 0.35, heat));
    if (uSeam < 1.0) {
      // Seen from below the body's curve would skew the dots, so their outline is taken as it appears.
      vec2 q = abs(s - uMon.xy);
      float apart = length(vec2(max(uMon.z * ${(DOT_IN / DOT_OUT).toFixed(3)} - q.x, 0.0), q.y)) - uMon.w;
      c = mix(c, bathe(air, veil(s)), (1.0 - uSeam) * smoothstep(-0.5, 0.5, apart / max(fwidth(apart), 1e-7)));
    }
  }
  outColor = vec4(finish(c), 1.0);
}
`;

const PLAIN: Tint = [1, 1, 1, 0];

export interface MonumentUniforms {
  [name: string]: IUniform;
  uClimb: IUniform;
  uTube: IUniform<Vector4>;
  uSeam: IUniform<number>;
}

export class Monument {
  readonly group = new Group();
  readonly sky: Mesh;
  readonly uniforms: MonumentUniforms;
  private readonly materials: RawShaderMaterial[];
  private readonly geometries: BufferGeometry[];

  constructor(world: Record<string, IUniform>, ray: IUniform) {
    this.uniforms = { uClimb: { value: [0, 0] }, uTube: { value: new Vector4() }, uSeam: { value: 1 } };
    const skyMaterial = new RawShaderMaterial({
      glslVersion: GLSL3, vertexShader: SKY_VERT, fragmentShader: SKY_FRAG, depthWrite: false,
      uniforms: { ...world, uRay: ray },
    });
    this.sky = new Mesh(new PlaneGeometry(2, 2), skyMaterial);
    this.sky.frustumCulled = false;
    // Last of the opaque passes: only pixels no snow or stem covers are shaded.
    this.sky.renderOrder = 10;
    const part = (bar: number): RawShaderMaterial => new RawShaderMaterial({
      glslVersion: GLSL3, vertexShader: STEM_VERT, fragmentShader: STEM_FRAG,
      uniforms: { ...world, ...this.uniforms, uBarPart: { value: bar } },
    });
    const upright = (a: number, b: number, c: number): readonly [number, number, number] => [a, b, c];
    const shift = (x: number, y: number) => (g: BufferGeometry): BufferGeometry => g.translate(x, y, 0);
    const stem = (): BufferGeometry => new Shape().slab(44, 112, 34, 6, 2.5, PLAIN, upright, 6, 4).build();
    const left = shift(-STEM_X, 44)(stem());
    const right = shift(STEM_X, 44)(stem());
    const bar = new Shape();
    for (const x of [-STEM_X, STEM_X]) bar.slab(44, 34, 34, 17, 16.9, PLAIN, upright, 14, 12, x);
    const dots = shift(0, 139)(bar.build());
    const stemMaterial = part(0);
    const barMaterial = part(1);
    for (const [g, m] of [[left, stemMaterial], [right, stemMaterial], [dots, barMaterial]] as const) {
      const mesh = new Mesh(g, m);
      mesh.frustumCulled = false;
      mesh.renderOrder = 5;
      this.group.add(mesh);
    }
    this.materials = [skyMaterial, stemMaterial, barMaterial];
    this.geometries = [this.sky.geometry as BufferGeometry, left, right, dots];
  }

  dispose(): void {
    for (const m of this.materials) m.dispose();
    for (const g of this.geometries) g.dispose();
  }
}
