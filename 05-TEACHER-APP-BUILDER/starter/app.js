// Teacher App Builder — стартовий прототип кабінету учня.
// Hash-маршрути працюють навіть із файлу (file://) і в Telegram Mini App.
// Стан живе лише в пам'яті браузера: це прототип, не production.

const data = window.MOCK;
const state = {
  role: "student",
  submissions: data.submissions.map((s) => ({ ...s })),
};

const view = document.getElementById("view");
const roleSelect = document.getElementById("role");

// Telegram Mini App: якщо прототип відкрито всередині Telegram, підхоплюємо тему.
// SDK тут не підключено — його додають лише після погодження архітектури.
const tg = window.Telegram && window.Telegram.WebApp;
if (tg) {
  tg.ready();
  document.documentElement.classList.add("in-telegram");
}

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const allLessons = () => data.courses.flatMap((c) => c.modules.flatMap((m) => m.lessons.map((l) => ({ ...l, course: c, module: m }))));
const progress = (course) => {
  const lessons = course.modules.flatMap((m) => m.lessons);
  if (!lessons.length) return 0;
  return Math.round((lessons.filter((l) => l.status === "done").length / lessons.length) * 100);
};
const statusLabel = { done: "Пройдено", current: "Наступний", locked: "Закрито" };

const screens = {
  home() {
    if (state.role === "teacher") return screens.review();
    const next = allLessons().find((l) => l.status === "current");
    const course = data.courses[0];
    return `
      <h1>Привіт, ${esc(data.student.name.split(" ")[1] || data.student.name)}!</h1>
      <section class="panel">
        <h2>Продовжити навчання</h2>
        ${next ? `
          <p class="muted">${esc(next.course.title)} · ${esc(next.module.title)}</p>
          <p class="lesson-title">${esc(next.title)}</p>
          <a class="btn" href="#/lesson/${next.id}">Відкрити урок</a>` : `<p>Усі доступні уроки пройдено.</p>`}
      </section>
      <section class="stats" aria-label="Прогрес">
        <div class="stat"><span class="stat-value">${progress(course)}%</span><span class="muted">курсу пройдено</span></div>
        <div class="stat"><span class="stat-value">${data.student.streak}</span><span class="muted">днів поспіль</span></div>
      </section>`;
  },

  courses() {
    return `
      <h1>Мої курси</h1>
      <ul class="list">
        ${data.courses.map((c) => `
          <li class="list-item">
            ${c.locked
              ? `<div class="row"><div><p class="item-title">${esc(c.title)}</p><p class="muted">${esc(c.description)}</p></div><span class="badge badge-locked">Закрито</span></div>`
              : `<a class="row row-link" href="#/course/${c.id}"><div><p class="item-title">${esc(c.title)}</p><p class="muted">${esc(c.description)}</p>
                  <div class="bar" role="progressbar" aria-label="Прогрес курсу" aria-valuenow="${progress(c)}" aria-valuemin="0" aria-valuemax="100"><span style="width:${progress(c)}%"></span></div></div>
                  <span class="badge">${progress(c)}%</span></a>`}
          </li>`).join("")}
      </ul>`;
  },

  course(id) {
    const c = data.courses.find((x) => x.id === id);
    if (!c) return screens.error();
    return `
      <a class="back" href="#/courses">← Усі курси</a>
      <h1>${esc(c.title)}</h1>
      ${c.modules.map((m) => `
        <section class="panel">
          <h2>${esc(m.title)}</h2>
          <ul class="list">
            ${m.lessons.map((l) => `
              <li class="list-item">
                ${l.status === "locked"
                  ? `<div class="row"><div><p class="item-title">${esc(l.title)}</p><p class="muted">${esc(l.type)} · ${l.minutes} хв</p></div><span class="badge badge-locked">${statusLabel[l.status]}</span></div>`
                  : `<a class="row row-link" href="#/lesson/${l.id}"><div><p class="item-title">${esc(l.title)}</p><p class="muted">${esc(l.type)} · ${l.minutes} хв</p></div><span class="badge ${l.status === "done" ? "badge-done" : ""}">${statusLabel[l.status]}</span></a>`}
              </li>`).join("")}
          </ul>
        </section>`).join("")}`;
  },

  lesson(id) {
    const l = allLessons().find((x) => x.id === id);
    if (!l || l.status === "locked") return screens.error();
    const mine = state.submissions.find((s) => s.lessonId === id && s.student === data.student.name);
    return `
      <a class="back" href="#/course/${l.course.id}">← ${esc(l.course.title)}</a>
      <h1>${esc(l.title)}</h1>
      <p class="muted">${esc(l.type)} · ${l.minutes} хв</p>
      <div class="media-placeholder" role="img" aria-label="Місце для матеріалу уроку">Матеріал уроку (${esc(l.type)})</div>
      <section class="panel">
        <h2>Конспект</h2>
        <p>[ЗАГЛУШКА: текст уроку з погоджених матеріалів викладача]</p>
      </section>
      ${l.homework ? `
        <section class="panel">
          <h2>Домашнє завдання</h2>
          <p>[ЗАГЛУШКА: умова завдання]</p>
          ${mine
            ? `<p class="notice">Відповідь надіслано. Статус: ${mine.status === "pending" ? "чекає на перевірку" : "перевірено"}.</p>`
            : `<form id="homework-form" class="form" novalidate>
                <label for="answer">Ваша відповідь</label>
                <textarea id="answer" name="answer" rows="5" required></textarea>
                <button class="btn" type="submit">Надіслати на перевірку</button>
                <p class="form-status" role="status"></p>
              </form>`}
        </section>` : ""}`;
  },

  homework() {
    if (state.role === "teacher") return screens.review();
    const mine = state.submissions.filter((s) => s.student === data.student.name);
    if (!mine.length) return screens.empty();
    return `
      <h1>Мої завдання</h1>
      <ul class="list">
        ${mine.map((s) => `<li class="list-item"><div class="row"><div><p class="item-title">${esc(allLessons().find((l) => l.id === s.lessonId)?.title || "")}</p><p class="muted">${esc(s.text)}</p></div><span class="badge">${s.status === "pending" ? "На перевірці" : "Перевірено"}</span></div></li>`).join("")}
      </ul>`;
  },

  review() {
    const pending = state.submissions.filter((s) => s.status === "pending");
    return `
      <h1>Перевірка завдань</h1>
      ${!pending.length ? `<div class="empty"><p class="item-title">Усе перевірено</p><p class="muted">Нові відповіді учнів з'являться тут.</p></div>` : `
      <ul class="list">
        ${pending.map((s) => `
          <li class="list-item panel">
            <p class="item-title">${esc(s.student)}</p>
            <p class="muted">${esc(allLessons().find((l) => l.id === s.lessonId)?.title || "")}</p>
            <p>${esc(s.text)}</p>
            <form class="form review-form" data-id="${s.id}" novalidate>
              <label for="fb-${s.id}">Коментар для учня</label>
              <textarea id="fb-${s.id}" name="feedback" rows="3" required></textarea>
              <button class="btn" type="submit">Зарахувати й надіслати коментар</button>
            </form>
          </li>`).join("")}
      </ul>`}`;
  },

  profile() {
    const who = state.role === "teacher" ? data.teacher : data.student;
    return `
      <h1>Профіль</h1>
      <section class="panel">
        <p class="item-title">${esc(who.name)}</p>
        <p class="muted">${state.role === "teacher" ? "Викладач" : `Учень · ${esc(data.student.level)}`}</p>
      </section>
      <p class="muted">Налаштування, оплати й сповіщення з'являться тут після погодження FEATURE_MAP.md.</p>`;
  },

  empty() {
    return `
      <h1>Мої завдання</h1>
      <div class="empty">
        <p class="item-title">Поки що немає завдань</p>
        <p class="muted">Коли ви надішлете першу відповідь, вона з'явиться тут.</p>
        <a class="btn" href="#/courses">До курсів</a>
      </div>`;
  },

  error() {
    return `
      <h1>Сторінку не знайдено</h1>
      <div class="empty">
        <p class="muted">Можливо, урок ще закритий або посилання застаріло.</p>
        <a class="btn" href="#/">На головну</a>
      </div>`;
  },
};

function render() {
  const [, name = "", param] = (location.hash || "#/").split("/");
  const screen = screens[name || "home"];
  view.innerHTML = screen ? screen(param) : screens.error();
  const tab = { "": "home", home: "home", courses: "courses", course: "courses", lesson: "courses", homework: "homework", review: "homework", empty: "homework", profile: "profile" }[name];
  for (const a of document.querySelectorAll(".tabbar a")) {
    if (a.dataset.tab === tab) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  document.querySelector('.tabbar a[data-tab="homework"]').textContent = state.role === "teacher" ? "Перевірка" : "Завдання";
}

view.addEventListener("submit", (e) => {
  e.preventDefault();
  const form = e.target;
  const field = form.querySelector("textarea");
  if (!field.value.trim()) {
    field.setAttribute("aria-invalid", "true");
    field.focus();
    return;
  }
  if (form.id === "homework-form") {
    const lessonId = location.hash.split("/")[2];
    state.submissions.push({ id: `s${Date.now()}`, lessonId, student: data.student.name, text: field.value.trim(), status: "pending", feedback: "" });
  } else if (form.classList.contains("review-form")) {
    const s = state.submissions.find((x) => x.id === form.dataset.id);
    if (s) { s.status = "reviewed"; s.feedback = field.value.trim(); }
  }
  render();
});

roleSelect.addEventListener("change", () => {
  state.role = roleSelect.value;
  render();
});

window.addEventListener("hashchange", () => { render(); view.focus({ preventScroll: true }); window.scrollTo(0, 0); });
render();
