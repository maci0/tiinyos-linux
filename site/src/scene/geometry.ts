import { BufferAttribute, BufferGeometry } from "three";

/** Linear albedo and metalness of a part. */
export type Tint = readonly [number, number, number, number];

export type Axes = (a: number, b: number, c: number) => readonly [number, number, number];

/** Collects surfaces of several parts into one draw call. */
export class Shape {
  private readonly pos: number[] = [];
  private readonly nor: number[] = [];
  private readonly tint: number[] = [];
  private readonly index: number[] = [];

  private vertex(p: readonly number[], n: readonly number[], t: Tint): number {
    this.pos.push(p[0] ?? 0, p[1] ?? 0, p[2] ?? 0);
    this.nor.push(n[0] ?? 0, n[1] ?? 0, n[2] ?? 0);
    this.tint.push(...t);
    return this.pos.length / 3 - 1;
  }

  /**
   * A rounded rectangle (a by b, corner radius r) extruded along c with quarter-round edges of radius e.
   * axes maps (a, b, c) to model directions and must keep handedness; the middle lands on x along the x axis.
   */
  slab(
    a: number, b: number, c: number, r: number, e: number, tint: Tint, axes: Axes, corner = 10, edge = 7, x = 0,
  ): this {
    const place = (i: number, j: number, k: number): readonly number[] => {
      const p = axes(i, j, k);
      return [(p[0] ?? 0) + x, p[1] ?? 0, p[2] ?? 0];
    };
    const ring: [number, number, number, number][] = [];
    const cx = a / 2 - r;
    const cy = b / 2 - r;
    for (let q = 0; q < 4; q++) {
      const sx = q === 0 || q === 3 ? 1 : -1;
      const sy = q < 2 ? 1 : -1;
      for (let i = 0; i <= corner; i++) {
        const t = ((q + i / corner) * Math.PI) / 2;
        ring.push([sx * cx, sy * cy, Math.cos(t), Math.sin(t)]);
      }
    }
    const rows: [number, number, number, number][] = [];
    for (let i = 0; i <= edge; i++) {
      const t = (i / edge) * (Math.PI / 2);
      rows.push([r - e + e * Math.sin(t), -c / 2 + e - e * Math.cos(t), Math.sin(t), -Math.cos(t)]);
    }
    for (let i = edge; i >= 0; i--) {
      const t = (i / edge) * (Math.PI / 2);
      rows.push([r - e + e * Math.sin(t), c / 2 - e + e * Math.cos(t), Math.sin(t), Math.cos(t)]);
    }
    const start = this.pos.length / 3;
    for (const [rad, z, nr, nz] of rows) {
      for (const [ox, oy, ux, uy] of ring) this.vertex(place(ox + ux * rad, oy + uy * rad, z), axes(ux * nr, uy * nr, nz), tint);
    }
    const n = ring.length;
    this.bands(start, rows.length, n);
    for (const end of [0, rows.length - 1]) {
      const s = end === 0 ? -1 : 1;
      const hub = this.vertex(place(0, 0, (s * c) / 2), axes(0, 0, s), tint);
      for (let i = 0; i < n; i++) {
        const p = start + end * n + i;
        const q = start + end * n + ((i + 1) % n);
        if (s > 0) this.index.push(hub, p, q);
        else this.index.push(hub, q, p);
      }
    }
    return this;
  }

  /** A round or oval sleeve along x: [x, half width along z, half height along y] stations. */
  sleeve(stations: readonly (readonly [number, number, number])[], tint: Tint, segments = 20): this {
    const start = this.pos.length / 3;
    stations.forEach(([x, rz, ry], i) => {
      const a = stations[Math.max(i - 1, 0)] ?? stations[i] ?? [0, 0, 0];
      const b = stations[Math.min(i + 1, stations.length - 1)] ?? a;
      const slope = -((b[1] + b[2] - a[1] - a[2]) / 2) / Math.max(Math.abs(b[0] - a[0]), 1e-6) * Math.sign(b[0] - a[0] || 1);
      for (let j = 0; j < segments; j++) {
        const t = (j / segments) * Math.PI * 2;
        const ny = Math.sin(t);
        const nz = Math.cos(t);
        const l = Math.hypot(1, slope);
        this.vertex([x, ry * ny, rz * nz], [slope / l, ny / l, nz / l], tint);
      }
    });
    this.bands(start, stations.length, segments);
    return this;
  }

  private bands(start: number, rows: number, n: number): void {
    for (let j = 0; j < rows - 1; j++) {
      for (let i = 0; i < n; i++) {
        const a = start + j * n + i;
        const b = start + j * n + ((i + 1) % n);
        this.index.push(a, b, a + n, a + n, b, b + n);
      }
    }
  }

  build(): BufferGeometry {
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(new Float32Array(this.pos), 3));
    g.setAttribute("normal", new BufferAttribute(new Float32Array(this.nor), 3));
    g.setAttribute("aTint", new BufferAttribute(new Float32Array(this.tint), 4));
    g.setIndex(this.index);
    return g;
  }
}
