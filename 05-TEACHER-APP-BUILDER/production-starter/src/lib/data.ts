// Єдиний шар доступу до даних: демо-режим або Supabase. Екрани не знають, звідки дані.
// Права перевіряє база (RLS), а не цей код: приховування кнопок — лише зручність.
import { supabase } from "./supabase";
import { DEMO_USER_ID, demoCourses, demoLessons, demoSubmissions } from "./demo-data";
import type { Course, Lesson, Submission } from "./types";

function check<T>(data: T | null, error: { message: string } | null): T {
  if (error) throw new Error(error.message);
  return data as T;
}

export async function listCourses(): Promise<Course[]> {
  if (!supabase) return demoCourses;
  const { data, error } = await supabase.from("courses").select("id, title, description").order("title");
  return check(data, error);
}

export async function getCourse(id: string): Promise<Course | null> {
  if (!supabase) return demoCourses.find((c) => c.id === id) ?? null;
  const { data, error } = await supabase.from("courses").select("id, title, description").eq("id", id).maybeSingle();
  return check(data, error);
}

export async function listLessons(courseId: string): Promise<Lesson[]> {
  if (!supabase) return demoLessons.filter((l) => l.course_id === courseId).sort((a, b) => a.position - b.position);
  const { data, error } = await supabase
    .from("lessons")
    .select("id, course_id, position, title, body, published")
    .eq("course_id", courseId)
    .order("position");
  return check(data, error);
}

export async function getLesson(id: string): Promise<Lesson | null> {
  if (!supabase) return demoLessons.find((l) => l.id === id) ?? null;
  const { data, error } = await supabase
    .from("lessons")
    .select("id, course_id, position, title, body, published")
    .eq("id", id)
    .maybeSingle();
  return check(data, error);
}

export async function mySubmission(lessonId: string): Promise<Submission | null> {
  if (!supabase) return demoSubmissions.find((s) => s.lesson_id === lessonId && s.student_id === DEMO_USER_ID) ?? null;
  const { data: auth } = await supabase.auth.getUser();
  if (!auth.user) return null;
  const { data, error } = await supabase
    .from("submissions")
    .select("id, lesson_id, student_id, answer, status, feedback")
    .eq("lesson_id", lessonId)
    .eq("student_id", auth.user.id)
    .maybeSingle();
  return check(data, error);
}

export async function submitHomework(lessonId: string, answer: string): Promise<Submission> {
  const text = answer.trim();
  if (!text) throw new Error("Напишіть відповідь перед надсиланням.");
  if (!supabase) {
    const s: Submission = { id: `s${demoSubmissions.length + 1}`, lesson_id: lessonId, student_id: DEMO_USER_ID, answer: text, status: "submitted", feedback: null };
    demoSubmissions.push(s);
    return s;
  }
  const { data: auth } = await supabase.auth.getUser();
  if (!auth.user) throw new Error("Увійдіть, щоб надіслати завдання.");
  const { data, error } = await supabase
    .from("submissions")
    .insert({ lesson_id: lessonId, student_id: auth.user.id, answer: text })
    .select("id, lesson_id, student_id, answer, status, feedback")
    .single();
  return check(data, error);
}
