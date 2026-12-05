// Вигадані тестові дані для демо-режиму. Не додавай сюди реальних учнів.
import type { Course, Lesson, Submission } from "./types";

export const DEMO_USER_ID = "demo-student";

export const demoCourses: Course[] = [
  { id: "c1", title: "[ЗАГЛУШКА: Курс 1]", description: "Тестовий курс для перевірки екранів." },
  { id: "c2", title: "[ЗАГЛУШКА: Курс 2]", description: "Ще один тестовий курс." },
];

export const demoLessons: Lesson[] = [
  { id: "l1", course_id: "c1", position: 1, title: "Урок 1. Знайомство", body: "Тестовий текст уроку.", published: true },
  { id: "l2", course_id: "c1", position: 2, title: "Урок 2. Практика", body: "Тестовий текст уроку з домашнім завданням.", published: true },
  { id: "l3", course_id: "c1", position: 3, title: "Урок 3. Скоро", body: "", published: false },
  { id: "l4", course_id: "c2", position: 1, title: "Урок 1", body: "Тестовий текст.", published: true },
];

export const demoSubmissions: Submission[] = [];
