#!/usr/bin/env node
// Точний нахил у глибину (телефон, екран, картка) за чотирма кутами — CSS matrix3d.
//
//   node perspective.mjs --corners "300,180 470,150 500,520 320,560" [--ref-size 540x675] [--size 360x740] [--json]
//
// --corners  кути предмета на слайді: ліво-верх, право-верх, право-низ, ліво-низ (px).
// --ref-size якщо кути заміряно на скріні референсу іншого розміру — його ширина×висота;
//            кути перераховуються на полотно (--canvas, типово 1080x1350).
// --size     розмір елемента до нахилу (мокап, який ти верстаєш). Типово — середні довжини сторін.
//
// Нахил «на око» через rotate чи skew не дає перспективи: дальній край не стає коротшим.
// Використовуй, лише коли нахил є в референсі чи дизайн-системі (craft-and-polish.md, розділ 5).
import path from "node:path";
import { fileURLToPath } from "node:url";

// Матриця перспективного перетворення (гомографія), що переводить прямокутник w×h у чотирикутник:
// 8 лінійних рівнянь, розв'язок методом Гаусса з вибором головного елемента.
export function homography(w, h, quad) {
  const src = [[0, 0], [w, 0], [w, h], [0, h]];
  const rows = [];
  src.forEach(([x, y], i) => {
    const [u, v] = quad[i];
    rows.push([x, y, 1, 0, 0, 0, -u * x, -u * y, u]);
    rows.push([0, 0, 0, x, y, 1, -v * x, -v * y, v]);
  });
  for (let c = 0; c < 8; c++) {
    let p = c;
    for (let r = c + 1; r < 8; r++) if (Math.abs(rows[r][c]) > Math.abs(rows[p][c])) p = r;
    if (Math.abs(rows[p][c]) < 1e-12) throw new Error("Кути лежать на одній лінії або повторюються — перевір порядок: ліво-верх, право-верх, право-низ, ліво-низ.");
    [rows[c], rows[p]] = [rows[p], rows[c]];
    for (let r = 0; r < 8; r++) {
      if (r === c) continue;
      const f = rows[r][c] / rows[c][c];
      for (let k = c; k < 9; k++) rows[r][k] -= f * rows[c][k];
    }
  }
  const [a, b, c, d, e, f, g, hh] = rows.map((r, i) => r[8] / r[i]);
  return { a, b, c, d, e, f, g, h: hh };
}

export function applyHomography(m, [x, y]) {
  const w = m.g * x + m.h * y + 1;
  return [(m.a * x + m.b * y + m.c) / w, (m.d * x + m.e * y + m.f) / w];
}

// CSS matrix3d задається по стовпцях: (a d 0 g) (b e 0 h) (0 0 1 0) (c f 0 1).
export function matrix3d(m) {
  const n = (v, p) => Number(v.toFixed(p));
  return `matrix3d(${[n(m.a, 6), n(m.d, 6), 0, n(m.g, 9), n(m.b, 6), n(m.e, 6), 0, n(m.h, 9), 0, 0, 1, 0, n(m.c, 3), n(m.f, 3), 0, 1].join(", ")})`;
}

export function parseCorners(text) {
  const pts = String(text).trim().split(/\s+/).map((p) => p.split(",").map(Number));
  if (pts.length !== 4 || pts.some((p) => p.length !== 2 || p.some((v) => !Number.isFinite(v)))) {
    throw new Error('--corners: чотири точки "x,y", через пробіл: ліво-верх, право-верх, право-низ, ліво-низ');
  }
  return pts;
}
export function parseSize(text, name) {
  const m = String(text).trim().match(/^(\d+(?:\.\d+)?)[x×](\d+(?:\.\d+)?)$/i);
  if (!m) throw new Error(`${name}: ширина×висота, наприклад 540x675`);
  return [Number(m[1]), Number(m[2])];
}

// Опуклий чотирикутник з кутами за годинниковою стрілкою (на екрані, де y донизу).
export function checkQuad(q) {
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const s = q.map((_, i) => cross(q[i], q[(i + 1) % 4], q[(i + 2) % 4]));
  if (s.every((v) => v > 0)) return null;
  if (s.every((v) => v < 0)) return "Кути йдуть проти годинникової стрілки: порядок має бути ліво-верх, право-верх, право-низ, ліво-низ.";
  return "Чотирикутник неопуклий або сторони перетинаються: перевір порядок кутів (ліво-верх, право-верх, право-низ, ліво-низ).";
}

export function perspective({ corners, refSize, canvas = [1080, 1350], size }) {
  let quad = corners;
  if (refSize) quad = quad.map(([x, y]) => [x * canvas[0] / refSize[0], y * canvas[1] / refSize[1]]);
  const problem = checkQuad(quad);
  if (problem) throw new Error(problem);
  const len = (p, q) => Math.hypot(p[0] - q[0], p[1] - q[1]);
  const [w, h] = size || [Math.round((len(quad[0], quad[1]) + len(quad[3], quad[2])) / 2), Math.round((len(quad[0], quad[3]) + len(quad[1], quad[2])) / 2)];
  const m = homography(w, h, quad);
  const xs = quad.map((p) => p[0]), ys = quad.map((p) => p[1]);
  const box = { left: Math.min(...xs), top: Math.min(...ys), width: Math.max(...xs) - Math.min(...xs), height: Math.max(...ys) - Math.min(...ys) };
  const css = `position:absolute; left:0; top:0; width:${w}px; height:${h}px; transform-origin:0 0; transform:${matrix3d(m)};`;
  return { width: w, height: h, quad, box, matrix: m, css };
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const argv = process.argv.slice(2);
  const get = (name) => { const i = argv.indexOf(name); return i < 0 ? null : argv[i + 1]; };
  try {
    if (!get("--corners")) {
      console.log('Використання: node perspective.mjs --corners "x,y x,y x,y x,y" [--ref-size WxH] [--canvas 1080x1350] [--size WxH] [--json]');
      process.exit(argv.includes("--help") ? 0 : 2);
    }
    const r = perspective({
      corners: parseCorners(get("--corners")),
      refSize: get("--ref-size") ? parseSize(get("--ref-size"), "--ref-size") : null,
      canvas: get("--canvas") ? parseSize(get("--canvas"), "--canvas") : [1080, 1350],
      size: get("--size") ? parseSize(get("--size"), "--size") : null,
    });
    if (argv.includes("--json")) { console.log(JSON.stringify(r, null, 2)); process.exit(0); }
    const rd = (v) => Math.round(v);
    console.log(`Елемент до нахилу: ${r.width}×${r.height} px. Кути на полотні: ${r.quad.map((p) => p.map(rd).join(",")).join("  ")}`);
    console.log(`Займає на слайді: x ${rd(r.box.left)}–${rd(r.box.left + r.box.width)}, y ${rd(r.box.top)}–${rd(r.box.top + r.box.height)} — тримай текст поза цією рамкою.`);
    console.log(`\nСтиль обгортки мокапа (вміст верстай усередині прямо, ${r.width}×${r.height}):\n${r.css}`);
  } catch (err) {
    console.error(`ПОМИЛКА: ${err.message}`);
    process.exit(2);
  }
}
