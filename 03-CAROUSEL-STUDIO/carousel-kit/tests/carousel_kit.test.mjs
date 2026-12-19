// Тести Carousel Kit: node --test 03-CAROUSEL-STUDIO/carousel-kit/tests/
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { run, validateTokens, checkTextLimits, parseArgs, checkFlow, layoutRules, colorRulesOf, padFace, overlapShare } from "../carousel_kit.mjs";
import { plainLength, inline, slideHtml, focusPosition, bindShortWords } from "../templates/templates.mjs";
import { createRequire } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const KIT = path.resolve(HERE, "..");
const tokens = JSON.parse(fs.readFileSync(path.join(KIT, "tokens.example.json"), "utf8"));
const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), "carousel-kit-"));

test("plainLength ignores emphasis markers", () => {
  assert.equal(plainLength("5 помилок у **плануванні**"), "5 помилок у плануванні".length);
  assert.equal(plainLength("*скрипт*"), 6);
});

test("inline escapes HTML and maps emphasis", () => {
  assert.equal(inline("<b>**так**</b>", false), '&lt;b&gt;<span class="accent">так</span>&lt;/b&gt;');
  assert.match(inline("*фраза*", true), /class="script"/);
  assert.match(inline("*фраза*", false), /<em>фраза<\/em>/);
});

test("slideHtml uses tokens and never hardcodes brand colours", () => {
  const html = slideHtml({ slide: { type: "text", title: "Т", body: "Б" }, tokens, index: 0, total: 1, baseCss: "" });
  assert.match(html, new RegExp(tokens.colors.accent));
  assert.match(html, /--w: 1080px; --h: 1350px/);
});

test("validateTokens reports missing values and draft status", () => {
  const bad = { ...tokens, status: "draft", colors: { ...tokens.colors, text: "чорний" } };
  const { problems, warnings } = validateTokens(bad);
  assert.ok(problems.some((p) => p.startsWith("colors.text")));
  assert.ok(warnings.length === 1);
  assert.deepEqual(validateTokens(tokens).problems, []);
});

test("checkTextLimits catches long fields and too many items", () => {
  const issues = checkTextLimits([
    { type: "cover", title: "x".repeat(61) },
    { type: "list", title: "ok", items: ["a", "b", "c", "d", "e", "f"] },
    { type: "mystery" },
  ], tokens.limits);
  assert.deepEqual(issues.map((i) => [i.slide, i.code]), [[1, "text_limit"], [2, "text_limit"], [3, "unknown_type"]]);
});

test("parseArgs", () => {
  assert.deepEqual(parseArgs(["a.json", "--out", "o", "--tokens", "t.json"]), { spec: "a.json", tokens: "t.json", out: "o", format: null });
});

test("demo carousel renders and passes all checks", async () => {
  const out = tmp();
  const { report } = await run({ spec: path.join(KIT, "examples", "demo-carousel.json"), out });
  assert.equal(report.status, "PASS", JSON.stringify(report.slides.flatMap((s) => s.issues), null, 2));
  assert.equal(report.slides.length, 9);
  for (const f of ["contact-sheet.png", "grid-preview.png", "report.md", "report.json", "png/slide-01.png", "html/slide-09.html", "html/assets/01-demo-photo.svg"]) {
    assert.ok(fs.existsSync(path.join(out, f)), f);
  }
  const png = fs.readFileSync(path.join(out, "png", "slide-01.png"));
  assert.equal(png.readUInt32BE(16), 1080);
  assert.equal(png.readUInt32BE(20), 1350);
});

test("broken carousel: every problem type is detected", async () => {
  const { report } = await run({ spec: path.join(HERE, "fixtures", "broken-carousel.json"), out: tmp() });
  assert.equal(report.status, "FAIL");
  const codes = (n) => new Set(report.slides[n - 1].issues.map((i) => i.code));
  assert.ok(codes(1).has("text_limit"), "cover title limit");
  assert.ok(codes(2).has("overflow"), "text overflow");
  assert.ok(codes(3).has("text_limit"), "list item count");
  const custom = codes(4);
  for (const c of ["safe_zone", "contrast", "min_font", "font_missing"]) assert.ok(custom.has(c), c);
});

test("cover text inside 3:4 grid crop is required", async () => {
  const dir = tmp();
  const t = { ...tokens, spacing: { ...tokens.spacing, safe_left: 10, safe_right: 10 } };
  fs.writeFileSync(path.join(dir, "tokens.json"), JSON.stringify(t));
  fs.writeFileSync(path.join(dir, "c.json"), JSON.stringify({ tokens: "tokens.json", slides: [{ type: "cover", title: "Широкий заголовок обкладинки тут" }] }));
  const { report } = await run({ spec: path.join(dir, "c.json"), out: path.join(dir, "out") });
  assert.ok(report.slides[0].issues.some((i) => i.code === "grid_crop"));
});

// ---------- фото ----------

function writeCarousel(dir, slides, tokensOverride) {
  const tokPath = path.join(dir, "tokens.json");
  fs.writeFileSync(tokPath, JSON.stringify(tokensOverride || tokens));
  fs.copyFileSync(path.join(HERE, "fixtures", "bright-busy.svg"), path.join(dir, "bright.svg"));
  fs.copyFileSync(path.join(KIT, "examples", "assets", "demo-photo.svg"), path.join(dir, "demo.svg"));
  fs.writeFileSync(path.join(dir, "c.json"), JSON.stringify({ tokens: "tokens.json", slides }));
  return path.join(dir, "c.json");
}

test("focusPosition accepts words and percentages, rejects junk", () => {
  assert.equal(focusPosition("top"), "50% 0%");
  assert.equal(focusPosition("30% 70%"), "30% 70%");
  assert.equal(focusPosition(undefined), "50% 50%");
  assert.throws(() => focusPosition("upper-ish"));
});

test("text on a bright busy photo without overlay fails pixel contrast", async () => {
  const dir = tmp();
  const spec = writeCarousel(dir, [
    { type: "photo-cover", image: "bright.svg", overlay: 0, title: "Білий текст на світлому фото" },
  ]);
  const { report } = await run({ spec, out: path.join(dir, "out") });
  const contrast = report.slides[0].issues.filter((i) => i.code === "contrast");
  assert.ok(contrast.length > 0, JSON.stringify(report.slides[0].issues));
  assert.match(contrast[0].message, /фон неоднорідний/);
});

test("the same photo with a text card passes contrast", async () => {
  const dir = tmp();
  const spec = writeCarousel(dir, [
    { type: "photo-card", image: "bright.svg", title: "Текст на картці", body: "Картка дає однотонне тло під текстом." },
  ]);
  const { report } = await run({ spec, out: path.join(dir, "out") });
  assert.ok(!report.slides[0].issues.some((i) => i.code === "contrast"), JSON.stringify(report.slides[0].issues));
});

test("stronger overlay raises measured contrast", async () => {
  const dir = tmp();
  const slide = (overlay) => ({ type: "photo-cover", image: "demo.svg", overlay, title: "Заголовок", subtitle: "Підзаголовок на фото" });
  const spec = writeCarousel(dir, [slide(0), slide(1)]);
  const { report } = await run({ spec, out: path.join(dir, "out") });
  const fails = report.slides.map((s) => s.issues.filter((i) => i.code === "contrast").length);
  assert.ok(fails[1] < fails[0] || (fails[0] === 0 && fails[1] === 0), JSON.stringify(fails));
  assert.equal(fails[1], 0);
});

test("photo-split left and top layouts render within safe zone", async () => {
  const dir = tmp();
  const spec = writeCarousel(dir, [
    { type: "photo-split", image: "demo.svg", layout: "left", title: "Зліва фото", body: "Текст праворуч." },
    { type: "photo-split", image: "demo.svg", title: "Фото зверху", body: "Текст знизу." },
  ]);
  const { report } = await run({ spec, out: path.join(dir, "out") });
  assert.equal(report.status, "PASS", JSON.stringify(report.slides.flatMap((s) => s.issues)));
});

test("missing photo, unsupported format and bad focus are reported", async () => {
  const dir = tmp();
  await assert.rejects(run({ spec: writeCarousel(dir, [{ type: "photo-cover", image: "nope.jpg", title: "x" }]), out: path.join(dir, "o1") }), /фото не знайдено/);
  fs.writeFileSync(path.join(dir, "phone.heic"), "fake");
  await assert.rejects(run({ spec: writeCarousel(dir, [{ type: "photo-cover", image: "phone.heic", title: "x" }]), out: path.join(dir, "o2") }), /Конвертуй/);
  const { report } = await run({ spec: writeCarousel(dir, [{ type: "photo-cover", image: "demo.svg", focus: "upper-ish", title: "x" }]), out: path.join(dir, "o3") });
  assert.ok(report.slides[0].issues.some((i) => i.code === "image_focus"));
  const { report: r2 } = await run({ spec: writeCarousel(dir, [{ type: "photo-card", title: "без фото" }]), out: path.join(dir, "o4") });
  assert.ok(r2.slides[0].issues.some((i) => i.code === "image_missing"));
});

test("low-resolution raster photo gets a warning", async () => {
  const dir = tmp();
  const { chromium } = createRequire(import.meta.url)("playwright");
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 200, height: 250 } });
  await page.setContent('<body style="margin:0;background:linear-gradient(#335,#a87)"></body>');
  await page.screenshot({ path: path.join(dir, "small.png") });
  await browser.close();
  const spec = writeCarousel(dir, [{ type: "photo-card", image: "small.png", title: "Маленьке фото" }]);
  const { report } = await run({ spec, out: path.join(dir, "out") });
  assert.ok(report.slides[0].issues.some((i) => i.code === "image_lowres" && i.level === "WARN"), JSON.stringify(report.slides[0].issues));
});

test("from_design converts Design canvas artboards into checkable custom slides", async () => {
  const { execFileSync } = await import("node:child_process");
  const dir = tmp();
  const proj = path.join(dir, "project");
  fs.mkdirSync(proj);
  fs.writeFileSync(path.join(proj, "canvas.json"), JSON.stringify({ v: 3, title: "Тест", boards: { "Main.dc.html": { x: 0, y: 0, w: 1080, h: 1350 } }, order: ["Main.dc.html"] }));
  fs.writeFileSync(path.join(proj, "Main.dc.html"), `<!doctype html><html lang="uk"><head><meta charset="utf-8"><title>Т</title><script src="./support.js"></script></head><body><x-dc>
<helmet><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=X"><style>body{margin:0}</style></helmet>
<div style="width:1080px;height:1350px;box-sizing:border-box;padding:120px;background:${tokens.colors.background};color:${tokens.colors.text};font-family:'${tokens.fonts.body.family}'"><h1 style="margin:0;font-size:72px;font-family:'${tokens.fonts.heading.family}'">Заголовок і ї є ґ</h1></div>
</x-dc><script type="text/x-dc" data-dc-script data-props='{}'>class Component extends DCLogic { renderVals() { return {}; } }</script></body></html>`);
  const out = path.join(dir, "check");
  execFileSync(process.execPath, [path.join(KIT, "from_design.mjs"), dir, "--tokens", path.join(KIT, "tokens.example.json"), "--out", out]);
  const spec = JSON.parse(fs.readFileSync(path.join(out, "carousel.json"), "utf8"));
  assert.equal(spec.slides.length, 1);
  assert.equal(spec.slides[0].type, "custom");
  const html = fs.readFileSync(path.join(out, spec.slides[0].html), "utf8");
  assert.match(html, /class="slide"/);
  assert.doesNotMatch(html, /<helmet>|googleapis|x-dc/);
  const { report } = await run({ spec: path.join(out, "carousel.json"), out: path.join(out, "result") });
  assert.notEqual(report.status, "FAIL", JSON.stringify(report.slides.flatMap((s) => s.issues), null, 2));
});

// ---------- між слайдами ----------

test("seamless bridge between two slides passes and produces panorama", async () => {
  const out = tmp();
  const { report } = await run({ spec: path.join(HERE, "fixtures", "bridge-good.json"), out });
  assert.equal(report.status, "PASS", JSON.stringify([...report.flow, ...report.slides.flatMap((s) => s.issues)], null, 2));
  assert.ok(fs.existsSync(path.join(out, "panorama.png")));
  assert.match(fs.readFileSync(path.join(out, "report.md"), "utf8"), /## Між слайдами/);
});

test("broken transitions, numbering and palette are detected between slides", async () => {
  const { report } = await run({ spec: path.join(HERE, "fixtures", "bridge-broken.json"), out: tmp() });
  const codes = new Set(report.flow.map((i) => i.code));
  for (const c of ["bridge_misaligned", "seam_mismatch", "bridge_dangling", "counter_wrong", "cut_edge", "off_palette"]) assert.ok(codes.has(c), c);
  assert.equal(report.status, "FAIL");
});

test("demo carousel template counter is checked and correct", async () => {
  const { report } = await run({ spec: path.join(KIT, "examples", "demo-carousel.json"), out: tmp() });
  assert.deepEqual(report.flow, []);
});

const flowSlide = (extra = {}) => ({ edges: [], counters: [], colors: [], titles: [], fonts: [], ...extra });
const bridge = (name, side, x, y = 600) => ({ bridge: name, bleed: false, left: side === "left", right: side === "right", cuts: { left: false, right: false }, x, y, w: 380, h: 40, snippet: "" });

test("checkFlow: missing continuation and orphan bridge", () => {
  const issues = checkFlow([
    flowSlide({ edges: [bridge("стрілка", "right", 700)] }),
    flowSlide(),
    flowSlide({ edges: [bridge("хвіст", "left", 0)] }),
  ], { width: 1080, tokens });
  assert.deepEqual(issues.map((i) => i.code).sort(), ["bridge_missing", "bridge_orphan"]);
});

test("checkFlow: slide count, off-system font and title size jump", () => {
  const many = Array.from({ length: 21 }, () => flowSlide());
  assert.ok(checkFlow(many, { width: 1080, tokens }).some((i) => i.code === "slide_count" && i.level === "FAIL"));
  const issues = checkFlow([
    flowSlide({ titles: [92] }),
    flowSlide({ titles: [66], fonts: ["DejaVu Serif"] }),
    flowSlide({ titles: [66] }),
    flowSlide({ titles: [48], fonts: ["Comic Neue"] }),
  ], { width: 1080, tokens });
  const jump = issues.find((i) => i.code === "title_size_jump");
  assert.deepEqual(jump.slides, [4]);
  assert.ok(issues.some((i) => i.code === "off_system_font" && i.message.includes("Comic Neue")));
});

// ---------- мінімальний розмір основного тексту ----------

test("body text below type_scale.body_min fails, captions and footer do not", async () => {
  const dir = tmp();
  const page = (bodySize) => `<!DOCTYPE html><html lang="uk"><head><meta charset="utf-8"><style>
html,body{margin:0;width:1080px;height:1350px}
.slide{position:relative;width:1080px;height:1350px;background:${tokens.colors.background};color:${tokens.colors.text};font-family:"${tokens.fonts.body.family}"}
.in{position:absolute;left:120px;right:120px;top:200px}
</style></head><body><div class="slide"><div class="in">
<h2 style="font-size:66px;margin:0;font-family:'${tokens.fonts.heading.family}'">Заголовок і ї є ґ</h2>
<p style="font-size:${bodySize}px">Основний текст слайда для перевірки.</p>
<p data-role="caption" style="font-size:28px">Підпис до фото</p>
<div class="footer" style="font-size:26px"><span data-counter>1/1</span></div>
</div></div></body></html>`;
  fs.writeFileSync(path.join(dir, "small.html"), page(32));
  fs.writeFileSync(path.join(dir, "ok.html"), page(44));
  const spec = writeCarousel(dir, [{ type: "custom", html: "small.html" }, { type: "custom", html: "ok.html" }]);
  const { report } = await run({ spec, out: path.join(dir, "out") });
  const body = (n) => report.slides[n].issues.filter((i) => i.code === "min_body");
  assert.equal(body(0).length, 1, JSON.stringify(report.slides[0].issues));
  assert.match(body(0)[0].message, /Основний текст 32px/);
  assert.equal(body(1).length, 0, JSON.stringify(report.slides[1].issues));
});

test("validateTokens warns when approved body size is below body_min", () => {
  const small = { ...tokens, type_scale: { ...tokens.type_scale, body: 36 } };
  assert.ok(validateTokens(small).warnings.some((w) => w.includes("body_min")));
  assert.ok(!validateTokens(tokens).warnings.some((w) => w.includes("body_min")));
  const noMin = { ...tokens, type_scale: { ...tokens.type_scale, body_min: undefined, body: 38 } };
  assert.ok(validateTokens(noMin).warnings.some((w) => w.includes("40px")), "default minimum 40px");
});

// ---------- сторіз ----------

test("story format: 1080×1920, text under the profile name fails, no grid preview", async () => {
  const dir = tmp();
  const story = (top) => `<!DOCTYPE html><html lang="uk"><head><meta charset="utf-8"><style>html,body{margin:0}
.slide{position:relative;width:1080px;height:1920px;background:${tokens.colors.background};color:${tokens.colors.text};font-family:"${tokens.fonts.body.family}"}
h1{position:absolute;left:120px;top:${top}px;margin:0;font-size:72px;font-family:"${tokens.fonts.heading.family}"}</style></head>
<body><div class="slide"><h1>Сторіз і ї є ґ</h1></div></body></html>`;
  fs.writeFileSync(path.join(dir, "ok.html"), story(800));
  fs.writeFileSync(path.join(dir, "top.html"), story(150));
  fs.writeFileSync(path.join(dir, "c.json"), JSON.stringify({ format: "story", tokens: path.join(KIT, "tokens.example.json"), slides: [{ type: "custom", html: "ok.html" }, { type: "custom", html: "top.html" }] }));
  const { report, outDir } = await run({ spec: path.join(dir, "c.json"), out: path.join(dir, "out") });
  assert.equal(report.canvas.height, 1920);
  assert.equal(report.slides[0].status === "FAIL", false, JSON.stringify(report.slides[0].issues));
  assert.ok(report.slides[1].issues.some((i) => i.code === "safe_zone"));
  assert.ok(!fs.existsSync(path.join(outDir, "grid-preview.png")));
  assert.match(fs.readFileSync(path.join(outDir, "report.md"), "utf8"), /Звіт перевірки сторіз/);
});

test("story format accepts only Design layouts", async () => {
  const dir = tmp();
  fs.writeFileSync(path.join(dir, "c.json"), JSON.stringify({ format: "story", tokens: path.join(KIT, "tokens.example.json"), slides: [{ type: "cover", title: "Т" }] }));
  await assert.rejects(run({ spec: path.join(dir, "c.json"), out: path.join(dir, "out") }), /лише макети з Design/);
});

// ---------- ремесло макета ----------

test("craft checks: covered text, service marks, wall of text, empty band, orphan word, small serif, mixed caps", async () => {
  const { report } = await run({ spec: path.join(HERE, "fixtures", "craft.json"), out: tmp() });
  const codes = (n) => report.slides[n - 1].issues.map((i) => i.code);
  // 1: число засічками на обкладинці й дрібний підпис засічками; data-air вимикає перевірку порожньої смуги
  assert.equal(codes(1).filter((c) => c === "serif_small").length, 2, JSON.stringify(report.slides[0].issues));
  assert.ok(!codes(1).includes("empty_band"));
  // 2: картка поверх заголовка, {{…}} і &nbsp; на слайді, три вільні абзаци
  for (const c of ["text_covered", "service_marks", "wall_of_text"]) assert.ok(codes(2).includes(c), c);
  assert.match(report.slides[1].issues.find((i) => i.code === "service_marks").message, /\{\{імʼя\}\}.*&nbsp;/);
  // 3: сяйво з pointer-events:none і наліпка data-over не вважаються накладкою; довгий список — не суцільний текст
  assert.ok(!codes(3).includes("text_covered"), JSON.stringify(report.slides[2].issues));
  assert.ok(!codes(3).includes("wall_of_text"));
  assert.ok(!codes(3).includes("empty_band"));
  // 4: одне коротке слово в останньому рядку заголовка і порожня нижня частина слайда
  assert.ok(codes(4).includes("orphan_word"), JSON.stringify(report.slides[3].issues));
  assert.ok(codes(4).includes("empty_band"));
  // між слайдами: заголовок слайда 2 капсом, 3 і 4 — ні
  const caps = report.flow.find((i) => i.code === "caps_mixed");
  assert.ok(caps, JSON.stringify(report.flow));
  assert.deepEqual(caps.slides, [2]);
});

test("craft composition checks skip Kit templates", async () => {
  const dir = tmp();
  const spec = writeCarousel(dir, [
    { type: "cover", title: "Обкладинка" },
    { type: "text", title: "Короткий слайд", body: "Один рядок." },
    { type: "cta", title: "Збережи" },
  ]);
  const { report } = await run({ spec, out: path.join(dir, "out") });
  const all = report.slides.flatMap((s) => s.issues.map((i) => i.code));
  assert.ok(!all.includes("empty_band") && !all.includes("wall_of_text"), JSON.stringify(all));
});

test("checkFlow: caps_mixed ignores cover and final slide", () => {
  const base = { edges: [], counters: [], colors: [], titles: [], fonts: [] };
  const slides = [true, false, false, false, true].map((titleCaps) => ({ ...base, titleCaps }));
  assert.ok(!checkFlow(slides, { width: 1080, tokens }).some((i) => i.code === "caps_mixed"));
  slides[2].titleCaps = true;
  assert.deepEqual(checkFlow(slides, { width: 1080, tokens }).find((i) => i.code === "caps_mixed").slides, [3]);
});

test("living checks: colour pairs, accents, phrase colours, template labels, text placement, centred series, no hand", async () => {
  const { report } = await run({ spec: path.join(HERE, "fixtures", "living-bad.json"), out: tmp() });
  const codes = (n) => report.slides[n - 1].issues.map((i) => i.code);
  for (const c of ["color_pair", "accent_many", "phrase_two_colors", "template_label"]) assert.ok(codes(1).includes(c), `${c}: ${JSON.stringify(codes(1))}`);
  assert.equal(report.slides[0].issues.find((i) => i.code === "color_pair").level, "FAIL");
  for (const c of ["text_justified", "short_word_eol", "line_long"]) assert.ok(codes(2).includes(c), `${c}: ${JSON.stringify(codes(2))}`);
  assert.ok(codes(3).includes("pure_black_white"), JSON.stringify(codes(3)));
  const flow = (c) => report.flow.find((i) => i.code === c);
  assert.ok(flow("no_hand"), JSON.stringify(report.flow));
  assert.deepEqual(flow("all_centered").slides, [1, 3]);
});

test("living checks stay quiet on an asymmetric carousel with a hand-made gesture", async () => {
  const { report } = await run({ spec: path.join(HERE, "fixtures", "living-good.json"), out: tmp() });
  const living = ["pure_black_white", "color_pair", "accent_many", "phrase_two_colors", "template_label", "text_justified", "text_centred_long", "short_word_eol", "line_long", "line_short", "all_centered", "no_hand", "dark_run"];
  const all = [...report.flow, ...report.slides.flatMap((s) => s.issues)].map((i) => i.code);
  assert.deepEqual(all.filter((c) => living.includes(c)), [], JSON.stringify(all));
});

test("checkFlow: dark slides in a row and dark share", () => {
  const s = (luma) => ({ edges: [], counters: [], colors: [], titles: [], luma });
  const tokens = JSON.parse(fs.readFileSync(path.join(HERE, "..", "tokens.example.json"), "utf8"));
  const issues = checkFlow([s(0.05), s(0.8), s(0.05), s(0.06), s(0.07), s(0.9)], { width: 1080, tokens: { ...tokens, color_rules: { dark_share_max: 0.4 } } });
  assert.deepEqual(issues.find((i) => i.code === "dark_run").slides, [3, 4, 5]);
  assert.ok(issues.find((i) => i.code === "dark_share"));
  // обкладинка (слайд 1) не рахується в ряд темних
  assert.ok(!checkFlow([s(0.05), s(0.05), s(0.05), s(0.8)], { width: 1080, tokens }).some((i) => i.code === "dark_run"));
});

test("validateTokens checks color_rules; layout and colour defaults", () => {
  const tokens = JSON.parse(fs.readFileSync(path.join(HERE, "..", "tokens.example.json"), "utf8"));
  const bad = validateTokens({ ...tokens, color_rules: { families: { a: ["red"] }, forbidden_pairs: [["a", "b"]] } }).problems;
  assert.ok(bad.some((p) => p.includes("color_rules.families.a")) && bad.some((p) => p.includes("forbidden_pairs")), JSON.stringify(bad));
  assert.equal(layoutRules(tokens).line_max, 42);
  assert.deepEqual(colorRulesOf(tokens).forbidden_pairs, []);
  assert.equal(colorRulesOf({ color_rules: { accent_moments_max: 0 } }).accent_moments_max, 0);
});

test("bindShortWords keeps short words with the next word", () => {
  assert.equal(bindShortWords("слово і переклад у списку"), "слово і\u00a0переклад у\u00a0списку");
  assert.equal(bindShortWords("І так"), "І\u00a0так");
});

test("face overlap geometry", () => {
  const face = padFace({ x: 400, y: 300, w: 200, h: 240 });
  assert.ok(overlapShare(face, { x: 450, y: 350, w: 300, h: 60 }) > 0.02);
  assert.equal(overlapShare(face, { x: 72, y: 1000, w: 300, h: 60 }), 0);
});
