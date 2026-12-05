-- Teacher App — стартова схема: ролі, курси, уроки, записи на курс, домашні завдання.
-- Права перевіряє база через RLS. Приховування кнопок у застосунку — лише зручність, не захист.
-- Перед production переглянь кожну політику під погоджені PERSONAS_AND_ROLES.md і BUSINESS_RULES.md.

-- ---------- таблиці ----------

create table public.profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  full_name text not null default '',
  role text not null default 'student' check (role in ('student', 'teacher', 'admin')),
  created_at timestamptz not null default now()
);

create table public.courses (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.profiles (id) on delete restrict,
  title text not null check (length(title) between 1 and 200),
  description text not null default '',
  created_at timestamptz not null default now()
);

create table public.lessons (
  id uuid primary key default gen_random_uuid(),
  course_id uuid not null references public.courses (id) on delete cascade,
  position int not null check (position > 0),
  title text not null check (length(title) between 1 and 200),
  body text not null default '',
  published boolean not null default false,
  created_at timestamptz not null default now(),
  unique (course_id, position)
);

create table public.enrollments (
  course_id uuid not null references public.courses (id) on delete cascade,
  student_id uuid not null references public.profiles (id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (course_id, student_id)
);

create table public.submissions (
  id uuid primary key default gen_random_uuid(),
  lesson_id uuid not null references public.lessons (id) on delete cascade,
  student_id uuid not null references public.profiles (id) on delete cascade,
  answer text not null check (length(answer) between 1 and 20000),
  status text not null default 'submitted' check (status in ('submitted', 'reviewed')),
  feedback text,
  reviewed_by uuid references public.profiles (id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (lesson_id, student_id)
);

create index lessons_course_idx on public.lessons (course_id, position);
create index enrollments_student_idx on public.enrollments (student_id);
create index submissions_lesson_idx on public.submissions (lesson_id);
create index submissions_student_idx on public.submissions (student_id);

-- ---------- профіль для кожного нового користувача (роль завжди student) ----------

create function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, full_name)
  values (new.id, coalesce(new.raw_user_meta_data ->> 'full_name', ''));
  return new;
end;
$$;

create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- ---------- допоміжні функції (security definer, щоб політики не зациклювались) ----------

create function public.is_course_owner(p_course uuid) returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (select 1 from public.courses c where c.id = p_course and c.owner_id = (select auth.uid()));
$$;

create function public.is_enrolled(p_course uuid) returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (select 1 from public.enrollments e where e.course_id = p_course and e.student_id = (select auth.uid()));
$$;

create function public.has_role(p_role text) returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (select 1 from public.profiles p where p.id = (select auth.uid()) and p.role = p_role);
$$;

revoke execute on function public.is_course_owner(uuid), public.is_enrolled(uuid), public.has_role(text) from public, anon;
grant execute on function public.is_course_owner(uuid), public.is_enrolled(uuid), public.has_role(text) to authenticated;

-- ---------- RLS ----------

alter table public.profiles enable row level security;
alter table public.courses enable row level security;
alter table public.lessons enable row level security;
alter table public.enrollments enable row level security;
alter table public.submissions enable row level security;

-- Анонімний відвідувач не бачить нічого.
revoke all on public.profiles, public.courses, public.lessons, public.enrollments, public.submissions from anon;

-- profiles: бачиш себе; викладач бачить учнів своїх курсів. Змінити можна лише ім'я, не роль.
create policy "profiles: own" on public.profiles for select to authenticated
  using (id = (select auth.uid()));
create policy "profiles: teacher sees own students" on public.profiles for select to authenticated
  using (exists (
    select 1 from public.enrollments e join public.courses c on c.id = e.course_id
    where e.student_id = profiles.id and c.owner_id = (select auth.uid())
  ));
create policy "profiles: update own" on public.profiles for update to authenticated
  using (id = (select auth.uid())) with check (id = (select auth.uid()));
revoke insert, update, delete on public.profiles from authenticated;
grant select on public.profiles to authenticated;
grant update (full_name) on public.profiles to authenticated;

-- courses: бачить власник і записані учні; створює й змінює лише викладач-власник.
grant select, insert, update, delete on public.courses to authenticated;
create policy "courses: owner or enrolled" on public.courses for select to authenticated
  using (owner_id = (select auth.uid()) or public.is_enrolled(id));
create policy "courses: teacher creates own" on public.courses for insert to authenticated
  with check (owner_id = (select auth.uid()) and public.has_role('teacher'));
create policy "courses: owner updates" on public.courses for update to authenticated
  using (owner_id = (select auth.uid())) with check (owner_id = (select auth.uid()));
create policy "courses: owner deletes" on public.courses for delete to authenticated
  using (owner_id = (select auth.uid()));

-- lessons: учень бачить лише опубліковані уроки своїх курсів; власник курсу — усі й змінює їх.
grant select, insert, update, delete on public.lessons to authenticated;
create policy "lessons: owner all" on public.lessons for all to authenticated
  using (public.is_course_owner(course_id)) with check (public.is_course_owner(course_id));
create policy "lessons: enrolled sees published" on public.lessons for select to authenticated
  using (published and public.is_enrolled(course_id));

-- enrollments: учень бачить свої записи; записує й виписує лише власник курсу (оплата — пізніше, через сервер).
grant select, insert, delete on public.enrollments to authenticated;
create policy "enrollments: own" on public.enrollments for select to authenticated
  using (student_id = (select auth.uid()));
create policy "enrollments: owner manages" on public.enrollments for all to authenticated
  using (public.is_course_owner(course_id)) with check (public.is_course_owner(course_id));

-- submissions: учень здає лише своє й лише до опублікованого уроку свого курсу;
-- бачить своє; викладач-власник бачить і перевіряє (status, feedback).
grant select, insert on public.submissions to authenticated;
grant update (status, feedback, reviewed_by, updated_at) on public.submissions to authenticated;
create policy "submissions: own" on public.submissions for select to authenticated
  using (student_id = (select auth.uid()));
create policy "submissions: student submits" on public.submissions for insert to authenticated
  with check (
    student_id = (select auth.uid())
    and status = 'submitted' and feedback is null and reviewed_by is null
    and exists (select 1 from public.lessons l where l.id = lesson_id and l.published and public.is_enrolled(l.course_id))
  );
create policy "submissions: teacher sees" on public.submissions for select to authenticated
  using (exists (select 1 from public.lessons l where l.id = lesson_id and public.is_course_owner(l.course_id)));
create policy "submissions: teacher reviews" on public.submissions for update to authenticated
  using (exists (select 1 from public.lessons l where l.id = lesson_id and public.is_course_owner(l.course_id)))
  with check (exists (select 1 from public.lessons l where l.id = lesson_id and public.is_course_owner(l.course_id)));
