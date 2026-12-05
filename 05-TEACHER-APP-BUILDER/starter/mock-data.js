// Вигадані тестові дані для прототипу. Не вставляй сюди реальних учнів, контакти чи оплати.
// Структура повторює типову модель: курс → модулі → уроки → завдання.
// Після погодження DATA_MODEL.md цю структуру замінюють на погоджену.
window.MOCK = {
  student: { id: "u1", name: "Тестова Учениця", level: "[ЗАГЛУШКА: рівень]", streak: 4 },
  teacher: { id: "t1", name: "Тестова Викладачка" },
  courses: [
    {
      id: "c1",
      title: "[ЗАГЛУШКА: Курс 1]",
      description: "[ЗАГЛУШКА: короткий опис курсу]",
      modules: [
        {
          id: "m1",
          title: "Модуль 1. [ЗАГЛУШКА]",
          lessons: [
            { id: "l1", title: "Урок 1. Вступ", type: "Відео", minutes: 12, status: "done" },
            { id: "l2", title: "Урок 2. [ЗАГЛУШКА]", type: "Текст і вправа", minutes: 20, status: "current", homework: true },
            { id: "l3", title: "Урок 3. [ЗАГЛУШКА]", type: "Аудіо", minutes: 15, status: "locked" },
          ],
        },
        {
          id: "m2",
          title: "Модуль 2. [ЗАГЛУШКА]",
          lessons: [
            { id: "l4", title: "Урок 4. [ЗАГЛУШКА]", type: "Тест", minutes: 10, status: "locked" },
          ],
        },
      ],
    },
    {
      id: "c2",
      title: "[ЗАГЛУШКА: Курс 2]",
      description: "[ЗАГЛУШКА: відкривається після першого курсу]",
      locked: true,
      modules: [],
    },
  ],
  submissions: [
    { id: "s1", lessonId: "l1", student: "Тестовий Учень А", text: "Тестова відповідь на завдання.", status: "reviewed", feedback: "Тестовий коментар викладача." },
    { id: "s2", lessonId: "l2", student: "Тестова Учениця Б", text: "Ще одна тестова відповідь.", status: "pending", feedback: "" },
  ],
};
