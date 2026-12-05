import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import type { Session } from "@supabase/supabase-js";
import { isDemo, supabase } from "./lib/supabase";
import { getCourse, getLesson, listCourses, listLessons, mySubmission, submitHomework } from "./lib/data";
import { parseRoute, type Route } from "./lib/route";
import type { Course, Lesson, Submission } from "./lib/types";

function useRoute(): Route {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const onChange = () => {
      setRoute(parseRoute(window.location.hash));
      document.getElementById("main")?.focus({ preventScroll: true });
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

/** Завантаження з трьома станами: завантаження, помилка, дані. */
function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [state, setState] = useState<{ data?: T; error?: string; loading: boolean }>({ loading: true });
  useEffect(() => {
    let alive = true;
    setState({ loading: true });
    load()
      .then((data) => alive && setState({ data, loading: false }))
      .catch((e: Error) => alive && setState({ error: e.message, loading: false }));
    return () => { alive = false; };
  }, deps);
  return state;
}

function Status({ loading, error, children }: { loading: boolean; error?: string; children: ReactNode }) {
  if (loading) return <p className="muted" role="status">Завантаження…</p>;
  if (error) return <p className="notice notice-error" role="alert">Не вдалося завантажити: {error}</p>;
  return <>{children}</>;
}

function CoursesScreen() {
  const s = useLoad<Course[]>(listCourses, []);
  return (
    <>
      <h1>Мої курси</h1>
      <Status {...s}>
        {s.data?.length ? (
          <ul className="list">
            {s.data.map((c) => (
              <li key={c.id}>
                <a className="row" href={`#/course/${c.id}`}>
                  <span><strong>{c.title}</strong><br /><span className="muted">{c.description}</span></span>
                  <span aria-hidden="true">→</span>
                </a>
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty">У вас поки немає курсів. Викладач додасть вас після запису.</p>
        )}
      </Status>
    </>
  );
}

function CourseScreen({ id }: { id: string }) {
  const s = useLoad(async () => ({ course: await getCourse(id), lessons: await listLessons(id) }), [id]);
  return (
    <>
      <a className="back" href="#/">← Усі курси</a>
      <Status {...s}>
        {s.data?.course ? (
          <>
            <h1>{s.data.course.title}</h1>
            <ol className="list">
              {s.data.lessons.map((l) => (
                <li key={l.id}>
                  {l.published ? (
                    <a className="row" href={`#/lesson/${l.id}`}><span>{l.title}</span><span aria-hidden="true">→</span></a>
                  ) : (
                    <span className="row row-locked"><span>{l.title}</span><span className="badge">скоро</span></span>
                  )}
                </li>
              ))}
            </ol>
          </>
        ) : (
          <NotFound />
        )}
      </Status>
    </>
  );
}

function LessonScreen({ id }: { id: string }) {
  const s = useLoad(async () => ({ lesson: await getLesson(id), submission: await mySubmission(id) }), [id]);
  const [sent, setSent] = useState<Submission | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const answer = String(new FormData(e.currentTarget).get("answer") ?? "");
    setBusy(true);
    setError("");
    try {
      setSent(await submitHomework(id, answer));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const lesson: Lesson | null | undefined = s.data?.lesson;
  const submission = sent ?? s.data?.submission ?? null;
  return (
    <Status {...s}>
      {lesson ? (
        <>
          <a className="back" href={`#/course/${lesson.course_id}`}>← До курсу</a>
          <h1>{lesson.title}</h1>
          <div className="panel">{lesson.body || <span className="muted">Матеріал уроку ще не додано.</span>}</div>
          <h2>Домашнє завдання</h2>
          {submission ? (
            <p className="notice" role="status">
              Відповідь надіслано{submission.status === "reviewed" ? `. Відгук викладача: ${submission.feedback ?? "—"}` : ". Викладач перевірить її найближчим часом."}
            </p>
          ) : (
            <form className="form" onSubmit={onSubmit} noValidate>
              <label htmlFor="answer">Ваша відповідь</label>
              <textarea id="answer" name="answer" rows={5} aria-invalid={error ? true : undefined} aria-describedby={error ? "answer-error" : undefined} />
              {error && <p id="answer-error" className="notice notice-error" role="alert">{error}</p>}
              <button className="btn" type="submit" disabled={busy}>{busy ? "Надсилаю…" : "Надіслати"}</button>
            </form>
          )}
        </>
      ) : (
        <NotFound />
      )}
    </Status>
  );
}

function NotFound() {
  return (
    <div className="empty">
      <h1>Сторінку не знайдено</h1>
      <p><a href="#/">Повернутися до курсів</a></p>
    </div>
  );
}

function SignIn() {
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");
  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const email = String(new FormData(e.currentTarget).get("email") ?? "").trim();
    if (!email) { setError("Вкажіть email."); return; }
    const { error } = await supabase!.auth.signInWithOtp({ email, options: { emailRedirectTo: window.location.origin } });
    if (error) setError(error.message);
    else setSent(true);
  }
  return (
    <>
      <h1>Вхід</h1>
      {sent ? (
        <p className="notice" role="status">Ми надіслали посилання для входу на вашу пошту.</p>
      ) : (
        <form className="form" onSubmit={onSubmit} noValidate>
          <label htmlFor="email">Email</label>
          <input id="email" name="email" type="email" autoComplete="email" />
          {error && <p className="notice notice-error" role="alert">{error}</p>}
          <button className="btn" type="submit">Отримати посилання для входу</button>
        </form>
      )}
    </>
  );
}

export default function App() {
  const route = useRoute();
  const [session, setSession] = useState<Session | null>(null);
  const [authReady, setAuthReady] = useState(isDemo);

  useEffect(() => {
    if (!supabase) return;
    supabase.auth.getSession().then(({ data }) => { setSession(data.session); setAuthReady(true); });
    const { data } = supabase.auth.onAuthStateChange((_event, s) => setSession(s));
    return () => data.subscription.unsubscribe();
  }, []);

  let screen: ReactNode;
  if (!authReady) screen = <p className="muted" role="status">Завантаження…</p>;
  else if (!isDemo && !session) screen = <SignIn />;
  else if (route.name === "courses") screen = <CoursesScreen />;
  else if (route.name === "course") screen = <CourseScreen id={route.id} />;
  else if (route.name === "lesson") screen = <LessonScreen id={route.id} />;
  else screen = <NotFound />;

  return (
    <>
      <a className="skip-link" href="#main">Перейти до змісту</a>
      {isDemo && (
        <div className="demo-banner" role="note" data-prototype-only>
          Демо-режим: тестові дані, нічого не зберігається. Щоб підключити базу, заповніть змінні з .env.example.
        </div>
      )}
      <header className="app-header">
        <a className="brand" href="#/">[ЗАГЛУШКА: Назва школи]</a>
        {session && <button className="link-button" type="button" onClick={() => supabase?.auth.signOut()}>Вийти</button>}
      </header>
      <main id="main" className="view" tabIndex={-1}>{screen}</main>
    </>
  );
}
