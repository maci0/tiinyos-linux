/**
 * Renders the pictures that show the hero scene. Needs Chromium with a GPU, ffmpeg and ImageMagick.
 *
 *   bun film/render.ts preview            site/public/og.jpg
 *   bun film/render.ts posters            site/img/hero-*.webp
 *   bun film/render.ts banner             docs/img/hero.webp and hero-still.webp
 *   bun film/render.ts film [score.wav]   docs/tiinyos-linux.mp4
 *   bun film/render.ts at 2,6,12 DIR      single frames of the film
 */
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { join, resolve } from "node:path";

const HERE = import.meta.dir;
const REPO = resolve(HERE, "../..");
const TABS = 3;

interface Tab {
  evaluate(expression: string): Promise<unknown>;
  shot(file: string): Promise<void>;
}

async function run(...command: string[]): Promise<void> {
  const code = await Bun.spawn(command, { stdout: "inherit", stderr: "inherit" }).exited;
  if (code !== 0) throw new Error(`${command[0]} exited with ${code}`);
}

async function openTab(port: string, page: string, width: number, height: number): Promise<Tab> {
  const made = (await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json()) as { webSocketDebuggerUrl: string };
  const socket = new WebSocket(made.webSocketDebuggerUrl);
  await new Promise((done) => socket.addEventListener("open", done, { once: true }));
  let id = 0;
  const waiting = new Map<number, (reply: { result?: Record<string, unknown>; error?: unknown }) => void>();
  socket.addEventListener("message", ({ data }) => {
    const reply = JSON.parse(String(data));
    waiting.get(reply.id)?.(reply);
    waiting.delete(reply.id);
  });
  const send = (method: string, params: object) =>
    new Promise<Record<string, unknown>>((done, fail) => {
      waiting.set(++id, ({ result, error }) => (result ? done(result) : fail(new Error(JSON.stringify(error)))));
      socket.send(JSON.stringify({ id, method, params }));
    });
  const evaluate = async (expression: string) => {
    const reply = (await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })) as {
      result: { value: unknown };
      exceptionDetails?: { exception?: { description?: string }; text: string };
    };
    if (reply.exceptionDetails) throw new Error(reply.exceptionDetails.exception?.description ?? reply.exceptionDetails.text);
    return reply.result.value;
  };
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: page });
  const limit = Date.now() + 90_000;
  while ((await evaluate("document.documentElement.dataset.ready === ''").catch(() => false)) !== true) {
    if (Date.now() > limit) throw new Error("The scene did not start. It needs WebGL 2 on a GPU.");
    await Bun.sleep(200);
  }
  return {
    evaluate,
    shot: async (file) => {
      // Chromium can stop drawing a tab that is not in front. Bring it forward and ask again.
      for (let tries = 0; tries < 5; tries++) {
        const answer = await Promise.race([send("Page.captureScreenshot", { format: "png", optimizeForSpeed: true }), Bun.sleep(5000)]);
        if (answer) {
          await Bun.write(file, Buffer.from(String(answer.data), "base64"));
          return;
        }
        await send("Page.bringToFront", {});
      }
      throw new Error(`No picture for ${file}`);
    },
  };
}

/** Serves the built page to a private Chromium and closes both afterwards. */
async function withPage<T>(use: (open: (width: number, height: number) => Promise<Tab>, work: string) => Promise<T>): Promise<T> {
  const scratch = join(REPO, ".scratch");
  await mkdir(scratch, { recursive: true });
  const work = await mkdtemp(join(scratch, "film-"));
  const built = await Bun.build({ entrypoints: [join(HERE, "index.html")], outdir: join(work, "page"), minify: true });
  if (!built.success) throw new AggregateError(built.logs, "The film page did not build");
  const files = new Map(built.outputs.map((file) => [`/${file.path.slice(join(work, "page").length + 1)}`, file]));
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    fetch: (request) => {
      const file = files.get(new URL(request.url).pathname);
      return file ? new Response(file) : new Response("Not found", { status: 404 });
    },
  });
  const browser = Bun.spawn(
    [process.env.CHROMIUM ?? "chromium", "--headless=new", "--ignore-gpu-blocklist", "--use-angle=gl-egl", "--no-first-run", "--hide-scrollbars",
      "--force-color-profile=srgb", `--user-data-dir=${join(work, "profile")}`, "--remote-debugging-port=0", "about:blank"],
    { stdout: "ignore", stderr: "pipe" },
  );
  try {
    let log = "";
    let port: string | undefined;
    for await (const chunk of browser.stderr) {
      log += new TextDecoder().decode(chunk);
      port = /ws:\/\/127\.0\.0\.1:(\d+)\//.exec(log)?.[1];
      if (port) break;
    }
    if (!port) throw new Error(`Chromium did not start: ${log}`);
    const found = port;
    return await use((width, height) => openTab(found, `http://127.0.0.1:${server.port}/index.html`, width, height), work);
  } finally {
    browser.kill();
    await browser.exited;
    server.stop(true);
    await rm(work, { recursive: true, force: true });
  }
}

/** Shoots `count` frames across a few tabs. Each frame depends only on its time. */
async function shoot(tabs: Tab[], count: number, call: (index: number) => string, file: (index: number) => string): Promise<void> {
  const share = Math.ceil(count / tabs.length);
  await Promise.all(
    tabs.map(async (tab, n) => {
      for (let i = n * share; i < Math.min((n + 1) * share, count); i++) {
        await tab.evaluate(call(i));
        await tab.shot(file(i));
      }
    }),
  );
}

const [job, ...rest] = process.argv.slice(2);
await withPage(async (open, work) => {
  if (job === "preview") {
    const tab = await open(1200, 630);
    await tab.evaluate("film.layout('preview'); film.still(12, true)");
    await tab.shot(join(work, "og.png"));
    await run("magick", join(work, "og.png"), "-strip", "-quality", "88", join(REPO, "site/public/og.jpg"));
  } else if (job === "posters") {
    for (const [name, width, height] of [["", 2400, 1500], ["-portrait", 1080, 2340]] as const) {
      const tab = await open(width, height);
      await tab.evaluate("film.layout('poster')");
      for (const state of ["off", "on"]) {
        await tab.evaluate(`film.still(20, ${state === "on"})`);
        await tab.shot(join(work, `${state}.png`));
        await run("magick", join(work, `${state}.png`), "-strip", "-quality", "80", join(rest[0] ?? join(REPO, "site/img"), `hero-${state}${name}.webp`));
      }
    }
  } else if (job === "banner") {
    const rate = 15;
    const from = 3.6;
    const count = Math.round(5.8 * rate);
    const tabs = await Promise.all(Array.from({ length: TABS }, () => open(1280, 560)));
    await Promise.all(tabs.map((tab) => tab.evaluate("film.layout('banner')")));
    const file = (i: number) => join(work, `${String(i).padStart(4, "0")}.png`);
    await shoot(tabs, count, (i) => `film.still(${from + i / rate}, true)`, file);
    // Plays once and rests on the lit scene. libwebp_anim smears the snowfall.
    await run("ffmpeg", "-v", "error", "-y", "-framerate", String(rate), "-i", join(work, "%04d.png"), "-c:v", "libwebp", "-quality", "46", "-compression_level", "6",
      "-loop", "1", join(REPO, "docs/img/hero.webp"));
    await run("magick", file(count - 1), "-strip", "-quality", "84", join(REPO, "docs/img/hero-still.webp"));
  } else if (job === "film") {
    const rate = 30;
    const tabs = await Promise.all(Array.from({ length: TABS }, () => open(1920, 1080)));
    const count = Math.round(Number(await tabs[0]?.evaluate("film.length")) * rate);
    await shoot(tabs, count, (i) => `film.frame(${i / rate})`, (i) => join(work, `${String(i).padStart(4, "0")}.png`));
    const sound = rest[0] ? ["-i", rest[0], "-c:a", "aac", "-b:a", "160k", "-shortest"] : [];
    await run("ffmpeg", "-v", "error", "-y", "-framerate", String(rate), "-i", join(work, "%04d.png"), ...sound, "-c:v", "libx264", "-preset", "slow",
      "-crf", "21", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
      "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-movflags", "+faststart", join(REPO, "docs/tiinyos-linux.mp4"));
  } else if (job === "at" && rest[0] && rest[1]) {
    const tab = await open(1920, 1080);
    await mkdir(rest[1], { recursive: true });
    for (const t of rest[0].split(",").map(Number)) {
      await tab.evaluate(`film.frame(${t})`);
      await tab.shot(join(rest[1], `${t}.png`));
    }
  } else throw new Error("Usage: bun film/render.ts posters | preview | banner | film [score.wav] | at SECONDS,... DIR");
});
