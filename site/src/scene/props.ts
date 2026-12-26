import { type BufferGeometry, Euler, GLSL3, type IUniform, Matrix4, Mesh, Quaternion, RawShaderMaterial, Vector3 } from "three";
import { Shape, type Tint } from "./geometry.ts";
import { FINISH, HEAD, NOISE, WORLD } from "./glsl.ts";
import { BOX_LIGHT } from "./snow.ts";
import { TERRAIN_LOOKUP } from "./terrain.ts";

/** 142 x 80 x 21.7 mm without the feet, which sit in the snow. Corners are 10 mm. */
export const BOX_HALF = new Vector3(0.071, 0.01085, 0.04);
const CORNER = 0.01;
const BOX_YAW = 0.50;
const BOX_POSE = new Matrix4().compose(
  new Vector3(0, 0.01235, 0),
  new Quaternion().setFromEuler(new Euler(0.16, BOX_YAW, -0.040, "YXZ")),
  new Vector3(1, 1, 1),
);

/** Mouth of the data port, the nearer of the two in this end, in box space. */
const PORT = new Vector3(-BOX_HALF.x, 0, 0.0102);

export const PLUG = {
  /** Metal shell, moulded body and strain relief along the plug's axis, metres. */
  shell: 0.0098, body: 0.031, boot: 0.019,
  /** The plug counts as this thick when it rests on the snow. */
  radius: 0.0052,
  cable: 0.0031,
};
export const PLUG_LENGTH = PLUG.shell + PLUG.body + PLUG.boot;

/** The box shader paints its own parts. */
const BODY: Tint = [0.10, 0.105, 0.112, 1];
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
${NOISE}
${WORLD}
${FINISH}
${TERRAIN_LOOKUP}
${BOX_LIGHT}

float pill(vec2 p, float half_, float r) { p.x -= clamp(p.x, -half_ + r, half_ - r); return length(p) - r; }

#ifdef BOX
/** Distance to a line from a to b. */
float seg(vec2 p, vec2 a, vec2 b) {
  vec2 d = b - a;
  return length(p - a - d * clamp(dot(p - a, d) / dot(d, d), 0.0, 1.0));
}

float roundRect(vec2 p, vec2 half_, float r) {
  vec2 q = abs(p) - half_ + r;
  return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

/** Share of a pixel covered by stripes one unit apart, so fine print fades to grey instead of flickering. */
float stripes(float at, float share) {
  float w = max(fwidth(at), 1e-4);
  vec2 e = at + vec2(0.5, -0.5) * w;
  vec2 area = floor(e) * share + min(fract(e), share);
  return clamp((area.x - area.y) / w, 0.0, 1.0);
}

/** Slanted vent slots between from and to. */
float slots(vec2 q, float from, float to) {
  const float PITCH = 0.0029;
  float x = q.x - q.y * 0.62;
  float mid = (clamp(floor((x - from) / PITCH), 0.0, floor((to - from) / PITCH) - 1.0) + 0.5) * PITCH + from;
  return pill(vec2(q.y, (x - mid) * 0.85), 0.0040, 0.00082);
}

/** The engraved lines of the front panel, in metres from its vented end and its long edge. */
float engraving(vec2 f) {
  float d = abs(roundRect(f - vec2(0.1222, 0.0320), vec2(0.0133, 0.0242), 0.0016));
  d = min(d, seg(f, vec2(0.1065, 0.0080), vec2(0.1065, 0.0330)));
  d = min(d, seg(f, vec2(0.1065, 0.0330), vec2(0.0750, 0.0690)));
  d = min(d, seg(f, vec2(0.1050, 0.0690), vec2(0.0560, 0.0690)));
  d = min(d, seg(f, vec2(0.0560, 0.0690), vec2(0.0530, 0.0735)));
  d = min(d, seg(f, vec2(0.0530, 0.0735), vec2(0.0235, 0.0735)));
  d = min(d, seg(f, vec2(0.0235, 0.0735), vec2(0.0235, 0.0260)));
  d = min(d, seg(f, vec2(0.0075, 0.0400), vec2(0.0400, 0.0070)));
  d = min(d, seg(f, vec2(0.0075, 0.0280), vec2(0.0270, 0.0075)));
  d = min(d, seg(f, vec2(0.0075, 0.0400), vec2(0.0075, 0.0650)));
  return min(d, seg(f, vec2(0.0075, 0.0650), vec2(0.0165, 0.0740)));
}
#endif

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
  float sheen = 0.30;

  vec2 huv = worldToWarp(vWorld.xz);
  vec4 ht = texture(uHeight, huv);
  float above = vWorld.y - ht.x - ht.y;

#ifdef BOX
  vec3 p = vLocal;
  float px = length(fwidth(p));
  float top = smoothstep(0.7, 1.0, vLocalNormal.y);
  float side = 1.0 - smoothstep(0.02, 0.35, abs(vLocalNormal.y));
  mat3 turn = mat3(transpose(uBoxInv));

  // Bead-blasted aluminium, polished where the edges are chamfered.
  float tooth = gnoise(p.xz * 900.0 + p.y * 700.0);
  albedo *= 1.0 + 0.10 * tooth * smoothstep(0.0012, 0.0003, px);
  rough = 0.42;
  float rim = 1.0 - side;
  albedo = mix(albedo * 1.25, vec3(0.62, 0.63, 0.64), rim);
  rough = mix(rough, 0.24, rim);
  metal = mix(0.72, 0.55, rim);
  // The snow lights the lower half of the sides, and the overhanging chamfer shades the top of them.
  inset *= mix(1.0, mix(1.22, 0.86, smoothstep(-uBoxHalf.y, uBoxHalf.y, p.y)), side);

  // The front is one sheet of black glass inside the chamfer.
  float pane = roundRect(p.xz, uBoxHalf.xz - 0.0017, 0.0083);
  float glass = smoothstep(px * 0.5, -px * 0.5, pane) * top;
  if (glass > 0.0) {
    n = normalize(n + turn * vec3(p.x * 0.35, 0.0, p.z * 0.6) * glass);
    vec2 f = vec2(uBoxHalf.x - p.x, uBoxHalf.z - p.z);
    vec3 print = vec3(0.0055, 0.0060, 0.0070);

    // Hatching over the fan, cut to a slanted outline.
    float cut = max(max(0.0270 - f.x, f.x - 0.1045), max(0.0115 - f.y, f.y - 0.0395));
    cut = max(cut, max((0.0555 - f.x - f.y) * 0.7071, (f.x + f.y - 0.1300) * 0.7071));
    float hatch = stripes((f.x + f.y) / 0.0030, 0.42) * smoothstep(px * 0.5, -px * 0.5, cut);
    print = mix(print, vec3(0.225, 0.235, 0.245), hatch);

    // Grooves catch the sky on one wall and lose it on the other.
    float groove = smoothstep(0.00045 + px * 0.6, 0.0001, engraving(f)) * 0.0004 / max(0.0004, px * 0.6);
    print += groove * vec3(0.075, 0.080, 0.086);

    // Raised pill with the microphone and the power button.
    vec2 b = f - vec2(0.1211, 0.0656);
    float oval = pill(b, 0.0138, 0.0078);
    print = mix(print, vec3(0.026, 0.027, 0.029), smoothstep(px * 0.5, -px * 0.5, oval));
    print += vec3(0.09) * smoothstep(0.0004 + px * 0.6, 0.0, abs(oval));
    print = mix(print, vec3(0.0), smoothstep(px * 0.5, -px * 0.5, pill(b + vec2(0.0062, 0.0), 0.0017, 0.0004)));
    float knob = length(p.xz - LED_AT.xz) - LED_RADIUS;
    print += vec3(0.11) * smoothstep(0.0003 + px * 0.6, 0.0, abs(knob));

    // Screws in the corners.
    vec2 c4 = abs(p.xz) - uBoxHalf.xz + 0.0062;
    print += vec3(0.05) * smoothstep(0.0003 + px * 0.6, 0.0, abs(length(c4) - 0.0014));

    float lit = smoothstep(px * 0.6, -px * 0.6, knob);
    float core = exp(-pow(max(knob + LED_RADIUS, 0.0) / (LED_RADIUS * 0.62), 2.0));
    glow += glass * uLed * lit * mix(AMBER * 1.1, CORE * 2.2, core);
    glow += glass * uLed * (1.0 - lit) * (AMBER * 0.60 * exp(-max(knob, 0.0) * 420.0) + AMBER * 0.10 * exp(-max(knob, 0.0) * 90.0));

    albedo = mix(albedo, print, glass);
    metal = mix(metal, 0.0, glass);
    rough = mix(rough, 0.05, glass);
    sheen = mix(sheen, 1.0, glass);
  }

  float hole = 0.0;
  if (abs(vLocalNormal.z) > 0.5) {
    vec2 q = p.xy - vec2(0.0, 0.0010);
    hole = smoothstep(px * 0.5, -px * 0.5, slots(q, -0.036, 0.014));
    // The lower lip of each slot shows its thickness.
    float lip = smoothstep(px * 0.5, -px * 0.5, slots(q - vec2(0.0, 0.0007), -0.036, 0.014));
    inset *= 1.0 + 0.7 * hole * (1.0 - lip);
    hole *= mix(0.55, 1.0, lip);
    // The end cap is plastic, for the antennas, and wraps around the corner.
    float cap = smoothstep(-px * 0.5, px * 0.5, p.x - 0.049) * side;
    albedo = mix(albedo, vec3(0.020, 0.021, 0.023), cap);
    metal *= 1.0 - cap;
    inset *= 1.0 - 0.6 * smoothstep(0.0003 + px * 0.6, 0.0, abs(p.x - 0.049)) * side;
  }
  if (vLocalNormal.x > 0.5) {
    albedo = mix(albedo, vec3(0.020, 0.021, 0.023), side);
    metal *= 1.0 - side;
    hole = smoothstep(px * 0.5, -px * 0.5, slots(p.zy, -0.030, 0.030));
  }
  if (vLocalNormal.x < -0.5) {
    // Two USB-C ports share a knurled recess.
    float dish = pill(p.zy, 0.0208, 0.0068);
    float inside = smoothstep(px * 0.5, -px * 0.5, dish);
    vec2 knurl = p.zy / 0.0009;
    float grip = sin((knurl.x + knurl.y) * 3.1416) * sin((knurl.x - knurl.y) * 3.1416) * smoothstep(0.0008, 0.0002, px);
    albedo = mix(albedo, vec3(0.070, 0.073, 0.078) * (1.0 + 0.5 * grip), inside);
    metal = mix(metal, 0.35, inside);
    rough = mix(rough, 0.55, inside);
    // The upper wall of the recess is in shade; the lower one faces the sky.
    float wall = smoothstep(0.0009 + px * 0.5, 0.0, abs(dish));
    n = normalize(n - vec3(0.0, p.y * 90.0, 0.0) * wall);
    vec2 q = vec2(abs(p.z) - 0.0102, p.y);
    float d = pill(q, 0.0047, 0.00175);
    float mouth = smoothstep(px * 0.5, -px * 0.5, d);
    float shell = smoothstep(0.0006 + px * 0.5, 0.0004, d) * (1.0 - mouth);
    albedo = mix(albedo, vec3(0.40, 0.42, 0.44), shell);
    metal = mix(metal, 1.0, shell);
    rough = mix(rough, 0.3, shell);
    hole = mouth;
    vec3 rl = normalize(mat3(uBoxInv) * -v);
    vec2 deep = q + rl.zy / max(rl.x, 0.2) * 0.004;
    glow += smoothstep(px, -px, pill(deep, 0.0034, 0.0004)) * mouth * vec3(0.012, 0.022, 0.028);
  }
  inset *= 1.0 - 0.97 * hole;
  // Snow that blew over the sheltered corner and stuck to the edges.
  float up = clamp(n.y, 0.0, 1.0);
  vec2 w = vWorld.xz;
  float drift = gnoise(w / 0.021) * 0.5 + gnoise(w / 0.008 + 5.0) * 0.32 + gnoise(w / 0.003) * 0.2;
  float corner = p.x * 9.0 - p.z * 11.0 - 0.80;
  frost = smoothstep(0.02, 0.34, corner + drift * 0.75) * smoothstep(0.35, 0.85, up);
  float cling = smoothstep(0.0034, 0.0004, above + drift * 0.0022);
  frost = max(frost, cling * 0.92);
  float powder = smoothstep(0.55, 0.9, gnoise(w / 0.0016) * 0.6 + drift * 0.4 + 0.22 * corner) * up;
  frost = max(frost, powder * 0.45);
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

  vec3 r = reflect(-v, n);
  float f0 = mix(0.045, 0.75, metal);
  float fres = f0 + (1.0 - f0) * pow(1.0 - clamp(dot(n, v), 0.0, 1.0), 5.0) * mix(sheen, 1.0, metal);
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
  return new Shape().slab(BOX_HALF.x * 2, BOX_HALF.z * 2, BOX_HALF.y * 2, CORNER, 0.0013, BODY, (a, b, c) => [a, c, -b], 14, 8).build();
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
