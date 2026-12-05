// Website Builder — стартовий прототип.
// Форма нічого не надсилає: у прототипі лише показує, що сталося б.
// Справжній прийом заявок (Netlify Forms / Function / CRM) додається тільки після погодження.

const toggle = document.querySelector(".menu-toggle");
const nav = document.getElementById("site-nav");
if (toggle && nav) {
  toggle.addEventListener("click", () => {
    const open = nav.classList.toggle("open");
    toggle.setAttribute("aria-expanded", String(open));
  });
  nav.addEventListener("click", (e) => {
    if (e.target.closest("a")) {
      nav.classList.remove("open");
      toggle.setAttribute("aria-expanded", "false");
    }
  });
}

const form = document.getElementById("signup-form");
if (form) {
  const status = form.querySelector(".form-status");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    let firstInvalid = null;
    for (const field of form.querySelectorAll("[required]")) {
      const valid = field.type === "checkbox" ? field.checked : field.value.trim() !== "";
      field.setAttribute("aria-invalid", String(!valid));
      if (!valid && !firstInvalid) firstInvalid = field;
    }
    if (firstInvalid) {
      status.textContent = "Заповніть, будь ласка, обов'язкові поля.";
      status.classList.add("error");
      firstInvalid.focus();
      return;
    }
    status.classList.remove("error");
    status.textContent = "Демо: заявку не надіслано. Відкриваю сторінку «дякуємо»…";
    form.reset();
    // Демо-перехід. У production сторінку «дякуємо» показують лише після успішного прийому заявки сервером.
    setTimeout(() => { window.location.href = "thank-you.html"; }, 600);
  });
}
