#!/usr/bin/env node
// Copy Fit — чи вміститься текст слайдів у макет, ще ДО погодження тексту.
//
// Навіщо: текст каруселі погоджують раніше, ніж з'являється макет. Якщо потім виявляється,
// що при розмірі основного тексту з дизайн-системи (типово 44 px) він не вміщається,
// погоджений текст доводиться різати й погоджувати знову. Ця перевірка міряє текст
// у браузері справжніми шрифтами й розмірами з tokens, без жодного макета.
//
// Вхід — copy.json:
// {
//   "title": "Тема каруселі",
//   "format": "carousel",            // або "story" (1080×1920, поля зверху й знизу ≥ 250 px)
//   "slides": [
//     { "role": "cover", "label": "...", "title": "...", "subtitle": "..." },
//     { "title": "...", "body": "..." },                // body — рядок або масив абзаців
//     { "title": "...", "items": ["...", "..."] },
//     { "quote": "...", "author": "..." },
//     { "role": "cta", "title": "...", "body": "...", "action": "..." }
//   ],
//   "criteria": ["темна обкладинка", "мінімум тексту", "без фото"]   // необов'язково: ознаки готового результату від людини
// }
// Сторіз: "format": "story", кожен кадр — окремий елемент slides; перший кадр не вважається обкладинкою.
//   "sticker": true на кадрі — місце під наліпку (опитування, запитання, посилання) віднімається від безпечної зони.
// Пост з одним зображенням: "format": "post" і один елемент slides (текст на зображенні).
// role: cover (типово — перший слайд), cta, inner (решта). **слово** і *фраза* — як у Carousel Kit.
//
// Запуск:
//   node 03-CAROUSEL-STUDIO/carousel-kit/copy_fit.mjs copy.json --tokens .user-profile/design-tokens.json [--json]
// Код виходу: 0 — вміщається; 1 — є FAIL; 2 — помилка у вхідних файлах або середовищі.
//
// Окремо — «звучить як шаблон» (ua_tells.json): шаблонні фрази, «не X, а Y», «без X, без Y, без Z»,
// «Чому? Бо…», невидимі символи. Лише WARN-підказки, не AI-детектор; тире «—» не рахується.
//
// Це оцінка «текст + повітря»: макет з картками, фото чи предметами забирає ще місце,
// тому WARN «тісно» вже означає, що композиції майже нема де розгорнутися.
// Нічого не публікує й не надсилає.

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";
import { PRESETS, escapeHtml } from "./templates/templates.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const STORY = { width: 1080, height: 1920, safe_top: 250, safe_bottom: 250 };

export const FIT = {
  fail: 1.0, // текст займає більше, ніж уся безпечна зона
  warn: 0.8, // для композиції лишається менше 20% місця
  body_lines: 6, // понад 6 рядків вільного тексту на внутрішньому слайді — «суцільний текст»
  body_paragraphs: 2,
  title_lines: 3,
  max_slides: 20,
  body_line_height: 1.35,
};

class InputError extends Error {}

const TELLS_FILE = path.join(HERE, "ua_tells.json");

// Усі текстові поля слайда одним списком (для пошуку шаблонних фраз).
export function slideTexts(slide) {
  return ["label", "title", "subtitle", "quote", "author", "action"].flatMap((k) => asList(slide[k]))
    .concat(asList(slide.body), asList(slide.items))
    .map((t) => String(t).replace(/\*\*(.+?)\*\*/g, "$1").replace(/\*(.+?)\*/g, "$1"));
}

export function findTells(slides, tells) {
  const phrases = (tells.phrases || []).map((p) => p.toLowerCase());
  const patterns = (tells.patterns || []).map((p) => ({ ...p, re: new RegExp(p.regex, "iu") }));
  const invisible = tells.invisible ? new RegExp(tells.invisible, "u") : null;
  return slides.map((slide) => {
    const issues = [];
    for (const text of slideTexts(slide)) {
      const low = text.toLowerCase();
      const hits = phrases.filter((p) => low.includes(p));
      // «давайте розберемо» всередині «давайте розберемося» — одне попередження, не два.
      for (const p of hits.filter((p) => !hits.some((q) => q !== p && q.includes(p)))) {
        issues.push({ level: "WARN", code: "tell_phrase", message: `Шаблонна фраза «${p}» — заміни своїми словами.` });
      }
      for (const p of patterns) {
        const m = text.match(p.re);
        if (m) issues.push({ level: "WARN", code: p.code, message: `${p.message} («${m[0].trim().slice(0, 60)}»)` });
      }
      if (invisible && invisible.test(text)) issues.push({ level: "WARN", code: "invisible_char", message: "Невидимий символ у тексті (нульова ширина чи м'який перенос) — прибери." });
    }
    return issues;
  });
}

export function parseArgs(argv) {
  const args = { copy: null, tokens: null, json: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--tokens") args.tokens = argv[++i];
    else if (a === "--json") args.json = true;
    else if (!args.copy) args.copy = a;
  }
  return args;
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch (err) {
    throw new InputError(`Не вдалося прочитати ${file}: ${err.message}`);
  }
}

// **слово** → акцент, *фраза* → курсив (для вимірювання достатньо).
function inline(value) {
  return escapeHtml(value).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*(.+?)\*/g, "<em>$1</em>");
}

const asList = (v) => (v === undefined || v === null || v === "" ? [] : Array.isArray(v) ? v : [v]);

export const STICKER_RESERVE = 320; // px: орієнтовна висота наліпки опитування чи запитання на кадрі 1080×1920

export function slideRole(slide, index, total, format = "carousel") {
  if (slide.role) return slide.role;
  if (format === "story") return "inner";
  if (index === 0) return "cover";
  return total > 1 && index === total - 1 && slide.action ? "cta" : "inner";
}

export function geometry(tokens, format) {
  const isStory = format === "story";
  const preset = isStory ? STORY : PRESETS[tokens.canvas?.preset || "4:5"];
  if (!preset) throw new InputError(`Невідомий canvas.preset «${tokens.canvas?.preset}» (є: ${Object.keys(PRESETS).join(", ")})`);
  const s = tokens.spacing || {};
  const top = isStory ? Math.max(s.safe_top ?? 90, STORY.safe_top) : s.safe_top ?? 90;
  const bottom = isStory ? Math.max(s.safe_bottom ?? 100, STORY.safe_bottom) : s.safe_bottom ?? 100;
  const width = preset.width - (s.safe_left ?? 90) - (s.safe_right ?? 90);
  // Місце під нікнейм і номер слайда, якщо вони є в дизайн-системі.
  const label = tokens.type_scale?.label ?? 26;
  const footer = !isStory && (tokens.brand?.handle || tokens.brand?.show_counter) ? Math.round(label * 1.4) + (s.gap ?? 32) : 0;
  return { width, height: preset.height - top - bottom - footer, canvas: `${preset.width}×${preset.height}` };
}

function slideHtml(slide, role) {
  const parts = [];
  if (slide.label) parts.push(`<div class="label">${inline(slide.label)}</div>`);
  if (slide.title) parts.push(role === "cover" ? `<h1 data-k="title">${inline(slide.title)}</h1>` : `<h2 data-k="title">${inline(slide.title)}</h2>`);
  if (slide.subtitle) parts.push(`<p class="subtitle" data-k="body">${inline(slide.subtitle)}</p>`);
  if (slide.quote) parts.push(`<blockquote>${inline(slide.quote)}</blockquote>`);
  if (slide.author) parts.push(`<div class="label">${inline(slide.author)}</div>`);
  for (const p of asList(slide.body)) parts.push(`<p data-k="body">${inline(p)}</p>`);
  const items = asList(slide.items);
  if (items.length) parts.push(`<ul>${items.map((it) => `<li>${inline(it)}</li>`).join("")}</ul>`);
  if (slide.action) parts.push(`<p class="action">${inline(slide.action)}</p>`);
  return `<section class="box">${parts.join("")}</section>`;
}

function fontFace(font) {
  if (!font || !font.file) return "";
  return `@font-face { font-family: "${font.family}"; src: url("${font.file}"); font-weight: ${font.weight || 400}; }`;
}

export function pageHtml(slides, roles, tokens, geo) {
  const t = tokens.type_scale || {};
  const f = tokens.fonts || {};
  const gap = tokens.spacing?.gap ?? 32;
  return `<!doctype html><html><head><meta charset="utf-8"><style>
${fontFace(f.heading)}
${fontFace(f.body)}
* { box-sizing: border-box; margin: 0; padding: 0; }
body { -webkit-font-smoothing: antialiased; }
.box { width: ${geo.width}px; display: flex; flex-direction: column; gap: ${gap}px; margin-bottom: 40px;
  font-family: "${f.body?.family}", sans-serif; font-weight: ${f.body?.weight || 400}; font-size: ${t.body ?? 44}px; line-height: ${FIT.body_line_height}; }
h1, h2, blockquote { font-family: "${f.heading?.family}", serif; font-weight: ${f.heading?.weight || 700}; line-height: 1.08; }
h1 { font-size: ${t.cover_title ?? 92}px; }
h2 { font-size: ${t.title ?? 66}px; }
blockquote { font-size: ${t.title ?? 66}px; line-height: 1.2; }
.label { font-size: ${t.label ?? 26}px; text-transform: uppercase; letter-spacing: 0.08em; }
ul { padding-left: 50px; display: flex; flex-direction: column; gap: 20px; }
</style></head><body>${slides.map((s, i) => slideHtml(s, roles[i])).join("")}</body></html>`;
}

// Виконується в браузері: висота кожного слайда, рядки заголовка й основного тексту, наявність шрифтів.
function measure(fontFamilies) {
  const lines = (el) => {
    const lh = parseFloat(getComputedStyle(el).lineHeight);
    return lh > 0 ? Math.round(el.getBoundingClientRect().height / lh) : 0;
  };
  const slides = [...document.querySelectorAll(".box")].map((box) => {
    const title = box.querySelector("[data-k=title]");
    const bodies = [...box.querySelectorAll("p[data-k=body], li")];
    return {
      height: Math.ceil(box.getBoundingClientRect().height),
      title_lines: title ? lines(title) : 0,
      body_lines: bodies.reduce((n, el) => n + lines(el), 0),
      paragraphs: box.querySelectorAll("p[data-k=body]").length,
    };
  });
  const c = document.createElement("canvas").getContext("2d");
  const sample = "Ґрунтовні їжаки є всюди 0123";
  const missing = fontFamilies.filter((fam) => ["monospace", "serif"].every((fb) => {
    c.font = `40px ${fb}`;
    const base = c.measureText(sample).width;
    c.font = `40px "${fam}", ${fb}`;
    return c.measureText(sample).width === base;
  }));
  return { slides, missing };
}

export function evaluate(slides, roles, measured, geo) {
  const results = slides.map((slide, i) => {
    const m = measured[i];
    const available = geo.height - (slides[i].sticker ? STICKER_RESERVE : 0);
    const fill = m.height / available;
    const issues = [];
    const pct = Math.round(fill * 100);
    if (fill > FIT.fail) {
      issues.push({ level: "FAIL", code: "overflow", message: `Текст займає ${pct}% безпечної зони — не вміститься навіть без картинок. Скороти або розділи на два слайди.` });
    } else if (fill > FIT.warn) {
      issues.push({ level: "WARN", code: "tight", message: `Текст займає ${pct}% безпечної зони — для композиції (картки, фото, повітря) майже нема місця. Варто скоротити або розділити.` });
    }
    if (m.title_lines > FIT.title_lines) {
      issues.push({ level: "WARN", code: "long_title", message: `Заголовок — ${m.title_lines} рядки. Понад ${FIT.title_lines} рядки читаються важко; скороти.` });
    }
    if (roles[i] === "inner" && (m.body_lines > FIT.body_lines || m.paragraphs > FIT.body_paragraphs)) {
      issues.push({ level: "WARN", code: "wall_of_text", message: `Основного тексту ${m.body_lines} рядків (${m.paragraphs} абз.) — на макеті доведеться розкласти його в картки чи список. Скажи людині це заздалегідь.` });
    }
    return { slide: i + 1, role: roles[i], fill: pct, title_lines: m.title_lines, body_lines: m.body_lines, issues };
  });
  const global = [];
  if (slides.length > FIT.max_slides) global.push({ level: "FAIL", code: "too_many", message: `Слайдів ${slides.length}, Instagram приймає не більше ${FIT.max_slides}.` });
  return { slides: results, global };
}

export function statusOf(report) {
  const all = [...report.global, ...report.slides.flatMap((s) => s.issues)];
  return all.some((i) => i.level === "FAIL") ? "FAIL" : all.some((i) => i.level === "WARN") ? "WARN" : "PASS";
}

const KIND = { carousel: "карусель", post: "пост", story: "сторіз" };

export function formatReport(report) {
  const out = [
    `Copy Fit — ${report.title || KIND[report.format] || "карусель"}: ${report.status}`,
    `Безпечна зона ${report.zone.width}×${report.zone.height} px (полотно ${report.zone.canvas}), основний текст ${report.body_size} px.`,
    "",
    "| # | Роль | Заповнення | Рядків заголовка | Рядків тексту | Висновок |",
    "|---|---|---|---|---|---|",
  ];
  for (const s of report.slides) {
    const verdict = s.issues.length ? s.issues.map((i) => `${i.level}: ${i.message}`).join(" ") : "вміщається";
    out.push(`| ${s.slide} | ${s.role} | ${s.fill}% | ${s.title_lines} | ${s.body_lines} | ${verdict} |`);
  }
  for (const g of report.global) out.push("", `${g.level}: ${g.message}`);
  if (report.missing_fonts.length) out.push("", `WARN: шрифт не знайдено (${report.missing_fonts.join(", ")}) — виміряно на запасному, результат приблизний. Додай файл шрифту в tokens (fonts.*.file).`);
  if (report.criteria?.length) {
    out.push("", "Ознаки готового результату (від людини) — звір кожну перед показом макета:");
    report.criteria.forEach((c, i) => out.push(`${i + 1}. ${c}`));
  } else {
    out.push("", "Ознак готового результату не вказано (поле criteria): спитай людину на брифі.");
  }
  out.push("", "«Звучить як шаблон» — локальний список (ua_tells.json), а не AI-детектор.");
  out.push("", "Це оцінка тексту без макета. Остаточну перевірку робить carousel_kit.mjs на готових слайдах.");
  return out.join("\n");
}

export async function run({ copy: copyPath, tokens: tokensOverride }) {
  if (!copyPath) throw new InputError("Вкажи файл з текстом слайдів: node copy_fit.mjs copy.json --tokens <tokens.json>");
  const copy = readJson(copyPath);
  if (!Array.isArray(copy.slides) || !copy.slides.length) throw new InputError("У copy.json немає slides.");
  const format = copy.format || "carousel";
  if (!["carousel", "post", "story"].includes(format)) throw new InputError(`format має бути carousel, post або story, а не «${format}»`);
  const tokensPath = path.resolve(tokensOverride || path.join(HERE, "tokens.example.json"));
  const tokens = readJson(tokensPath);
  for (const key of ["heading", "body"]) {
    const f = tokens.fonts?.[key];
    if (!f?.family) throw new InputError(`У tokens немає fonts.${key}.family`);
    if (f.file && !/^(https?:|file:)/.test(f.file)) f.file = pathToFileURL(path.resolve(path.dirname(tokensPath), f.file)).href;
  }
  const geo = geometry(tokens, format);
  const roles = copy.slides.map((s, i) => slideRole(s, i, copy.slides.length, format));

  const require = createRequire(import.meta.url);
  let chromium;
  try {
    ({ chromium } = require("playwright"));
  } catch {
    throw new InputError("Не знайдено Playwright. У хмарній сесії Claude Code він уже встановлений.");
  }
  const browser = await chromium.launch();
  let measured;
  try {
    const page = await browser.newPage({ viewport: { width: geo.width + 40, height: 1000 } });
    await page.setContent(pageHtml(copy.slides, roles, tokens, geo), { waitUntil: "load" });
    await page.evaluate(() => document.fonts.ready);
    measured = await page.evaluate(measure, [...new Set([tokens.fonts.heading.family, tokens.fonts.body.family])]);
  } finally {
    await browser.close();
  }
  const tells = fs.existsSync(TELLS_FILE) ? readJson(TELLS_FILE) : {};
  const report = {
    title: copy.title || "",
    format,
    criteria: asList(copy.criteria).map(String),
    zone: geo,
    body_size: tokens.type_scale?.body ?? 44,
    missing_fonts: measured.missing,
    ...evaluate(copy.slides, roles, measured.slides, geo),
  };
  findTells(copy.slides, tells).forEach((list, i) => report.slides[i].issues.push(...list));
  report.status = statusOf(report);
  return report;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = parseArgs(process.argv.slice(2));
  run(args).then(
    (report) => {
      console.log(args.json ? JSON.stringify(report, null, 2) : formatReport(report));
      process.exit(report.status === "FAIL" ? 1 : 0);
    },
    (err) => {
      console.error(err instanceof InputError ? err.message : err.stack || String(err));
      process.exit(2);
    },
  );
}
