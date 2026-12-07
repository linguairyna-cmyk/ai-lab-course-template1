#!/usr/bin/env node
// Carousel Kit — збирання, рендер і автоматична перевірка каруселі.
//
//   node carousel_kit.mjs <carousel.json> [--tokens <tokens.json>] [--out <dir>]
//
// Результат у <out> (за замовчуванням ./carousel-output поруч із carousel.json):
//   html/slide-NN.html   — редаговані HTML-слайди
//   png/slide-NN.png     — PNG у точному розмірі (1080×1350 або 1080×1440; сторіз — 1080×1920)
//   contact-sheet.png    — уся карусель в одному зображенні
//   grid-preview.png     — обкладинка в сітці профілю (обрізання 3:4)
//   report.md / report.json — результат перевірок (PASS / WARN / FAIL)
//
// Код виходу: 0 — немає FAIL; 1 — є FAIL; 2 — помилка вхідних даних або середовища.
// Нічого не публікує й не надсилає. Мережа не потрібна (крім шрифтів, якщо їх вказано URL).

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";
import { PRESETS, SLIDE_TYPES, PHOTO_TYPES, plainLength, slideHtml, focusPosition } from "./templates/templates.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const UKRAINIAN_GLYPHS = "іїєґІЇЄҐ";
const LARGE_TEXT_PX = 64; // на полотні 1080 px; на телефоні це ≈ 23 px, тобто «великий» текст за WCAG
const HEX_RE = /^#(?:[0-9a-fA-F]{3}){1,2}$/;
const IMAGE_EXT = new Set([".jpg", ".jpeg", ".png", ".webp", ".svg", ".gif", ".avif"]);
const CONTRAST_PERCENTILE = 0.1; // 90% площі під текстом мають бути не гіршими за поріг
const UPSCALE_WARN = 1.25;       // фото розтягнуте більш ніж у 1.25 раза — може бути розмитим
const DEFAULT_BODY_MIN = 40;     // мінімум основного тексту на полотні 1080 px (≈ 14.5 pt на телефоні), якщо в tokens немає type_scale.body_min
// Основний текст: абзаци й пункти списку. Підписи, нікнейм, нумерація, автор цитати — не основний текст.
// Ремесло макета (див. .claude/skills/carousel-studio/references/craft-and-polish.md)
const EMPTY_BAND_PX = 300;      // порожня горизонтальна смуга, з якої слайд виглядає незаповненим
const WALL_PARAGRAPHS = 2;      // вільного основного тексту на внутрішньому слайді — не більше 2 абзаців…
const WALL_LINES = 6;           // …і не більше 6 рядків; решту — у форму (картки, кроки, список)
const ORPHAN_SHARE = 0.3;       // останній рядок заголовка з одного слова, коротший за 30% ширини блоку
const SERIF_TEXT_MIN = 56;      // контрастні засічки дрібніше — тонкі штрихи рвуться на телефоні
const SERIF_DIGITS_MIN = 100;
const SERIF_COVER_NUMBER_MIN = 200;
// Контрастні (дисплейні) засічки. Текстові засічки на кшталт Lora чи Merriweather сюди не входять.
const CONTRAST_SERIF_RE = "playfair|cormorant|bodoni|didot|prata|abril|dm serif|gilda|yeseva|rozha|marcellus|cinzel|tenor";
// Службові знаки, які не мають бути видимі на слайді: HTML-сутності, шаблонні поля, \u-коди, теги.
export const SERVICE_MARK_RE = String.raw`&(?:[a-zA-Z]{2,8}|#\d{2,5}|#x[0-9a-fA-F]{2,5});|\{\{[^{}]{0,40}\}\}|\{(?:NB|nbsp|NBSP|shy)\}|\\u[0-9a-fA-F]{4}|<\/?[a-zA-Z][a-zA-Z0-9-]*(?:\s[^<>]*)?>`;
const TITLE_SELECTOR = "h1, h2, [data-role='title']";

const BODY_SELECTOR = "p, li, [data-role='body']";
const NOT_BODY_SELECTOR = "h1, h2, h3, blockquote, .label, .footer, .author, [data-counter], [data-role='title'], [data-role='label'], [data-role='caption'], [data-role='meta']";

// Сторіз Instagram: 1080×1920. Верх і низ закривають ім'я профілю й поле відповіді,
// тому текст має бути щонайменше на 250 px від верхнього й нижнього краю (≈ 14% висоти).
export const STORY = { width: 1080, height: 1920, safe_top: 250, safe_bottom: 250 };

export function bodyMin(tokens) {
  const v = Number(tokens.type_scale?.body_min);
  return v > 0 ? v : DEFAULT_BODY_MIN;
}

// ---------- вхідні дані ----------

export function parseArgs(argv) {
  const args = { spec: null, tokens: null, out: null, format: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--tokens") args.tokens = argv[++i];
    else if (a === "--out") args.out = argv[++i];
    else if (a === "--format") args.format = argv[++i];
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

class InputError extends Error {}

export function validateTokens(tokens) {
  const problems = [];
  const warnings = [];
  if (!PRESETS[tokens.canvas?.preset || "4:5"]) problems.push(`canvas.preset має бути "4:5" або "3:4"`);
  for (const key of ["background", "surface", "text", "muted", "accent", "accent_text"]) {
    if (!HEX_RE.test(tokens.colors?.[key] || "")) problems.push(`colors.${key}: потрібен HEX-колір, наприклад #1E1A16`);
  }
  for (const key of ["heading", "body"]) {
    if (!tokens.fonts?.[key]?.family) problems.push(`fonts.${key}.family: не вказано шрифт`);
  }
  for (const key of ["cover_title", "title", "body", "label", "min"]) {
    if (!(Number(tokens.type_scale?.[key]) > 0)) problems.push(`type_scale.${key}: потрібне число в px`);
  }
  const bm = tokens.type_scale?.body_min;
  if (bm !== undefined && !(Number(bm) > 0)) problems.push("type_scale.body_min: потрібне число в px");
  if (Number(tokens.type_scale?.body) > 0 && Number(tokens.type_scale.body) < bodyMin(tokens)) {
    warnings.push(`Основний текст у дизайн-системі ${tokens.type_scale.body}px — менше за мінімум читабельності ${bodyMin(tokens)}px (type_scale.body_min). Перевірка дасть FAIL min_body: запропонуй людині збільшити type_scale.body (рекомендовано 44px) і онови дизайн-систему лише після її погодження.`);
  }
  for (const key of ["safe_left", "safe_right", "safe_top", "safe_bottom", "gap", "radius"]) {
    if (!(Number(tokens.spacing?.[key]) >= 0)) problems.push(`spacing.${key}: потрібне число в px`);
  }
  for (const key of ["overlay", "text_on_photo"]) {
    const v = tokens.photo?.[key];
    if (v !== undefined && v !== "" && !HEX_RE.test(v)) problems.push(`photo.${key}: потрібен HEX-колір`);
  }
  const op = tokens.photo?.overlay_opacity;
  if (op !== undefined && !(op >= 0 && op <= 1)) problems.push("photo.overlay_opacity: число від 0 до 1");
  if (tokens.status !== "approved" && tokens.status !== "demo") {
    warnings.push(`Статус дизайн-системи "${tokens.status || "не вказано"}": це не затверджена версія. Результат — лише чернетка.`);
  }
  return { problems, warnings };
}

export function checkTextLimits(slides, limits = {}) {
  const issues = [];
  slides.forEach((slide, i) => {
    const n = i + 1;
    if (slide.type === "custom") return;
    if (!SLIDE_TYPES.includes(slide.type)) {
      issues.push({ level: "FAIL", slide: n, code: "unknown_type", message: `Невідомий тип слайда "${slide.type}". Доступні: ${SLIDE_TYPES.join(", ")}, custom.` });
      return;
    }
    if (PHOTO_TYPES.includes(slide.type)) {
      if (!slide.image) issues.push({ level: "FAIL", slide: n, code: "image_missing", message: `Для макета ${slide.type} потрібне фото (поле image).` });
      try { focusPosition(slide.focus); } catch (err) { issues.push({ level: "FAIL", slide: n, code: "image_focus", message: err.message }); }
    }
    const lim = limits[slide.type] || {};
    for (const [field, max] of Object.entries(lim)) {
      if (field === "items") {
        const count = (slide.items || []).length;
        if (count > max) issues.push({ level: "FAIL", slide: n, code: "text_limit", message: `Пунктів у списку ${count}, ліміт ${max}.` });
        continue;
      }
      if (field === "item") {
        (slide.items || []).forEach((item, k) => {
          const len = plainLength(item);
          if (len > max) issues.push({ level: "FAIL", slide: n, code: "text_limit", message: `Пункт ${k + 1}: ${len} знаків, ліміт ${max}.` });
        });
        continue;
      }
      const len = plainLength(slide[field]);
      if (len > max) issues.push({ level: "FAIL", slide: n, code: "text_limit", message: `Поле «${field}»: ${len} знаків, ліміт ${max}.` });
    }
  });
  return issues;
}

// ---------- перевірки в браузері (виконуються всередині сторінки) ----------

function inPageChecks({ safe, minFont, bodyMinFont, bodySel, notBodySel, glyphs, cropRect, upscaleWarn, craft }) {
  const issues = [];
  const slide = document.querySelector(".slide") || document.body;
  const sr = slide.getBoundingClientRect();
  const snippet = (el) => (el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 50);

  const parse = (c) => {
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(",").map((v) => parseFloat(v));
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };

  // 0. Фото: чи завантажилися й чи не розтягнуті
  slide.querySelectorAll("img").forEach((im) => {
    const name = (im.getAttribute("src") || "").split("/").pop();
    if (!im.complete || im.naturalWidth === 0) {
      issues.push({ level: "FAIL", code: "image_broken", message: `Фото не завантажилося: ${name}` });
      return;
    }
    if (/\.svg(\?|$)/i.test(im.getAttribute("src") || "")) return;
    const r = im.getBoundingClientRect();
    // object-fit: cover — фото масштабується так, щоб закрити всю рамку
    const scale = Math.max(r.width / im.naturalWidth, r.height / im.naturalHeight);
    if (scale > upscaleWarn) {
      issues.push({ level: "WARN", code: "image_lowres", message: `Фото ${name} (${im.naturalWidth}×${im.naturalHeight}) розтягнуте в ${scale.toFixed(1)} раза — може бути розмитим. Краще ≥ ${Math.ceil(r.width)}×${Math.ceil(r.height)} px.` });
    }
  });

  // 1. Розмір і переповнення
  document.querySelectorAll("[data-box]").forEach((box) => {
    if (box.scrollHeight > box.clientHeight + 1 || box.scrollWidth > box.clientWidth + 1) {
      issues.push({ level: "FAIL", code: "overflow", message: `Текст не вміщається в блок (${box.scrollHeight}px > ${box.clientHeight}px): «${snippet(box)}»` });
    }
  });

  // 2. Текстові елементи
  const textEls = [...slide.querySelectorAll("*")].filter((el) =>
    [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()) && getComputedStyle(el).visibility !== "hidden");
  const families = new Set();
  const cyrFamilies = new Set(); // шрифти, якими набрано кирилицю: лише від них вимагаємо і ї є ґ
  const texts = [];
  const colors = new Set();
  const titles = [];
  for (const el of textEls) {
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const fam0 = cs.fontFamily.split(",")[0].trim().replace(/^["']|["']$/g, "");
    families.add(fam0);
    if ([...el.childNodes].some((n) => n.nodeType === 3 && /[\u0400-\u04FF]/.test(n.textContent))) cyrFamilies.add(fam0);
    const x = r.left - sr.left, y = r.top - sr.top;
    if (el.closest("[data-bridge]")) {
      // Текст переходу на сусідній слайд: межі слайда перевіряються в розділі «Між слайдами».
    } else if (x < -0.5 || y < -0.5 || x + r.width > sr.width + 0.5 || y + r.height > sr.height + 0.5) {
      issues.push({ level: "FAIL", code: "out_of_canvas", message: `Текст виходить за межі слайда: «${snippet(el)}»` });
    } else if (!el.closest("[data-bleed]") &&
      (x < safe.left - 0.5 || y < safe.top - 0.5 || x + r.width > sr.width - safe.right + 0.5 || y + r.height > sr.height - safe.bottom + 0.5)) {
      issues.push({ level: "FAIL", code: "safe_zone", message: `Текст поза безпечною зоною: «${snippet(el)}»` });
    }
    if (cropRect && (x < cropRect.left - 0.5 || x + r.width > cropRect.right + 0.5 || y < cropRect.top - 0.5 || y + r.height > cropRect.bottom + 0.5)) {
      issues.push({ level: "FAIL", code: "grid_crop", message: `У сітці профілю (3:4) цей текст обріжеться: «${snippet(el)}»` });
    }
    const size = parseFloat(cs.fontSize);
    if (size < minFont - 0.01) {
      issues.push({ level: "FAIL", code: "min_font", message: `Шрифт ${size}px менший за мінімум ${minFont}px: «${snippet(el)}»` });
    } else if (size < bodyMinFont - 0.01 && el.closest(bodySel) && !el.closest(notBodySel)) {
      issues.push({ level: "FAIL", code: "min_body", message: `Основний текст ${size}px менший за мінімум читабельності ${bodyMinFont}px (на телефоні буде задрібно). Не зменшуй шрифт, щоб текст уліз: скороти текст або розділи на два слайди. Якщо це підпис, а не основний текст, познач його data-role="caption": «${snippet(el)}»` });
    }
    const fg = parse(cs.color);
    if (fg && fg.a > 0) colors.add(`${Math.round(fg.r)},${Math.round(fg.g)},${Math.round(fg.b)}`);
    if (el.matches("h2, [data-role='title']") || el.closest("h2, [data-role='title']")) {
      const t = el.closest("h2, [data-role='title']") || el;
      titles.push(parseFloat(getComputedStyle(t).fontSize));
    }
    if (fg) {
      // Контраст рахується пізніше по реальних пікселях під текстом (див. measureContrast).
      const cx = Math.max(0, x), cy = Math.max(0, y);
      const cw = Math.min(sr.width, x + r.width) - cx, ch = Math.min(sr.height, y + r.height) - cy;
      if (cw > 0 && ch > 0) texts.push({ x: cx, y: cy, w: cw, h: ch, fg, size, snippet: snippet(el) });
    }
  }

  // 3. Шрифти: чи доступні та чи мають літери і ї є ґ (евристика через ширину тексту)
  const measure = (family, fallback, text) => {
    const span = document.createElement("span");
    span.style.cssText = `position:absolute;visibility:hidden;font-size:120px;white-space:nowrap;font-family:${family ? `"${family}", ` : ""}${fallback}`;
    span.textContent = text;
    document.body.appendChild(span);
    const w = span.getBoundingClientRect().width;
    span.remove();
    return w;
  };
  const fontReport = [];
  for (const fam of families) {
    if (!fam) continue;
    const latin = "AaBbQqWw123";
    const missing = ["monospace", "serif"].every((fb) => Math.abs(measure(fam, fb, latin) - measure("", fb, latin)) < 0.5);
    const noGlyphs = cyrFamilies.has(fam) && ["monospace", "serif"].every((fb) => Math.abs(measure(fam, fb, glyphs) - measure("", fb, glyphs)) < 0.5);
    if (missing) {
      issues.push({ level: "FAIL", code: "font_missing", message: `Шрифт «${fam}» не знайдено — браузер підставив запасний. Додай файл шрифту в tokens (fonts.*.file).` });
    } else if (noGlyphs) {
      issues.push({ level: "FAIL", code: "ukrainian_glyphs", message: `Шрифт «${fam}» не має літер ${glyphs} — вони відображаються запасним шрифтом.` });
    }
    fontReport.push(fam);
  }
  // 4. Дані для перевірок «між слайдами»: елементи, які перетинають лівий або правий край,
  //    номери слайдів (data-counter) і кольори тексту.
  const crosses = (r) => ({ left: r.left - sr.left < -0.5, right: r.right - sr.left > sr.width + 0.5 });
  const edges = [];
  for (const el of slide.querySelectorAll("*")) {
    const r = el.getBoundingClientRect();
    const own = el.getAttribute("data-bridge");
    if (r.width === 0 || r.height === 0) continue;
    if (!own && r.width >= sr.width - 0.5) continue; // фон на весь слайд — не перехід
    if (r.right - sr.left <= 0.5 || r.left - sr.left >= sr.width - 0.5) continue; // повністю поза слайдом
    const c = crosses(r);
    // Елемент переходу може й не виходити за край, а лише торкатися його (дві половини на двох слайдах).
    if (own) { c.left ||= r.left - sr.left <= 1.5; c.right ||= r.right - sr.left >= sr.width - 1.5; }
    if (!c.left && !c.right) continue;
    const parent = el.parentElement && el.parentElement !== slide ? el.parentElement.getBoundingClientRect() : null;
    if (parent && parent.width < sr.width - 0.5) {
      const pc = crosses(parent);
      if ((c.left && pc.left) || (c.right && pc.right)) continue; // рахуємо лише зовнішній елемент
    }
    if (!own && el.closest("[data-bridge]")) continue; // частина вже врахованого елемента переходу
    edges.push({
      bridge: own,
      cuts: { left: r.left - sr.left < -0.5, right: r.right - sr.left > sr.width + 0.5 },
      bleed: Boolean(el.closest("[data-bleed]")),
      left: c.left, right: c.right,
      x: r.left - sr.left, y: r.top - sr.top, w: r.width, h: r.height,
      snippet: snippet(el) || el.tagName.toLowerCase(),
    });
  }

  // 5. Ремесло макета: накладки на текст, порожні смуги, суцільний текст, «вдова» в заголовку,
  //    дрібні контрастні засічки, службові знаки, капс заголовка (для перевірки серії).
  const craftData = craft ? craftChecks(craft) : { titleCaps: null };
  function craftChecks(c) {
    const sw = sr.width, sh = sr.height;
    const paints = (el) => {
      if (!(el instanceof Element) || el === slide) return false;
      if (["IMG", "SVG", "CANVAS", "VIDEO", "PICTURE"].includes(el.tagName.toUpperCase())) return true;
      if (el instanceof SVGElement) return true; // фігура SVG потрапляє в hit-test лише зафарбованою частиною
      const cs = getComputedStyle(el);
      const bg = parse(cs.backgroundColor);
      if (bg && bg.a > 0.05) return true;
      if (cs.backgroundImage && cs.backgroundImage !== "none") return true;
      if (["Top", "Right", "Bottom", "Left"].some((k) => parseFloat(cs[`border${k}Width`]) > 0 && cs[`border${k}Style`] !== "none")) return true;
      return [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    };
    const effOpacity = (el) => { let o = 1; for (let e = el; e && e !== document.documentElement; e = e.parentElement) o *= parseFloat(getComputedStyle(e).opacity); return o; };
    const label = (el) => {
      const t = snippet(el);
      if (t) return `«${t}»`;
      const id = el.id ? `#${el.id}` : "";
      const cls = typeof el.className === "string" && el.className.trim() ? `.${el.className.trim().split(/\s+/)[0]}` : "";
      return `<${el.tagName.toLowerCase()}${id}${cls}>`;
    };
    // Слова елемента з їхніми прямокутниками (останній фрагмент, якщо слово перенеслося).
    const wordRects = (el) => {
      const out = [];
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        const re = /\S+/g; let m;
        while ((m = re.exec(n.textContent))) {
          const rg = document.createRange();
          rg.setStart(n, m.index); rg.setEnd(n, m.index + m[0].length);
          const rects = [...rg.getClientRects()].filter((r) => r.width > 0 && r.height > 0);
          if (rects.length) out.push({ word: m[0], rect: rects[rects.length - 1] });
        }
      }
      return out;
    };
    // Рядки тексту: слова, згруповані за вертикаллю.
    const lines = (el) => {
      const res = [];
      for (const w of wordRects(el)) {
        const mid = (w.rect.top + w.rect.bottom) / 2;
        const line = res.find((l) => mid > l.top && mid < l.bottom);
        if (line) { line.words.push(w); line.left = Math.min(line.left, w.rect.left); line.right = Math.max(line.right, w.rect.right); }
        else res.push({ top: w.rect.top, bottom: w.rect.bottom, left: w.rect.left, right: w.rect.right, words: [w] });
      }
      return res.sort((a, b) => a.top - b.top);
    };
    const own = textEls.filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; });

    // 5.1 Щось лежить поверх тексту (предмет, картка, фото). Декор з pointer-events:none не враховується;
    //     навмисну накладку познач data-over.
    const covered = new Map();
    for (const el of own) {
      if (el.closest("[data-bridge]")) continue;
      for (const w of wordRects(el)) {
        const r = w.rect;
        const x = r.left + r.width / 2, y = r.top + r.height / 2;
        if (x < 0 || y < 0 || x >= sw || y >= sh) continue;
        for (const top of document.elementsFromPoint(x, y)) {
          if (top === el || el.contains(top) || top.contains(el)) break;
          if (top.closest("[data-over]") || !paints(top) || effOpacity(top) < 0.3) continue;
          covered.set(el, top);
          break;
        }
        if (covered.has(el)) break;
      }
    }
    for (const [el, top] of covered) {
      issues.push({ level: "FAIL", code: "text_covered", message: `${label(top)} лежить поверх тексту «${snippet(el)}» і закриває його. Посунь елемент, постав його під текст (z-index) або, якщо накладка задумана, познач її data-over.` });
    }

    // 5.2 Порожня горизонтальна смуга в межах безпечної зони. Лише для макетів з Design (custom):
    //     базові макети Kit мають сталу композицію. Фото чи картинка на весь слайд — смуги немає.
    const spans = [];
    const fullPicture = [...slide.querySelectorAll("img, svg, picture, video, canvas, [style*='background-image']")].some((el) => {
      const r = el.getBoundingClientRect();
      return r.width * r.height > 0.8 * sw * sh && effOpacity(el) > 0.3;
    }) || getComputedStyle(slide).backgroundImage.includes("url(");
    for (const el of slide.querySelectorAll("*")) {
      if (getComputedStyle(el).visibility === "hidden" || effOpacity(el) < 0.05) continue;
      if (!paints(el)) continue;
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      if (r.width * r.height > 0.8 * sw * sh) continue; // фон на весь слайд
      spans.push([Math.max(0, r.top - sr.top), Math.min(sh, r.bottom - sr.top)]);
    }
    for (const el of own) for (const l of lines(el)) spans.push([l.top - sr.top, l.bottom - sr.top]);
    spans.sort((a, b) => a[0] - b[0]);
    let y = c.safeTop;
    const gaps = [];
    for (const [a, b] of spans) {
      if (b <= y) continue;
      if (a - y > c.emptyBand) gaps.push([y, a]);
      y = Math.max(y, b);
    }
    if (sh - c.safeBottom - y > c.emptyBand) gaps.push([y, sh - c.safeBottom]);
    // Навмисне повітря з дизайн-системи: атрибут data-air на корені слайда.
    const air = slide.hasAttribute("data-air") || Boolean(slide.querySelector("[data-air]"));
    for (const [a, b] of (c.composition && !fullPicture && !air ? gaps : [])) {
      issues.push({ level: "WARN", code: "empty_band", message: `Порожня смуга ${Math.round(a)}–${Math.round(b)} px (${Math.round(b - a)} px заввишки): слайд виглядає незаповненим. Збільш форму чи предмет або розподіли блоки рівніше. Якщо це задумане повітря з дизайн-системи — познач корінь слайда data-air.` });
    }

    // 5.3 Суцільний текст: забагато вільного основного тексту поза формою (картка, плитка, мокап, список).
    //     Лише для макетів з Design (custom), як і 5.2.
    if (!c.isCover && c.composition) {
      let paragraphs = 0, lineCount = 0;
      const blocks = new Set(own.map((el) => el.closest(bodySel)).filter((b) => b && !b.closest(notBodySel) && !b.closest("li, ul, ol")));
      for (const b of blocks) {
        if ([...blocks].some((o) => o !== b && o.contains(b))) continue; // <p> всередині <li> рахуємо раз
        let inCard = false;
        for (let e = b; e && e !== slide; e = e.parentElement) {
          const cs = getComputedStyle(e);
          const bg = parse(cs.backgroundColor);
          if ((bg && bg.a > 0.05) || (e !== b && cs.backgroundImage !== "none") || ["Top", "Left"].some((k) => parseFloat(cs[`border${k}Width`]) > 0 && cs[`border${k}Style`] !== "none")) { inCard = true; break; }
        }
        if (inCard) continue;
        if ((b.textContent || "").trim().split(/\s+/).length <= 4) continue;
        paragraphs++;
        lineCount += lines(b).length;
      }
      if (paragraphs > c.wallParagraphs || lineCount > c.wallLines) {
        issues.push({ level: "WARN", code: "wall_of_text", message: `Суцільний текст: ${paragraphs} абз., ${lineCount} рядк. вільного тексту на слайді (орієнтир — до ${c.wallParagraphs} абзаців і ${c.wallLines} рядків). Залиш під заголовком 1–2 короткі рядки, а решту речень зроби частинами форми: кроки, картки, рядки списку, бульбашки чату. Затверджений текст не скорочуй — розкладай.` });
      }
    }

    // 5.4 Одне коротке слово в останньому рядку заголовка.
    for (const t of slide.querySelectorAll(c.titleSel)) {
      if (t.parentElement && t.parentElement.closest(c.titleSel)) continue;
      const ls = lines(t);
      if (ls.length < 2) continue;
      const last = ls[ls.length - 1];
      const width = Math.max(...ls.map((l) => l.right - l.left));
      if (last.words.length === 1 && last.right - last.left < c.orphanShare * width) {
        issues.push({ level: "WARN", code: "orphan_word", message: `В останньому рядку заголовка одне коротке слово «${last.words[0].word}». Розшир колонку, перенеси слово раніше (<br>) або погодь іншу розбивку: «${snippet(t)}»` });
      }
    }

    // 5.5 Контрастні засічки в дрібному розмірі.
    const serifRe = new RegExp(c.serifRe, "i");
    const smallSerif = [];
    for (const el of own) {
      const cs = getComputedStyle(el);
      const fam = cs.fontFamily.split(",")[0].replace(/["']/g, "").trim();
      if (!serifRe.test(fam)) continue;
      const size = parseFloat(cs.fontSize);
      const text = (el.textContent || "").trim();
      const digits = /^[\d\s.,:%+×–—-]+$/.test(text);
      if (c.isCover && digits && size < c.serifCoverNumberMin) {
        issues.push({ level: "WARN", code: "serif_small", message: `Число засічками «${text}» ${size}px на обкладинці: у стрічці вона втричі менша, тонкі штрихи зникнуть. Від ${c.serifCoverNumberMin}px або шрифтом без засічок з дизайн-системи.` });
      } else if (size < (digits ? c.serifDigitsMin : c.serifTextMin)) {
        smallSerif.push(`«${snippet(el).slice(0, 24)}» ${size}px (${fam})`);
      }
    }
    if (smallSerif.length) {
      issues.push({ level: "WARN", code: "serif_small", message: `Дрібні контрастні засічки: ${smallSerif.slice(0, 4).join("; ")}${smallSerif.length > 4 ? " …" : ""}. На телефоні тонкі штрихи рвуться, «4» читається як «1»: текст засічками від ${c.serifTextMin}px, цифри від ${c.serifDigitsMin}px, дрібніше — шрифтом без засічок.` });
    }

    // 5.6 Службові знаки, видимі на слайді як текст.
    const markRe = new RegExp(c.serviceRe, "g");
    const marks = new Set();
    for (const el of own) for (const n of el.childNodes) if (n.nodeType === 3) for (const m of n.textContent.matchAll(markRe)) marks.add(m[0]);
    if (marks.size) {
      issues.push({ level: "FAIL", code: "service_marks", message: `На слайді видно службові знаки: ${[...marks].slice(0, 5).map((m) => `«${m}»`).join(", ")}. Нерозривний пробіл став самим символом (U+00A0), шаблонні поля заповни текстом, теги прибери.` });
    }

    // 5.7 Капс найбільшого тексту слайда — для перевірки єдиної системи в серії.
    let titleCaps = null;
    const big = own.filter((el) => !el.closest("[data-bridge]")).map((el) => ({ el, size: parseFloat(getComputedStyle(el).fontSize) })).sort((a, b) => b.size - a.size)[0];
    if (big) {
      const t = big.el.closest(c.titleSel) || big.el;
      const letters = [...(t.textContent || "")].filter((ch) => /\p{L}/u.test(ch));
      if (letters.length >= 3) titleCaps = getComputedStyle(t).textTransform === "uppercase" || letters.filter((ch) => ch === ch.toUpperCase() && ch !== ch.toLowerCase()).length > 0.7 * letters.length;
    }
    return { titleCaps };
  }

  const counters = [...slide.querySelectorAll("[data-counter]")].map((el) => (el.textContent || "").trim());
  return {
    issues, texts, size: { width: Math.round(sr.width), height: Math.round(sr.height) }, fonts: fontReport,
    flow: { edges, counters, colors: [...colors], titles, titleCaps: craftData.titleCaps },
  };
}

// Контраст по реальних пікселях. Виконується в окремій сторінці: отримує знімок слайда,
// на якому текст зроблено прозорим (видно лише те, що під ним: фото, затемнення, картку),
// і для кожного текстового блоку рахує контраст кольору тексту з кожним пікселем під ним.
function measureContrastInPage({ b64, items, percentile }) {
  const lum = (r, g, b) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement("canvas");
      c.width = img.width; c.height = img.height;
      const ctx = c.getContext("2d");
      ctx.drawImage(img, 0, 0);
      resolve(items.map((it) => {
        const x = Math.floor(it.x), y = Math.floor(it.y);
        const w = Math.max(1, Math.min(c.width - x, Math.ceil(it.w))), h = Math.max(1, Math.min(c.height - y, Math.ceil(it.h)));
        const d = ctx.getImageData(x, y, w, h).data;
        const step = Math.max(1, Math.floor(Math.sqrt((w * h) / 40000))); // до ~40 тис. точок на блок
        const ratios = [];
        let minL = 1, maxL = 0;
        for (let yy = 0; yy < h; yy += step) {
          for (let xx = 0; xx < w; xx += step) {
            const i = (yy * w + xx) * 4;
            const bg = lum(d[i], d[i + 1], d[i + 2]);
            const a = it.fg.a;
            const fl = a < 1 ? lum(it.fg.r * a + d[i] * (1 - a), it.fg.g * a + d[i + 1] * (1 - a), it.fg.b * a + d[i + 2] * (1 - a)) : lum(it.fg.r, it.fg.g, it.fg.b);
            ratios.push((Math.max(fl, bg) + 0.05) / (Math.min(fl, bg) + 0.05));
            minL = Math.min(minL, bg); maxL = Math.max(maxL, bg);
          }
        }
        ratios.sort((p, q) => p - q);
        return {
          low: ratios[Math.floor(ratios.length * percentile)],
          median: ratios[Math.floor(ratios.length / 2)],
          worst: ratios[0],
          uniform: maxL - minL < 0.02, // однотонний фон
        };
      }));
    };
    img.onerror = () => reject(new Error("Не вдалося прочитати знімок слайда для перевірки контрасту"));
    img.src = "data:image/png;base64," + b64;
  });
}

const HIDE_TEXT_CSS = "*, *::before, *::after { color: transparent !important; text-shadow: none !important; -webkit-text-stroke: 0 !important; text-decoration-color: transparent !important; caret-color: transparent !important; }";

// ---------- перевірки «між слайдами» ----------

const MAX_SLIDES = 20;      // Instagram приймає до 20 слайдів у каруселі
const BRIDGE_TOLERANCE = 2; // px: допустимий зсув половин елемента переходу
const SEAM_DIFF = 60;       // різниця сусідніх пікселів на шві, вище якої рядок вважається «розірваним»
const SEAM_SHARE = 0.15;    // частка таких рядків, з якої шов дає WARN

const hexToRgb = (hex) => {
  let h = hex.replace("#", "");
  if (h.length === 3) h = h.split("").map((c) => c + c).join("");
  return [0, 2, 4].map((k) => parseInt(h.slice(k, k + 2), 16));
};
const rgbToHex = (rgb) => "#" + rgb.map((v) => v.toString(16).padStart(2, "0")).join("").toUpperCase();

// Кольори й шрифти, які дозволяє дизайн-система.
export function systemPalette(tokens) {
  const p = tokens.photo || {};
  return [...Object.values(tokens.colors || {}), p.text_on_photo, p.overlay].filter((v) => HEX_RE.test(v || "")).map(hexToRgb);
}
export function systemFonts(tokens) {
  return Object.values(tokens.fonts || {}).filter((f) => f && f.family).map((f) => f.family.toLowerCase());
}

const COUNTER_RE = /^0*(\d+)(?:\s*(?:\/|з|із|of)\s*0*(\d+))?$/i;

// Чиста функція: отримує дані кожного слайда (flow з inPageChecks + шви) і повертає список проблем.
// slides[i] = { edges, counters, colors, titles, fonts, seam? }, seam = { left: [[r,g,b]…], right: [[r,g,b]…] }
export function checkFlow(slides, { width, tokens }) {
  const issues = [];
  const n = slides.length;
  const add = (level, code, at, message) => issues.push({ level, code, slides: at, message });

  // 1. Кількість слайдів
  if (n > MAX_SLIDES) add("FAIL", "slide_count", [], `Слайдів ${n}, а Instagram приймає не більше ${MAX_SLIDES}. Поділи на дві каруселі або скороти.`);
  if (n === 1) add("WARN", "slide_count", [], "Лише один слайд: це звичайний пост, а не карусель.");

  // 2. Переходи між слайдами (data-bridge)
  const bridgesOn = (i, side) => slides[i].edges.filter((e) => e.bridge && e[side]);
  for (let i = 0; i < n; i++) {
    for (const e of bridgesOn(i, "right")) {
      if (i === n - 1) {
        add("FAIL", "bridge_dangling", [i + 1], `Елемент переходу «${e.bridge}» іде за правий край останнього слайда, а продовження немає.`);
        continue;
      }
      const next = bridgesOn(i + 1, "left").find((x) => x.bridge === e.bridge);
      if (!next) {
        add("FAIL", "bridge_missing", [i + 1, i + 2], `Елемент переходу «${e.bridge}» іде за правий край слайда ${i + 1}, але на слайді ${i + 2} його продовження біля лівого краю немає.`);
        continue;
      }
      const problems = [];
      if (e.cuts.right && next.cuts.left) {
        // Один і той самий елемент, розміщений на обох слайдах: геометрія має збігатися зі зсувом на ширину слайда.
        const dx = next.x - (e.x - width);
        if (Math.abs(dx) > BRIDGE_TOLERANCE) problems.push(`по горизонталі на ${Math.round(Math.abs(dx))} px`);
        if (Math.abs(next.y - e.y) > BRIDGE_TOLERANCE) problems.push(`по вертикалі на ${Math.round(Math.abs(next.y - e.y))} px`);
        if (Math.abs(next.h - e.h) > BRIDGE_TOLERANCE || Math.abs(next.w - e.w) > BRIDGE_TOLERANCE) problems.push(`за розміром (${Math.round(e.w)}×${Math.round(e.h)} і ${Math.round(next.w)}×${Math.round(next.h)} px)`);
      }
      if (problems.length) {
        add("FAIL", "bridge_misaligned", [i + 1, i + 2], `Половини елемента переходу «${e.bridge}» на слайдах ${i + 1} і ${i + 2} не стикуються: зсув ${problems.join(", ")}.`);
      }
      // Шов по пікселях: останній стовпчик слайда i і перший стовпчик слайда i+1 у рядках переходу.
      const a = slides[i].seam?.right, b = slides[i + 1].seam?.left;
      if (a && b) {
        const top = Math.max(0, Math.floor(Math.min(e.y, next.y)));
        const bottom = Math.min(a.length, b.length, Math.ceil(Math.max(e.y + e.h, next.y + next.h)));
        let torn = 0, rows = 0;
        for (let y = top; y < bottom; y++) {
          rows++;
          if (Math.max(...[0, 1, 2].map((k) => Math.abs(a[y][k] - b[y][k]))) > SEAM_DIFF) torn++;
        }
        if (rows && torn / rows > SEAM_SHARE) {
          add("WARN", "seam_mismatch", [i + 1, i + 2], `На шві між слайдами ${i + 1} і ${i + 2} елемент «${e.bridge}» видимо розривається (${Math.round((100 * torn) / rows)}% рядків не збігаються за кольором). Перевір panorama.png.`);
        }
      }
    }
    for (const e of bridgesOn(i, "left")) {
      if (i === 0) {
        add("FAIL", "bridge_orphan", [1], `Елемент переходу «${e.bridge}» виходить за лівий край першого слайда — його початок ніхто не побачить.`);
      } else if (!bridgesOn(i - 1, "right").some((x) => x.bridge === e.bridge)) {
        add("FAIL", "bridge_orphan", [i, i + 1], `Елемент переходу «${e.bridge}» на слайді ${i + 1} починається від лівого краю, але на слайді ${i} його початку біля правого краю немає.`);
      }
    }
    // Обрізані краєм елементи без позначки
    for (const e of slides[i].edges.filter((x) => !x.bridge && !x.bleed && (x.cuts.left || x.cuts.right))) {
      add("WARN", "cut_edge", [i + 1], `Слайд ${i + 1}: елемент «${e.snippet}» обрізаний ${e.cuts.right ? "правим" : "лівим"} краєм. Якщо це перехід на сусідній слайд — познач data-bridge="назва" на обох слайдах; якщо обрізання задумане — data-bleed.`);
    }
  }

  // 3. Нумерація слайдів (data-counter або лічильник шаблону)
  const withCounter = slides.map((s) => s.counters.length > 0);
  slides.forEach((s, i) => {
    for (const text of s.counters) {
      const m = text.match(COUNTER_RE);
      const ok = m && Number(m[1]) === i + 1 && (m[2] === undefined || Number(m[2]) === n);
      if (!ok) add("FAIL", "counter_wrong", [i + 1], `Номер на слайді ${i + 1}: «${text}», а має бути «${i + 1}/${n}» (або «${i + 1}»). Після зміни порядку слайдів онови нумерацію.`);
    }
  });
  if (withCounter.filter(Boolean).length >= 2) {
    const missing = withCounter.map((v, i) => (!v && i > 0 && i < n - 1 ? i + 1 : null)).filter(Boolean);
    if (missing.length) add("WARN", "counter_missing", missing, `Нумерація є на інших слайдах, але немає на ${missing.join(", ")}.`);
  }

  // 4. Сталість стилю: кольори тексту, шрифти, розмір заголовків
  const palette = systemPalette(tokens);
  const offColors = new Map();
  slides.forEach((s, i) => s.colors.forEach((c) => {
    const rgb = c.split(",").map(Number);
    if (!palette.some((p) => p.every((v, k) => Math.abs(v - rgb[k]) <= 3))) {
      const hex = rgbToHex(rgb);
      offColors.set(hex, [...(offColors.get(hex) || []), i + 1]);
    }
  }));
  for (const [hex, at] of offColors) add("WARN", "off_palette", at, `Колір тексту ${hex} (слайди ${at.join(", ")}) не з дизайн-системи.`);

  const fonts = systemFonts(tokens);
  const offFonts = new Map();
  slides.forEach((s, i) => (s.fonts || []).forEach((f) => {
    if (!fonts.includes(f.toLowerCase())) offFonts.set(f, [...(offFonts.get(f) || []), i + 1]);
  }));
  for (const [f, at] of offFonts) add("WARN", "off_system_font", at, `Шрифт «${f}» (слайди ${at.join(", ")}) не з дизайн-системи.`);

  // Заголовки внутрішніх слайдів (h2 або data-role="title") мають бути одного розміру; обкладинку не порівнюємо.
  const sizes = slides.map((s, i) => (i > 0 && s.titles.length ? Math.max(...s.titles) : null));
  const present = sizes.filter((v) => v !== null);
  if (present.length >= 3) {
    const freq = new Map();
    present.forEach((v) => freq.set(Math.round(v), (freq.get(Math.round(v)) || 0) + 1));
    const main = [...freq.entries()].sort((p, q) => q[1] - p[1] || q[0] - p[0])[0][0];
    const odd = sizes.map((v, i) => (v !== null && Math.abs(v - main) / main > 0.1 ? i + 1 : null)).filter(Boolean);
    if (odd.length) add("WARN", "title_size_jump", odd, `Заголовки на слайдах ${odd.join(", ")} іншого розміру, ніж на решті (${main} px): ${odd.map((k) => `${Math.round(sizes[k - 1])} px`).join(", ")}. Карусель «стрибає» при гортанні.`);
  }

  // 5. Капс заголовків: на внутрішніх слайдах або всі великими літерами, або всі ні.
  const inner = slides.map((s, i) => (i > 0 && i < n - 1 ? s.titleCaps : null));
  const yes = inner.map((v, i) => (v === true ? i + 1 : null)).filter(Boolean);
  const no = inner.map((v, i) => (v === false ? i + 1 : null)).filter(Boolean);
  if (yes.length && no.length) {
    const [odd, how] = yes.length <= no.length ? [yes, "великими літерами"] : [no, "не великими літерами"];
    add("WARN", "caps_mixed", odd, `Заголовки на слайдах ${odd.join(", ")} набрані ${how}, а на решті внутрішніх слайдів — інакше. Зроби одну систему на всю серію (обкладинка й фінал можуть відрізнятися).`);
  }
  return issues;
}

// Перший і останній стовпчики пікселів слайда — для перевірки шва між сусідніми слайдами.
function edgeColumnsInPage({ b64 }) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement("canvas");
      c.width = img.width; c.height = img.height;
      const ctx = c.getContext("2d");
      ctx.drawImage(img, 0, 0);
      const col = (x) => {
        const d = ctx.getImageData(x, 0, 1, c.height).data;
        const out = [];
        for (let y = 0; y < c.height; y++) out.push([d[y * 4], d[y * 4 + 1], d[y * 4 + 2]]);
        return out;
      };
      resolve({ left: col(0), right: col(c.width - 1) });
    };
    img.onerror = () => reject(new Error("Не вдалося прочитати знімок слайда для перевірки шва"));
    img.src = "data:image/png;base64," + b64;
  });
}

// ---------- службові сторінки ----------

// Слайди впритул один до одного — так видно переходи між ними.
function panoramaHtml(pngs, preset) {
  const h = 540, w = Math.round((h * preset.width) / preset.height);
  const items = pngs.map((p) => `<img src="${pathToFileURL(p).href}" width="${w}" height="${h}">`).join("");
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{margin:0;background:#2b2b2b;display:flex;width:${pngs.length * w}px}img{display:block}
</style></head><body>${items}</body></html>`;
}


function contactSheetHtml(pngs, preset) {
  const w = 300, h = Math.round((w * preset.height) / preset.width);
  const items = pngs.map((p, i) => `<figure><img src="${pathToFileURL(p).href}" width="${w}" height="${h}"><figcaption>${i + 1}</figcaption></figure>`).join("");
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{margin:0;padding:24px;background:#2b2b2b;font-family:sans-serif;display:flex;flex-wrap:wrap;gap:20px;width:${Math.min(pngs.length, 4) * (w + 20) - 20}px}
figure{margin:0;color:#ddd;text-align:center;font-size:18px}img{display:block;border-radius:6px}
</style></head><body>${items}</body></html>`;
}

function gridPreviewHtml(coverPng) {
  const cell = 260, cellH = Math.round((cell * 4) / 3);
  const cells = Array.from({ length: 9 }, (_, i) => i === 0
    ? `<div class="c"><img src="${pathToFileURL(coverPng).href}"></div>`
    : `<div class="c ph">пост ${i + 1}</div>`).join("");
  return `<!DOCTYPE html><html lang="uk"><head><meta charset="utf-8"><style>
body{margin:0;padding:20px;background:#fff;font-family:sans-serif;width:${cell * 3 + 4 + 40}px}
.g{display:grid;grid-template-columns:repeat(3,${cell}px);gap:2px}
.c{width:${cell}px;height:${cellH}px;overflow:hidden;background:#e9e9e9}
.c img{width:100%;height:100%;object-fit:cover;object-position:center}
.ph{display:flex;align-items:center;justify-content:center;color:#999;font-size:16px}
p{font-size:14px;color:#666;margin:12px 0 0}
</style></head><body><div class="g">${cells}</div>
<p>Прев'ю обкладинки в сітці профілю (обрізання 3:4 по центру). Перевір також у фактичному застосунку перед публікацією.</p></body></html>`;
}

function reportMarkdown(r) {
  const icon = { PASS: "✅", WARN: "⚠️", FAIL: "❌" };
  const lines = [
    r.format === "story" ? `# Звіт перевірки сторіз` : `# Звіт перевірки каруселі`, ``,
    `- Карусель: ${r.title || r.spec}`,
    `- Формат: ${r.preset} (${r.canvas.width}×${r.canvas.height})`,
    `- Слайдів: ${r.slides.length}`,
    `- Дизайн-система: ${r.tokens} (статус: ${r.tokensStatus || "не вказано"})`,
    `- Підсумок: ${icon[r.status]} **${r.status}** — FAIL: ${r.counts.FAIL}, WARN: ${r.counts.WARN}`, ``,
  ];
  if (r.general.length) {
    lines.push(`## Загальне`, ``);
    r.general.forEach((i) => lines.push(`- ${icon[i.level]} ${i.message}`));
    lines.push(``);
  }
  lines.push(`## Між слайдами`, ``);
  if (!r.flow.length) lines.push(`- ✅ Переходи, нумерація і сталість стилю — без зауважень.`);
  r.flow.forEach((i) => lines.push(`- ${icon[i.level]} ${i.message}`));
  if (r.outputs.panorama) lines.push(``, `Переходи між слайдами видно на \`panorama.png\` (слайди впритул один до одного).`);
  lines.push(``);
  lines.push(`## По слайдах`, ``);
  r.slides.forEach((s) => {
    lines.push(`### Слайд ${s.index} (${s.type}) — ${icon[s.status]} ${s.status}`);
    if (!s.issues.length) lines.push(`- Усі перевірки пройдено.`);
    s.issues.forEach((i) => lines.push(`- ${icon[i.level]} ${i.message}`));
    lines.push(``);
  });
  lines.push(`## Що перевірено автоматично`, ``,
    `Розмір полотна, однаковий розмір усіх слайдів, переповнення текстових блоків, вихід тексту за межі слайда й безпечної зони, обрізання обкладинки в сітці 3:4, мінімальний розмір шрифту, мінімальний розмір основного тексту (абзаци й пункти списку; типово 40 px), контраст тексту по реальних пікселях під ним — зокрема на фото (WCAG; 90% площі під текстом мають бути ≥ 3:1 для тексту від ${LARGE_TEXT_PX}px і ≥ 4.5:1 для меншого), чи завантажилися фото й чи не розтягнуті вони, доступність шрифтів і літер і ї є ґ (евристика), ліміти тексту на тип слайда.`, ``,
    `Ремесло макета: предмет, картка чи фото поверх тексту, службові знаки на слайді (\`&nbsp;\`, \`{{…}}\`, теги), порожня смуга понад ${EMPTY_BAND_PX}px, суцільний текст (понад ${WALL_PARAGRAPHS} абзаци чи ${WALL_LINES} рядків вільного тексту на внутрішньому слайді), одне коротке слово в останньому рядку заголовка, контрастні засічки дрібніше ${SERIF_TEXT_MIN}px (цифри — ${SERIF_DIGITS_MIN}px).`, ``,
    `Між слайдами: кількість слайдів (до ${MAX_SLIDES}), стикування елементів переходу (\`data-bridge\`) за геометрією і по пікселях шва, обрізані краєм елементи без позначки, правильність нумерації слайдів, кольори тексту й шрифти поза дизайн-системою, однаковий розмір заголовків внутрішніх слайдів, одна система капсу в заголовках.`, ``,
    `Не перевіряється автоматично: зміст і тон тексту, доречність фото, чи не перекриває текст обличчя або важливі деталі на фото, загальне враження. Це залишається за людиною.`);
  return lines.join("\n") + "\n";
}

// ---------- головний процес ----------

export async function run({ spec: specPath, tokens: tokensOverride, out, format }) {
  const specFile = path.resolve(specPath);
  const spec = readJson(specFile);
  const specDir = path.dirname(specFile);
  const tokensPath = path.resolve(tokensOverride || (spec.tokens ? path.resolve(specDir, spec.tokens) : path.join(HERE, "tokens.example.json")));
  const tokens = readJson(tokensPath);
  const { problems, warnings } = validateTokens(tokens);
  if (problems.length) throw new InputError(`Помилки в design tokens (${tokensPath}):\n- ${problems.join("\n- ")}`);
  if (!Array.isArray(spec.slides) || !spec.slides.length) throw new InputError("У carousel.json немає слайдів (slides).");

  for (const key of ["heading", "body", "script"]) {
    const f = tokens.fonts[key];
    if (f && f.file && !/^(https?:|file:)/.test(f.file)) f.file = pathToFileURL(path.resolve(path.dirname(tokensPath), f.file)).href;
  }

  const outDir = path.resolve(out || path.join(specDir, "carousel-output"));
  const htmlDir = path.join(outDir, "html"), pngDir = path.join(outDir, "png");
  fs.mkdirSync(htmlDir, { recursive: true });
  fs.mkdirSync(pngDir, { recursive: true });

  const fmt = format || spec.format || "carousel";
  if (!["carousel", "post", "story"].includes(fmt)) throw new InputError(`format має бути carousel, post або story, а не «${fmt}»`);
  const isStory = fmt === "story";
  if (isStory && spec.slides.some((s) => s.type !== "custom")) throw new InputError("Для сторіз підтримуються лише макети з Design (type \"custom\"). Зроби макет на полотні й запусти from_design.mjs --format story.");
  const preset = isStory ? { width: STORY.width, height: STORY.height } : PRESETS[tokens.canvas?.preset || "4:5"];
  const presetName = isStory ? "9:16 (сторіз)" : tokens.canvas?.preset || "4:5";
  const baseCss = fs.readFileSync(path.join(HERE, "templates", "base.css"), "utf8");
  const limitIssues = checkTextLimits(spec.slides, tokens.limits);

  // Фото копіюються поруч із HTML (html/assets/), щоб слайди залишалися переносними й редагованими.
  const assetsDir = path.join(htmlDir, "assets");
  const slides = spec.slides.map((slide, i) => {
    if (!slide.image) return slide;
    const src = path.resolve(specDir, slide.image);
    const ext = path.extname(src).toLowerCase();
    if (!fs.existsSync(src)) throw new InputError(`Слайд ${i + 1}: фото не знайдено — ${slide.image}`);
    if (!IMAGE_EXT.has(ext)) throw new InputError(`Слайд ${i + 1}: формат ${ext || "без розширення"} не підтримується. Конвертуй фото в JPG або PNG (наприклад, HEIC з iPhone).`);
    fs.mkdirSync(assetsDir, { recursive: true });
    const name = `${String(i + 1).padStart(2, "0")}-${path.basename(src).replace(/[^\w.-]+/g, "_")}`;
    fs.copyFileSync(src, path.join(assetsDir, name));
    return { ...slide, image: `assets/${name}` };
  });

  const htmlFiles = slides.map((slide, i) => {
    const file = path.join(htmlDir, `slide-${String(i + 1).padStart(2, "0")}.html`);
    if (slide.type === "custom") {
      if (!slide.html) throw new InputError(`Слайд ${i + 1}: для type "custom" потрібне поле html (шлях до HTML-файлу).`);
      fs.copyFileSync(path.resolve(specDir, slide.html), file);
    } else if (SLIDE_TYPES.includes(slide.type)) {
      try {
        fs.writeFileSync(file, slideHtml({ slide, tokens, index: i, total: spec.slides.length, baseCss }));
      } catch (err) {
        fs.writeFileSync(file, `<!DOCTYPE html><html><body><div class="slide"></div></body></html>`);
      }
    } else {
      fs.writeFileSync(file, `<!DOCTYPE html><html><body><div class="slide"></div></body></html>`);
    }
    return file;
  });

  const require = createRequire(import.meta.url);
  let chromium;
  try {
    ({ chromium } = require("playwright"));
  } catch {
    throw new InputError("Не знайдено Playwright. У хмарній сесії Claude Code він уже встановлений; в іншому середовищі див. README.");
  }
  const browser = await chromium.launch();
  const safe = { left: tokens.spacing.safe_left, right: tokens.spacing.safe_right, top: tokens.spacing.safe_top, bottom: tokens.spacing.safe_bottom };
  if (isStory) { safe.top = Math.max(safe.top, STORY.safe_top); safe.bottom = Math.max(safe.bottom, STORY.safe_bottom); }
  const slidesReport = [];
  const pngs = [];
  const flowData = [];
  let flowIssues = [];
  let hasBridges = false;
  try {
    const page = await browser.newPage({ viewport: { width: preset.width, height: preset.height }, deviceScaleFactor: 1 });
    const helper = await browser.newPage();
    for (let i = 0; i < htmlFiles.length; i++) {
      await page.goto(pathToFileURL(htmlFiles[i]).href);
      await page.evaluate(() => document.fonts.ready);
      // Обкладинка 4:5 у сітці профілю показується з обрізанням до 3:4 по центру.
      let cropRect = null;
      if (i === 0 && !isStory && preset.height / preset.width < 4 / 3 - 0.001) {
        const visibleW = preset.height * 3 / 4;
        const cut = (preset.width - visibleW) / 2;
        cropRect = { left: cut, right: preset.width - cut, top: 0, bottom: preset.height };
      }
      await page.evaluate(() => Promise.all([...document.images].map((im) => im.complete ? null : new Promise((r) => { im.onload = im.onerror = r; }))));
      const craft = {
        isCover: i === 0, composition: spec.slides[i].type === "custom", safeTop: safe.top, safeBottom: safe.bottom, emptyBand: EMPTY_BAND_PX,
        wallParagraphs: WALL_PARAGRAPHS, wallLines: WALL_LINES, orphanShare: ORPHAN_SHARE, titleSel: TITLE_SELECTOR,
        serifRe: CONTRAST_SERIF_RE, serifTextMin: SERIF_TEXT_MIN, serifDigitsMin: SERIF_DIGITS_MIN, serifCoverNumberMin: SERIF_COVER_NUMBER_MIN,
        serviceRe: SERVICE_MARK_RE,
      };
      const res = await page.evaluate(inPageChecks, { safe, minFont: tokens.type_scale.min, bodyMinFont: bodyMin(tokens), bodySel: BODY_SELECTOR, notBodySel: NOT_BODY_SELECTOR, glyphs: UKRAINIAN_GLYPHS, cropRect, upscaleWarn: UPSCALE_WARN, craft });
      const png = path.join(pngDir, `slide-${String(i + 1).padStart(2, "0")}.png`);
      const clip = { x: 0, y: 0, width: preset.width, height: preset.height };
      await page.screenshot({ path: png, clip });
      pngs.push(png);
      const issues = [...limitIssues.filter((x) => x.slide === i + 1), ...res.issues];
      const flow = { ...res.flow, fonts: res.fonts };
      if (flow.edges.some((e) => e.bridge)) {
        hasBridges = true;
        flow.seam = await helper.evaluate(edgeColumnsInPage, { b64: fs.readFileSync(png).toString("base64") });
      }
      flowData.push(flow);

      // Контраст: знімок без тексту → пікселі під кожним текстовим блоком.
      if (res.texts.length) {
        const hide = await page.addStyleTag({ content: HIDE_TEXT_CSS });
        const bare = await page.screenshot({ clip });
        await hide.evaluate((el) => el.remove());
        const measured = await helper.evaluate(measureContrastInPage, { b64: bare.toString("base64"), items: res.texts, percentile: CONTRAST_PERCENTILE });
        res.texts.forEach((tx, k) => {
          const m = measured[k];
          const need = tx.size >= LARGE_TEXT_PX ? 3 : 4.5;
          if (m.low < need) {
            const where = m.uniform ? "" : ` (фон неоднорідний: медіана ${m.median.toFixed(2)}:1, найгірше місце ${m.worst.toFixed(2)}:1)`;
            issues.push({ level: "FAIL", code: "contrast", message: `Контраст ${m.low.toFixed(2)}:1 на 90% площі під текстом, потрібно ≥ ${need}:1${where}: «${tx.snippet}». Посиль затемнення фото, зміни точку фокусу або колір тексту.` });
          }
        });
      }
      if (res.size.width !== preset.width || res.size.height !== preset.height) {
        issues.push({ level: "FAIL", code: "canvas_size", message: `Розмір слайда ${res.size.width}×${res.size.height}, потрібно ${preset.width}×${preset.height}.` });
      }
      const status = issues.some((x) => x.level === "FAIL") ? "FAIL" : issues.some((x) => x.level === "WARN") ? "WARN" : "PASS";
      slidesReport.push({ index: i + 1, type: spec.slides[i].type, status, issues, fonts: res.fonts, png: path.relative(outDir, png) });
    }
    flowIssues = checkFlow(flowData, { width: preset.width, tokens });
    // Службові сторінки відкриваються як файли, щоб браузер міг завантажити локальні PNG.
    const sheet = await browser.newPage({ viewport: { width: 400, height: 300 }, deviceScaleFactor: 1 });
    const pages = [["contact-sheet", contactSheetHtml(pngs, preset)]];
    if (!isStory) pages.push(["grid-preview", gridPreviewHtml(pngs[0])]);
    if (hasBridges) pages.push(["panorama", panoramaHtml(pngs, preset)]);
    for (const [name, html] of pages) {
      const file = path.join(htmlDir, `_${name}.html`);
      fs.writeFileSync(file, html);
      await sheet.goto(pathToFileURL(file).href, { waitUntil: "load" });
      const box = await sheet.evaluate(() => ({ w: Math.ceil(document.body.scrollWidth), h: Math.ceil(document.body.scrollHeight) }));
      await sheet.setViewportSize({ width: box.w, height: Math.max(box.h, 100) });
      await sheet.screenshot({ path: path.join(outDir, `${name}.png`), fullPage: true });
    }
  } finally {
    await browser.close();
  }

  const general = warnings.map((m) => ({ level: "WARN", message: m }));
  const all = [...general, ...flowIssues, ...slidesReport.flatMap((s) => s.issues)];
  const counts = { FAIL: all.filter((x) => x.level === "FAIL").length, WARN: all.filter((x) => x.level === "WARN").length };
  const report = {
    spec: path.relative(process.cwd(), specFile), title: spec.title || "", tokens: path.relative(process.cwd(), tokensPath),
    tokensStatus: tokens.status || "", format: fmt, preset: presetName, canvas: preset,
    status: counts.FAIL ? "FAIL" : counts.WARN ? "WARN" : "PASS", counts, general, flow: flowIssues, slides: slidesReport,
    outputs: { html: "html/", png: "png/", contact_sheet: "contact-sheet.png", ...(isStory ? {} : { grid_preview: "grid-preview.png" }), ...(hasBridges ? { panorama: "panorama.png" } : {}) },
  };
  fs.writeFileSync(path.join(outDir, "report.json"), JSON.stringify(report, null, 2) + "\n");
  fs.writeFileSync(path.join(outDir, "report.md"), reportMarkdown(report));
  return { report, outDir };
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const args = parseArgs(process.argv.slice(2));
  if (args.help || !args.spec) {
    console.log("Використання: node carousel_kit.mjs <carousel.json> [--tokens <tokens.json>] [--out <dir>] [--format carousel|post|story]");
    process.exit(args.help ? 0 : 2);
  }
  run(args).then(({ report, outDir }) => {
    console.log(`${report.status} — FAIL: ${report.counts.FAIL}, WARN: ${report.counts.WARN}`);
    for (const s of report.slides) for (const i of s.issues) console.log(`  [${i.level}] слайд ${s.index}: ${i.message}`);
    for (const f of report.flow) console.log(`  [${f.level}] між слайдами: ${f.message}`);
    for (const g of report.general) console.log(`  [${g.level}] ${g.message}`);
    console.log(`Результат: ${outDir}/report.md`);
    process.exit(report.counts.FAIL ? 1 : 0);
  }).catch((err) => {
    console.error(err instanceof InputError ? err.message : err.stack || String(err));
    process.exit(2);
  });
}
