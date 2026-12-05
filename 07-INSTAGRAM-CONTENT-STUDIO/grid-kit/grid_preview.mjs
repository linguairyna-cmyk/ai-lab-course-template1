#!/usr/bin/env node
// Grid Kit — прев'ю сітки профілю Instagram з кількох постів і автоматична перевірка.
//
//   node grid_preview.mjs <grid.json> [--out <dir>]
//
// Результат у <out> (за замовчуванням ./grid-output поруч із grid.json):
//   grid.html             — редагована сітка (обкладинки копіюються в assets/)
//   grid-preview.png      — сітка як у профілі (3 колонки, обрізання 3:4)
//   grid-phone.png        — та сама сітка в розмірі екрана телефона (≈ 390 px) — чи читається з першого погляду
//   grid-annotated.png    — з позначками: позиція, черговість публікації, статус, закріплені
//   report.md / report.json — перевірки (PASS / WARN / FAIL) і черговість публікації
//
// Код виходу: 0 — немає FAIL; 1 — є FAIL; 2 — помилка вхідних даних або середовища.
// Нічого не публікує, не планує й не підключається до Instagram. Мережа не потрібна.

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const IMAGE_EXT = new Set([".jpg", ".jpeg", ".png", ".webp", ".svg", ".gif", ".avif"]);
const CROPS = { "3:4": 3 / 4, "1:1": 1, "4:5": 4 / 5 };
const FORMATS = { post: "пост", carousel: "карусель", reel: "Reels" };
const STATUSES = new Set(["approved", "draft", "placeholder"]);
const HEX_RE = /^#(?:[0-9a-fA-F]{3}){1,2}$/;
const MAX_PINNED = 3;
const CROP_WARN = 0.2;          // обрізається понад 20% ширини або висоти обкладинки
const SIMILAR = { color: 0.11, light: 0.08, detail: 0.035 }; // пороги «майже однакові сусіди»
const CELL_W = 360, CELL_H = 480, GAP = 3;

class InputError extends Error {}

// ---------- вхідні дані ----------

export function parseArgs(argv) {
  const args = { spec: null, out: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--out") args.out = argv[++i];
    else if (a === "-h" || a === "--help") args.help = true;
    else if (!args.spec) args.spec = a;
  }
  return args;
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch (err) {
    throw new InputError(`Не вдалося прочитати JSON ${file}: ${err.message}`);
  }
}

const FOCUS_WORDS = { top: [0.5, 0], center: [0.5, 0.5], bottom: [0.5, 1], left: [0, 0.5], right: [1, 0.5] };
// Точка фокусу: top / center / bottom / left / right або "X% Y%" → частки [0..1].
export function parseFocus(value) {
  if (!value) return [0.5, 0.5];
  if (FOCUS_WORDS[value]) return FOCUS_WORDS[value];
  const m = /^(\d{1,3})% (\d{1,3})%$/.exec(value);
  if (m && +m[1] <= 100 && +m[2] <= 100) return [+m[1] / 100, +m[2] / 100];
  throw new InputError(`Невідома точка фокусу "${value}". Використай top, center, bottom, left, right або "X% Y%".`);
}

export const position = (i) => `Р${Math.floor(i / 3) + 1}К${(i % 3) + 1}`;

// Перевірки структури: закріплені пости, уже опубліковані, статуси, неповний ряд.
export function validateSpec(spec) {
  const issues = [];
  const add = (level, tile, code, message) => issues.push({ level, tile, code, message });
  if (!Array.isArray(spec.tiles) || !spec.tiles.length) throw new InputError("У grid.json немає плиток (tiles).");
  if (spec.crop && !CROPS[spec.crop]) throw new InputError(`crop має бути "3:4" (зараз у профілі), "4:5" або "1:1".`);
  const ids = new Set();
  let seenUnpinned = false, seenExisting = false, pinned = 0;
  spec.tiles.forEach((t, i) => {
    const n = i + 1;
    if (!t.id) throw new InputError(`Плитка ${n}: потрібне поле id.`);
    if (ids.has(t.id)) throw new InputError(`Плитка ${n}: id "${t.id}" повторюється.`);
    ids.add(t.id);
    if (t.format && !FORMATS[t.format]) throw new InputError(`Плитка ${t.id}: format має бути post, carousel або reel.`);
    if (t.status && !STATUSES.has(t.status)) throw new InputError(`Плитка ${t.id}: status має бути approved, draft або placeholder.`);
    if (t.color && !HEX_RE.test(t.color)) throw new InputError(`Плитка ${t.id}: color має бути HEX, наприклад #E6E1DA.`);
    parseFocus(t.focus);
    for (const [k, box] of (t.critical || []).entries()) {
      const ok = ["x", "y", "w", "h"].every((key) => typeof box[key] === "number" && box[key] >= 0 && box[key] <= 100) && box.x + box.w <= 100.01 && box.y + box.h <= 100.01;
      if (!ok) throw new InputError(`Плитка ${t.id}: critical[${k}] — потрібні x, y, w, h у відсотках від 0 до 100.`);
    }
    if (t.pinned) {
      pinned += 1;
      if (seenUnpinned) add("FAIL", t.id, "pinned_order", `Закріплений пост ${t.id} стоїть на ${position(i)}: закріплені завжди показуються першими, у верхньому ряду.`);
    } else {
      seenUnpinned = true;
    }
    if (t.existing) seenExisting = true;
    else if (!t.pinned && seenExisting) add("FAIL", t.id, "existing_order", `Новий пост ${t.id} стоїть після вже опублікованого: нові пости з'являються зверху, перед опублікованими.`);
    const status = t.image ? (t.status || "draft") : "placeholder";
    if (status === "placeholder") add("WARN", t.id, "placeholder", `${position(i)} (${t.id}): заглушка без обкладинки — це не готовий дизайн.`);
    else if (status === "draft" && !t.existing) add("WARN", t.id, "draft", `${position(i)} (${t.id}): обкладинка ще не погоджена (status: draft).`);
  });
  if (pinned > MAX_PINNED) add("FAIL", null, "pinned_count", `Закріплених постів ${pinned}, Instagram дозволяє не більше ${MAX_PINNED}.`);
  if (spec.tiles.length % 3) add("WARN", null, "incomplete_row", `Плиток ${spec.tiles.length}: останній ряд неповний (у сітці по 3 в ряду).`);
  return issues;
}

// Черговість публікації: у профілі найновіший пост — зверху зліва, тож публікувати треба у зворотному порядку.
export function publishOrder(tiles) {
  const fresh = tiles.map((t, i) => ({ t, i })).filter(({ t }) => !t.existing && !t.pinned);
  const order = new Map();
  fresh.forEach(({ t }, k) => order.set(t.id, fresh.length - k));
  return order;
}

// Яка частина обкладинки видна в комірці сітки (object-fit: cover + точка фокусу). Повертає відсотки джерела.
export function visibleCrop(imgW, imgH, cellRatio, focus) {
  const [fx, fy] = focus;
  const imgRatio = imgW / imgH;
  let visW = 100, visH = 100;
  if (imgRatio > cellRatio) visW = (cellRatio / imgRatio) * 100;
  else visH = (imgRatio / cellRatio) * 100;
  return { x: (100 - visW) * fx, y: (100 - visH) * fy, w: visW, h: visH };
}

export function cropIssues(tile, idx, crop, cropName) {
  const issues = [];
  const lostW = 100 - crop.w, lostH = 100 - crop.h;
  if (Math.max(lostW, lostH) > CROP_WARN * 100) {
    const side = lostW > lostH ? "ширини" : "висоти";
    issues.push({ level: "WARN", tile: tile.id, code: "heavy_crop", message: `${position(idx)} (${tile.id}): у сітці ${cropName} видно лише ${Math.round(100 - Math.max(lostW, lostH))}% ${side} обкладинки. Для сітки краще 4:5 або 3:4.` });
  }
  for (const box of tile.critical || []) {
    const eps = 0.5;
    const inside = box.x >= crop.x - eps && box.y >= crop.y - eps && box.x + box.w <= crop.x + crop.w + eps && box.y + box.h <= crop.y + crop.h + eps;
    if (!inside) {
      issues.push({ level: "FAIL", tile: tile.id, code: "critical_crop", message: `${position(idx)} (${tile.id}): «${box.label || "важлива ділянка"}» обріжеться в сітці ${cropName}. Зсунь точку фокусу (focus) або перенеси елемент ближче до центру.` });
    }
  }
  return issues;
}

// Пари сусідів (по горизонталі й вертикалі).
export function neighbourPairs(count) {
  const pairs = [];
  for (let i = 0; i < count; i++) {
    if (i % 3 < 2 && i + 1 < count) pairs.push([i, i + 1, "поруч"]);
    if (i + 3 < count) pairs.push([i, i + 3, "одна під одною"]);
  }
  return pairs;
}

export function similar(a, b) {
  return a && b && colorDistance(a.rgb, b.rgb) < SIMILAR.color && Math.abs(a.light - b.light) < SIMILAR.light && Math.abs(a.detail - b.detail) < SIMILAR.detail;
}

function colorDistance(a, b) {
  return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) / 441.7;
}

export function rhythmIssues(tiles, metrics) {
  const issues = [];
  for (const [i, j, how] of neighbourPairs(tiles.length)) {
    const a = tiles[i], b = tiles[j];
    if (a.existing && b.existing) continue;
    if (a.image && b.image && a.image === b.image) {
      issues.push({ level: "WARN", tile: b.id, code: "duplicate_cover", message: `${position(i)} і ${position(j)} (${how}): однакова обкладинка.` });
    } else if (similar(metrics[i], metrics[j])) {
      issues.push({ level: "WARN", tile: b.id, code: "similar_neighbours", message: `${position(i)} (${a.id}) і ${position(j)} (${b.id}) ${how} майже однакові за кольором, яскравістю й щільністю деталей — у сітці зіллються. Якщо це не задуманий мотив, зміни одну з обкладинок.` });
    }
  }
  return issues;
}

// ---------- HTML ----------

function esc(value) {
  return String(value ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function formatIcon(format) {
  if (format === "carousel") return `<svg class="ico" viewBox="0 0 24 24"><rect x="7" y="3" width="14" height="14" rx="2"/><path d="M3 7v12a2 2 0 0 0 2 2h12" fill="none"/></svg>`;
  if (format === "reel") return `<svg class="ico" viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="4" fill="none"/><path d="M10 8.5v7l6-3.5z"/></svg>`;
  return "";
}

export function gridHtml(spec, { annotate = false, cellW = CELL_W, order = new Map() } = {}) {
  const ratio = CROPS[spec.crop || "3:4"];
  const cellH = Math.round(cellW / ratio);
  const gap = Math.max(1, Math.round((GAP * cellW) / CELL_W));
  const scale = cellW / CELL_W;
  const cells = spec.tiles.map((t, i) => {
    const [fx, fy] = parseFocus(t.focus);
    const status = t.image ? (t.status || "draft") : "placeholder";
    const media = t.image
      ? `<img src="${esc(t.image)}" alt="${esc(t.post || t.id)}" style="object-position:${fx * 100}% ${fy * 100}%">`
      : `<div class="ph" style="background:${esc(t.color || "#E6E1DA")}"><span>${esc(t.cover_text || t.post || t.id)}</span></div>`;
    const badges = annotate ? `
      <div class="tag pos">${position(i)}${t.pinned ? " · закріплено" : order.has(t.id) ? ` · публікація ${order.get(t.id)}` : t.existing ? " · опубліковано" : ""}</div>
      ${status !== "approved" && !t.existing ? `<div class="tag st ${status}">${status === "placeholder" ? "заглушка" : "чернетка"}</div>` : ""}
      <div class="tag id">${esc(t.id)}${t.post ? ` — ${esc(t.post)}` : ""}</div>` : (status === "placeholder" ? `<div class="tag st placeholder">заглушка</div>` : "");
    return `<div class="c${t.existing ? " old" : ""}" data-tile="${esc(t.id)}">${media}${t.pinned ? `<svg class="pin" viewBox="0 0 24 24"><path d="M14 3l7 7-3 1-4 4 1 5-2 1-4-5-5 5-1-1 5-5-5-4 1-2 5 1 4-4z"/></svg>` : ""}${formatIcon(t.format)}${badges}</div>`;
  }).join("");
  return `<!DOCTYPE html>
<html lang="uk"><head><meta charset="utf-8"><title>${esc(spec.title || "Сітка профілю")}</title><style>
body{margin:0;padding:${Math.round(16 * scale)}px;background:#fff;font-family:"DejaVu Sans",sans-serif;width:${cellW * 3 + gap * 2}px}
.g{display:grid;grid-template-columns:repeat(3,${cellW}px);gap:${gap}px}
.c{position:relative;width:${cellW}px;height:${cellH}px;overflow:hidden;background:#eee}
.c img{width:100%;height:100%;object-fit:cover;display:block}
.ph{width:100%;height:100%;display:flex;align-items:center;justify-content:center;text-align:center;padding:${Math.round(28 * scale)}px;box-sizing:border-box;color:#3a332c;font-size:${Math.round(26 * scale)}px;line-height:1.25}
.ico,.pin{position:absolute;top:${Math.round(10 * scale)}px;right:${Math.round(10 * scale)}px;width:${Math.max(10, Math.round(26 * scale))}px;height:${Math.max(10, Math.round(26 * scale))}px;fill:#fff;stroke:#fff;stroke-width:1.6;filter:drop-shadow(0 0 2px rgba(0,0,0,.6))}
.pin{right:auto;left:${Math.round(10 * scale)}px}
.tag{position:absolute;left:8px;padding:3px 7px;border-radius:4px;font-size:15px;background:rgba(0,0,0,.72);color:#fff;max-width:${cellW - 30}px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tag.id{bottom:8px}.tag.pos{bottom:40px}.tag.st{bottom:72px}
.tag.st.draft{background:#b26b00}.tag.st.placeholder{background:#8a2b2b}${annotate ? "" : `.tag.st.placeholder{bottom:auto;top:${Math.round(10 * scale)}px;left:auto;right:${Math.round(8 * scale)}px;font-size:${Math.max(9, Math.round(15 * scale))}px}`}
.old{opacity:.55}
p.note{font-size:14px;color:#666;margin:12px 0 0;width:${cellW * 3}px}
</style></head><body><div class="g">${cells}</div>
${annotate ? `<p class="note">Позначки: Р — ряд, К — колонка. «Публікація N» — черговість: спершу N = 1. Напівпрозорі плитки — уже опубліковані пости.</p>` : ""}
</body></html>`;
}

// ---------- вимірювання в браузері ----------

// Виконується в сторінці: розміри обкладинок і чи завантажилися вони.
function imageInfoInPage() {
  return [...document.querySelectorAll(".c")].map((c) => {
    const img = c.querySelector("img");
    const r = c.getBoundingClientRect();
    return { id: c.dataset.tile, rect: { x: r.x, y: r.y, w: r.width, h: r.height },
      img: img ? { w: img.naturalWidth, h: img.naturalHeight, ok: img.complete && img.naturalWidth > 0 } : null };
  });
}

// Виконується в допоміжній сторінці: середній колір, яскравість і щільність деталей кожної видимої плитки.
function measureTilesInPage({ b64, rects }) {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = img.width; canvas.height = img.height;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(img, 0, 0);
      const S = 48;
      const small = document.createElement("canvas");
      small.width = S; small.height = S;
      const sctx = small.getContext("2d");
      resolve(rects.map((r) => {
        sctx.clearRect(0, 0, S, S);
        sctx.drawImage(canvas, r.x, r.y, r.w, r.h, 0, 0, S, S);
        const d = sctx.getImageData(0, 0, S, S).data;
        let R = 0, G = 0, B = 0, L = 0, edges = 0, n = S * S;
        const lum = new Float32Array(n);
        for (let k = 0; k < n; k++) {
          const p = k * 4;
          R += d[p]; G += d[p + 1]; B += d[p + 2];
          lum[k] = (0.2126 * d[p] + 0.7152 * d[p + 1] + 0.0722 * d[p + 2]) / 255;
          L += lum[k];
        }
        for (let y = 0; y < S; y++) for (let x = 0; x < S - 1; x++) edges += Math.abs(lum[y * S + x] - lum[y * S + x + 1]);
        for (let y = 0; y < S - 1; y++) for (let x = 0; x < S; x++) edges += Math.abs(lum[y * S + x] - lum[(y + 1) * S + x]);
        return { rgb: [R / n, G / n, B / n], light: L / n, detail: edges / (2 * S * (S - 1)) };
      }));
    };
    img.src = "data:image/png;base64," + b64;
  });
}

async function screenshotHtml(page, file, html, png) {
  fs.writeFileSync(file, html);
  await page.goto(pathToFileURL(file).href, { waitUntil: "load" });
  const box = await page.evaluate(() => ({ w: Math.ceil(document.body.scrollWidth), h: Math.ceil(document.body.scrollHeight) }));
  await page.setViewportSize({ width: box.w, height: Math.max(box.h, 100) });
  return page.screenshot({ path: png, fullPage: true });
}

// ---------- звіт ----------

function reportMarkdown(r) {
  const icon = { PASS: "✅", WARN: "⚠️", FAIL: "❌" };
  const lines = [
    `# Прев'ю сітки профілю — звіт`, ``,
    `- Сітка: ${r.title || r.spec}`,
    `- Плиток: ${r.tiles.length} (${Math.ceil(r.tiles.length / 3)} ряди), обрізання в сітці: ${r.crop}`,
    `- Підсумок: ${icon[r.status]} **${r.status}** — FAIL: ${r.counts.FAIL}, WARN: ${r.counts.WARN}`, ``,
    `## Перевірки`, ``,
  ];
  if (!r.issues.length) lines.push(`- Усі автоматичні перевірки пройдено.`);
  r.issues.forEach((i) => lines.push(`- ${icon[i.level]} ${i.message}`));
  lines.push(``, `## Черговість публікації`, ``,
    `У профілі найновіший пост показується зверху зліва, тому публікувати треба знизу вгору: спершу пост із номером 1.`, ``,
    `| Публікація | Позиція в сітці | Пост | Формат | Статус |`, `|---:|---|---|---|---|`);
  const rows = r.tiles.filter((t) => t.publish).sort((a, b) => a.publish - b.publish);
  rows.forEach((t) => lines.push(`| ${t.publish} | ${t.position} | ${t.id}${t.post ? ` — ${t.post}` : ""} | ${FORMATS[t.format] || "—"} | ${t.statusLabel} |`));
  if (!rows.length) lines.push(`| — | — | Нових постів немає | — | — |`);
  const pinned = r.tiles.filter((t) => t.pinned);
  if (pinned.length) lines.push(``, `Закріплені (${pinned.map((t) => t.id).join(", ")}) показуються першими незалежно від дати. Їх закріплюють уручну після публікації; перевір, чи вони мають лишитися закріпленими.`);
  lines.push(``, `## Що перевірено автоматично`, ``,
    `Чи знайдено й завантажено обкладинки; скільки обкладинки обрізається в сітці ${r.crop}; чи не обріжуться позначені важливі ділянки (critical: текст, обличчя, логотип); закріплені пости зверху й не більше ${MAX_PINNED}; нові пости перед уже опублікованими; заглушки й непогоджені обкладинки; однакові обкладинки поруч; сусідні плитки, майже однакові за кольором, яскравістю й щільністю деталей (евристика); неповний останній ряд.`, ``,
    `Не перевіряється автоматично: чи читається текст на обкладинці в маленькому розмірі (переглянь grid-phone.png), чи відповідає обкладинка змісту поста, загальне враження й відповідність дизайн-системі. Це оцінює людина за рубрикою GRID-VISUAL-AUDIT.md.`);
  return lines.join("\n") + "\n";
}

// ---------- головний процес ----------

export async function run({ spec: specPath, out }) {
  const specFile = path.resolve(specPath);
  const spec = readJson(specFile);
  const specDir = path.dirname(specFile);
  const issues = validateSpec(spec);
  const cropName = spec.crop || "3:4";
  const cellRatio = CROPS[cropName];
  const outDir = path.resolve(out || path.join(specDir, "grid-output"));
  const assetsDir = path.join(outDir, "assets");
  fs.mkdirSync(assetsDir, { recursive: true });

  // Обкладинки копіюються в assets/, щоб grid.html залишався переносним і редагованим.
  const tiles = spec.tiles.map((t, i) => {
    if (!t.image) return { ...t };
    const src = path.resolve(specDir, t.image);
    const ext = path.extname(src).toLowerCase();
    if (!fs.existsSync(src)) {
      issues.push({ level: "FAIL", tile: t.id, code: "image_missing", message: `${position(i)} (${t.id}): обкладинку не знайдено — ${t.image}` });
      return { ...t, image: null, status: "placeholder", missing: true };
    }
    if (!IMAGE_EXT.has(ext)) {
      issues.push({ level: "FAIL", tile: t.id, code: "image_format", message: `${position(i)} (${t.id}): формат ${ext || "без розширення"} не підтримується. Конвертуй у JPG або PNG (наприклад, HEIC з iPhone).` });
      return { ...t, image: null, status: "placeholder", missing: true };
    }
    const name = `${String(i + 1).padStart(2, "0")}-${path.basename(src).replace(/[^\w.-]+/g, "_")}`;
    fs.copyFileSync(src, path.join(assetsDir, name));
    return { ...t, image: `assets/${name}`, source: src };
  });
  const view = { ...spec, tiles };
  const order = publishOrder(tiles);

  const require = createRequire(import.meta.url);
  let chromium;
  try {
    ({ chromium } = require("playwright"));
  } catch {
    throw new InputError("Не знайдено Playwright. У хмарній сесії Claude Code він уже встановлений; в іншому середовищі див. README.");
  }
  const browser = await chromium.launch();
  let metrics = [];
  try {
    const page = await browser.newPage({ viewport: { width: 400, height: 300 }, deviceScaleFactor: 1 });
    const shot = await screenshotHtml(page, path.join(outDir, "grid.html"), gridHtml(view), path.join(outDir, "grid-preview.png"));
    const info = await page.evaluate(imageInfoInPage);
    info.forEach((cell, i) => {
      const t = tiles[i];
      if (!cell.img) return;
      if (!cell.img.ok) {
        issues.push({ level: "FAIL", tile: t.id, code: "image_broken", message: `${position(i)} (${t.id}): обкладинка не завантажилася — файл пошкоджений або це не зображення.` });
        return;
      }
      issues.push(...cropIssues(t, i, visibleCrop(cell.img.w, cell.img.h, cellRatio, parseFocus(t.focus)), cropName));
    });
    const helper = await browser.newPage();
    metrics = await helper.evaluate(measureTilesInPage, { b64: shot.toString("base64"), rects: info.map((c) => c.rect) });
    metrics = metrics.map((m, i) => (tiles[i].image && info[i].img?.ok ? m : null));
    issues.push(...rhythmIssues(tiles, metrics));

    await screenshotHtml(page, path.join(outDir, "_grid-annotated.html"), gridHtml(view, { annotate: true, order }), path.join(outDir, "grid-annotated.png"));
    // Профіль на телефоні: екран ≈ 390 px, тобто плитка ≈ 128 px завширшки.
    await screenshotHtml(page, path.join(outDir, "_grid-phone.html"), gridHtml(view, { cellW: 128 }), path.join(outDir, "grid-phone.png"));
  } finally {
    await browser.close();
  }

  const counts = { FAIL: issues.filter((x) => x.level === "FAIL").length, WARN: issues.filter((x) => x.level === "WARN").length };
  const report = {
    spec: path.relative(process.cwd(), specFile), title: spec.title || "", crop: cropName,
    status: counts.FAIL ? "FAIL" : counts.WARN ? "WARN" : "PASS", counts, issues,
    tiles: tiles.map((t, i) => {
      const status = t.image ? (t.status || "draft") : "placeholder";
      return { id: t.id, post: t.post || "", format: t.format || "", position: position(i), publish: order.get(t.id) || null,
        pinned: Boolean(t.pinned), existing: Boolean(t.existing), status,
        statusLabel: { approved: "погоджено", draft: "чернетка", placeholder: "заглушка" }[status], metrics: metrics[i] || null };
    }),
    outputs: { html: "grid.html", preview: "grid-preview.png", phone: "grid-phone.png", annotated: "grid-annotated.png" },
  };
  fs.writeFileSync(path.join(outDir, "report.json"), JSON.stringify(report, null, 2) + "\n");
  fs.writeFileSync(path.join(outDir, "report.md"), reportMarkdown(report));
  return { report, outDir };
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const args = parseArgs(process.argv.slice(2));
  if (args.help || !args.spec) {
    console.log("Використання: node grid_preview.mjs <grid.json> [--out <dir>]");
    process.exit(args.help ? 0 : 2);
  }
  run(args).then(({ report, outDir }) => {
    console.log(`${report.status} — FAIL: ${report.counts.FAIL}, WARN: ${report.counts.WARN}`);
    for (const i of report.issues) console.log(`  [${i.level}] ${i.message}`);
    console.log(`Результат: ${outDir}/report.md`);
    process.exit(report.counts.FAIL ? 1 : 0);
  }).catch((err) => {
    console.error(err instanceof InputError ? err.message : err.stack || String(err));
    process.exit(2);
  });
}
