-- Перевірка правил доступу (RLS) на тестових даних із seed.sql.
-- Кожна перевірка, що не пройшла, зупиняє скрипт з помилкою «RLS FAIL: …».
\set ON_ERROR_STOP on

create or replace function pg_temp.as_user(uid text) returns void language plpgsql as $$
begin
  perform set_config('request.jwt.claim.sub', coalesce(uid, ''), false);
  if uid is null then execute 'set role anon'; else execute 'set role authenticated'; end if;
end $$;

create or replace function pg_temp.expect(ok boolean, what text) returns void language plpgsql as $$
begin
  if not ok then raise exception 'RLS FAIL: %', what; end if;
  raise notice 'ok: %', what;
end $$;

-- учень 1 (записаний)
select pg_temp.as_user('00000000-0000-0000-0000-0000000000b1');
select pg_temp.expect((select count(*) from public.courses) = 1, 'записаний учень бачить свій курс');
select pg_temp.expect((select count(*) from public.lessons) = 1, 'учень бачить лише опублікований урок');
select pg_temp.expect((select count(*) from public.profiles) = 1, 'учень бачить лише свій профіль');
insert into public.submissions (lesson_id, student_id, answer)
  values ('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-0000000000b1', 'Моя відповідь');
select pg_temp.expect((select count(*) from public.submissions) = 1, 'учень здав завдання до опублікованого уроку');

do $$ begin
  insert into public.submissions (lesson_id, student_id, answer)
    values ('00000000-0000-0000-0000-0000000000d2', '00000000-0000-0000-0000-0000000000b1', 'x');
  raise exception 'RLS FAIL: учень здав завдання до неопублікованого уроку';
exception when insufficient_privilege then raise notice 'ok: здати до чернетки уроку не можна';
end $$;

do $$ begin
  update public.profiles set role = 'teacher' where id = '00000000-0000-0000-0000-0000000000b1';
  raise exception 'RLS FAIL: учень змінив собі роль';
exception when insufficient_privilege then raise notice 'ok: роль змінити не можна';
end $$;

-- RLS не дає помилки, а просто не знаходить рядків для зміни: перевіряємо, що нічого не змінилось.
update public.submissions set feedback = 'сам собі 10/10', status = 'reviewed';
select pg_temp.expect((select feedback is null and status = 'submitted' from public.submissions limit 1), 'учень не може поставити собі відгук');

do $$ begin
  insert into public.enrollments (course_id, student_id)
    values ('00000000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-0000000000b1');
  raise exception 'RLS FAIL: учень сам записався на курс';
exception when insufficient_privilege or unique_violation then raise notice 'ok: самостійно записатися не можна';
end $$;

do $$ begin
  insert into public.courses (owner_id, title)
    values ('00000000-0000-0000-0000-0000000000b1', 'Мій курс');
  raise exception 'RLS FAIL: учень створив курс';
exception when insufficient_privilege then raise notice 'ok: учень не створює курси';
end $$;

-- учень 2 (не записаний)
select pg_temp.as_user('00000000-0000-0000-0000-0000000000b2');
select pg_temp.expect((select count(*) from public.courses) = 0, 'незаписаний учень не бачить курс');
select pg_temp.expect((select count(*) from public.lessons) = 0, 'незаписаний учень не бачить уроки');
select pg_temp.expect((select count(*) from public.submissions) = 0, 'незаписаний учень не бачить чужі відповіді');

-- викладачка (власниця курсу)
select pg_temp.as_user('00000000-0000-0000-0000-0000000000a1');
select pg_temp.expect((select count(*) from public.lessons) = 2, 'власниця бачить і чернетки уроків');
select pg_temp.expect((select count(*) from public.profiles) = 2, 'власниця бачить себе й записаного учня, але не інших');
update public.submissions set status = 'reviewed', feedback = 'Добре!', reviewed_by = '00000000-0000-0000-0000-0000000000a1';
select pg_temp.expect((select status from public.submissions limit 1) = 'reviewed', 'власниця перевірила завдання');

-- анонім
select pg_temp.as_user(null);
do $$ begin
  perform count(*) from public.courses;
  raise exception 'RLS FAIL: анонім читає курси';
exception when insufficient_privilege then raise notice 'ok: анонім нічого не бачить';
end $$;

reset role;
\echo 'RLS: усі перевірки пройдено'
