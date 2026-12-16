-- EconCompare schema. Public data is read-only for app users; private tables are owner-only via RLS.

-- ---------- public data ----------
create table if not exists indicators (
  code text primary key,
  label text not null,
  short_label text not null,
  unit text not null,
  unit_type text not null check (unit_type in ('percent','currency','count','years','rate')),
  description text not null default '',
  synonyms text[] not null default '{}',
  source_url text not null,
  coverage_start int,
  coverage_end int,
  last_imported_at timestamptz,
  search tsvector
);
create or replace function indicators_search_update() returns trigger language plpgsql as $$
begin
  new.search :=
    setweight(to_tsvector('english', coalesce(new.label,'')), 'A') ||
    setweight(to_tsvector('english', coalesce(new.short_label,'')), 'A') ||
    setweight(to_tsvector('english', coalesce(array_to_string(new.synonyms,' '),'')), 'B') ||
    setweight(to_tsvector('english', coalesce(new.description,'')), 'C');
  return new;
end $$;
drop trigger if exists indicators_search_trg on indicators;
create trigger indicators_search_trg before insert or update on indicators for each row execute function indicators_search_update();
create index if not exists indicators_search_idx on indicators using gin(search);

create table if not exists countries (
  iso3 text primary key,
  iso2 text,
  name text not null,
  aliases text[] not null default '{}',
  region text,
  income_group text
);

create table if not exists country_groups (
  id serial primary key,
  name text not null unique,
  kind text not null check (kind in ('region','income','custom')),
  aliases text[] not null default '{}'
);

create table if not exists country_group_members (
  group_id int not null references country_groups(id) on delete cascade,
  iso3 text not null references countries(iso3) on delete cascade,
  primary key (group_id, iso3)
);

create table if not exists import_runs (
  id uuid primary key default gen_random_uuid(),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  status text not null default 'running' check (status in ('running','ok','partial','failed')),
  indicators text[] not null default '{}',
  row_counts jsonb not null default '{}',
  error text
);

create table if not exists observations (
  indicator_code text not null references indicators(code) on delete cascade,
  iso3 text not null references countries(iso3) on delete cascade,
  year int not null,
  value numeric,
  import_run_id uuid references import_runs(id),
  imported_at timestamptz not null default now(),
  unique (indicator_code, iso3, year)
);
create index if not exists observations_lookup on observations (indicator_code, iso3, year);

-- ---------- private data ----------
create table if not exists conversations (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  title text not null default 'New chat',
  saved_filters jsonb not null default '{}',
  run_lock_until timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists conversations_owner on conversations (owner_id, updated_at desc);

create table if not exists messages (
  id uuid primary key default gen_random_uuid(),
  conversation_id uuid not null references conversations(id) on delete cascade,
  role text not null check (role in ('user','assistant')),
  content text not null default '',
  request_id text,
  reply_to uuid references messages(id) on delete cascade,
  status text not null default 'complete' check (status in ('pending','streaming','complete','failed')),
  error_kind text check (error_kind in ('validation','usage_limit','rate_limit','provider','data')),
  error_detail jsonb,
  data_block jsonb,
  value_map jsonb,
  followups text[] not null default '{}',
  created_at timestamptz not null default now(),
  unique (conversation_id, request_id)
);
create index if not exists messages_conv on messages (conversation_id, created_at);

create table if not exists tool_runs (
  id uuid primary key default gen_random_uuid(),
  conversation_id uuid not null references conversations(id) on delete cascade,
  message_id uuid not null references messages(id) on delete cascade,
  seq int not null default 0,
  tool_name text not null,
  args jsonb not null default '{}',
  status text not null check (status in ('ok','error')),
  duration_ms int not null default 0,
  result_meta jsonb not null default '{}',
  created_at timestamptz not null default now()
);
create index if not exists tool_runs_msg on tool_runs (message_id, seq);

create table if not exists usage_counters (
  user_id uuid not null references auth.users(id) on delete cascade,
  window_start timestamptz not null,
  runs int not null default 0,
  primary key (user_id, window_start)
);

-- ---------- RLS ----------
alter table indicators enable row level security;
alter table countries enable row level security;
alter table country_groups enable row level security;
alter table country_group_members enable row level security;
alter table observations enable row level security;
alter table import_runs enable row level security;
alter table conversations enable row level security;
alter table messages enable row level security;
alter table tool_runs enable row level security;
alter table usage_counters enable row level security;

do $$
declare t text;
begin
  foreach t in array array['indicators','countries','country_groups','country_group_members','observations','import_runs'] loop
    execute format('drop policy if exists "read %1$s" on %1$I', t);
    execute format('create policy "read %1$s" on %1$I for select to authenticated using (true)', t);
  end loop;
end $$;

drop policy if exists "own conversations" on conversations;
create policy "own conversations" on conversations for all to authenticated
  using (owner_id = auth.uid()) with check (owner_id = auth.uid());

drop policy if exists "own messages" on messages;
create policy "own messages" on messages for all to authenticated
  using (exists (select 1 from conversations c where c.id = conversation_id and c.owner_id = auth.uid()))
  with check (exists (select 1 from conversations c where c.id = conversation_id and c.owner_id = auth.uid()));

drop policy if exists "own tool_runs" on tool_runs;
create policy "own tool_runs" on tool_runs for all to authenticated
  using (exists (select 1 from conversations c where c.id = conversation_id and c.owner_id = auth.uid()))
  with check (exists (select 1 from conversations c where c.id = conversation_id and c.owner_id = auth.uid()));
-- usage_counters: no policy => no direct access; use bump_usage().

-- ---------- functions ----------

-- Full-text indicator search (label, short label, synonyms, description). OR semantics, ranked.
create or replace function search_indicators_rpc(q text, lim int default 3)
returns table (code text, label text, unit text, coverage_start int, coverage_end int, rank real, matched text)
language sql stable security invoker as $$
  with qq as (
    select to_tsquery('english', string_agg(w, ' | ')) as tsq, lower(trim(q)) as raw
    from (select distinct regexp_replace(lower(w), '[^a-z0-9]', '', 'g') as w
          from regexp_split_to_table(q, '\s+') w) s
    where w <> ''
  )
  select i.code, i.label, i.unit, i.coverage_start, i.coverage_end,
         (ts_rank(i.search, qq.tsq)
           + case when exists (select 1 from unnest(i.synonyms) s where lower(s) = qq.raw or qq.raw like '%' || lower(s) || '%') then 1 else 0 end)::real as rank,
         case
           when exists (select 1 from unnest(i.synonyms) s where lower(s) = qq.raw or qq.raw like '%' || lower(s) || '%') then 'synonym'
           when to_tsvector('english', i.label || ' ' || i.short_label) @@ qq.tsq then 'label'
           else 'description'
         end as matched
  from indicators i, qq
  where i.search @@ qq.tsq
     or exists (select 1 from unnest(i.synonyms) s where qq.raw like '%' || lower(s) || '%')
  order by 6 desc, i.code
  limit greatest(1, least(lim, 5));
$$;

-- Atomic per-conversation lock. Returns true when acquired.
create or replace function acquire_run_lock(p_conversation uuid, p_seconds int default 90)
returns boolean language plpgsql security invoker as $$
declare n int;
begin
  update conversations set run_lock_until = now() + make_interval(secs => p_seconds)
   where id = p_conversation and owner_id = auth.uid()
     and (run_lock_until is null or run_lock_until < now());
  get diagnostics n = row_count;
  return n = 1;
end $$;

create or replace function release_run_lock(p_conversation uuid)
returns void language sql security invoker as $$
  update conversations set run_lock_until = null where id = p_conversation and owner_id = auth.uid();
$$;

-- Hourly usage limit. Returns {allowed, runs, reset_at}.
create or replace function bump_usage(p_limit int)
returns jsonb language plpgsql security definer set search_path = public as $$
declare w timestamptz := date_trunc('hour', now()); r int; uid uuid := auth.uid();
begin
  if uid is null then raise exception 'not authenticated'; end if;
  insert into usage_counters(user_id, window_start, runs) values (uid, w, 0) on conflict do nothing;
  select runs into r from usage_counters where user_id = uid and window_start = w for update;
  if r >= p_limit then
    return jsonb_build_object('allowed', false, 'runs', r, 'reset_at', w + interval '1 hour');
  end if;
  update usage_counters set runs = runs + 1 where user_id = uid and window_start = w;
  return jsonb_build_object('allowed', true, 'runs', r + 1, 'reset_at', w + interval '1 hour');
end $$;
revoke all on function bump_usage(int) from public;
grant execute on function bump_usage(int) to authenticated;

-- Single-transaction commit of a successful run.
create or replace function commit_run(
  p_conversation uuid, p_message uuid, p_content text, p_followups text[],
  p_data_block jsonb, p_value_map jsonb, p_tool_runs jsonb, p_filters jsonb
) returns void language plpgsql security invoker as $$
begin
  update messages set content = p_content, followups = coalesce(p_followups,'{}'), data_block = p_data_block,
         value_map = p_value_map, status = 'complete', error_kind = null, error_detail = null
   where id = p_message and conversation_id = p_conversation;
  if not found then raise exception 'message not found'; end if;
  delete from tool_runs where message_id = p_message;
  insert into tool_runs (conversation_id, message_id, seq, tool_name, args, status, duration_ms, result_meta)
    select p_conversation, p_message, (t->>'seq')::int, t->>'tool_name', coalesce(t->'args','{}'), t->>'status',
           coalesce((t->>'duration_ms')::int,0), coalesce(t->'result_meta','{}')
    from jsonb_array_elements(coalesce(p_tool_runs,'[]'::jsonb)) t;
  update conversations set saved_filters = coalesce(p_filters, saved_filters), updated_at = now(), run_lock_until = null
   where id = p_conversation and owner_id = auth.uid();
end $$;

-- Import one indicator atomically (service role only). Rows: [{iso3, year, value}]
create or replace function import_indicator(p_meta jsonb, p_rows jsonb, p_run uuid)
returns int language plpgsql security invoker as $$
declare n int;
begin
  insert into indicators (code, label, short_label, unit, unit_type, description, synonyms, source_url, coverage_start, coverage_end, last_imported_at)
  values (p_meta->>'code', p_meta->>'label', p_meta->>'short_label', p_meta->>'unit', p_meta->>'unit_type',
          p_meta->>'description', array(select jsonb_array_elements_text(p_meta->'synonyms')), p_meta->>'source_url',
          nullif(p_meta->>'coverage_start','')::int, nullif(p_meta->>'coverage_end','')::int, now())
  on conflict (code) do update set label = excluded.label, short_label = excluded.short_label, unit = excluded.unit,
    unit_type = excluded.unit_type, description = excluded.description, synonyms = excluded.synonyms,
    source_url = excluded.source_url, coverage_start = excluded.coverage_start, coverage_end = excluded.coverage_end,
    last_imported_at = now();
  insert into observations (indicator_code, iso3, year, value, import_run_id, imported_at)
    select p_meta->>'code', r->>'iso3', (r->>'year')::int, nullif(r->>'value','')::numeric, p_run, now()
    from jsonb_array_elements(p_rows) r
  on conflict (indicator_code, iso3, year) do update set value = excluded.value, import_run_id = excluded.import_run_id, imported_at = now();
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function import_indicator(jsonb, jsonb, uuid) from public, anon, authenticated;
