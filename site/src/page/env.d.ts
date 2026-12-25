// The build-time files here (facts, blocks, sync, capture) run in Bun; the project carries no Node types.
declare module "node:fs" {
  export function readFileSync(path: URL | string, encoding: "utf8"): string;
  export function writeFileSync(path: URL | string, data: string): void;
  export function existsSync(path: URL | string): boolean;
  export function mkdtempSync(prefix: string): string;
  export function mkdirSync(path: string, options?: { recursive: boolean }): void;
  export function symlinkSync(target: string, path: string): void;
  export function chmodSync(path: string, mode: number): void;
  export function rmSync(path: string, options: { recursive: boolean }): void;
}
declare module "node:child_process" {
  export function execFileSync(file: string, args: string[], options: { encoding: "utf8" }): string;
  export function spawnSync(
    file: string,
    args: string[],
    options: { encoding: "utf8"; env: Record<string, string>; timeout: number },
  ): { status: number | null; stdout: string; stderr: string };
}
declare module "node:crypto" {
  export function createHash(name: "sha256"): { update(data: string): { digest(encoding: "hex"): string } };
}
declare module "node:url" {
  export function fileURLToPath(url: URL): string;
}
declare module "node:http" {
  export function createServer(
    answer: (request: { url?: string }, response: { end(body: string): void }) => void,
  ): { listen(port: number, host: string): void };
}
declare const process: { argv: string[]; execPath: string };
declare module "node:os" {
  export function tmpdir(): string;
}
declare module "node:module" {
  export function createRequire(from: string): (id: string) => unknown;
}
