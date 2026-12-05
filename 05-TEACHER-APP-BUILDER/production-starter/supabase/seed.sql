-- ЛИШЕ ТЕСТОВІ ДАНІ для локальної розробки (supabase db reset). Не запускай у production-проєкті.
-- Вигадані користувачі: викладач і двоє учнів (другий не записаний на курс).

insert into auth.users (id, email, raw_user_meta_data) values
  ('00000000-0000-0000-0000-0000000000a1', 'teacher@example.com', '{"full_name": "Тестова викладачка"}'),
  ('00000000-0000-0000-0000-0000000000b1', 'student1@example.com', '{"full_name": "Тестовий учень 1"}'),
  ('00000000-0000-0000-0000-0000000000b2', 'student2@example.com', '{"full_name": "Тестовий учень 2"}');

update public.profiles set role = 'teacher' where id = '00000000-0000-0000-0000-0000000000a1';

insert into public.courses (id, owner_id, title, description) values
  ('00000000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-0000000000a1', 'Тестовий курс', 'Курс для перевірки застосунку.');

insert into public.lessons (id, course_id, position, title, body, published) values
  ('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-0000000000c1', 1, 'Урок 1', 'Тестовий текст.', true),
  ('00000000-0000-0000-0000-0000000000d2', '00000000-0000-0000-0000-0000000000c1', 2, 'Урок 2 (чернетка)', '', false);

insert into public.enrollments (course_id, student_id) values
  ('00000000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-0000000000b1');
