#!/usr/bin/env node
// Graphics Kit renderer: spec.json -> transparent PNG frames -> overlay.mov, optionally laid onto a video.
//   node render.mjs --spec spec.json --out outdir [--size 1080x1920] [--fps 30] [--onto in.mp4 --at 3.2 --result out.mp4]
// spec.json: { "type": "compare", "duration": 3.5, "params": { ... } }  (same shape the review page saves)
import { createRequire } from "module"; import fs from "fs"; import path from "path"; import { execFileSync } from "child_process"; import { fileURLToPath } from "url";
const require = createRequire(import.meta.url), here = path.dirname(fileURLToPath(import.meta.url));
const GK = require("./gfx_kit.js");
const arg = k => { const i = process.argv.indexOf("--" + k); return i > 0 ? process.argv[i + 1] : null; };
const specPath = arg("spec"), out = arg("out");
if (!specPath || !out) { console.error("usage: node render.mjs --spec spec.json --out outdir [--size 1080x1920] [--fps 30] [--onto in.mp4 --at 3.2 --result out.mp4]"); process.exit(2); }
const spec = JSON.parse(fs.readFileSync(specPath, "utf8"));
if (!GK.has(spec.type)) { console.error("unknown graphic type: " + spec.type + " (known: " + GK.TYPES.join(", ") + ")"); process.exit(2); }
const [W, H] = (arg("size") || "1080x1920").split("x").map(Number), fps = +(arg("fps") || 30), d = +spec.duration || 3.5, n = Math.round(d * fps);
fs.mkdirSync(out, { recursive: true });
const { chromium } = require("playwright");
const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
await page.setContent(`<!doctype html><html><body style="margin:0;background:transparent"><div id="s" style="position:relative;width:${W}px;height:${H}px"></div><script>${fs.readFileSync(path.join(here, "gfx_kit.js"), "utf8")}</script></body></html>`);
// colours: --theme file, else the person's design tokens, else the neutral default
const themePath = arg("theme") || [".user-profile/design-tokens.json"].map(p => path.resolve(here, "../../..", p)).find(p => fs.existsSync(p));
if (themePath) {
  const j = JSON.parse(fs.readFileSync(themePath, "utf8")), c = j.colors || j;
  await page.evaluate(t => GK.theme(t), { light: c.light || c.background, accent: c.accent, dark: c.dark || c.text, mid: c.mid || c.muted, main: c.main || c.muted });
}
await page.evaluate(() => document.fonts.ready);
for (let i = 0; i < n; i++) {
  await page.evaluate(([s, t]) => { document.getElementById("s").innerHTML = GK.html(s, t); }, [spec, i / fps]);
  await page.screenshot({ path: path.join(out, "f" + String(i).padStart(4, "0") + ".png"), omitBackground: true });
}
await browser.close();
const mov = path.join(out, "overlay.mov");
execFileSync("ffmpeg", ["-v", "error", "-y", "-framerate", String(fps), "-i", path.join(out, "f%04d.png"), "-c:v", "qtrle", "-pix_fmt", "argb", mov]);
const onto = arg("onto"), result = arg("result");
if (onto && result) {
  const at = +(arg("at") || 0);
  execFileSync("ffmpeg", ["-v", "error", "-y", "-i", onto, "-itsoffset", String(at), "-i", mov, "-filter_complex", `[0:v][1:v]overlay=0:0:eof_action=pass:enable='between(t,${at},${at + d})'[v]`, "-map", "[v]", "-map", "0:a?", "-c:a", "copy", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", result]);
}
console.log(JSON.stringify({ frames: n, fps, size: [W, H], overlay: mov, result: result || null }));
