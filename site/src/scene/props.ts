import { type BufferGeometry, Euler, GLSL3, type IUniform, Matrix4, Mesh, Quaternion, RawShaderMaterial, Vector3 } from "three";
import { Shape, type Tint } from "./geometry.ts";
import { FINISH, HEAD, NOISE, WORLD } from "./glsl.ts";
import { BOX_LIGHT } from "./snow.ts";
import { TERRAIN_LOOKUP } from "./terrain.ts";

export const BOX_HALF = new Vector3(0.071, 0.0125, 0.04);
const BOX_YAW = 0.50;
const BOX_POSE = new Matrix4().compose(
  new Vector3(0, 0.0140, 0),
  new Quaternion().setFromEuler(new Euler(0.10, BOX_YAW, -0.040, "YXZ")),
  new Vector3(1, 1, 1),
);

/** Centre of the port opening and the direction it faces, in box space. */
const PORT = new Vector3(-BOX_HALF.x, 0.0012, 0.004);

export const PLUG = {
  /** Metal shell, moulded body and strain relief along the plug's axis, metres. */
  shell: 0.0098, body: 0.031, boot: 0.019,
  /** The plug counts as this thick when it rests on the snow. */
  radius: 0.0052,
  cable: 0.0031,
};
export const PLUG_LENGTH = PLUG.shell + PLUG.body + PLUG.boot;

const INK: Tint = [0.038, 0.058, 0.068, 0];
const RUBBER: Tint = [0.022, 0.030, 0.035, 0];
const STEEL: Tint = [0.52, 0.56, 0.58, 1];
const VOID: Tint = [0.002, 0.003, 0.004, 0];

const VERT = /* glsl */ `
in vec3 position;
in vec3 normal;
#ifdef TINTED
in vec4 aTint;
#endif
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;
out vec3 vLocal;
out vec3 vLocalNormal;
out vec3 vNor;
out vec3 vWorld;
out vec4 vTint;
void main() {
  vLocal = position;
  vLocalNormal = normal;
  vNor = mat3(modelMatrix) * normal;
#ifdef TINTED
  vTint = aTint;
#else
  vTint = vec4(${RUBBER.map((x) => x.toFixed(4)).join(", ")});
#endif
  vec4 w = modelMatrix * vec4(position, 1.0);
  vWorld = w.xyz;
  gl_Position = projectionMatrix * viewMatrix * w;
}
`;

const FRAG = /* glsl */ `
${HEAD}
in vec3 vLocal;
in vec3 vLocalNormal;
in vec3 vNor;
in vec3 vWorld;
in vec4 vTint;
layout(location = 0) out vec4 outColor;
uniform float uFlood;
#ifdef BOX
const float SHEEN = 0.75;
#else
const float SHEEN = 0.30;
#endif
${NOISE}
${WORLD}
${FINISH}
${TERRAIN_LOOKUP}
${BOX_LIGHT}

float pill(vec2 p, float half_, float r) { p.x -= clamp(p.x, -half_ + r, half_ - r); return length(p) - r; }

/** What a satin surface sees along r: sky, lit snow, and the giant bar smeared by roughness. */
vec3 around(vec3 r, float rough, float power) {
  float flatLen = max(length(r.xz), 1e-3);
  float el = r.y / flatLen;
  float az = r.z < -0.05 ? r.x / -r.z : sign(r.x) * 4.0;
  vec3 up = skyBase(vec2(az, max(el, 0.0) + rough * 0.12));
  vec3 snow = mix(vec3(0.150, 0.255, 0.310) * mix(1.0, 0.1, uNight), vec3(0.50, 0.36, 0.22), clamp(power, 0.0, 1.0) * 0.55);
  vec3 c = mix(snow, up, smoothstep(-0.12 - rough * 0.35, 0.05 + rough * 0.25, el));
  float g = sdBar(vec2(az, el));
  float w = 0.030 + rough * 0.17;
  float ahead = smoothstep(0.0, -0.3, r.z);
  return c + ahead * uBar * (CORE * exp(-g * g / (w * w)) * 0.10 / w + WARM * exp(-g / (w * 3.0)) * 0.10);
}

void main() {
  vec3 n = normalize(vNor);
  vec3 v = normalize(uCam - vWorld);
  vec3 sun = normalize(vec3(uMon.x, sunRise(), -1.0));
  vec3 albedo = vTint.rgb;
  float metal = vTint.a;
  float rough = mix(0.55, 0.28, metal);
  vec3 glow = vec3(0.0);
  float frost = 0.0;
  float inset = 1.0;

  vec2 huv = worldToWarp(vWorld.xz);
  vec4 ht = texture(uHeight, huv);
  float above = vWorld.y - ht.x - ht.y;

#ifdef BOX
  vec3 p = vLocal;
  // The top is very slightly domed, so reflections slide across it instead of filling it.
  n = normalize(n + mat3(transpose(uBoxInv)) * vec3(p.x * 1.1, 0.0, p.z * 1.9) * smoothstep(0.7, 1.0, vLocalNormal.y));
  float px = length(fwidth(p));
  // One seam around the slab.
  float side = 1.0 - abs(vLocalNormal.y);
  float seam = smoothstep(px * 0.75 + 0.00022, 0.00018, abs(p.y + 0.0048)) * side;
  inset *= 1.0 - 0.72 * seam;
  n = normalize(n + vec3(0.0, 0.25, 0.0) * smoothstep(0.0011, 0.0004, abs(p.y + 0.0056)) * side);

  // Mineral finish: a very fine tooth, no pattern.
  float tooth = gnoise(p.xz * 900.0 + p.y * 700.0);
  albedo *= 1.0 + 0.10 * tooth * smoothstep(0.0012, 0.0003, px);

  if (vLocalNormal.z > 0.5) {
    float d = pill(p.xy - LED_AT.xy, LED_HALF, 0.00155);
    float lens = smoothstep(px * 0.6, -px * 0.6, d);
    float rim = smoothstep(px * 0.8 + 0.0004, 0.0, abs(d)) * (1.0 - lens);
    inset *= 1.0 - 0.5 * rim;
    albedo = mix(albedo, vec3(0.0016, 0.0030, 0.0036), lens);
    rough = mix(rough, 0.16, lens);
    float along = 1.0 - 0.25 * pow(abs(p.x) / LED_HALF, 4.0);
    float core = smoothstep(0.0, -0.0011, d);
    glow += uLed * lens * mix(AMBER * 1.3, CORE * 1.7, core) * along;
    glow += uLed * (1.0 - lens) * (AMBER * 0.55 * exp(-max(d, 0.0) * 620.0) + AMBER * 0.05 * exp(-max(d, 0.0) * 110.0));
  }
  if (vLocalNormal.x < -0.5) {
    vec2 q = vec2(p.z - 0.004, p.y - 0.0012);
    float d = pill(q, 0.0072, 0.0026);
    float hole = smoothstep(px * 0.5, -px * 0.5, d);
    float ring = smoothstep(0.0009 + px * 0.5, 0.0007, d) * (1.0 - hole);
    vec3 rl = normalize(mat3(uBoxInv) * -v);
    vec2 deep = q + rl.zy / max(rl.x, 0.2) * 0.005;
    float tongue = smoothstep(px, -px, pill(deep, 0.0046, 0.0007)) * hole;
    albedo = mix(albedo, vec3(0.40, 0.44, 0.46), ring);
    metal = mix(metal, 1.0, ring);
    rough = mix(rough, 0.3, ring);
    inset *= 1.0 - 0.97 * hole;
    glow += tongue * vec3(0.012, 0.022, 0.028) * (1.0 - uBar * 0.0);
  }
  // Snow that blew over the sheltered corner and stuck to the edges.
  float up = clamp(n.y, 0.0, 1.0);
  vec2 w = vWorld.xz;
  float drift = gnoise(w / 0.021) * 0.5 + gnoise(w / 0.008 + 5.0) * 0.32 + gnoise(w / 0.003) * 0.2;
  float corner = p.x * 9.0 - p.z * 11.0 - 0.62;
  frost = smoothstep(0.02, 0.34, corner + drift * 0.75) * smoothstep(0.35, 0.85, up);
  float cling = smoothstep(0.0034, 0.0004, above + drift * 0.0022);
  frost = max(frost, cling * 0.92);
  float powder = smoothstep(0.55, 0.9, gnoise(w / 0.0016) * 0.6 + drift * 0.4 + 0.22 * corner) * up;
  frost = max(frost, powder * 0.75);
#endif

  float ao = mix(0.35, 1.0, smoothstep(-0.001, 0.016, above));
  ao = mix(ao, 1.0, clamp(n.y, 0.0, 1.0));
  float power = uBar * smoothstep(0.55, 1.0, uFlood);

  vec3 sky = mix(vec3(0.075, 0.150, 0.190), vec3(0.120, 0.225, 0.275), n.y * 0.5 + 0.5) * mix(1.0, 0.1, uNight);
  vec3 band = vec3(0.30, 0.50, 0.58) * clamp(dot(n, normalize(vec3(uMon.x, 0.34, -1.0))) * 0.8 + 0.2, 0.0, 1.0) * mix(1.0, 0.1, uNight);
  float shade = 1.0;
#ifndef BOX
  shade = boxShadow(vWorld + n * 0.001, sun, 0.08);
#endif
  sky *= 1.0 - 0.24 * uHush;
  band *= 1.0 - 0.24 * uHush;
  vec3 warm = vec3(1.0, 0.62, 0.30) * clamp(dot(n, sun), 0.0, 1.0) * 2.6 * power * shade;
  vec3 diffuse = (sky + band) * ao + warm;
  vec3 led = vec3(0.0);
#ifndef BOX
  led = ledLight(vWorld, n);
#endif
  diffuse += led;

  vec3 r = reflect(-v, n);
  float f0 = mix(0.045, 0.75, metal);
  float fres = f0 + (1.0 - f0) * pow(1.0 - clamp(dot(n, v), 0.0, 1.0), 5.0) * mix(SHEEN, 1.0, metal);
  vec3 spec = around(r, rough, power) * fres * mix(vec3(1.0), albedo * 1.6, metal);
  vec3 c = (albedo * diffuse * (1.0 - metal) + spec * mix(ao, 1.0, 0.3)) * inset;

#ifndef BOX
  // Frost on the rubber catches light along the upper edge.
  float edge = pow(1.0 - clamp(dot(n, v), 0.0, 1.0), 2.5) * smoothstep(0.0, 0.7, n.y) * (1.0 - metal);
  c += edge * (band * 0.16 + vec3(1.0, 0.62, 0.28) * 0.55 * power * shade);
#endif

  vec3 fluff = (sky * 1.25 + band * 1.15) * mix(0.75, 1.0, ao) + warm * 0.55 + vec3(0.05, 0.028, 0.012) * power;
  c = mix(c, fluff, frost);
  c += glow * (1.0 - frost);
  c += veil(vec2(0.35, 0.0) + uMon.xy) * 0.12;
  outColor = vec4(finish(c), 1.0);
}
`;

export function propMaterial(uniforms: Record<string, IUniform>, kind: "box" | "plug" | "cable"): RawShaderMaterial {
  const defines: Record<string, string> = {};
  if (kind === "box") defines.BOX = "1";
  if (kind !== "cable") defines.TINTED = "1";
  return new RawShaderMaterial({ glslVersion: GLSL3, vertexShader: VERT, fragmentShader: FRAG, uniforms, defines });
}

function boxGeometry(): BufferGeometry {
  // The outline lies in plan (x, z) and is extruded along y; (a, b, c) to (a, c, -b) keeps handedness.
  return new Shape().slab(BOX_HALF.x * 2, BOX_HALF.z * 2, BOX_HALF.y * 2, 0.0135, 0.0046, INK, (a, b, c) => [a, c, -b], 14, 8).build();
}

/** The plug points along +x with its tip at the origin. */
function plugGeometry(): BufferGeometry {
  const forward = (a: number, b: number, c: number): readonly [number, number, number] => [c, b, -a];
  const { shell, body, boot } = PLUG;
  const shape = new Shape();
  shape.slab(0.0124, 0.0038, shell, 0.00188, 0.0003, STEEL, forward, 8, 2, -shell / 2);
  shape.slab(0.0106, 0.0021, 0.0004, 0.00104, 0.0001, VOID, forward, 6, 1, 0.0001);
  shape.slab(0.0186, 0.0098, body, 0.0046, 0.0011, RUBBER, forward, 10, 5, -shell - body / 2);
  const from = -shell - body + 0.0006;
  const stations: [number, number, number][] = [[from, 0.0062, 0.0044]];
  const ribs = 5;
  for (let i = 0; i < ribs; i++) {
    const t = i / ribs;
    const x = from - boot * t;
    const pitch = boot / ribs;
    const z = 0.0062 + (PLUG.cable + 0.0007 - 0.0062) * t;
    const y = 0.0044 + (PLUG.cable + 0.0007 - 0.0044) * t;
    stations.push([x - pitch * 0.08, z, y], [x - pitch * 0.58, z * 0.97, y * 0.97], [x - pitch * 0.66, z * 0.80, y * 0.80], [x - pitch * 0.92, z * 0.79, y * 0.79]);
  }
  stations.push([from - boot, PLUG.cable * 1.12, PLUG.cable * 1.12], [from - boot - 0.0002, PLUG.cable * 0.9, PLUG.cable * 0.9]);
  shape.sleeve(stations, RUBBER, 22);
  return shape.build();
}

/** Rigid parts: the box, which gives a little when the plug seats, and the plug. */
export class Props {
  readonly box: Mesh<BufferGeometry, RawShaderMaterial>;
  readonly plug: Mesh<BufferGeometry, RawShaderMaterial>;
  /** Port mouth and the unit direction out of it, world space, at rest. */
  readonly port = PORT.clone().applyMatrix4(BOX_POSE);
  readonly out = new Vector3(-1, 0, 0).transformDirection(BOX_POSE);
  readonly up = new Vector3(0, 1, 0).transformDirection(BOX_POSE);
  readonly boxInverse: IUniform<Matrix4> = { value: new Matrix4().copy(BOX_POSE).invert() };

  constructor(uniforms: Record<string, IUniform>) {
    const shared = { ...uniforms, uBoxInv: this.boxInverse };
    this.box = new Mesh(boxGeometry(), propMaterial(shared, "box"));
    this.plug = new Mesh(plugGeometry(), propMaterial(shared, "plug"));
    for (const m of [this.box, this.plug]) {
      m.frustumCulled = false;
      m.matrixAutoUpdate = false;
      m.renderOrder = 0;
    }
    this.nudge(0);
  }

  /** Column-major matrix taking world x, z to box plan x, z. */
  static plan(): readonly number[] {
    const c = Math.cos(BOX_YAW);
    const s = Math.sin(BOX_YAW);
    return [c, s, 0, -s, c, 0, 0, 0, 1];
  }

  /** Pushes the box along the insertion direction, metres. */
  nudge(depth: number): void {
    this.box.matrix.copy(BOX_POSE).setPosition(
      -this.out.x * depth, (BOX_POSE.elements[13] ?? 0) - this.out.y * depth, -this.out.z * depth,
    );
    this.box.matrixWorldNeedsUpdate = true;
    this.boxInverse.value.copy(this.box.matrix).invert();
  }

  dispose(): void {
    for (const m of [this.box, this.plug]) {
      m.geometry.dispose();
      m.material.dispose();
    }
  }
}
