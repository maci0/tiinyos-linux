import {
  BufferAttribute, BufferGeometry, CustomBlending, DoubleSide, GLSL3, type IUniform, LinearFilter, LinearMipmapLinearFilter,
  MaxEquation, Mesh, OneFactor, OrthographicCamera, RawShaderMaterial, RGBAFormat, Scene, Vector3, Vector4,
  type WebGLRenderer, WebGLRenderTarget,
} from "three";
import { HEAD } from "./glsl.ts";
import { PLUG, type Props, propMaterial } from "./props.ts";
import type { Rope } from "./rope.ts";
import { type Terrain, TERRAIN_LOOKUP } from "./terrain.ts";

const SIDES = 10;
const SPLIT = 3;

/** Flattens the cable and plug onto the snow: straight down for contact (x), away from the giant bar for shadow (y). */
const CONTACT_VERT = /* glsl */ `
precision highp float;
precision highp sampler2D;
in vec3 position;
in vec3 normal;
uniform mat4 modelMatrix;
uniform vec4 uContactRect;
uniform vec4 uMon;
uniform float uCast;
out float vAbove;
${TERRAIN_LOOKUP}
void main() {
  vec4 w = modelMatrix * vec4(position, 1.0);
  vec4 h = textureLod(uHeight, worldToWarp(w.xz), 0.0);
  float above = max(w.y - h.x - h.y, 0.0);
  vAbove = above;
  vec2 p = w.xz + uCast * vec2(-uMon.x, 1.0) * above / clamp(uMon.y * 0.66, 0.135, 0.18);
  gl_Position = vec4((p - uContactRect.xy) / uContactRect.zw * 2.0 - 1.0, 0.0, 1.0);
}
`;

const CONTACT_FRAG = /* glsl */ `
${HEAD}
in float vAbove;
layout(location = 0) out vec4 outColor;
uniform float uCast;
void main() {
  outColor = uCast > 0.5 ? vec4(0.0, exp(-vAbove * 5.0), 0.0, 1.0) : vec4(exp(-vAbove * 45.0), 0.0, 0.0, 1.0);
}
`;

/** The cable's skin and the contact map it shares with the plug. */
export class Cable {
  readonly mesh: Mesh<BufferGeometry, RawShaderMaterial>;
  readonly contact: IUniform;
  readonly rect: IUniform<Vector4> = { value: new Vector4() };
  private readonly target: WebGLRenderTarget;
  private readonly stage = new Scene();
  private readonly eye = new OrthographicCamera(-1, 1, 1, -1, 0, 1);
  private readonly drop: RawShaderMaterial;
  private readonly cast: RawShaderMaterial;
  private readonly plugShadow: Mesh;
  private readonly rings: number;
  private readonly position: Float32Array;
  private readonly normal: Float32Array;
  private readonly line: Vector3[];
  private readonly knots: Vector3[];
  private readonly a = new Vector3();
  private readonly b = new Vector3();

  constructor(uniforms: Record<string, IUniform>, terrain: Terrain, private readonly props: Props, points: number) {
    this.rings = (points - 2) * SPLIT + 2;
    this.line = Array.from({ length: this.rings }, () => new Vector3());
    this.knots = Array.from({ length: points - 1 }, () => new Vector3());
    this.position = new Float32Array(this.rings * SIDES * 3);
    this.normal = new Float32Array(this.rings * SIDES * 3);
    const index: number[] = [];
    for (let j = 0; j < this.rings - 1; j++) {
      for (let i = 0; i < SIDES; i++) {
        const a = j * SIDES + i;
        const b = j * SIDES + ((i + 1) % SIDES);
        index.push(a, a + SIDES, b, b, a + SIDES, b + SIDES);
      }
    }
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(this.position, 3));
    g.setAttribute("normal", new BufferAttribute(this.normal, 3));
    g.setIndex(index);
    this.mesh = new Mesh(g, propMaterial({ ...uniforms, uBoxInv: props.boxInverse }, "cable"));
    this.mesh.frustumCulled = false;
    this.mesh.renderOrder = 0;

    this.target = new WebGLRenderTarget(512, 512, {
      format: RGBAFormat, depthBuffer: false, generateMipmaps: true, minFilter: LinearMipmapLinearFilter, magFilter: LinearFilter,
    });
    this.contact = { value: this.target.texture };
    const flat = (cast: number): RawShaderMaterial => new RawShaderMaterial({
      glslVersion: GLSL3, vertexShader: CONTACT_VERT, fragmentShader: CONTACT_FRAG, side: DoubleSide, depthTest: false, depthWrite: false,
      blending: CustomBlending, blendEquation: MaxEquation, blendSrc: OneFactor, blendDst: OneFactor, transparent: true,
      uniforms: { ...terrain.uniforms, uMon: uniforms.uMon ?? { value: new Vector4() }, uContactRect: this.rect, uCast: { value: cast } },
    });
    this.drop = flat(0);
    this.cast = flat(1);
    this.plugShadow = new Mesh(props.plug.geometry, this.drop);
    this.plugShadow.matrixAutoUpdate = false;
    this.plugShadow.frustumCulled = false;
  }

  /** The materials of the contact map, to compile ahead. */
  get materials(): readonly RawShaderMaterial[] { return [this.drop, this.cast]; }

  /** Skins the rope and refreshes the contact map; only needed when the rope or plug moved. */
  update(rope: Rope, renderer: WebGLRenderer): void {
    this.sample(rope);
    this.skin();
    const old = this.mesh.material;
    this.plugShadow.matrix.copy(this.props.plug.matrix);
    this.plugShadow.matrixWorldNeedsUpdate = true;
    const auto = renderer.autoClear;
    renderer.setRenderTarget(this.target);
    renderer.setClearColor(0x000000, 0);
    renderer.clear();
    renderer.autoClear = false;
    const parent = this.mesh.parent;
    this.stage.add(this.mesh, this.plugShadow);
    this.target.texture.generateMipmaps = false;
    this.mesh.material = this.drop;
    this.plugShadow.material = this.drop;
    renderer.render(this.stage, this.eye);
    this.target.texture.generateMipmaps = true;
    this.mesh.material = this.cast;
    this.plugShadow.material = this.cast;
    renderer.render(this.stage, this.eye);
    renderer.setRenderTarget(null);
    renderer.autoClear = auto;
    this.mesh.material = old;
    parent?.add(this.mesh);
  }

  dispose(): void {
    this.mesh.geometry.dispose();
    this.mesh.material.dispose();
    this.drop.dispose();
    this.cast.dispose();
    this.target.dispose();
  }

  /** A spline through the rope points, softened, that ends inside the strain relief. */
  private sample(rope: Rope): void {
    const end = rope.tail;
    const { knots, line } = this;
    knots.forEach((p, i) => { rope.read(i, p); });
    for (let pass = 0; pass < 2; pass++) {
      const before = this.a.copy(knots[0] ?? this.a);
      for (let i = 1; i < end - 1; i++) {
        const p = knots[i];
        const next = knots[i + 1];
        if (p === undefined || next === undefined) continue;
        this.b.copy(p);
        p.multiplyScalar(2).add(before).add(next).multiplyScalar(0.25);
        before.copy(this.b);
      }
    }
    const at = (i: number): Vector3 => knots[Math.min(Math.max(i, 0), end)] ?? this.a;
    let k = 0;
    for (let i = 0; i < end; i++) {
      for (let j = 0; j < SPLIT; j++) line[k++]?.copy(spline(at(i - 1), at(i), at(i + 1), at(i + 2), j / SPLIT, this.b));
    }
    line[k++]?.copy(at(end));
    rope.read(rope.tip, this.b).sub(at(end)).normalize();
    line[k]?.copy(at(end)).addScaledVector(this.b, PLUG.boot * 0.6);
  }

  private skin(): void {
    const { line, position, normal } = this;
    const dir = new Vector3();
    const side = new Vector3();
    const up = new Vector3(0, 1, 0);
    let k = 0;
    for (let j = 0; j < this.rings; j++) {
      const p = line[j];
      const a = line[Math.max(j - 1, 0)];
      const b = line[Math.min(j + 1, this.rings - 1)];
      if (p === undefined || a === undefined || b === undefined) return;
      dir.subVectors(b, a).normalize();
      // Carry the frame along so the tube never twists.
      side.crossVectors(dir, up).normalize();
      up.crossVectors(side, dir).normalize();
      for (let i = 0; i < SIDES; i++) {
        const t = (i / SIDES) * Math.PI * 2;
        const c = Math.cos(t);
        const s = Math.sin(t);
        const nx = side.x * c + up.x * s;
        const ny = side.y * c + up.y * s;
        const nz = side.z * c + up.z * s;
        normal[k] = nx;
        normal[k + 1] = ny;
        normal[k + 2] = nz;
        position[k++] = p.x + nx * PLUG.cable;
        position[k++] = p.y + ny * PLUG.cable;
        position[k++] = p.z + nz * PLUG.cable;
      }
    }
    for (const name of ["position", "normal"]) {
      const attribute = this.mesh.geometry.getAttribute(name);
      attribute.needsUpdate = true;
    }
  }
}

/** Catmull-Rom between b and c. */
function spline(a: Vector3, b: Vector3, c: Vector3, d: Vector3, t: number, out: Vector3): Vector3 {
  const t2 = t * t;
  const t3 = t2 * t;
  return out.set(0, 0, 0)
    .addScaledVector(a, 0.5 * (2 * t2 - t3 - t))
    .addScaledVector(b, 0.5 * (3 * t3 - 5 * t2 + 2))
    .addScaledVector(c, 0.5 * (4 * t2 - 3 * t3 + t))
    .addScaledVector(d, 0.5 * (t3 - t2));
}
