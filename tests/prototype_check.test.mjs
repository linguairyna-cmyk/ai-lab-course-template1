// Тести Prototype Check: node --test tests/prototype_check.test.mjs
// Потрібен Playwright із Chromium (у хмарній сесії Claude Code вже встановлений).
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { run, parseArgs, scanFiles } from "../scripts/prototype_check.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), "prototype-check-"));
const checks = (report, level) => new Set(report.results.filter((r) => r.level === level).map((r) => r.check));

function write(dir, files) {
  for (const [name, content] of Object.entries(files)) {
    fs.mkdirSync(path.dirname(path.join(dir, name)), { recursive: true });
    fs.writeFileSync(path.join(dir, name), content);
  }
  return dir;
}

const GOOD_HEAD = `<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Тест"><style>body{font:16px sans-serif;color:#111;background:#fff} a{display:inline-block;min-height:44px}</style>`;

test("parseArgs reads options", () => {
  const a = parseArgs(["site", "--type", "app", "--release", "--routes", "#/a, #/b", "--out", "o"]);
  assert.deepEqual(a, { target: "site", type: "app", release: true, routes: ["#/a", "#/b"], tokens: null, out: "o" });
  assert.equal(parseArgs(["x", "--tokens", "t.json"]).tokens, "t.json");
});

test("scanFiles finds secrets and placeholders", () => {
  const fakeKey = "s" + "k-" + "A".repeat(24);
  const fakeBot = "123456789:" + "B".repeat(35);
  const dir = write(tmp(), {
    "index.html": "<p>[ЗАГЛУШКА: текст]</p>",
    "app.js": `const key = "${fakeKey}";\nconst bot = "${fakeBot}";\nconst service_role_key = "abcdefghijkl";`,
  });
  const { secrets, placeholders } = scanFiles(dir);
  assert.equal(placeholders.length, 1);
  assert.equal(secrets.length, 3);
});

test("website starter has no FAIL in prototype mode", async () => {
  const { report } = await run({ target: path.join(ROOT, "06-WEBSITE-BUILDER/starter"), type: "site", out: tmp() });
  assert.equal(report.summary.FAIL, 0, JSON.stringify(report.results.filter((r) => r.level === "FAIL"), null, 2));
  assert.ok(checks(report, "INFO").has("Заглушки"));
  assert.deepEqual(report.pages, ["index.html", "privacy.html", "thank-you.html"]);
});

test("business-card starter has no FAIL in prototype mode", async () => {
  const { report } = await run({ target: path.join(ROOT, "06-WEBSITE-BUILDER/starter-business-card"), type: "site", out: tmp() });
  assert.equal(report.summary.FAIL, 0, JSON.stringify(report.results.filter((r) => r.level === "FAIL"), null, 2));
});

test("website starter fails --release while placeholders remain", async () => {
  const { report } = await run({ target: path.join(ROOT, "06-WEBSITE-BUILDER/starter"), type: "site", release: true, out: tmp() });
  assert.ok(checks(report, "FAIL").has("Заглушки"));
  assert.ok(checks(report, "WARN").has("SEO-файли"));
});

test("app starter has no FAIL and its hash routes are visited", async () => {
  const out = tmp();
  const { report } = await run({ target: path.join(ROOT, "05-TEACHER-APP-BUILDER/starter"), type: "app", out });
  assert.equal(report.summary.FAIL, 0, JSON.stringify(report.results.filter((r) => r.level === "FAIL"), null, 2));
  for (const route of ["index.html#/courses", "index.html#/course/c1", "index.html#/lesson/l2", "index.html#/empty", "index.html#/error", "index.html#/review"]) {
    assert.ok(report.pages.includes(route), `не відкрито ${route}`);
  }
  assert.ok(fs.existsSync(path.join(out, "screens", "index-route-courses-mobile.png")));
  assert.ok(fs.existsSync(path.join(out, "report.md")));
});

test("multi-page site is crawled through local links", async () => {
  const dir = write(tmp(), {
    "index.html": `<!DOCTYPE html><html lang="uk"><head>${GOOD_HEAD}<title>Головна</title></head><body><h1>Головна</h1><a href="about.html">Про нас</a></body></html>`,
    "about.html": `<!DOCTYPE html><html lang="uk"><head>${GOOD_HEAD}<title>Про нас</title></head><body><h1>Про нас</h1><a href="index.html">Назад</a></body></html>`,
  });
  const { report } = await run({ target: dir, type: "site", out: tmp() });
  assert.deepEqual(report.pages, ["index.html", "about.html"]);
  assert.equal(report.summary.FAIL, 0, JSON.stringify(report.results.filter((r) => r.level === "FAIL"), null, 2));
});

test("broken prototype: every planted problem is reported as FAIL", async () => {
  const fakeKey = "s" + "k-" + "Z".repeat(24);
  const dir = write(tmp(), {
    "index.html": `<!DOCTYPE html><html><head><meta charset="utf-8"><title></title>
<style>body{margin:0;font:16px sans-serif;background:#fff;color:#111}.wide{width:900px;height:20px;background:#eee}.pale{color:#bbb}.tiny{width:16px;height:16px;padding:0;border:0}</style></head>
<body>
<p class="pale">Блідий текст, який важко прочитати</p>
<img src="missing.jpg">
<div class="wide"></div>
<input name="email" type="text">
<button class="tiny"></button>
<a href="nowhere.html">Зламане посилання</a>
<a href="#no-such-id">Якір у нікуди</a>
<script src="app.js"></script>
<script>undefinedFunction();</script>
</body></html>`,
    "app.js": `const KEY = "${fakeKey}";`,
  });
  const { report } = await run({ target: dir, type: "site", out: tmp() });
  const fail = checks(report, "FAIL");
  for (const expected of [
    "Секрети в коді", "Мова сторінки", "Viewport", "Title", "Заголовок H1", "Alt у зображень",
    "Підписи полів форми", "Назви кнопок і посилань", "Якорі", "Зламане посилання", "Контраст тексту",
    "Горизонтальний скрол (mobile 375 px)", "Замалі елементи для пальця (< 24 px)",
    "Помилки JavaScript (desktop)", "Не знайдено локальний файл",
  ]) {
    assert.ok(fail.has(expected), `очікувався FAIL «${expected}»; отримано: ${[...fail].join(", ")}`);
  }
});

test("external requests are blocked and reported as WARN", async () => {
  const dir = write(tmp(), {
    "index.html": `<!DOCTYPE html><html lang="uk"><head>${GOOD_HEAD}<title>Т</title><link rel="stylesheet" href="https://fonts.example.com/font.css"></head><body><h1>Т</h1></body></html>`,
  });
  const { report } = await run({ target: dir, type: "site", out: tmp() });
  const warn = report.results.find((r) => r.check === "Зовнішні ресурси");
  assert.ok(warn && warn.level === "WARN" && warn.detail.includes("fonts.example.com"));
});

// ---------- клавіатура ----------

test("keyboard: missing focus style and div-buttons are FAIL", async () => {
  const dir = write(tmp(), {
    "index.html": `<!DOCTYPE html><html lang="uk"><head>${GOOD_HEAD}<title>К</title>
<style>a,button{outline:none!important;min-height:44px} .fake{cursor:pointer;padding:12px}</style></head>
<body><h1>К</h1><a href="#x" id="x">Посилання</a><button type="button">Кнопка</button>
<div class="card" onclick="alert(1)">Картка-кнопка</div><span role="button">Ще кнопка</span><div class="fake">Схоже на кнопку</div></body></html>`,
  });
  const { report } = await run({ target: dir, type: "site", out: tmp() });
  const fail = checks(report, "FAIL");
  assert.ok(fail.has("Видимий фокус"), [...fail].join(", "));
  assert.ok(fail.has("Недоступно з клавіатури"), [...fail].join(", "));
  assert.ok(checks(report, "WARN").has("Схоже на кнопку, але без клавіатури"));
});

test("keyboard: starters pass Tab traversal with visible focus", async () => {
  for (const [dir, type] of [["06-WEBSITE-BUILDER/starter", "site"], ["06-WEBSITE-BUILDER/starter-business-card", "site"], ["05-TEACHER-APP-BUILDER/starter", "app"]]) {
    const { report } = await run({ target: path.join(ROOT, dir), type, out: tmp() });
    assert.ok(checks(report, "PASS").has("Робота з клавіатури"), dir);
  }
});

// ---------- дизайн-система ----------

const DS_PAGE = (extraCss = "") => `<!DOCTYPE html><html lang="uk"><head>${GOOD_HEAD}<title>Д</title>
<style>body{font-family:"DejaVu Sans",sans-serif;color:#1e1a16;background:#f4efe8} h1{font-family:"DejaVu Serif",serif} ${extraCss}</style></head>
<body><div class="prototype-banner" data-prototype-only style="background:#fff4d6;color:#4a3a00;font-family:Arial">Прототип</div>
<h1>Заголовок</h1><p>Текст сторінки</p></body></html>`;
const tokens = (over = {}) => JSON.stringify({
  status: "approved",
  colors: { background: "#F4EFE8", text: "#1E1A16", accent: "#9C3F1E" },
  fonts: { heading: { family: "DejaVu Serif" }, body: { family: "DejaVu Sans" } },
  ...over,
});

test("design system: matching fonts and colors pass; banner is ignored", async () => {
  const dir = write(tmp(), { "index.html": DS_PAGE(), "design-tokens.json": tokens() });
  const { report } = await run({ target: dir, type: "site", out: tmp() });
  const pass = checks(report, "PASS");
  assert.ok(pass.has("Шрифти з дизайн-системи") && pass.has("Кольори з палітри") && pass.has("Дизайн-система"),
    JSON.stringify(report.results.filter((r) => r.level !== "PASS"), null, 2));
  assert.equal(report.summary.FAIL, 0);
});

test("design system: foreign font is FAIL, off-palette color is WARN", async () => {
  const dir = write(tmp(), { "index.html": DS_PAGE("p{font-family:monospace;color:#2255ee}") });
  const tok = write(tmp(), { "t.json": tokens() });
  const { report } = await run({ target: dir, type: "site", tokens: path.join(tok, "t.json"), out: tmp() });
  assert.ok(checks(report, "FAIL").has("Шрифт не з дизайн-системи"));
  const warn = report.results.find((r) => r.check === "Кольори поза палітрою");
  assert.ok(warn && warn.detail.includes("#2255ee"));
});

test("design system: font that is not installed or loaded is FAIL", async () => {
  const dir = write(tmp(), {
    "index.html": DS_PAGE('h1{font-family:"Нема Такого Шрифту Pro",serif}'),
    "design-tokens.json": tokens({ fonts: { heading: { family: "Нема Такого Шрифту Pro" }, body: { family: "DejaVu Sans" } } }),
  });
  const { report } = await run({ target: dir, type: "site", out: tmp() });
  assert.ok(checks(report, "FAIL").has("Шрифт дизайн-системи не завантажився"));
});

test("design system: draft status is WARN in prototype and FAIL in --release", async () => {
  const dir = write(tmp(), { "index.html": DS_PAGE(), "design-tokens.json": tokens({ status: "draft" }) });
  const a = await run({ target: dir, type: "site", out: tmp() });
  assert.ok(checks(a.report, "WARN").has("Дизайн-система"));
  const b = await run({ target: dir, type: "site", release: true, out: tmp() });
  assert.ok(checks(b.report, "FAIL").has("Дизайн-система"));
});

test("design system: invalid tokens are an input error", async () => {
  const dir = write(tmp(), { "index.html": DS_PAGE(), "design-tokens.json": JSON.stringify({ colors: { text: "чорний" }, fonts: {} }) });
  await assert.rejects(run({ target: dir, type: "site", out: tmp() }), /HEX/);
});

test("missing target is an input error", async () => {
  await assert.rejects(run({ target: path.join(tmp(), "nope"), out: tmp() }), /Не знайдено/);
});
