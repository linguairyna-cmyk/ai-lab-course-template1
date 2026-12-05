#!/usr/bin/env node
// Prototype Check — автоматична перевірка HTML-прототипів App Builder і Website Builder.
//
//   node scripts/prototype_check.mjs <папка-або-index.html> [--type site|app] [--release]
//                                    [--routes "#/,#/lesson/1"] [--out <dir>]
//
//   --type site     сайт / лендінг (за замовчуванням): суворіше до SEO-метаданих і структури заголовків
//   --type app      застосунок: додатково обходить hash-маршрути (#/...), знайдені в посиланнях
//   --release       перевірка перед production: заглушки [ЗАГЛУШКА ...] та відсутні метадані стають FAIL
//   --routes        додаткові hash-маршрути, які треба відкрити (через кому); те саме можна
//                   оголосити в самому прототипі: <meta name="prototype-routes" content="#/empty, #/error">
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
// Зовнішні запити (CDN, шрифти, аналітика) блокуються й позначаються WARN: прототип має працювати офлайн.
//
// Результат: <out>/report.md, <out>/report.json, <out>/screens/*.png
// Код виходу: 0 — немає FAIL; 1 — є FAIL; 2 — помилка вхідних даних або середовища.
// Не є заміною Lighthouse чи ручної перевірки з екранним читачем.

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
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
  const args = { target: null, type: "site", release: false, routes: [], out: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--type") args.type = argv[++i];
    else if (a === "--release") args.release = true;
    else if (a === "--routes") args.routes = (argv[++i] || "").split(",").map((s) => s.trim()).filter(Boolean);
    else if (a === "--out") args.out = argv[++i];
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
        page.on("console", (m) => { if (m.type() === "error" && !/net::ERR_FAILED|blocked/i.test(m.text())) errors.push(m.text().split("\n")[0]); });
        await page.route(/^(https?|wss?):/, (route) => {
          try { external.add(new URL(route.request().url()).host); } catch { /* ignore */ }
          return route.abort();
        });
        page.on("requestfailed", (req) => {
          const url = req.url();
          if (url.startsWith("file:")) brokenLocal.push(decodeURIComponent(path.relative(root, fileURLToPath(url.split(/[?#]/)[0]))));
        });
        await page.goto(pathToFileURL(item.file).href + item.hash, { waitUntil: "load" });
        await page.waitForTimeout(item.hash ? 250 : 150);

        const layout = await page.evaluate(inspectLayout, vpName === "mobile");
        if (layout.overflow > 1) add("FAIL", `Горизонтальний скрол (${vpName} ${vp.width} px)`, pageLabel, `сторінка ширша за екран на ${layout.overflow} px: ${layout.wide.join("; ")}`);
        if (layout.tiny.length) add("FAIL", "Замалі елементи для пальця (< 24 px)", pageLabel, layout.tiny.slice(0, 8).join("; "));
        if (layout.small.length) add("WARN", "Невеликі елементи для пальця (< 44 px)", pageLabel, layout.small.slice(0, 8).join("; "));
        await page.screenshot({ path: path.join(out, "screens", `${slug(pageLabel)}-${vpName}.png`), fullPage: true });

        if (vpName === "desktop") {
          const f = await page.evaluate(inspectPage);
          checkFacts(f, { type, release, pageLabel, add });
          // нові сторінки / маршрути
          for (const href of f.links) {
            const clean = href.split(/[?#]/)[0];
            if (!clean) continue;
            const target = path.resolve(path.dirname(item.file), decodeURIComponent(clean));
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
  }
  if (external.size) add("WARN", "Зовнішні ресурси", "усі", `заблоковано під час перевірки (прототип має працювати й без них): ${[...external].join(", ")}`);

  const summary = { FAIL: 0, WARN: 0, PASS: 0, INFO: 0 };
  for (const r of results) summary[r.level]++;
  const report = { target: path.relative(process.cwd(), root) || ".", type, release, pages: pagesChecked, summary, results };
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
    `- Перевірено сторінок/маршрутів: ${r.pages.length} (${r.pages.join(", ")})`,
    `- Підсумок: ${r.summary.FAIL} FAIL · ${r.summary.WARN} WARN · ${r.summary.PASS} PASS`,
    "",
    r.summary.FAIL ? "**Є FAIL — виправ їх перед тим, як показувати людині.**" : "**FAIL немає.** Перевір WARN і скриншоти в `screens/` очима.",
    "",
    "Автоматична перевірка не замінює Lighthouse, ручну перевірку клавіатурою та екранним читачем і перегляд дизайну людиною.",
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
    console.log("Використання: node scripts/prototype_check.mjs <папка-або-index.html> [--type site|app] [--release] [--routes \"#/,#/x\"] [--out <dir>]");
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
