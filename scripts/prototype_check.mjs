#!/usr/bin/env node
// Prototype Check — автоматична перевірка HTML-прототипів App Builder і Website Builder.
//
//   node scripts/prototype_check.mjs <папка-або-index.html> [--type site|app] [--release]
//                                    [--routes "#/,#/lesson/1"] [--tokens <design-tokens.json>] [--out <dir>]
//
//   --type site     сайт / лендінг (за замовчуванням): суворіше до SEO-метаданих і структури заголовків
//   --type app      застосунок: додатково обходить hash-маршрути (#/...), знайдені в посиланнях
//   --release       перевірка перед production: заглушки [ЗАГЛУШКА ...] та відсутні метадані стають FAIL
//   --routes        додаткові hash-маршрути, які треба відкрити (через кому); те саме можна
//                   оголосити в самому прототипі: <meta name="prototype-routes" content="#/empty, #/error">
//                   Сторінки без прямого посилання (наприклад, «дякуємо» після форми):
//                   <meta name="prototype-pages" content="thank-you.html">
//   --tokens        параметри дизайн-системи (той самий формат, що в Carousel Kit:
//                   .user-profile/design-tokens.json). Без прапорця береться design-tokens.json
//                   з папки прототипу, якщо він там є. Без параметрів перевірка дизайн-системи пропускається.
//   --out           куди покласти звіт і скриншоти (за замовчуванням ./prototype-check-output)
//
// Що перевіряє (локально, без мережі):
//   - мова сторінки, viewport, title, description, заголовки, alt у зображень
//   - підписи полів форм і доступні назви кнопок/посилань
//   - локальні посилання й якорі, дубльовані id
//   - горизонтальний скрол на телефоні (375 px) і desktop (1280 px)
//   - помилки JavaScript у консолі й зламані локальні файли
//   - контраст тексту (WCAG AA: 4.5 : 1, великий текст 3 : 1)
//   - розмір елементів, на які натискають пальцем (≥ 24 px — FAIL, < 44 px — WARN)
//   - схожі на секрети рядки (ключі, токени ботів, JWT, service_role)
//   - заглушки [ЗАГЛУШКА ...] — у прототипі це норма, у --release — FAIL
//   - робота з клавіатури: обхід клавішею Tab, видимий фокус, пастки фокусу,
//     «кнопки» з div/span, до яких не дістатися клавіатурою
//   - дизайн-система (з --tokens): шрифт не з дизайн-системи або не завантажився — FAIL;
//     кольори поза палітрою — WARN; незатверджена дизайн-система — WARN
//     (елементи всередині [data-prototype-only], напр. банер «це прототип», не перевіряються)
// Зовнішні запити (CDN, шрифти, аналітика) блокуються й позначаються WARN: прототип має працювати офлайн.
//
// Результат: <out>/report.md, <out>/report.json, <out>/screens/*.png
// Код виходу: 0 — немає FAIL; 1 — є FAIL; 2 — помилка вхідних даних або середовища.
// Не є заміною Lighthouse чи ручної перевірки з екранним читачем.

import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

export const VIEWPORTS = {
  mobile: { width: 375, height: 812 },
  desktop: { width: 1280, height: 800 },
};
const MAX_PAGES = 30;
const TEXT_EXT = new Set([".html", ".htm", ".css", ".js", ".mjs", ".json", ".md", ".txt", ".toml", ".svg"]);
const PLACEHOLDER_RE = /\[ЗАГЛУШКА[^\]]*\]/g;

export const SECRET_PATTERNS = [
  ["API-ключ (sk-…)", /\bsk-[A-Za-z0-9_-]{20,}/],
  ["GitHub token", /\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})/],
  ["AWS key", /\bAKIA[0-9A-Z]{16}\b/],
  ["Telegram bot token", /\b\d{8,10}:[A-Za-z0-9_-]{35}\b/],
  ["JWT / Supabase key", /\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/],
  ["service_role key у коді", /service_role[A-Za-z_]*\s*[:=]\s*["'`][^"'`\s]{8,}/i],
];

class InputError extends Error {}

export function parseArgs(argv) {
  const args = { target: null, type: "site", release: false, routes: [], tokens: null, out: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--type") args.type = argv[++i];
    else if (a === "--release") args.release = true;
    else if (a === "--routes") args.routes = (argv[++i] || "").split(",").map((s) => s.trim()).filter(Boolean);
    else if (a === "--out") args.out = argv[++i];
    else if (a === "--tokens") args.tokens = argv[++i];
    else if (a === "-h" || a === "--help") args.help = true;
    else if (!args.target) args.target = a;
  }
  return args;
}

// ---------- статичні перевірки файлів ----------

function walk(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name === "prototype-check-output" || entry.name.startsWith(".git")) continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walk(full));
    else out.push(full);
  }
  return out;
}

export function scanFiles(root) {
  const secrets = [];
  const placeholders = [];
  for (const file of walk(root)) {
    if (!TEXT_EXT.has(path.extname(file).toLowerCase())) continue;
    const rel = path.relative(root, file);
    const lines = fs.readFileSync(file, "utf8").split(/\r?\n/);
    lines.forEach((line, i) => {
      for (const [label, re] of SECRET_PATTERNS) {
        if (re.test(line)) secrets.push(`${rel}:${i + 1}: ${label}`);
      }
      const found = line.match(PLACEHOLDER_RE);
      if (found) for (const f of found) placeholders.push(`${rel}:${i + 1}: ${f}`);
    });
  }
  return { secrets, placeholders };
}

// ---------- перевірки в браузері ----------

// Виконується всередині сторінки. Повертає факти; рішення PASS/WARN/FAIL приймає Node-частина.
function inspectPage() {
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== "hidden" && cs.display !== "none" && Number(cs.opacity) > 0.05;
  };
  const describe = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += `#${el.id}`;
    else if (el.classList.length) s += "." + [...el.classList].slice(0, 2).join(".");
    const text = (el.innerText || el.getAttribute("aria-label") || "").trim().replace(/\s+/g, " ").slice(0, 40);
    return text ? `${s} «${text}»` : s;
  };
  const accName = (el) => {
    const label = el.getAttribute("aria-label") || el.getAttribute("title") || "";
    const by = el.getAttribute("aria-labelledby");
    const byText = by ? by.split(/\s+/).map((id) => document.getElementById(id)?.innerText || "").join(" ") : "";
    const imgAlt = [...el.querySelectorAll("img[alt], svg[aria-label]")].map((i) => i.getAttribute("alt") || i.getAttribute("aria-label")).join(" ");
    return (el.innerText + " " + label + " " + byText + " " + imgAlt + " " + (el.value && el.tagName === "INPUT" ? el.value : "")).trim();
  };

  const facts = {
    lang: document.documentElement.getAttribute("lang") || "",
    title: document.title.trim(),
    viewport: document.querySelector('meta[name="viewport"]')?.getAttribute("content") || "",
    description: document.querySelector('meta[name="description"]')?.getAttribute("content")?.trim() || "",
    ogTitle: !!document.querySelector('meta[property="og:title"]'),
    favicon: !!document.querySelector('link[rel~="icon"]'),
    h1: [...document.querySelectorAll("h1")].filter(visible).length,
    headings: [...document.querySelectorAll("h1,h2,h3")].filter(visible).length,
    imgNoAlt: [...document.querySelectorAll("img")].filter((i) => !i.hasAttribute("alt")).map((i) => i.getAttribute("src") || "img"),
    unlabeled: [],
    unnamed: [],
    badAnchors: [],
    emptyHash: 0,
    duplicateIds: [],
    links: [],
    hashRoutes: (document.querySelector('meta[name="prototype-routes"]')?.getAttribute("content") || "")
      .split(",").map((x) => x.trim()).filter((x) => x.startsWith("#")),
    extraPages: (document.querySelector('meta[name="prototype-pages"]')?.getAttribute("content") || "")
      .split(",").map((x) => x.trim()).filter(Boolean),
    contrast: [],
    contrastSkipped: 0,
    contrastChecked: 0,
  };

  for (const el of document.querySelectorAll("input, select, textarea")) {
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (["hidden", "submit", "button", "reset", "image"].includes(type)) continue;
    const labelled = (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || el.closest("label") ||
      el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || el.getAttribute("title");
    if (!labelled) facts.unlabeled.push(describe(el) + (el.name ? ` name="${el.name}"` : ""));
  }
  for (const el of document.querySelectorAll('button, a[href], [role="button"], input[type="submit"], input[type="button"]')) {
    if (!visible(el)) continue;
    if (!accName(el)) facts.unnamed.push(describe(el) + (el.getAttribute("href") ? ` href="${el.getAttribute("href")}"` : ""));
  }
  const ids = {};
  for (const el of document.querySelectorAll("[id]")) ids[el.id] = (ids[el.id] || 0) + 1;
  facts.duplicateIds = Object.entries(ids).filter(([, n]) => n > 1).map(([id, n]) => `${id} ×${n}`);

  for (const a of document.querySelectorAll("a[href]")) {
    const href = a.getAttribute("href").trim();
    if (href === "#") { facts.emptyHash++; continue; }
    if (href.startsWith("#/")) { facts.hashRoutes.push(href); continue; }
    if (href.startsWith("#")) {
      const id = decodeURIComponent(href.slice(1));
      if (!document.getElementById(id) && !document.getElementsByName(id).length) facts.badAnchors.push(href);
      continue;
    }
    if (/^(mailto:|tel:|https?:|javascript:|data:)/i.test(href)) continue;
    facts.links.push(href);
  }

  // Контраст: колір тексту проти складеного фону предків.
  const parse = (c) => {
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const over = (top, bottom) => ({
    r: top.r * top.a + bottom.r * (1 - top.a),
    g: top.g * top.a + bottom.g * (1 - top.a),
    b: top.b * top.a + bottom.b * (1 - top.a),
    a: 1,
  });
  const lum = ({ r, g, b }) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };
  const seen = new Set();
  for (const el of document.body.querySelectorAll("*")) {
    if (["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "svg", "OPTION"].includes(el.tagName)) continue;
    const hasText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 0);
    if (!hasText || !visible(el)) continue;
    const chain = [];
    let unknown = false;
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const cs = getComputedStyle(node);
      if (cs.backgroundImage && cs.backgroundImage !== "none") { unknown = true; break; }
      const bg = parse(cs.backgroundColor);
      if (bg && bg.a > 0) chain.push(bg);
    }
    if (unknown) { facts.contrastSkipped++; continue; }
    let bg = { r: 255, g: 255, b: 255, a: 1 };
    for (let i = chain.length - 1; i >= 0; i--) bg = over(chain[i], bg);
    const cs = getComputedStyle(el);
    const fg = over(parse(cs.color) || { r: 0, g: 0, b: 0, a: 1 }, bg);
    const size = parseFloat(cs.fontSize);
    const bold = Number(cs.fontWeight) >= 700;
    const large = size >= 24 || (bold && size >= 18.66);
    const need = large ? 3 : 4.5;
    const r = ratio(fg, bg);
    facts.contrastChecked++;
    if (r + 0.005 < need) {
      const key = `${cs.color}|${bg.r},${bg.g},${bg.b}|${need}`;
      if (seen.has(key)) continue;
      seen.add(key);
      facts.contrast.push(`${describe(el)}: ${r.toFixed(2)} : 1 (потрібно ${need} : 1)`);
    }
  }
  return facts;
}

function inspectLayout(isMobile) {
  const vw = document.documentElement.clientWidth;
  const overflow = document.documentElement.scrollWidth - vw;
  const wide = [];
  if (overflow > 1) {
    for (const el of document.body.querySelectorAll("*")) {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.right > vw + 1) {
        // лише найглибші винуватці
        if (![...el.children].some((c) => c.getBoundingClientRect().right > vw + 1)) {
          let s = el.tagName.toLowerCase();
          if (el.id) s += `#${el.id}`;
          else if (el.classList.length) s += "." + [...el.classList].slice(0, 2).join(".");
          wide.push(`${s} (виходить на ${Math.round(r.right - vw)} px)`);
          if (wide.length >= 5) break;
        }
      }
    }
  }
  const small = [];
  const tiny = [];
  if (isMobile) {
    const targets = document.querySelectorAll('button, [role="button"], input:not([type="hidden"]), select, textarea, nav a, a.btn, a.button, .btn');
    for (const el of targets) {
      // чекбокс/радіо всередині <label>: натискати можна на весь підпис
      const wrap = el.matches('input[type="checkbox"], input[type="radio"]') ? el.closest("label") : null;
      const r = (wrap || el).getBoundingClientRect();
      const cs = getComputedStyle(el);
      if (r.width === 0 || r.height === 0 || cs.visibility === "hidden") continue;
      const min = Math.min(r.width, r.height);
      let s = el.tagName.toLowerCase() + (el.id ? `#${el.id}` : el.classList.length ? "." + el.classList[0] : "");
      const t = (el.innerText || el.getAttribute("aria-label") || el.getAttribute("name") || "").trim().slice(0, 30);
      if (t) s += ` «${t}»`;
      const item = `${s}: ${Math.round(r.width)}×${Math.round(r.height)} px`;
      if (min < 24) tiny.push(item);
      else if (min < 44) small.push(item);
    }
  }
  return { overflow: Math.max(0, Math.round(overflow)), wide, small, tiny };
}

// ---------- дизайн-система ----------

const HEX_RE = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
const GENERIC_FONTS = new Set(["serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-serif", "ui-sans-serif", "ui-monospace", "ui-rounded", "emoji", "math", "fangsong", "-apple-system", "blinkmacsystemfont"]);

export function hexToRgb(hex) {
  let h = hex.replace("#", "");
  if (h.length === 3) h = [...h].map((c) => c + c).join("");
  return { r: parseInt(h.slice(0, 2), 16), g: parseInt(h.slice(2, 4), 16), b: parseInt(h.slice(4, 6), 16) };
}

// Палітра й шрифти з design-tokens.json (формат Carousel Kit + необов'язковий розділ "web").
export function tokensForWeb(tokens) {
  const problems = [];
  const palette = [];
  const collect = (obj, prefix) => {
    if (!obj || typeof obj !== "object") return;
    for (const [k, v] of Object.entries(obj)) {
      if (typeof v === "string" && HEX_RE.test(v)) palette.push({ name: prefix + k, hex: v.toLowerCase(), ...hexToRgb(v) });
      else if (typeof v === "string" && v && k !== "$comment") problems.push(`${prefix}${k}: "${v}" — потрібен HEX-колір`);
    }
  };
  collect(tokens.colors, "colors.");
  if (tokens.photo) collect({ overlay: tokens.photo.overlay, text_on_photo: tokens.photo.text_on_photo }, "photo.");
  collect(tokens.web?.colors, "web.colors.");
  if (!palette.length) problems.push("colors: немає жодного HEX-кольору");
  const families = [];
  for (const src of [tokens.fonts, tokens.web?.fonts]) {
    if (!src) continue;
    for (const v of Object.values(src)) {
      const fam = typeof v === "string" ? v : v?.family;
      if (fam && !families.some((f) => f.toLowerCase() === fam.toLowerCase())) families.push(fam);
    }
  }
  if (!families.length) problems.push("fonts: не вказано жодного шрифту (fonts.heading.family, fonts.body.family)");
  return { palette, families, status: tokens.status || "", problems };
}

export function nearestColor(rgb, palette) {
  let best = null;
  for (const c of palette) {
    const d = Math.hypot(rgb.r - c.r, rgb.g - c.g, rgb.b - c.b);
    if (!best || d < best.d) best = { ...c, d };
  }
  return best;
}

// Виконується в сторінці: які шрифти реально відмальовано й які кольори використано.
async function inspectDesign(tokenFamilies) {
  await document.fonts.ready;
  const GENERIC = new Set(["serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-serif", "ui-sans-serif", "ui-monospace", "ui-rounded", "emoji", "math", "fangsong", "-apple-system", "blinkmacsystemfont"]);
  const canvas = document.createElement("canvas").getContext("2d");
  const sample = "Абвгґдеєжзиіїйк Wwmli 0123";
  const width = (font) => { canvas.font = `32px ${font}`; return canvas.measureText(sample).width; };
  const availableCache = new Map();
  const available = (fam) => {
    const key = fam.toLowerCase();
    if (GENERIC.has(key)) return true;
    if (!availableCache.has(key)) {
      const q = `"${fam.replace(/"/g, "")}"`;
      availableCache.set(key, ["monospace", "serif", "sans-serif"].some((g) => Math.abs(width(`${q}, ${g}`) - width(g)) > 0.5));
    }
    return availableCache.get(key);
  };
  const split = (stack) => stack.split(",").map((s) => s.trim().replace(/^["']|["']$/g, "")).filter(Boolean);
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== "hidden" && cs.display !== "none" && Number(cs.opacity) > 0.05;
  };
  const describe = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += `#${el.id}`;
    else if (el.classList.length) s += "." + [...el.classList].slice(0, 2).join(".");
    return s;
  };
  const parse = (c) => {
    const m = c && c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const fonts = {}; // rendered family -> { count, example, declared, missing: [] }
  const colors = {}; // "r,g,b" -> { count, where: Set, example }
  const addColor = (raw, where, el) => {
    const c = parse(raw);
    if (!c || c.a < 0.05) return;
    const key = `${c.r},${c.g},${c.b}`;
    colors[key] ||= { rgb: { r: c.r, g: c.g, b: c.b }, count: 0, where: [], examples: [] };
    const e = colors[key];
    e.count++;
    if (!e.where.includes(where)) e.where.push(where);
    if (e.examples.length < 3) e.examples.push(describe(el));
  };
  for (const el of document.body.querySelectorAll("*")) {
    if (["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "OPTION", "BR"].includes(el.tagName)) continue;
    if (el.closest("[data-prototype-only], svg")) continue;
    if (!visible(el)) continue;
    const cs = getComputedStyle(el);
    const hasText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 0) ||
      ["TEXTAREA", "SELECT", "BUTTON"].includes(el.tagName) ||
      (el.tagName === "INPUT" && !["checkbox", "radio", "range", "color", "file", "image"].includes((el.type || "").toLowerCase()));
    if (hasText) {
      const stack = split(cs.fontFamily);
      const rendered = stack.find(available) || "(шрифт браузера за замовчуванням)";
      const missing = stack.filter((f) => !available(f) && tokenFamilies.some((t) => t.toLowerCase() === f.toLowerCase()));
      fonts[rendered] ||= { count: 0, examples: [], missing: [] };
      const fe = fonts[rendered];
      fe.count++;
      if (fe.examples.length < 3) fe.examples.push(describe(el));
      for (const m of missing) if (!fe.missing.includes(m)) fe.missing.push(m);
      addColor(cs.color, "текст", el);
    }
    addColor(cs.backgroundColor, "фон", el);
    if (parseFloat(cs.borderTopWidth) > 0 && cs.borderTopStyle !== "none") addColor(cs.borderTopColor, "рамка", el);
  }
  const tokenAvailability = Object.fromEntries(tokenFamilies.map((f) => [f, available(f)]));
  return { fonts, colors: Object.values(colors), tokenAvailability };
}

export function checkDesign(d, web, { pageLabel, add }) {
  const tokenSet = new Set(web.families.map((f) => f.toLowerCase()));
  const notLoaded = Object.entries(d.tokenAvailability).filter(([, ok]) => !ok).map(([f]) => f);
  const used = Object.keys(d.fonts);
  const foreign = used.filter((f) => !tokenSet.has(f.toLowerCase()));
  if (notLoaded.length) {
    const usedMissing = notLoaded.filter((f) => Object.values(d.fonts).some((x) => x.missing.includes(f)));
    if (usedMissing.length) add("FAIL", "Шрифт дизайн-системи не завантажився", pageLabel,
      `${usedMissing.join(", ")} — браузер підставив інший шрифт. Додай файл шрифту в папку прототипу (@font-face) або встанови його`);
  }
  if (foreign.length) {
    add("FAIL", "Шрифт не з дизайн-системи", pageLabel, foreign.map((f) => {
      const x = d.fonts[f];
      return `«${f}» (${x.count} ел., напр. ${x.examples.join(", ")})${x.missing.length ? ` — замість ${x.missing.join(", ")}` : ""}`;
    }).join("; ") + `. Дозволені: ${web.families.join(", ")}`);
  } else if (used.length) {
    add("PASS", "Шрифти з дизайн-системи", pageLabel, used.join(", "));
  }
  const off = [];
  for (const c of d.colors) {
    const near = nearestColor(c.rgb, web.palette);
    if (near && near.d <= 12) continue;
    const hex = "#" + [c.rgb.r, c.rgb.g, c.rgb.b].map((v) => v.toString(16).padStart(2, "0")).join("");
    off.push({ hex, count: c.count, text: `${hex} (${c.where.join(", ")}; ${c.count} ел., напр. ${c.examples.join(", ")}; найближчий у палітрі — ${near ? `${near.name} ${near.hex}` : "—"})` });
  }
  off.sort((a, b) => b.count - a.count);
  if (off.length) add("WARN", "Кольори поза палітрою", pageLabel,
    `${off.length} шт.: ` + off.slice(0, 8).map((o) => o.text).join("; ") + (off.length > 8 ? "; …" : "") +
    ". Заміни на кольори з дизайн-системи або, якщо колір потрібен (рамки, фокус, помилки), погодь його й додай у web.colors");
  else add("PASS", "Кольори з палітри", pageLabel, `усі ${d.colors.length} кольорів збігаються з дизайн-системою`);
}

// ---------- клавіатура ----------

// Статична частина: позначає елементи, на які можна перейти Tab, і запам'ятовує їхній вигляд без фокусу.
function prepareKeyboard() {
  const style = document.createElement("style");
  style.textContent = "*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}";
  document.head.appendChild(style);
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== "hidden" && cs.display !== "none";
  };
  const describe = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += `#${el.id}`;
    else if (el.classList.length) s += "." + [...el.classList].slice(0, 2).join(".");
    const text = (el.innerText || el.getAttribute("aria-label") || el.getAttribute("name") || "").trim().replace(/\s+/g, " ").slice(0, 30);
    return text ? `${s} «${text}»` : s;
  };
  const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex], [contenteditable="true"]';
  const isFocusable = (el) => el.matches(FOCUSABLE) && el.getAttribute("tabindex") !== "-1";
  const snap = (el) => {
    const cs = getComputedStyle(el);
    return [cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) > 0 ? `${cs.outlineStyle} ${cs.outlineWidth} ${cs.outlineColor}` : "none",
      cs.boxShadow, cs.backgroundColor, cs.color, cs.borderTopColor, cs.borderBottomColor, cs.textDecorationLine].join("|");
  };
  window.__pcKb = { snap, describe, base: new Map() };
  let n = 0;
  const candidates = [];
  for (const el of document.querySelectorAll(FOCUSABLE)) {
    if (!isFocusable(el)) continue;
    el.setAttribute("data-pc-kb", String(n));
    window.__pcKb.base.set(String(n), snap(el));
    if (visible(el) || el.classList.contains("skip-link")) candidates.push({ id: String(n), label: describe(el) });
    n++;
  }
  // Схоже на кнопку, але клавіатурою не дістатися.
  const ROLES = ["button", "link", "tab", "menuitem", "checkbox", "switch", "option", "radio"];
  const unreachable = [];
  const suspicious = [];
  for (const el of document.body.querySelectorAll("*")) {
    if (el.matches(FOCUSABLE) || el.closest("[data-prototype-only]") || !visible(el)) continue;
    if (["LABEL", "OPTION", "svg", "path"].includes(el.tagName)) continue;
    const role = el.getAttribute("role");
    if (el.hasAttribute("onclick") || (role && ROLES.includes(role))) { unreachable.push(describe(el)); continue; }
    const cs = getComputedStyle(el);
    if (cs.cursor === "pointer" && getComputedStyle(el.parentElement || el).cursor !== "pointer" &&
      !el.closest(FOCUSABLE) && !el.querySelector(FOCUSABLE) && !el.closest("label")) suspicious.push(describe(el));
  }
  return { candidates, unreachable: unreachable.slice(0, 10), suspicious: suspicious.slice(0, 10) };
}

function focusedState() {
  const el = document.activeElement;
  if (!el || el === document.body || el === document.documentElement) return null;
  const id = el.getAttribute("data-pc-kb");
  const kb = window.__pcKb;
  const base = id != null ? kb.base.get(id) : null;
  const now = kb.snap(el);
  const outline = now.split("|")[0] !== "none";
  return { id, label: kb.describe(el), visibleFocus: outline || (base != null && base !== now) };
}

async function checkKeyboard(page, { pageLabel, add }) {
  const prep = await page.evaluate(prepareKeyboard);
  if (prep.unreachable.length) add("FAIL", "Недоступно з клавіатури", pageLabel,
    `елементи з onclick / role кнопки чи посилання без tabindex: ${prep.unreachable.join("; ")}. Використовуй <button> або <a href>`);
  if (prep.suspicious.length) add("WARN", "Схоже на кнопку, але без клавіатури", pageLabel,
    `курсор «рука», але Tab сюди не переходить: ${prep.suspicious.join("; ")}`);
  if (!prep.candidates.length) return;
  await page.evaluate(() => { document.activeElement?.blur?.(); window.scrollTo(0, 0); });
  const reached = new Map();
  const noFocus = new Map();
  let prev = null;
  let repeats = 0;
  let trapped = null;
  const limit = Math.min(prep.candidates.length + 10, 120);
  for (let i = 0; i < limit; i++) {
    await page.keyboard.press("Tab");
    const s = await page.evaluate(focusedState);
    if (!s) { if (reached.size) break; continue; }
    const key = s.id ?? s.label;
    if (reached.has(key) && key !== prev) break; // пройшли коло
    if (key === prev) { if (++repeats >= 2) { trapped = s.label; break; } } else repeats = 0;
    reached.set(key, s.label);
    if (!s.visibleFocus) noFocus.set(key, s.label);
    prev = key;
  }
  if (trapped) add("FAIL", "Пастка фокусу", pageLabel, `клавіша Tab не виходить з елемента ${trapped}`);
  if (noFocus.size) add("FAIL", "Видимий фокус", pageLabel,
    `не видно, де фокус, на ${noFocus.size} ел.: ${[...noFocus.values()].slice(0, 8).join("; ")}. Додай стиль :focus-visible (наприклад, outline)`);
  const missed = prep.candidates.filter((c) => !reached.has(c.id));
  if (missed.length && !trapped) add("WARN", "Обхід клавішею Tab", pageLabel,
    `не дійшли до ${missed.length} ел.: ${missed.slice(0, 6).map((m) => m.label).join("; ")}`);
  if (!noFocus.size && !trapped) add("PASS", "Робота з клавіатури", pageLabel, `Tab проходить ${reached.size} елементів, фокус видно`);
}

// ---------- локальний сервер ----------
// Прототип відкривається через http://127.0.0.1, а не file://: так працюють і зібрані
// застосунки (ES-модулі, шляхи від кореня /assets/...). Сервер бачить лише папку прототипу.

const MIME = { ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
  ".ico": "image/x-icon", ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf", ".txt": "text/plain; charset=utf-8",
  ".xml": "application/xml", ".webmanifest": "application/manifest+json", ".mp4": "video/mp4", ".mp3": "audio/mpeg", ".pdf": "application/pdf" };

function serveFolder(root) {
  const server = http.createServer((req, res) => {
    let rel;
    try { rel = decodeURIComponent(new URL(req.url, "http://x").pathname); } catch { res.writeHead(400).end(); return; }
    let file = path.join(root, rel);
    if (!file.startsWith(root)) { res.writeHead(403).end(); return; }
    if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, "index.html");
    if (!fs.existsSync(file)) { res.writeHead(404).end(); return; }
    res.writeHead(200, { "Content-Type": MIME[path.extname(file).toLowerCase()] || "application/octet-stream", "Cache-Control": "no-store" });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve({ server, base: `http://127.0.0.1:${server.address().port}` }));
  });
}

// ---------- основний прогін ----------

function loadPlaywright() {
  const require = createRequire(import.meta.url);
  try {
    return require("playwright");
  } catch {
    throw new InputError("Не знайдено Playwright. У хмарній сесії Claude Code він уже встановлений; локально: npm install playwright && npx playwright install chromium");
  }
}

function slug(pageId) {
  return pageId.replace(/\.html?(?=#|$)/i, "").replace(/#\/?$/, "-route-home").replace(/#\/?/, "-route-").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "") || "index";
}

export async function run(opts) {
  const { type = "site", release = false, routes = [] } = opts;
  if (!opts.target) throw new InputError("Вкажи папку прототипу або index.html");
  if (!["site", "app"].includes(type)) throw new InputError('--type має бути "site" або "app"');
  let entry = path.resolve(opts.target);
  if (!fs.existsSync(entry)) throw new InputError(`Не знайдено: ${opts.target}`);
  if (fs.statSync(entry).isDirectory()) entry = path.join(entry, "index.html");
  if (!fs.existsSync(entry)) throw new InputError(`У папці немає index.html: ${opts.target}`);
  const root = path.dirname(entry);
  const out = path.resolve(opts.out || "prototype-check-output");

  let web = null;
  let tokensPath = opts.tokens ? path.resolve(opts.tokens) : path.join(root, "design-tokens.json");
  if (opts.tokens && !fs.existsSync(tokensPath)) throw new InputError(`Не знайдено файл дизайн-системи: ${opts.tokens}`);
  if (fs.existsSync(tokensPath)) {
    let tokens;
    try { tokens = JSON.parse(fs.readFileSync(tokensPath, "utf8")); } catch (e) { throw new InputError(`Не вдалося прочитати ${tokensPath}: ${e.message}`); }
    web = tokensForWeb(tokens);
    if (web.problems.length) throw new InputError(`Помилки в дизайн-системі (${tokensPath}):\n- ${web.problems.join("\n- ")}`);
  } else tokensPath = null;
  fs.mkdirSync(path.join(out, "screens"), { recursive: true });

  const results = []; // { level, check, page, detail }
  const add = (level, check, page, detail = "") => results.push({ level, check, page, detail });

  // 1. файли
  const { secrets, placeholders } = scanFiles(root);
  if (secrets.length) for (const s of secrets) add("FAIL", "Секрети в коді", "файли", s);
  else add("PASS", "Секрети в коді", "файли", "схожих на ключі чи токени рядків не знайдено");
  if (placeholders.length) {
    add(release ? "FAIL" : "INFO", "Заглушки", "файли",
      `${placeholders.length} шт. ${release ? "— перед production замінити справжнім погодженим текстом" : "— це нормально для прототипу"}` +
      "\n" + placeholders.slice(0, 15).map((p) => "  " + p).join("\n") + (placeholders.length > 15 ? "\n  …" : ""));
  }
  if (web) {
    const src = path.relative(process.cwd(), tokensPath);
    if (web.status === "approved") add("PASS", "Дизайн-система", "файли", `${src}: затверджена`);
    else if (web.status === "demo") add("INFO", "Дизайн-система", "файли", `${src}: демо-параметри, не чиясь дизайн-система`);
    else add(release ? "FAIL" : "WARN", "Дизайн-система", "файли", `${src}: статус «${web.status || "не вказано"}» — не затверджена, прототип лише чернетка`);
  } else {
    add("INFO", "Дизайн-система", "файли", "не перевірялась: немає --tokens і design-tokens.json у папці прототипу");
  }
  if (type === "site" && release) {
    for (const f of ["robots.txt", "sitemap.xml"]) {
      if (!fs.existsSync(path.join(root, f))) add("WARN", "SEO-файли", "файли", `немає ${f}`);
    }
  }

  // 2. браузер
  const { chromium } = loadPlaywright();
  let browser;
  try {
    browser = await chromium.launch();
  } catch (err) {
    throw new InputError(`Не вдалося запустити Chromium: ${err.message.split("\n")[0]}`);
  }

  const { server, base } = await serveFolder(root);
  const urlFor = (file) => base + "/" + path.relative(root, file).split(path.sep).map(encodeURIComponent).join("/");
  const queue = [{ id: path.basename(entry), file: entry, hash: "" }];
  for (const r of routes) queue.push({ id: r, file: entry, hash: r.startsWith("#") ? r : `#${r}` });
  const seen = new Set(queue.map((q) => q.file + q.hash));
  const external = new Set();
  const pagesChecked = [];

  try {
    for (let qi = 0; qi < queue.length && qi < MAX_PAGES; qi++) {
      const item = queue[qi];
      const pageLabel = path.relative(root, item.file) + item.hash;
      pagesChecked.push(pageLabel);
      for (const [vpName, vp] of Object.entries(VIEWPORTS)) {
        const context = await browser.newContext({ viewport: vp, deviceScaleFactor: 1 });
        const page = await context.newPage();
        const errors = [];
        const brokenLocal = [];
        page.on("pageerror", (e) => errors.push(e.message.split("\n")[0]));
        page.on("console", (m) => { if (m.type() === "error" && !/net::ERR_FAILED|blocked|Failed to load resource/i.test(m.text())) errors.push(m.text().split("\n")[0]); });
        await page.route(/^(https?|wss?):/, (route) => {
          const url = route.request().url();
          if (url.startsWith(base + "/")) return route.continue();
          try { external.add(new URL(url).host); } catch { /* ignore */ }
          return route.abort();
        });
        const localPath = (url) => decodeURIComponent(url.slice(base.length + 1).split(/[?#]/)[0]);
        page.on("requestfailed", (req) => { if (req.url().startsWith(base + "/")) brokenLocal.push(localPath(req.url())); });
        page.on("response", (res) => { if (res.status() >= 400 && res.url().startsWith(base + "/")) brokenLocal.push(localPath(res.url())); });
        await page.goto(urlFor(item.file) + item.hash, { waitUntil: "load" });
        await page.waitForTimeout(item.hash ? 250 : 150);

        const layout = await page.evaluate(inspectLayout, vpName === "mobile");
        if (layout.overflow > 1) add("FAIL", `Горизонтальний скрол (${vpName} ${vp.width} px)`, pageLabel, `сторінка ширша за екран на ${layout.overflow} px: ${layout.wide.join("; ")}`);
        if (layout.tiny.length) add("FAIL", "Замалі елементи для пальця (< 24 px)", pageLabel, layout.tiny.slice(0, 8).join("; "));
        if (layout.small.length) add("WARN", "Невеликі елементи для пальця (< 44 px)", pageLabel, layout.small.slice(0, 8).join("; "));
        await page.screenshot({ path: path.join(out, "screens", `${slug(pageLabel)}-${vpName}.png`), fullPage: true });

        if (vpName === "desktop") {
          const f = await page.evaluate(inspectPage);
          checkFacts(f, { type, release, pageLabel, add });
          if (web) checkDesign(await page.evaluate(inspectDesign, web.families), web, { pageLabel, add });
          // нові сторінки / маршрути
          for (const href of [...f.links, ...f.extraPages]) {
            const clean = href.split(/[?#]/)[0];
            if (!clean) continue;
            const target = clean.startsWith("/") ? path.join(root, decodeURIComponent(clean))
              : path.resolve(path.dirname(item.file), decodeURIComponent(clean));
            if (!fs.existsSync(target)) { add("FAIL", "Зламане посилання", pageLabel, href); continue; }
            if (/\.html?$/i.test(target) && target.startsWith(root) && !seen.has(target)) {
              seen.add(target);
              queue.push({ id: path.relative(root, target), file: target, hash: "" });
            }
          }
          if (type === "app") {
            for (const h of f.hashRoutes) {
              if (!seen.has(item.file + h)) { seen.add(item.file + h); queue.push({ id: h, file: item.file, hash: h }); }
            }
          }
        }
        if (vpName === "desktop") await checkKeyboard(page, { pageLabel, add });
        const uniq = [...new Set(errors)];
        if (uniq.length) add("FAIL", `Помилки JavaScript (${vpName})`, pageLabel, uniq.slice(0, 5).join("; "));
        const brokenUniq = [...new Set(brokenLocal)];
        if (brokenUniq.length) add("FAIL", "Не знайдено локальний файл", pageLabel, brokenUniq.join(", "));
        await context.close();
      }
    }
    if (queue.length > MAX_PAGES) add("WARN", "Обхід сторінок", "усі", `перевірено лише перші ${MAX_PAGES} сторінок/маршрутів`);
  } finally {
    await browser.close();
    server.close();
  }
  if (external.size) add("WARN", "Зовнішні ресурси", "усі", `заблоковано під час перевірки (прототип має працювати й без них): ${[...external].join(", ")}`);

  const summary = { FAIL: 0, WARN: 0, PASS: 0, INFO: 0 };
  for (const r of results) summary[r.level]++;
  const report = { target: path.relative(process.cwd(), root) || ".", type, release, tokens: tokensPath ? path.relative(process.cwd(), tokensPath) : null, pages: pagesChecked, summary, results };
  fs.writeFileSync(path.join(out, "report.json"), JSON.stringify(report, null, 2));
  fs.writeFileSync(path.join(out, "report.md"), toMarkdown(report));
  return { report, out };
}

export function checkFacts(f, { type, release, pageLabel, add }) {
  const ok = (check, detail) => add("PASS", check, pageLabel, detail);
  f.lang ? ok("Мова сторінки", `lang="${f.lang}"`) : add("FAIL", "Мова сторінки", pageLabel, 'немає <html lang="uk">');
  /width\s*=\s*device-width/.test(f.viewport) ? ok("Viewport", f.viewport)
    : add("FAIL", "Viewport", pageLabel, 'немає <meta name="viewport" content="width=device-width, initial-scale=1">');
  f.title ? ok("Title", f.title) : add("FAIL", "Title", pageLabel, "порожній або відсутній <title>");
  if (!f.description) add(type === "site" && release ? "FAIL" : "WARN", "Meta description", pageLabel, 'немає <meta name="description">');
  if (type === "site") {
    if (f.h1 === 0) add("FAIL", "Заголовок H1", pageLabel, "на сторінці немає видимого <h1>");
    else if (f.h1 > 1) add("WARN", "Заголовок H1", pageLabel, `видимих <h1>: ${f.h1}; рекомендовано один`);
    else ok("Заголовок H1", "один");
    if (release && !f.ogTitle) add("WARN", "Open Graph", pageLabel, 'немає <meta property="og:title"> — посилання в месенджерах буде без картки');
    if (release && !f.favicon) add("WARN", "Favicon", pageLabel, "немає <link rel=\"icon\">");
  } else if (f.headings === 0) {
    add("WARN", "Заголовки", pageLabel, "на екрані немає жодного h1–h3");
  }
  f.imgNoAlt.length ? add("FAIL", "Alt у зображень", pageLabel, f.imgNoAlt.join(", ")) : ok("Alt у зображень", "");
  f.unlabeled.length ? add("FAIL", "Підписи полів форми", pageLabel, f.unlabeled.join("; ")) : ok("Підписи полів форми", "");
  f.unnamed.length ? add("FAIL", "Назви кнопок і посилань", pageLabel, `без тексту чи aria-label: ${f.unnamed.join("; ")}`) : ok("Назви кнопок і посилань", "");
  if (f.badAnchors.length) add("FAIL", "Якорі", pageLabel, `немає елемента з таким id: ${f.badAnchors.join(", ")}`);
  if (f.emptyHash) add("WARN", "Порожні посилання", pageLabel, `href="#" — ${f.emptyHash} шт. (кнопка без дії?)`);
  if (f.duplicateIds.length) add("WARN", "Дубльовані id", pageLabel, f.duplicateIds.join(", "));
  if (f.contrast.length) add("FAIL", "Контраст тексту", pageLabel, f.contrast.slice(0, 8).join("; "));
  else ok("Контраст тексту", `перевірено ${f.contrastChecked} текстових елементів`);
  if (f.contrastSkipped) add("INFO", "Контраст тексту", pageLabel, `${f.contrastSkipped} елементів на фоні зображення/градієнта не перевірено автоматично — подивись на скриншоті`);
}

export function toMarkdown(r) {
  const icon = { FAIL: "❌ FAIL", WARN: "⚠️ WARN", PASS: "✅ PASS", INFO: "ℹ️ INFO" };
  const lines = [
    "# Prototype Check — звіт",
    "",
    `- Прототип: \`${r.target}\``,
    `- Тип: ${r.type === "app" ? "застосунок" : "сайт"}${r.release ? " · режим перед production (--release)" : " · режим прототипу"}`,
    `- Дизайн-система: ${r.tokens ? `\`${r.tokens}\`` : "не перевірялась"}`,
    `- Перевірено сторінок/маршрутів: ${r.pages.length} (${r.pages.join(", ")})`,
    `- Підсумок: ${r.summary.FAIL} FAIL · ${r.summary.WARN} WARN · ${r.summary.PASS} PASS`,
    "",
    r.summary.FAIL ? "**Є FAIL — виправ їх перед тим, як показувати людині.**" : "**FAIL немає.** Перевір WARN і скриншоти в `screens/` очима.",
    "",
    "Автоматична перевірка не замінює Lighthouse, перевірку екранним читачем і перегляд дизайну людиною. Перевірка клавіатури — лише базова (Tab і видимий фокус).",
    "",
  ];
  for (const level of ["FAIL", "WARN", "INFO"]) {
    const items = r.results.filter((x) => x.level === level);
    if (!items.length) continue;
    lines.push(`## ${icon[level]}`, "");
    for (const x of items) lines.push(`- **${x.check}** — ${x.page}${x.detail ? `: ${x.detail}` : ""}`);
    lines.push("");
  }
  const passed = [...new Set(r.results.filter((x) => x.level === "PASS").map((x) => x.check))];
  if (passed.length) lines.push(`## ${icon.PASS}`, "", passed.map((p) => `- ${p}`).join("\n"), "");
  return lines.join("\n");
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const args = parseArgs(process.argv.slice(2));
  if (args.help || !args.target) {
    console.log("Використання: node scripts/prototype_check.mjs <папка-або-index.html> [--type site|app] [--release] [--routes \"#/,#/x\"] [--tokens <design-tokens.json>] [--out <dir>]");
    process.exit(args.help ? 0 : 2);
  }
  run(args).then(({ report, out }) => {
    const s = report.summary;
    console.log(`Prototype Check: ${s.FAIL} FAIL · ${s.WARN} WARN · ${s.PASS} PASS — ${report.pages.length} сторінок/маршрутів`);
    for (const x of report.results.filter((r) => r.level === "FAIL")) console.log(`  FAIL ${x.check} — ${x.page}: ${x.detail.split("\n")[0]}`);
    console.log(`Звіт: ${path.join(out, "report.md")}`);
    process.exit(s.FAIL ? 1 : 0);
  }).catch((err) => {
    console.error(err instanceof InputError ? `Помилка: ${err.message}` : err);
    process.exit(2);
  });
}
