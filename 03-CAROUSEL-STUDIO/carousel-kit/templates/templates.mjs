// Carousel Kit — базові макети слайдів.
// Це стартові композиції, а не обов'язковий шаблон: для унікального слайда використовуй
// type "custom" зі своїм HTML — перевірки працюють для нього так само.

export const PRESETS = {
  "4:5": { width: 1080, height: 1350 },
  "3:4": { width: 1080, height: 1440 },
};

export function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// **слово** → акцентний колір; *фраза* → декоративний шрифт (якщо він є в tokens), інакше курсив.
// Короткі слова («і», «у», «та»…) не лишаються в кінці рядка: прив'язуємо їх до наступного слова нерозривним пробілом.
const SHORT_WORD_RE = /(^|[\s(«"])(і|й|у|в|а|о|з|та|не|І|Й|У|В|А|О|З|Та|Не) +(?=\S)/g;
export function bindShortWords(text) {
  return String(text).replace(SHORT_WORD_RE, "$1$2\u00a0");
}

export function inline(value, hasScript) {
  return bindShortWords(escapeHtml(value))
    .replace(/\*\*(.+?)\*\*/g, '<span class="accent">$1</span>')
    .replace(/\*(.+?)\*/g, hasScript ? '<span class="script">$1</span>' : "<em>$1</em>");
}

// Довжина тексту без службових позначок ** і *.
export function plainLength(value) {
  return String(value ?? "").replace(/\*\*(.+?)\*\*/g, "$1").replace(/\*(.+?)\*/g, "$1").length;
}

function fontFace(font) {
  if (!font || !font.file) return "";
  return `@font-face { font-family: "${font.family}"; src: url("${font.file}"); font-weight: ${font.weight || 400}; }`;
}

// Параметри для тексту на фото. Якщо в tokens немає розділу photo, беремо кольори з палітри:
// затемнення — колір тексту, текст на фото — колір поверхні (зазвичай світлий).
export function photo(tokens) {
  const p = tokens.photo || {};
  return {
    overlay: p.overlay || tokens.colors.text,
    overlay_opacity: p.overlay_opacity ?? 0.55,
    text_on_photo: p.text_on_photo || tokens.colors.surface,
  };
}

const FOCUS_WORDS = { top: "50% 0%", center: "50% 50%", bottom: "50% 100%", left: "0% 50%", right: "100% 50%" };
// Точка фокусу фото: top / center / bottom / left / right або "X% Y%".
export function focusPosition(value) {
  if (!value) return "50% 50%";
  if (FOCUS_WORDS[value]) return FOCUS_WORDS[value];
  if (/^\d{1,3}% \d{1,3}%$/.test(value)) return value;
  throw new Error(`Невідома точка фокусу фото "${value}". Використай top, center, bottom, left, right або "X% Y%".`);
}

// Сила затемнення для окремого слайда (0 — без затемнення, 1 — максимальне); інакше з tokens.
function overlayStyle(s) {
  if (s.overlay === undefined) return "";
  const v = Number(s.overlay);
  if (!(v >= 0 && v <= 1)) throw new Error(`overlay має бути числом від 0 до 1, отримано "${s.overlay}"`);
  return ` style="opacity:${v}"`;
}

function img(s) {
  return `<img class="photo" src="${escapeHtml(s.image)}" alt="${escapeHtml(s.image_alt || "")}" style="object-position:${focusPosition(s.focus)}">`;
}

export function cssVars(tokens) {
  const preset = PRESETS[tokens.canvas?.preset || "4:5"];
  const c = tokens.colors, t = tokens.type_scale, s = tokens.spacing, f = tokens.fonts;
  const script = f.script || null;
  return `:root {
  --w: ${preset.width}px; --h: ${preset.height}px;
  --bg: ${c.background}; --surface: ${c.surface}; --text: ${c.text}; --muted: ${c.muted};
  --accent: ${c.accent}; --accent-text: ${c.accent_text};
  --font-heading: "${f.heading.family}"; --weight-heading: ${f.heading.weight || 700};
  --font-body: "${f.body.family}"; --weight-body: ${f.body.weight || 400};
  --font-script: "${script ? script.family : f.heading.family}";
  --size-cover-title: ${t.cover_title}px; --size-title: ${t.title}px; --size-body: ${t.body}px; --size-label: ${t.label}px;
  --safe-left: ${s.safe_left}px; --safe-right: ${s.safe_right}px; --safe-top: ${s.safe_top}px; --safe-bottom: ${s.safe_bottom}px;
  --gap: ${s.gap}px; --radius: ${s.radius}px;
  --on-photo: ${photo(tokens).text_on_photo}; --overlay: ${photo(tokens).overlay}; --overlay-opacity: ${photo(tokens).overlay_opacity};
}
${fontFace(f.heading)}
${fontFace(f.body)}
${fontFace(script)}`;
}

function footer(tokens, index, total) {
  const handle = tokens.brand?.handle ? `<span>${escapeHtml(tokens.brand.handle)}</span>` : "<span></span>";
  const counter = tokens.brand?.show_counter ? `<span data-counter>${index + 1}/${total}</span>` : "<span></span>";
  return `<div class="footer">${handle}${counter}</div>`;
}

const LAYOUTS = {
  cover: (s, x) => `
    <div data-box>
      ${s.label ? `<div class="label">${x(s.label)}</div>` : ""}
      <h1>${x(s.title)}</h1>
      ${s.subtitle ? `<p class="subtitle">${x(s.subtitle)}</p>` : ""}
    </div>`,
  text: (s, x) => `
    <div data-box>
      <h2>${x(s.title)}</h2>
      <p>${x(s.body)}</p>
    </div>`,
  list: (s, x) => `
    <div data-box>
      <h2>${x(s.title)}</h2>
      <ol class="items">${(s.items || []).map((i) => `<li><span>${x(i)}</span></li>`).join("")}</ol>
    </div>`,
  quote: (s, x) => `
    <div data-box>
      <blockquote>${x(s.quote)}</blockquote>
      ${s.author ? `<p class="author">${x(s.author)}</p>` : ""}
    </div>`,
  compare: (s, x) => `
    <div data-box>
      <h2>${x(s.title)}</h2>
      <div class="cols">
        <div class="card before"><div class="label">${x(s.left_label || "")}</div><p>${x(s.left)}</p></div>
        <div class="card after"><div class="label">${x(s.right_label || "")}</div><p>${x(s.right)}</p></div>
      </div>
    </div>`,
  cta: (s, x) => `
    <div data-box>
      <h2>${x(s.title)}</h2>
      ${s.body ? `<p>${x(s.body)}</p>` : ""}
      ${s.action ? `<div class="button">${x(s.action)}</div>` : ""}
    </div>`,
};

// Фото-макети повертають { outside, inside }: outside — фото на всю площу (дозволено виходити
// за безпечну зону, data-bleed), inside — текст у безпечній зоні.
LAYOUTS["photo-cover"] = (s, x, f) => ({
  cls: `on-photo text-${s.text_position === "top" ? "top" : "bottom"}`,
  outside: `<div class="bleed" data-bleed>${img(s)}<div class="scrim"${overlayStyle(s)}></div></div>`,
  inside: `
    <div data-box>
      ${s.label ? `<div class="label">${x(s.label)}</div>` : ""}
      <h1>${x(s.title)}</h1>
      ${s.subtitle ? `<p class="subtitle">${x(s.subtitle)}</p>` : ""}
    </div>${f}`,
});
LAYOUTS["photo-card"] = (s, x, f) => ({
  cls: `card-${["top", "center"].includes(s.card_position) ? s.card_position : "bottom"}`,
  outside: `<div class="bleed" data-bleed>${img(s)}</div>`,
  inside: `
    <div class="photo-card-box">
      <div class="card" data-box>
        ${s.title ? `<h2>${x(s.title)}</h2>` : ""}
        ${s.body ? `<p>${x(s.body)}</p>` : ""}
        ${f}
      </div>
    </div>`,
});
LAYOUTS["photo-split"] = (s, x, f) => ({
  cls: `split-${s.layout === "left" ? "left" : "top"}`,
  outside: `<div class="split-photo" data-bleed>${img(s)}</div>`,
  inside: `
    <div data-box>
      ${s.label ? `<div class="label">${x(s.label)}</div>` : ""}
      <h2>${x(s.title)}</h2>
      ${s.body ? `<p>${x(s.body)}</p>` : ""}
    </div>${f}`,
});

export const SLIDE_TYPES = Object.keys(LAYOUTS);
export const PHOTO_TYPES = ["photo-cover", "photo-card", "photo-split"];

export function slideHtml({ slide, tokens, index, total, baseCss }) {
  const layout = LAYOUTS[slide.type];
  if (!layout) throw new Error(`Невідомий тип слайда: ${slide.type}`);
  const x = (v) => inline(v, Boolean(tokens.fonts.script));
  const f = footer(tokens, index, total);
  const res = layout(slide, x, f);
  const parts = typeof res === "string" ? { cls: "", outside: "", inside: res + f } : res;
  return `<!DOCTYPE html>
<html lang="uk"><head><meta charset="utf-8">
<style>${cssVars(tokens)}
${baseCss}</style></head>
<body><div class="slide ${slide.type} ${parts.cls}" data-type="${slide.type}">
  ${parts.outside}
  <div class="safe">
    ${parts.inside}
  </div>
</div></body></html>`;
}
