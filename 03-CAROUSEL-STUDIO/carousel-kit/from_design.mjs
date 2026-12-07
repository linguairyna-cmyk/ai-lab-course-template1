#!/usr/bin/env node
// Перевірка каруселі, створеної на полотні Design, тим самим Carousel Kit.
//
//   node 03-CAROUSEL-STUDIO/carousel-kit/from_design.mjs <папка-з-canvas.json> --tokens <design-tokens.json> [--out <папка>] [--format carousel|post|story]
//
// --format story — макети сторіз 1080×1920: перевірка бере розмір сторіз і безпечні поля 250 px зверху й знизу.
//
// <папка-з-canvas.json> — локальна копія файлів полотна (project/canvas.json і project/*.dc.html).
// Скрипт бере макети в порядку canvas.json (`order`), перетворює кожен на звичайний HTML-слайд
// (без редактора Design), підключає шрифти з tokens локальними файлами і складає carousel.json
// з типом "custom". Далі запускай carousel_kit.mjs на цьому carousel.json: перевірки ті самі.
// Нічого не публікує й не змінює полотно.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

function die(msg) { console.error(`ПОМИЛКА: ${msg}`); process.exit(2); }

const argv = process.argv.slice(2);
let src = null, tokensPath = null, out = null, format = null;
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === "--tokens") tokensPath = argv[++i];
  else if (argv[i] === "--out") out = argv[++i];
  else if (argv[i] === "--format") format = argv[++i];
  else if (!src) src = argv[i];
  else die(`зайвий аргумент: ${argv[i]}`);
}
if (!src || !tokensPath) die("вкажи папку полотна й --tokens <design-tokens.json>");
if (format && !["carousel", "post", "story"].includes(format)) die("--format: carousel, post або story");
src = path.resolve(src);
const canvasFile = fs.existsSync(path.join(src, "canvas.json")) ? path.join(src, "canvas.json") : path.join(src, "project", "canvas.json");
if (!fs.existsSync(canvasFile)) die(`не знайдено canvas.json у ${src}`);
const projectDir = path.dirname(canvasFile);
tokensPath = path.resolve(tokensPath);
if (!fs.existsSync(tokensPath)) die(`не знайдено ${tokensPath}`);
const tokens = JSON.parse(fs.readFileSync(tokensPath, "utf8"));
out = path.resolve(out || path.join(projectDir, "..", "design-check"));
fs.mkdirSync(path.join(out, "slides"), { recursive: true });

const canvas = JSON.parse(fs.readFileSync(canvasFile, "utf8"));
const order = (canvas.order || Object.keys(canvas.boards || {})).filter((f) => f.endsWith(".dc.html"));
if (!order.length) die("у canvas.json немає жодного макета");

const tokensDir = path.dirname(tokensPath);
const fontFaces = [];
for (const f of Object.values(tokens.fonts || {})) {
  if (!f || !f.family || !f.file) continue;
  const file = path.resolve(tokensDir, f.file);
  if (!fs.existsSync(file)) die(`немає файлу шрифту ${file}`);
  fontFaces.push(`@font-face{font-family:"${f.family}";src:url("${pathToFileURL(file).href}");font-weight:${f.weight || 400}}`);
}

const warnings = [];
const slides = order.map((name, i) => {
  const file = path.join(projectDir, name);
  if (!fs.existsSync(file)) die(`макет ${name} є в canvas.json, але файлу немає`);
  const html = fs.readFileSync(file, "utf8");
  const m = html.match(/<x-dc>([\s\S]*?)<\/x-dc>/);
  if (!m) die(`${name}: немає блоку <x-dc>`);
  let body = m[1];
  const styles = [];
  body = body.replace(/<helmet>([\s\S]*?)<\/helmet>/, (_, inner) => {
    inner.replace(/<style>([\s\S]*?)<\/style>/g, (_, css) => { styles.push(css); return ""; });
    return "";
  });
  if (/\{\{[^}]*\}\}/.test(body)) warnings.push(`${name}: є динамічні поля {{…}} — у перевірці вони лишаться як текст`);
  // корінь слайда — перший елемент
  body = body.replace(/^\s*<([a-z0-9-]+)(\s|>)/i, (all, tag, rest) => `<${tag} class="slide"${rest}`);
  const page = `<!DOCTYPE html>\n<html lang="uk"><head><meta charset="utf-8"><style>${fontFaces.join("")}\nhtml,body{margin:0}\n${styles.join("\n")}</style></head><body>${body}</body></html>\n`;
  const outName = `slide-${String(i + 1).padStart(2, "0")}.html`;
  fs.writeFileSync(path.join(out, "slides", outName), page);
  return { type: "custom", html: `slides/${outName}` };
});

const spec = { title: canvas.title || "Карусель з Design", tokens: path.relative(out, tokensPath), ...(format ? { format } : {}), slides };
fs.writeFileSync(path.join(out, "carousel.json"), JSON.stringify(spec, null, 2));
for (const w of warnings) console.log(`[WARN] ${w}`);
console.log(`Готово: ${slides.length} слайдів → ${path.join(out, "carousel.json")}`);
console.log(`Далі: node 03-CAROUSEL-STUDIO/carousel-kit/carousel_kit.mjs "${path.join(out, "carousel.json")}" --tokens "${tokensPath}"`);
