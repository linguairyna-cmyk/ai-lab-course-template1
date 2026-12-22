/* Graphics Kit: nine on-screen schemes drawn as a pure function of time.
   GK.html(spec, t) returns the HTML of one frame, so the same code draws the try-on
   on the review page and the frames that render.mjs turns into a video overlay.
   spec = { type, duration, params }. Sizes are in cqw (1% of the frame width). */
(function (root) {
  const C = { light: "#f4f6fb", accent: "#ffd23f", dark: "#1b2338", mid: "#2a3a63", main: "#3e5a99" };
  const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)).join(",");
  const hex = v => typeof v === "string" && /^#[0-9a-f]{6}$/i.test(v);
  const TYPES = ["objections", "files", "rings", "windows", "compare", "process", "notify", "prompt", "proof"];
  const FULL = { files: 1, rings: 1, compare: 1, process: 1, prompt: 1, proof: 1 };
  const cl = x => Math.max(0, Math.min(1, x));
  const eo = x => 1 - Math.pow(1 - cl(x), 3);
  const pr = (t, s, l) => cl((t - s) / l);
  const f = n => (Math.round(n * 1000) / 1000).toString();
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = n => Math.round(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, "\u00a0");
  const pop = (k, dy) => { const e = eo(k); return `opacity:${f(e)};transform:translateY(${f((1 - e) * (dy == null ? 4 : dy))}cqw) scale(${f(0.94 + 0.06 * e)});`; };
  const pill = () => `background:rgba(${rgb(C.dark)},.9);border:.25cqw solid rgba(${rgb(C.light)},.28);border-radius:5cqw;padding:2.2cqw 4.2cqw;font-weight:700;`;
  const scene = () => `<div style="position:absolute;inset:0;background:linear-gradient(180deg,${C.main} 0%,${C.mid} 55%,${C.dark} 100%)"></div>`;
  const col = inner => `<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3.6cqw;padding:9cqw;box-sizing:border-box;text-align:center">${inner}</div>`;
  const title = (p, t) => p.title ? `<div style="font-weight:800;font-size:6.4cqw;line-height:1.15;${pop(pr(t, 0.05, 0.4))}">${esc(p.title)}</div>` : "";
  const track = (w, color) => `<div style="height:3.2cqw;border-radius:2cqw;background:rgba(${rgb(C.light)},.18);overflow:hidden;margin-top:1.6cqw"><div style="height:100%;width:${f(w)}%;border-radius:2cqw;background:${color}"></div></div>`;

  const DRAW = {
    objections(p, t, d, T) {
      const it = p.items || [], P = [[6, 12], [52, 20], [4, 44], [50, 52], [10, 66], [54, 72], [28, 80]];
      return it.map((x, i) => { const k = pr(t, T * i / it.length, 0.4), fl = Math.sin(t * 1.4 + i * 1.7) * 0.7;
        return `<div style="position:absolute;left:${P[i % 7][0]}%;top:${P[i % 7][1]}%;max-width:44cqw;font-size:3.9cqw;line-height:1.2;${pill()}opacity:${f(eo(k))};transform:translateY(${f((1 - eo(k)) * 5 + fl)}cqw) scale(${f(0.9 + 0.1 * eo(k))})">${esc(x)}</div>`; }).join("");
    },
    windows(p, t, d, T) {
      const it = p.items || [], P = [[5, 12], [55, 18], [4, 46], [56, 50]];
      return it.map((x, i) => { const k = eo(pr(t, T * i / it.length, 0.5)), side = i % 2 ? 1 : -1, fl = Math.sin(t * 1.1 + i * 2.1) * 0.8;
        return `<div style="position:absolute;left:${P[i % 4][0]}%;top:${P[i % 4][1]}%;width:39cqw;height:25cqw;border-radius:3cqw;background:rgba(${rgb(C.dark)},.92);border:.35cqw solid rgba(${rgb(C.light)},.9);box-sizing:border-box;overflow:hidden;opacity:${f(k)};transform:translate(${f((1 - k) * 22 * side)}cqw,${f(fl)}cqw)">
          <div style="display:flex;align-items:center;gap:1.2cqw;padding:1.6cqw 2.2cqw;border-bottom:.25cqw solid rgba(${rgb(C.light)},.25)"><i style="width:1.6cqw;height:1.6cqw;border-radius:50%;background:${C.accent}"></i><i style="width:1.6cqw;height:1.6cqw;border-radius:50%;background:rgba(${rgb(C.light)},.5)"></i><i style="width:1.6cqw;height:1.6cqw;border-radius:50%;background:rgba(${rgb(C.light)},.5)"></i></div>
          <div style="padding:2.6cqw;font-weight:800;font-size:4.2cqw;text-align:left">${esc(x)}</div></div>`; }).join("");
    },
    notify(p, t, d, T) {
      const it = p.items || [];
      return `<div style="position:absolute;left:6cqw;right:6cqw;top:9cqw;display:flex;flex-direction:column;gap:2.4cqw">${it.map((x, i) => { const k = eo(pr(t, T * i / Math.max(1, it.length), 0.45));
        return `<div style="background:rgba(${rgb(C.light)},.97);color:${C.dark};border-radius:4.6cqw;padding:3cqw 4cqw;text-align:left;box-shadow:0 2cqw 6cqw rgba(0,0,0,.25);opacity:${f(k)};transform:translateY(${f((k - 1) * 9)}cqw)">
          <div style="display:flex;justify-content:space-between;font-size:3cqw;font-weight:600;opacity:.65"><span>${esc(x.app || "")}</span><span>${esc(x.time || "")}</span></div>
          <div style="font-weight:800;font-size:4.3cqw;line-height:1.2;margin-top:.6cqw">${esc(x.title)}</div>${x.text ? `<div style="font-weight:500;font-size:3.8cqw;line-height:1.25;margin-top:.5cqw">${esc(x.text)}</div>` : ""}</div>`; }).join("")}</div>`;
    },
    files(p, t, d, T) {
      const n = Math.max(1, Math.min(12, +p.count || 8)); let inF = 0;
      const files = Array.from({ length: n }, (_, i) => { const s = T * i / n, a = eo(pr(t, s, 0.2)), g = eo(pr(t, s + 0.28, 0.35)); if (g >= 1) inF++;
        return `<span style="display:inline-block;width:7cqw;height:9cqw;margin:1cqw;border-radius:1.2cqw;background:${C.light};opacity:${f(a * (1 - g))};transform:translateY(${f(g * 16)}cqw) scale(${f(0.7 + 0.3 * a - 0.4 * g)})"></span>`; }).join("");
      const folder = `<div style="position:relative;width:26cqw;height:19cqw;margin:0 auto"><div style="position:absolute;left:0;top:0;width:11cqw;height:5cqw;border-radius:1.6cqw 1.6cqw 0 0;background:${C.accent}"></div><div style="position:absolute;left:0;right:0;top:3cqw;bottom:0;border-radius:0 2.4cqw 2.4cqw 2.4cqw;background:${C.accent}"></div></div>`;
      return scene() + col(`${p.title ? `<div style="font-weight:600;font-size:3.6cqw;opacity:.75">${esc(p.title)}</div>` : ""}<div style="min-height:24cqw;max-width:74cqw">${files}</div>${folder}
        <div style="font-weight:800;font-size:6cqw">${esc(p.folder)}</div><div style="width:70cqw"><div style="font-weight:700;font-size:3.8cqw">${inF} / ${n}</div>${track(inF / n * 100, C.accent)}</div>
        <div style="font-size:4.6cqw;${pill()}${pop(pr(t, T + 0.45, 0.4))}"><span style="color:${C.accent}">✓</span> ${esc(p.done)}</div>`);
    },
    rings(p, t, d, T) {
      const rows = p.rows || [], R = 9, L = 2 * Math.PI * R;
      return scene() + col(title(p, t) + rows.map((r, i) => { const s = 0.3 + i * T * 0.45, k = eo(pr(t, s, T * 0.5)), v = (+r.value || 0) * k, c = i ? C.accent : C.light;
        return `<div style="display:flex;align-items:center;gap:5cqw;width:78cqw;text-align:left;${pop(pr(t, s - 0.15, 0.35))}"><svg viewBox="0 0 24 24" style="width:30cqw;height:30cqw;flex:none"><circle cx="12" cy="12" r="${R}" fill="none" stroke="rgba(${rgb(C.light)},.18)" stroke-width="2.6"/><circle cx="12" cy="12" r="${R}" fill="none" stroke="${c}" stroke-width="2.6" stroke-linecap="round" stroke-dasharray="${f(L * v / 100)} ${f(L)}" transform="rotate(-90 12 12)"/><text x="12" y="13.9" text-anchor="middle" font-size="5.2" font-weight="800" fill="${C.light}" font-family="Montserrat,sans-serif">${Math.round(v)}%</text></svg>
          <div><div style="font-weight:800;font-size:5.4cqw;line-height:1.15">${esc(r.label)}</div>${r.tag ? `<div style="font-weight:600;font-size:3.6cqw;opacity:.75;margin-top:1cqw">${esc(r.tag)}</div>` : ""}</div></div>`; }).join(""));
    },
    compare(p, t, d, T) {
      const rows = p.rows || [], mx = Math.max(1, ...rows.map(r => +r.value || 0));
      return scene() + col(title(p, t) + rows.map((r, i) => { const s = 0.3 + i * 0.35, k = eo(pr(t, s, T * 0.7)), v = (+r.value || 0) * k, shown = r.text ? (String(r.text).includes(String(r.value)) ? String(r.text).replace(String(r.value), num(v)) : r.text) : num(v);
        return `<div style="width:78cqw;text-align:left;${pop(pr(t, s - 0.15, 0.35))}"><div style="display:flex;justify-content:space-between;align-items:baseline;gap:3cqw"><span style="font-weight:700;font-size:4.6cqw">${esc(r.label)}</span><span style="font-weight:800;font-size:5.6cqw;color:${i === rows.length - 1 ? C.accent : C.light}">${esc(shown)}</span></div>${track(Math.max(2, (+r.value || 0) / mx * 100 * k), i === rows.length - 1 ? C.accent : C.light)}${r.note ? `<div style="font-weight:500;font-size:3.4cqw;opacity:.75;margin-top:1cqw">${esc(r.note)}</div>` : ""}</div>`; }).join("") +
        (p.conclusion ? `<div style="font-size:4.8cqw;line-height:1.2;${pill()}${pop(pr(t, T + 0.5, 0.4))}">${esc(p.conclusion)}</div>` : ""));
    },
    process(p, t, d, T) {
      const st = p.steps || [], n = Math.max(1, st.length);
      return scene() + col(title(p, t) + st.map((x, i) => { const s = 0.25 + T * i / n;
        return (i ? `<div style="width:.5cqw;height:${f(5 * eo(pr(t, s - T / n * 0.5, T / n * 0.5)))}cqw;background:repeating-linear-gradient(180deg,${C.light} 0 1cqw,transparent 1cqw 2cqw);margin:-1.6cqw 0"></div>` : "") +
          `<div style="min-width:46cqw;font-size:5cqw;line-height:1.15;${pill()}${pop(pr(t, s, 0.4))}"><span style="color:${C.accent};margin-right:1.6cqw">${i + 1}</span>${esc(x.name)}${x.sub ? `<div style="font-weight:500;font-size:3.6cqw;opacity:.8;margin-top:.8cqw">${esc(x.sub)}</div>` : ""}</div>`; }).join(""));
    },
    prompt(p, t, d) {
      const tx = String(p.text || ""), len = Math.min(d * 0.7, 3.2), shown = tx.slice(0, Math.round(tx.length * pr(t, 0.4, len))), caret = Math.floor(t * 2.5) % 2 === 0 || shown.length < tx.length;
      return scene() + col(`<div style="align-self:flex-start;font-weight:700;font-size:3.8cqw;opacity:.8;${pop(pr(t, 0.05, 0.3))}">${esc(p.label || "Промпт")}</div>
        <div style="width:100%;box-sizing:border-box;min-height:26cqw;text-align:left;background:rgba(${rgb(C.dark)},.9);border:.3cqw solid rgba(${rgb(C.light)},.45);border-radius:4cqw;padding:4cqw;font-weight:500;font-size:4.6cqw;line-height:1.35;${pop(pr(t, 0.1, 0.35))}">${esc(shown)}<span style="display:inline-block;width:.5cqw;height:5cqw;margin-left:.4cqw;vertical-align:-0.8cqw;background:${C.accent};opacity:${caret ? 1 : 0}"></span></div>`);
    },
    proof(p, t, d) {
      const len = Math.min(d * 0.5, 1.6), k = eo(pr(t, 0.2, len));
      return scene() + col(`<div style="font-weight:900;font-size:${String(Math.round(+p.value || 0)).length > 5 ? 17 : 24}cqw;line-height:1;color:${C.accent};font-variant-numeric:tabular-nums;${pop(pr(t, 0.05, 0.3))}">${num((+p.value || 0) * k)}</div>` +
        (p.label ? `<div style="font-weight:800;font-size:5.4cqw;line-height:1.2;${pop(pr(t, 0.2 + len, 0.4))}">${esc(p.label)}</div>` : ""));
    }
  };

  function html(spec, t) {
    const draw = DRAW[spec && spec.type]; if (!draw) return "";
    const d = Math.max(0.5, +spec.duration || +spec.dur || 3.5), tt = Math.max(0, Math.min(d, +t || 0)), T = Math.min(d * 0.55, 2.4);
    const env = Math.min(pr(tt, 0, 0.25), 1 - pr(tt, d - 0.3, 0.3));
    return `<div style="position:absolute;inset:0;container-type:inline-size;overflow:hidden;font-family:Montserrat,'Helvetica Neue',Arial,sans-serif;color:${C.light};opacity:${f(env)}">${draw(spec.params || {}, tt, d, T)}</div>`;
  }
  const theme = t => { for (const k of Object.keys(C)) if (t && hex(t[k])) C[k] = t[k]; return { ...C }; };
  const GK = { html, theme, TYPES, FULL, has: t => !!DRAW[t] };
  root.GK = GK; if (typeof module !== "undefined" && module.exports) module.exports = GK;
})(typeof globalThis !== "undefined" ? globalThis : this);
