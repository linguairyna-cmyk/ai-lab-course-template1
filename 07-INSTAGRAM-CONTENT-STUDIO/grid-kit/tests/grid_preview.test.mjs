// Тести Grid Kit: node --test 07-INSTAGRAM-CONTENT-STUDIO/grid-kit/tests/*.test.mjs
// Лише векторні демо-обкладинки; жодних реальних фото чи акаунтів.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { run, validateSpec, publishOrder, visibleCrop, cropIssues, neighbourPairs, similar, parseFocus, parseArgs, position } from "../grid_preview.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const KIT = path.resolve(HERE, "..");
const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), "grid-kit-"));
const codes = (issues) => issues.map((i) => i.code);

function writeSpec(dir, tiles, extra = {}) {
  const file = path.join(dir, "grid.json");
  fs.writeFileSync(file, JSON.stringify({ title: "Тест", tiles, ...extra }));
  return file;
}
const fx = (name) => path.join(HERE, "fixtures", name);

test("parseArgs and parseFocus", () => {
  assert.deepEqual(parseArgs(["g.json", "--out", "o"]), { spec: "g.json", out: "o" });
  assert.deepEqual(parseFocus("top"), [0.5, 0]);
  assert.deepEqual(parseFocus("20% 80%"), [0.2, 0.8]);
  assert.throws(() => parseFocus("upper"));
});

test("publish order is reversed display order, skipping pinned and existing", () => {
  const tiles = [{ id: "P", pinned: true }, { id: "A" }, { id: "B" }, { id: "C" }, { id: "O", existing: true }];
  const order = publishOrder(tiles);
  assert.deepEqual([...order.entries()], [["A", 3], ["B", 2], ["C", 1]]);
  assert.equal(position(4), "Р2К2");
});

test("structure checks: pinned below unpinned, too many pinned, new after existing, incomplete row", () => {
  const issues = validateSpec({ tiles: [
    { id: "A", image: "a.png", status: "approved" }, { id: "P", pinned: true, image: "p.png", status: "approved" },
    { id: "O", existing: true, image: "o.png" }, { id: "B", image: "b.png", status: "approved" },
  ] });
  assert.ok(codes(issues).includes("pinned_order"));
  assert.ok(codes(issues).includes("existing_order"));
  assert.ok(codes(issues).includes("incomplete_row"));
  const many = validateSpec({ tiles: [1, 2, 3, 4].map((n) => ({ id: `P${n}`, pinned: true, image: "x.png", status: "approved" })).concat([{ id: "Z", image: "z.png", status: "approved" }, { id: "Y", image: "y.png", status: "approved" }]) });
  assert.ok(codes(many).includes("pinned_count"));
});

test("placeholders and drafts are flagged, bad input rejected", () => {
  const issues = validateSpec({ tiles: [{ id: "A" }, { id: "B", image: "b.png" }, { id: "C", image: "c.png", status: "approved" }] });
  assert.deepEqual(codes(issues), ["placeholder", "draft"]);
  assert.throws(() => validateSpec({ tiles: [{ id: "A" }, { id: "A" }] }), /повторюється/);
  assert.throws(() => validateSpec({ tiles: [{ id: "A", format: "story" }] }), /format/);
  assert.throws(() => validateSpec({ tiles: [{ id: "A", critical: [{ x: 90, y: 0, w: 20, h: 10 }] }] }), /critical/);
  assert.throws(() => validateSpec({ tiles: [] }), /немає плиток/);
});

test("visible crop: 4:5 loses a little width in 3:4, square loses a quarter", () => {
  const c45 = visibleCrop(1080, 1350, 3 / 4, [0.5, 0.5]);
  assert.ok(Math.abs(c45.w - 93.75) < 0.01 && c45.h === 100 && Math.abs(c45.x - 3.125) < 0.01);
  const sq = visibleCrop(1080, 1080, 3 / 4, [0, 0.5]);
  assert.equal(sq.x, 0);
  assert.equal(sq.w, 75);
  const tile = { id: "S", critical: [{ label: "заголовок", x: 80, y: 40, w: 15, h: 10 }] };
  const issues = cropIssues(tile, 0, visibleCrop(1080, 1080, 3 / 4, [0.5, 0.5]), "3:4");
  assert.deepEqual(codes(issues), ["heavy_crop", "critical_crop"]);
  assert.deepEqual(cropIssues({ id: "T", critical: [{ x: 30, y: 10, w: 40, h: 10 }] }, 0, c45, "3:4"), []);
});

test("neighbour pairs and similarity heuristic", () => {
  assert.deepEqual(neighbourPairs(4).map(([a, b]) => [a, b]), [[0, 1], [0, 3], [1, 2]]);
  const a = { rgb: [90, 124, 153], light: 0.46, detail: 0.01 };
  assert.ok(similar(a, { rgb: [94, 126, 155], light: 0.47, detail: 0.012 }));
  assert.ok(!similar(a, { rgb: [233, 196, 106], light: 0.76, detail: 0.01 }));
  assert.ok(!similar(a, { rgb: [90, 124, 153], light: 0.46, detail: 0.2 }));
});

test("demo grid renders all outputs with no FAIL", async () => {
  const out = tmp();
  const { report } = await run({ spec: path.join(KIT, "examples", "demo-grid.json"), out });
  assert.equal(report.counts.FAIL, 0, JSON.stringify(report.issues, null, 2));
  for (const f of ["grid.html", "grid-preview.png", "grid-phone.png", "grid-annotated.png", "report.md", "report.json"]) {
    assert.ok(fs.existsSync(path.join(out, f)), f);
  }
  const md = fs.readFileSync(path.join(out, "report.md"), "utf8");
  assert.match(md, /\| 1 \| Р3К1 \| N6 — Типові помилки/);
  assert.match(md, /Закріплені \(P1\)/);
  const html = fs.readFileSync(path.join(out, "grid.html"), "utf8");
  assert.match(html, /assets\/02-02-tips\.svg/);
  assert.ok(fs.existsSync(path.join(out, "assets", "02-02-tips.svg")));
  // PNG: ширина сітки = 3 плитки по 360 px + 2 проміжки по 3 px + поля по 16 px.
  const png = fs.readFileSync(path.join(out, "grid-preview.png"));
  assert.equal(png.readUInt32BE(16), 3 * 360 + 2 * 3 + 2 * 16);
});

test("broken grid: missing file, HEIC, cropped title, near-duplicate neighbours", async () => {
  const dir = tmp();
  // HEIC створюється під час тесту: медіафайли не комітяться (scripts/check_repo.py).
  fs.writeFileSync(path.join(dir, "photo.heic"), "not really heic");
  const spec = writeSpec(dir, [
    { id: "A", image: fx("flat-a.svg"), status: "approved" },
    { id: "B", image: fx("flat-b.svg"), status: "approved" },
    { id: "C", image: fx("square-edge-title.svg"), status: "approved", critical: [{ label: "заголовок", x: 1, y: 44, w: 40, h: 9 }] },
    { id: "D", image: fx("nope.png"), status: "approved" },
    { id: "E", image: path.join(dir, "photo.heic"), status: "approved" },
    { id: "F", image: fx("square-edge-title.svg"), status: "approved", focus: "left", critical: [{ label: "заголовок", x: 1, y: 44, w: 40, h: 9 }] },
  ]);
  const { report } = await run({ spec, out: path.join(dir, "out") });
  const c = codes(report.issues);
  assert.equal(report.status, "FAIL");
  assert.ok(c.includes("image_missing"));
  assert.ok(c.includes("image_format"));
  assert.ok(c.includes("similar_neighbours"), JSON.stringify(report.issues));
  assert.equal(report.issues.filter((i) => i.code === "critical_crop").map((i) => i.tile).join(), "C");
  assert.ok(c.includes("heavy_crop"));
});
