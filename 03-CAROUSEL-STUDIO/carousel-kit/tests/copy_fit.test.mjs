// Тести Copy Fit: node --test 03-CAROUSEL-STUDIO/carousel-kit/tests/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { run, parseArgs, geometry, slideRole, evaluate, statusOf } from "../copy_fit.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const KIT = path.resolve(HERE, "..");
const tokens = JSON.parse(fs.readFileSync(path.join(KIT, "tokens.example.json"), "utf8"));
const writeCopy = (copy) => {
  const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "copy-fit-")), "copy.json");
  fs.writeFileSync(file, JSON.stringify(copy));
  return file;
};

test("parseArgs", () => {
  assert.deepEqual(parseArgs(["c.json", "--tokens", "t.json", "--json"]), { copy: "c.json", tokens: "t.json", json: true });
});

test("geometry uses safe zone, footer and story margins", () => {
  const g = geometry(tokens, "carousel");
  assert.equal(g.width, 900);
  assert.equal(g.height, 1350 - 90 - 100 - (Math.round(26 * 1.4) + 32));
  const s = geometry(tokens, "story");
  assert.equal(s.height, 1920 - 250 - 250);
});

test("slideRole: first is cover, last with action is cta", () => {
  assert.equal(slideRole({}, 0, 3), "cover");
  assert.equal(slideRole({}, 1, 3), "inner");
  assert.equal(slideRole({ action: "Збережи" }, 2, 3), "cta");
  assert.equal(slideRole({ role: "inner" }, 0, 3), "inner");
});

test("evaluate thresholds without a browser", () => {
  const geo = { height: 1000 };
  const r = evaluate([{}, {}, {}], ["cover", "inner", "inner"], [
    { height: 500, title_lines: 2, body_lines: 2, paragraphs: 1 },
    { height: 900, title_lines: 4, body_lines: 9, paragraphs: 3 },
    { height: 1100, title_lines: 1, body_lines: 3, paragraphs: 1 },
  ], geo);
  assert.deepEqual(r.slides[0].issues, []);
  assert.deepEqual(r.slides[1].issues.map((i) => i.code), ["tight", "long_title", "wall_of_text"]);
  assert.equal(r.slides[2].issues[0].level, "FAIL");
  assert.equal(statusOf(r), "FAIL");
});

test("demo copy fits", async () => {
  const report = await run({ copy: path.join(KIT, "examples", "demo-copy.json") });
  assert.equal(report.status, "PASS", JSON.stringify(report, null, 2));
  assert.equal(report.slides.length, 5);
  assert.ok(report.slides.every((s) => s.fill > 5 && s.fill < 80));
});

test("long text fails and the CLI exits with 1", async () => {
  const long = "Це дуже довгий абзац, який точно не вміститься на одному слайді при розмірі тексту сорок чотири пікселі. ".repeat(6);
  const file = writeCopy({ slides: [{ title: "Обкладинка" }, { title: "Забагато тексту", body: [long, long] }] });
  const report = await run({ copy: file });
  assert.equal(report.status, "FAIL");
  assert.equal(report.slides[1].issues[0].code, "overflow");
  assert.ok(report.slides[1].issues.some((i) => i.code === "wall_of_text"));
  let code = 0;
  try { execFileSync("node", [path.join(KIT, "copy_fit.mjs"), file], { stdio: "pipe" }); } catch (err) { code = err.status; }
  assert.equal(code, 1);
});

test("too many slides is a FAIL; bad input exits with 2", async () => {
  const file = writeCopy({ slides: Array.from({ length: 21 }, (_, i) => ({ title: `Слайд ${i + 1}` })) });
  const report = await run({ copy: file });
  assert.equal(report.global[0].code, "too_many");
  let code = 0;
  try { execFileSync("node", [path.join(KIT, "copy_fit.mjs"), writeCopy({ slides: [] })], { stdio: "pipe" }); } catch (err) { code = err.status; }
  assert.equal(code, 2);
});

test("findTells flags Ukrainian template phrases but never the dash", async () => {
  const { findTells } = await import("../copy_fit.mjs");
  const tells = JSON.parse(fs.readFileSync(path.join(KIT, "ua_tells.json"), "utf8"));
  const res = findTells([
    { title: "Це не просто план, а система" },
    { body: "Без стресу, без хаосу, без вигорання." },
    { body: "Чому це працює? Бо мозок любить ясність." },
    { body: "Давайте розберемося, що робити далі." },
    { body: "План — це підказка на тиждень. Обери три справи." },
    { body: "Текст​з невидимим символом" },
  ], tells);
  assert.deepEqual(res.map((l) => l.map((i) => i.code)), [
    ["not_x_but_y"], ["triple_list"], ["qa_reveal"], ["tell_phrase"], [], ["invisible_char"],
  ]);
  assert.ok(res.flat().every((i) => i.level === "WARN"));
});

test("criteria are carried into the report", async () => {
  const { formatReport } = await import("../copy_fit.mjs");
  const file = writeCopy({ criteria: ["темна обкладинка", "без фото"], slides: [{ title: "Обкладинка" }, { title: "Слайд", body: "Короткий текст." }] });
  const report = await run({ copy: file });
  assert.deepEqual(report.criteria, ["темна обкладинка", "без фото"]);
  assert.match(formatReport(report), /1\. темна обкладинка/);
  const bare = await run({ copy: writeCopy({ slides: [{ title: "Обкладинка" }] }) });
  assert.match(formatReport(bare), /Ознак готового результату не вказано/);
});

test("stories: no cover role, sticker space is reserved", async () => {
  assert.equal(slideRole({}, 0, 3, "story"), "inner");
  const body = "Кадр сторіз із текстом середньої довжини, щоб було що міряти на полотні. ".repeat(5);
  const plain = await run({ copy: writeCopy({ format: "story", slides: [{ body }] }) });
  const withSticker = await run({ copy: writeCopy({ format: "story", slides: [{ body, sticker: true }] }) });
  assert.equal(plain.zone.canvas, "1080×1920");
  assert.equal(plain.slides[0].role, "inner");
  assert.ok(withSticker.slides[0].fill > plain.slides[0].fill, "наліпка забирає місце");
});

test("single post with template-sounding text gets a WARN", async () => {
  const report = await run({ copy: writeCopy({ format: "post", slides: [{ title: "Це не просто план, а система" }] }) });
  assert.equal(report.slides[0].role, "cover");
  assert.ok(report.slides[0].issues.some((i) => i.code === "not_x_but_y"));
  assert.equal(report.status, "WARN");
});
