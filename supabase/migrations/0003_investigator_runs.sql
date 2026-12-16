-- Investigator conversations, runs and answer snapshots (private, owner-only via RLS).
-- Old EconCompare conversations/messages are untouched: new columns are nullable/defaulted.

alter table conversations add column if not exists kind text not null default 'econ' check (kind in ('econ','investigator'));
alter table messages add column if not exists payload jsonb;                 -- versioned investigator result
alter table messages add column if not exists payload_version int;

create table if not exists investigation_runs (
  id uuid primary key default gen_random_uuid(),
  conversation_id uuid not null references conversations(id) on delete cascade,
  owner_id uuid not null references auth.users(id) on delete cascade,
  request_id text not null,
  question text not null,
  status text not null default 'running' check (status in ('running','complete','partial','failed')),
  state jsonb not null default '{}',          -- typed coordinator state: filters, cutoff, referenced result ids
  user_message_id uuid references messages(id) on delete set null,
  answer_message_id uuid references messages(id) on delete set null,
  mode text not null default 'deterministic' check (mode in ('deterministic','llm')),
  model_id text,
  tool_calls int not null default 0,
  llm_calls int not null default 0,
  error text,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  unique (conversation_id, request_id)
);
create index if not exists investigation_runs_conv on investigation_runs (conversation_id, started_at desc);

create table if not exists run_events (
  id bigserial primary key,
  run_id uuid not null references investigation_runs(id) on delete cascade,
  seq int not null,
  event text not null,                        -- branch_start | tool_finish | evidence_available | partial_failure | answer_ready | done
  data jsonb not null default '{}',
  created_at timestamptz not null default now(),
  unique (run_id, seq)
);

create table if not exists answer_snapshots (
  id uuid primary key default gen_random_uuid(),
  run_id uuid not null references investigation_runs(id) on delete cascade,
  message_id uuid references messages(id) on delete cascade,
  schema_version int not null default 1,
  answer jsonb not null,                      -- claims, derived numbers, tables, scope
  evidence jsonb not null,                    -- evidence snapshot (excerpts) so reimports never change a saved answer
  created_at timestamptz not null default now()
);

alter table investigation_runs enable row level security;
alter table run_events enable row level security;
alter table answer_snapshots enable row level security;

drop policy if exists "own investigation_runs" on investigation_runs;
create policy "own investigation_runs" on investigation_runs for all to authenticated
  using (owner_id = auth.uid()) with check (owner_id = auth.uid());
drop policy if exists "own run_events" on run_events;
create policy "own run_events" on run_events for all to authenticated
  using (exists (select 1 from investigation_runs r where r.id = run_id and r.owner_id = auth.uid()))
  with check (exists (select 1 from investigation_runs r where r.id = run_id and r.owner_id = auth.uid()));
drop policy if exists "own answer_snapshots" on answer_snapshots;
create policy "own answer_snapshots" on answer_snapshots for all to authenticated
  using (exists (select 1 from investigation_runs r where r.id = run_id and r.owner_id = auth.uid()))
  with check (exists (select 1 from investigation_runs r where r.id = run_id and r.owner_id = auth.uid()));
