#!/usr/bin/env node
// Палітра референсу цифрами і контраст пари кольорів з підбором відтінку, що проходить.
//
//   node palette.mjs ref1.png ref2.jpg [--colors 6] [--json]     головні кольори, частка площі, акцент
//   node palette.mjs --pick ref.png 320,410                      колір у точці (штрих літери, а не фон між ними)
//   node palette.mjs --contrast "#C8553D" "#F4EFE8" [--min 4.5]  контраст і найближчий відтінок, що проходить
//
// Зображення читає браузер (Playwright/Chromium, як і решта Carousel Kit): JPG, PNG, WebP, SVG.
// Лише підказка для розбору референсу: кольори людини беруться із затвердженої дизайн-системи,
// а колір з референсу потрапляє туди тільки після погодження. Нічого не змінює й не надсилає.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

// ---------- кольори (чисті функції, покриті тестами) ----------

export const hexToRgb = (hex) => {
  let h = String(hex).trim().replace(/^#/, "");
  if (h.length === 3) h = [...h].map((c) => c + c).join("");
  if (!/^[0-9a-fA-F]{6}$/.test(h)) throw new Error(`Колір має бути у форматі #RRGGBB, а не «${hex}»`);
  return [0, 2, 4].map((k) => parseInt(h.slice(k, k + 2), 16));
};
export const rgbToHex = (rgb) => "#" + rgb.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("").toUpperCase();

// Відносна яскравість і контраст за WCAG 2.x.
export function luminance([r, g, b]) {
  const ch = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b);
}
export function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

export function rgbToHsl([r, g, b]) {
  r /= 255; g /= 255; b /= 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
  if (mx === mn) return [0, 0, l];
  const d = mx - mn;
  const s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
  const h = mx === r ? ((g - b) / d + (g < b ? 6 : 0)) : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, s, l];
}
export function hslToRgb([h, s, l]) {
  const c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs(((h / 60) % 2) - 1)), m = l - c / 2;
  const [r, g, b] = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
  return [r, g, b].map((v) => Math.round((v + m) * 255));
}
// Насиченість як у HSV: наскільки колір «яскравий», а не сірий.
export const chroma = ([r, g, b]) => { const mx = Math.max(r, g, b); return mx ? (mx - Math.min(r, g, b)) / mx : 0; };

// Найближчий відтінок того самого тону (змінюється лише світлота), що дає потрібний контраст з фоном.
// Повертає { darker, lighter } — кожен або null, якщо в цей бік потрібного контрасту не досягти.
export function passingShades(fg, bg, min = 4.5) {
  const [h, s, l0] = rgbToHsl(fg);
  const search = (dir) => {
    for (let step = 1; step <= 100; step++) {
      const l = l0 + dir * step / 100;
      if (l < 0 || l > 1) return null;
      const c = hslToRgb([h, s, l]);
      if (contrast(c, bg) >= min) return { hex: rgbToHex(c), ratio: contrast(c, bg) };
    }
    return null;
  };
  return { darker: search(-1), lighter: search(+1) };
}

// Головні кольори зі списку пікселів [r,g,b,…]: групи по 4 біти на канал, близькі групи зливаються.
export function dominantColors(px, { count = 6, mergeDistance = 28 } = {}) {
  const buckets = new Map();
  const total = px.length / 3;
  for (let i = 0; i < px.length; i += 3) {
    const key = (px[i] >> 4) << 8 | (px[i + 1] >> 4) << 4 | (px[i + 2] >> 4);
    const b = buckets.get(key) || { n: 0, r: 0, g: 0, b: 0 };
    b.n++; b.r += px[i]; b.g += px[i + 1]; b.b += px[i + 2];
    buckets.set(key, b);
  }
  const groups = [];
  for (const b of [...buckets.values()].sort((p, q) => q.n - p.n)) {
    const rgb = [b.r / b.n, b.g / b.n, b.b / b.n];
    const near = groups.find((g) => Math.hypot(...g.rgb.map((v, k) => v - rgb[k])) < mergeDistance);
    if (near) {
      const n = near.n + b.n;
      near.rgb = near.rgb.map((v, k) => (v * near.n + rgb[k] * b.n) / n);
      near.n = n;
    } else groups.push({ rgb, n: b.n });
  }
  return groups.sort((p, q) => q.n - p.n).slice(0, count).map((g) => {
    const rgb = g.rgb.map(Math.round);
    return { hex: rgbToHex(rgb), share: g.n / total, rgb, luminance: luminance(rgb), chroma: chroma(rgb), role: roleHint(rgb) };
  });
}

function roleHint(rgb) {
  const L = luminance(rgb);
  if (chroma(rgb) > 0.45 && Math.max(...rgb) > 90) return "акцент / колір форми";
  if (L > 0.7) return "світлий фон";
  if (L < 0.05) return "темний фон / текст";
  return "проміжний / другорядний";
}

// Акцент: найчастіший насичений і не темний колір, якщо він займає хоча б 0,2% площі.
// Тіні предметів темні й сюди не потрапляють.
export function accentColor(px, { minShare = 0.002 } = {}) {
  const sat = [];
  for (let i = 0; i < px.length; i += 3) {
    const c = [px[i], px[i + 1], px[i + 2]];
    if (chroma(c) > 0.45 && Math.max(...c) > 110) sat.push(...c);
  }
  const share = sat.length / px.length;
  if (share < minShare) return null;
  const [top] = dominantColors(sat, { count: 1 });
  return { hex: top.hex, rgb: top.rgb, share: share * top.share };
}

// Спільний акцент кількох скрінів: колір, що повторюється хоча б на двох. Колір, який є лише
// на одному скріні, — це, найімовірніше, предмет чи фото, а не акцент каруселі.
export function sharedAccents(accents, distance = 60) {
  const list = accents.filter(Boolean);
  const out = [];
  for (const a of list) {
    const seen = list.filter((b) => Math.hypot(...a.rgb.map((v, k) => v - b.rgb[k])) < distance).length;
    if (seen >= 2 && !out.some((o) => Math.hypot(...o.rgb.map((v, k) => v - a.rgb[k])) < distance)) out.push(a);
  }
  return out;
}

// Колір штриха біля точки: найнасиченіша третина пікселів квадрата 7×7, медіана по каналах.
export function strokeColor(px) {
  const cs = [];
  for (let i = 0; i < px.length; i += 3) cs.push([px[i], px[i + 1], px[i + 2]]);
  cs.sort((a, b) => chroma(b) - chroma(a) || luminance(a) - luminance(b));
  const top = cs.slice(0, Math.max(5, Math.floor(cs.length / 3)));
  return [0, 1, 2].map((k) => top.map((c) => c[k]).sort((a, b) => a - b)[Math.floor(top.length / 2)]);
}

// ---------- читання зображень через браузер ----------

const MIME = { ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml", ".gif": "image/gif", ".avif": "image/avif" };
// Порожня сторінка браузера не відкриває локальні файли, тож зображення передається як data URL.
function dataUrl(f) {
  const file = path.resolve(f);
  if (!fs.existsSync(file)) throw new Error(`Файл не знайдено: ${f}`);
  const mime = MIME[path.extname(file).toLowerCase()];
  if (!mime) throw new Error(`Формат ${path.extname(file) || "без розширення"} не підтримується (${f}). Конвертуй у JPG чи PNG (наприклад, HEIC з iPhone).`);
  return `data:${mime};base64,${fs.readFileSync(file).toString("base64")}`;
}

async function withPage(fn) {
  let chromium;
  try { ({ chromium } = createRequire(import.meta.url)("playwright")); }
  catch { throw new Error("Не знайдено Playwright. У хмарній сесії Claude Code він уже встановлений; див. README Carousel Kit."); }
  const browser = await chromium.launch();
  try { return await fn(await browser.newPage()); } finally { await browser.close(); }
}

// Пікселі зображення (зменшеного до maxSide по довшій стороні) або квадрата навколо точки.
function readPixelsInPage({ url, maxSide, point }) {
  return new Promise((resolve, reject) => {
    const im = new Image();
    im.onload = () => {
      const k = point ? 1 : Math.min(1, maxSide / Math.max(im.naturalWidth, im.naturalHeight));
      const w = Math.max(1, Math.round(im.naturalWidth * k)), h = Math.max(1, Math.round(im.naturalHeight * k));
      const cv = document.createElement("canvas");
      cv.width = w; cv.height = h;
      const ctx = cv.getContext("2d");
      ctx.drawImage(im, 0, 0, w, h);
      let x0 = 0, y0 = 0, cw = w, ch = h;
      if (point) {
        x0 = Math.max(0, Math.min(w - 1, point[0] - 3)); y0 = Math.max(0, Math.min(h - 1, point[1] - 3));
        cw = Math.min(7, w - x0); ch = Math.min(7, h - y0);
      }
      const d = ctx.getImageData(x0, y0, cw, ch).data;
      const out = [];
      for (let i = 0; i < d.length; i += 4) {
        if (d[i + 3] < 128) continue; // прозорі пікселі PNG не рахуємо
        out.push(d[i], d[i + 1], d[i + 2]);
      }
      resolve({ px: out, width: im.naturalWidth, height: im.naturalHeight });
    };
    im.onerror = () => reject(new Error("не вдалося відкрити зображення"));
    im.src = url;
  });
}

export async function analyze(files, { colors = 6 } = {}) {
  return withPage(async (page) => {
    const images = [];
    for (const f of files) {
      const { px, width, height } = await page.evaluate(readPixelsInPage, { url: dataUrl(f), maxSide: 400 });
      images.push({ file: f, width, height, colors: dominantColors(px, { count: colors }), accent: accentColor(px) });
    }
    return { images, sharedAccents: images.length > 1 ? sharedAccents(images.map((i) => i.accent)) : [] };
  });
}

export async function pick(file, [x, y]) {
  return withPage(async (page) => {
    const { px } = await page.evaluate(readPixelsInPage, { url: dataUrl(file), point: [x, y] });
    if (!px.length) throw new Error("У цій точці лише прозорі пікселі.");
    return rgbToHex(strokeColor(px));
  });
}

// ---------- командний рядок ----------

const pct = (v) => `${(v * 100).toFixed(1)}%`;

function printAnalysis(res) {
  for (const im of res.images) {
    console.log(`\n${im.file} (${im.width}×${im.height})`);
    console.log("  колір     частка   яскравість  контраст з білим / чорним  підказка");
    for (const c of im.colors) {
      console.log(`  ${c.hex}  ${pct(c.share).padStart(6)}   ${c.luminance.toFixed(2).padStart(5)}       ${contrast(c.rgb, [255, 255, 255]).toFixed(2).padStart(5)} / ${contrast(c.rgb, [0, 0, 0]).toFixed(2).padEnd(5)}          ${c.role}`);
    }
    console.log(im.accent ? `  акцент (насичені пікселі): ${im.accent.hex}, ${pct(im.accent.share)} площі` : "  акцент: насичених кольорів майже немає (монохром)");
  }
  if (res.images.length > 1) {
    console.log(res.sharedAccents.length
      ? `\nСпільний акцент кількох скрінів: ${res.sharedAccents.map((a) => a.hex).join(", ")}. Звір очима: це може бути колір фото чи предмета. Точніше — --pick на акцентному слові чи формі.`
      : "\nСпільного яскравого акценту немає: акцент — найнасиченіший із головних кольорів або темний текст. Перевір --pick на акцентному слові.");
  }
  console.log("\nЦе підказка для розбору референсу. Колір потрапляє в дизайн-систему людини лише після її погодження.");
}

function printContrast(fgHex, bgHex, min) {
  const fg = hexToRgb(fgHex), bg = hexToRgb(bgHex);
  const r = contrast(fg, bg);
  console.log(`${rgbToHex(fg)} на ${rgbToHex(bg)}: контраст ${r.toFixed(2)}:1 — ${r >= min ? "проходить" : "не проходить"} ${min}:1`);
  if (r >= min) return 0;
  const { darker, lighter } = passingShades(fg, bg, min);
  if (darker) console.log(`  темніший відтінок того самого тону: ${darker.hex} (${darker.ratio.toFixed(2)}:1)`);
  if (lighter) console.log(`  світліший відтінок того самого тону: ${lighter.hex} (${lighter.ratio.toFixed(2)}:1)`);
  if (!darker && !lighter) console.log("  жоден відтінок цього тону не дає потрібного контрасту на цьому фоні: зміни фон або колір");
  console.log(`  Поріг WCAG: 4.5:1 для звичайного тексту, 3:1 для великого (від 64 px на полотні 1080, як у Carousel Kit). Новий відтінок — лише після погодження дизайн-системи.`);
  return 1;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const argv = process.argv.slice(2);
  const opt = (name, def) => { const i = argv.indexOf(name); if (i < 0) return def; const v = argv[i + 1]; argv.splice(i, 2); return v; };
  const flag = (name) => { const i = argv.indexOf(name); if (i < 0) return false; argv.splice(i, 1); return true; };
  try {
    if (flag("--help") || !argv.length) {
      console.log(fs.readFileSync(fileURLToPath(import.meta.url), "utf8").split("\n").slice(1, 10).map((l) => l.replace(/^\/\/ ?/, "")).join("\n"));
      process.exit(argv.length ? 0 : 2);
    }
    const json = flag("--json");
    const min = Number(opt("--min", "4.5"));
    if (argv[0] === "--contrast") {
      if (argv.length !== 3) throw new Error("--contrast <колір тексту> <колір фону>");
      if (json) {
        const fg = hexToRgb(argv[1]), bg = hexToRgb(argv[2]);
        console.log(JSON.stringify({ ratio: contrast(fg, bg), pass: contrast(fg, bg) >= min, ...passingShades(fg, bg, min) }, null, 2));
        process.exit(0);
      }
      process.exit(printContrast(argv[1], argv[2], min));
    }
    if (argv[0] === "--pick") {
      if (argv.length !== 3 || !/^\d+,\d+$/.test(argv[2])) throw new Error("--pick <зображення> <x,y> (координати в пікселях самого зображення)");
      const hex = await pick(argv[1], argv[2].split(",").map(Number));
      console.log(json ? JSON.stringify({ hex }) : `колір у точці ${argv[2]}: ${hex}`);
      process.exit(0);
    }
    const colors = Number(opt("--colors", "6"));
    const res = await analyze(argv, { colors });
    if (json) console.log(JSON.stringify(res, null, 2)); else printAnalysis(res);
  } catch (err) {
    console.error(`ПОМИЛКА: ${err.message}`);
    process.exit(2);
  }
}
