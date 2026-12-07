// Тести допоміжних інструментів Carousel Kit: palette.mjs і perspective.mjs.
// node --test 03-CAROUSEL-STUDIO/carousel-kit/tests/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { hexToRgb, rgbToHex, contrast, passingShades, rgbToHsl, hslToRgb, dominantColors, accentColor, sharedAccents, strokeColor, analyze, pick } from "../palette.mjs";
import { homography, applyHomography, perspective, parseCorners, checkQuad } from "../perspective.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const KIT = path.resolve(HERE, "..");

// ---------- палітра ----------

test("contrast follows WCAG reference values", () => {
  assert.equal(contrast([0, 0, 0], [255, 255, 255]).toFixed(2), "21.00");
  assert.equal(contrast(hexToRgb("#777777"), [255, 255, 255]).toFixed(2), "4.48");
  assert.equal(rgbToHex(hexToRgb("#abc")), "#AABBCC");
  assert.throws(() => hexToRgb("червоний"));
});

test("hsl round trip keeps the colour", () => {
  for (const hex of ["#C8553D", "#1E1A16", "#F4EFE8", "#2E86AB"]) {
    const back = hslToRgb(rgbToHsl(hexToRgb(hex)));
    hexToRgb(hex).forEach((v, k) => assert.ok(Math.abs(v - back[k]) <= 1, hex));
  }
});

test("passingShades finds the nearest shade of the same hue that passes", () => {
  const fg = hexToRgb("#E07A5F"), bg = hexToRgb("#F4EFE8");
  const { darker, lighter } = passingShades(fg, bg, 4.5);
  assert.ok(darker && darker.ratio >= 4.5 && darker.ratio < 4.8, JSON.stringify(darker));
  assert.equal(lighter, null); // світліший на світлому фоні не пройде
  assert.ok(Math.abs(rgbToHsl(hexToRgb(darker.hex))[0] - rgbToHsl(fg)[0]) < 3, "тон збережено");
  const onDark = passingShades(hexToRgb("#9C3F1E"), hexToRgb("#1E1A16"), 4.5);
  assert.ok(onDark.lighter && onDark.lighter.ratio >= 4.5);
});

const fill = (rgb, n) => Array.from({ length: n }, () => rgb).flat();

test("dominantColors merges near shades and reports shares", () => {
  const px = [...fill([244, 239, 232], 700), ...fill([246, 240, 233], 100), ...fill([30, 26, 22], 150), ...fill([200, 85, 61], 50)];
  const cs = dominantColors(px, { count: 5 });
  assert.equal(cs.length, 3);
  assert.ok(Math.abs(cs[0].share - 0.8) < 0.01);
  assert.equal(cs[0].role, "світлий фон");
  assert.equal(cs[1].role, "темний фон / текст");
  assert.equal(cs[2].role, "акцент / колір форми");
});

test("accentColor ignores tiny specks and dark shadows", () => {
  assert.equal(accentColor([...fill([244, 239, 232], 999), ...fill([200, 85, 61], 1)]), null);
  assert.equal(accentColor([...fill([244, 239, 232], 900), ...fill([80, 10, 5], 100)]), null);
  assert.equal(accentColor([...fill([244, 239, 232], 900), ...fill([200, 85, 61], 100)]).hex, "#C8553D");
});

test("sharedAccents keeps colours seen on at least two screens", () => {
  const a = { rgb: [200, 85, 61], hex: "#C8553D" }, a2 = { rgb: [205, 90, 64], hex: "#CD5A40" }, b = { rgb: [40, 120, 200], hex: "#2878C8" };
  assert.deepEqual(sharedAccents([a, b, a2, null]).map((x) => x.hex), ["#C8553D"]);
  assert.deepEqual(sharedAccents([a, b]), []);
});

test("strokeColor prefers the saturated stroke over the background between letters", () => {
  assert.equal(rgbToHex(strokeColor([...fill([244, 239, 232], 30), ...fill([200, 85, 61], 19)])), "#C8553D");
});

test("analyze and pick read real image files", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "palette-"));
  const svg = (accent) => `<svg xmlns="http://www.w3.org/2000/svg" width="200" height="250"><rect width="200" height="250" fill="#F4EFE8"/><rect y="200" width="200" height="50" fill="#1E1A16"/><rect x="20" y="20" width="60" height="40" fill="${accent}"/></svg>`;
  fs.writeFileSync(path.join(dir, "a.svg"), svg("#C8553D"));
  fs.writeFileSync(path.join(dir, "b.svg"), svg("#C8553D"));
  const res = await analyze([path.join(dir, "a.svg"), path.join(dir, "b.svg")]);
  assert.equal(res.images[0].colors[0].hex, "#F4EFE8");
  assert.equal(res.images[0].accent.hex, "#C8553D");
  assert.deepEqual(res.sharedAccents.map((x) => x.hex), ["#C8553D"]);
  assert.equal(await pick(path.join(dir, "a.svg"), [50, 40]), "#C8553D");
  await assert.rejects(() => analyze([path.join(dir, "photo.heic")]), /не знайдено/);
});

test("palette CLI: contrast exit codes", () => {
  const cli = path.join(KIT, "palette.mjs");
  assert.match(execFileSync("node", [cli, "--contrast", "#1E1A16", "#F4EFE8"], { encoding: "utf8" }), /проходить 4.5:1/);
  assert.throws(() => execFileSync("node", [cli, "--contrast", "#E07A5F", "#F4EFE8"], { encoding: "utf8" }), (e) => e.status === 1 && /темніший відтінок/.test(e.stdout));
});

// ---------- перспектива ----------

const QUAD = [[600, 330], [940, 270], [1000, 1040], [640, 1120]];

test("homography maps the rectangle corners exactly onto the quad", () => {
  const m = homography(360, 740, QUAD);
  [[0, 0], [360, 0], [360, 740], [0, 740]].forEach((p, i) => {
    const [u, v] = applyHomography(m, p);
    assert.ok(Math.abs(u - QUAD[i][0]) < 1e-6 && Math.abs(v - QUAD[i][1]) < 1e-6, `${p} → ${u},${v}`);
  });
});

test("perspective scales reference corners to the canvas and rejects bad order", () => {
  const r = perspective({ corners: parseCorners("300,165 470,135 500,520 320,560"), refSize: [540, 675] });
  assert.deepEqual(r.quad[0], [600, 330]);
  assert.match(r.css, /transform-origin:0 0; transform:matrix3d\(/);
  assert.match(checkQuad([QUAD[1], QUAD[0], QUAD[3], QUAD[2]]), /проти годинникової/);
  assert.throws(() => perspective({ corners: [QUAD[0], QUAD[2], QUAD[1], QUAD[3]] }), /неопуклий/);
  assert.throws(() => parseCorners("1,2 3,4"), /чотири точки/);
});

test("matrix3d renders in the browser with corners on the target points", async () => {
  const { chromium } = createRequire(import.meta.url)("playwright");
  const r = perspective({ corners: QUAD, size: [360, 740] });
  const dot = (x, y) => `<i style="position:absolute;left:${x - 1}px;top:${y - 1}px;width:2px;height:2px"></i>`;
  const html = `<body style="margin:0"><div style="position:relative;width:1080px;height:1350px"><div style="${r.css}">${dot(0, 0)}${dot(360, 0)}${dot(360, 740)}${dot(0, 740)}</div></div></body>`;
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1080, height: 1350 } });
    await page.setContent(html);
    const pts = await page.$$eval("i", (els) => els.map((e) => { const b = e.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; }));
    pts.forEach((p, i) => assert.ok(Math.hypot(p[0] - QUAD[i][0], p[1] - QUAD[i][1]) < 1.5, `кут ${i}: ${p} замість ${QUAD[i]}`));
  } finally {
    await browser.close();
  }
});
