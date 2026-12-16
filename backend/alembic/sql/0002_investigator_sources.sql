-- Ford/GM Investigator: public-source evidence tables (read-only to app users; written by the importer role).
-- Additive only: nothing from 0001 is altered or dropped.

create table if not exists sources (
  id uuid primary key default gen_random_uuid(),
  file text not null unique,                 -- manifest file name
  company text check (company in ('ford','gm','nhtsa','sec','multi')),
  source_type text not null,                 -- sales_release | sec_filing | sec_json | earnings_release | recall_archive | recall_spec | dealer_notice | sales_exhibit
  doc_type text,                             -- e.g. 10-K, 10-Q, safety_recall_hold, customer_satisfaction_program
  url text,
  accession text,
  reporting_period text,                     -- period the document reports on (kept apart from publication)
  publication_date date,
  publication_provenance text not null default 'unknown'
    check (publication_provenance in ('sec_submissions','document_text','pdf_metadata','unknown')),
  created_at timestamptz not null default now()
);

create table if not exists ingestion_runs (
  id uuid primary key default gen_random_uuid(),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  status text not null default 'running' check (status in ('running','ok','partial','failed')),
  command text not null default 'import',
  counts jsonb not null default '{}',
  failures jsonb not null default '[]',
  parser_versions jsonb not null default '{}'
);

create table if not exists source_versions (
  id uuid primary key default gen_random_uuid(),
  source_id uuid not null references sources(id) on delete cascade,
  ref text not null unique,                  -- "<file>@<sha256[:12]>", used in evidence ids
  content_hash text not null,
  parser_version text not null,
  bytes bigint,
  pages int,
  local_key text,                            -- path relative to corpus dir (dev) or object key (hosted)
  status text not null default 'committed' check (status in ('committed','failed')),
  is_current boolean not null default true,
  counts jsonb not null default '{}',
  review_flags jsonb not null default '[]',
  run_id uuid references ingestion_runs(id),
  committed_at timestamptz not null default now(),
  unique (source_id, content_hash, parser_version)
);
create index if not exists source_versions_current on source_versions (source_id) where is_current;

create table if not exists passages (
  id bigserial primary key,
  source_version_id uuid not null references source_versions(id) on delete cascade,
  locator text not null,                     -- p{page} | b{n} | campaign:{RECORD_ID}
  section text,
  page int,
  kind text not null default 'paragraph',    -- paragraph | table_row | notice_page | footnote
  text text not null,
  meta jsonb not null default '{}',
  fts tsvector generated always as (to_tsvector('english', coalesce(text,''))) stored,
  unique (source_version_id, locator)
);
create index if not exists passages_fts on passages using gin (fts);
create index if not exists passages_sv on passages (source_version_id);

create table if not exists source_tables (
  id uuid primary key default gen_random_uuid(),
  source_version_id uuid not null references source_versions(id) on delete cascade,
  layout_id text not null,
  page int not null,
  title text,
  review_status text not null default 'needs_review' check (review_status in ('needs_review','verified','failed')),
  reconciliation jsonb not null default '[]',   -- residuals disclosed, never hidden
  meta jsonb not null default '{}'
);

create table if not exists source_cells (
  id bigserial primary key,
  table_id uuid not null references source_tables(id) on delete cascade,
  row_idx int not null,
  row_label text not null,
  col_name text not null,
  raw text,
  value numeric,
  status text not null check (status in ('value','none_reported','not_meaningful')),
  unit text,
  level text,
  parent text,
  brand text,
  bbox jsonb,
  unique (table_id, row_idx, col_name)
);

create table if not exists companies (
  id text primary key,                       -- ford | gm
  name text not null,
  cik text
);
create table if not exists makes (
  make text primary key,                     -- as in NHTSA MAKETXT
  company_id text not null references companies(id)
);
create table if not exists model_families (
  id text primary key,                       -- e.g. ford:model:f-series
  company_id text not null references companies(id),
  label text not null,
  level text not null,                       -- model | variant | brand_total | segment_subtotal | ...
  parent_id text references model_families(id)
);
create table if not exists model_aliases (
  alias text not null,
  family_id text not null references model_families(id) on delete cascade,
  scope_note text,
  primary key (alias, family_id)
);

create table if not exists sales_observations (
  id bigserial primary key,
  company_id text not null references companies(id),
  geography text not null default 'US',
  period text not null,                      -- 2025Q3
  period_type text not null check (period_type in ('quarter','ytd')),
  basis text not null check (basis in ('us_sales','us_deliveries','global_wholesale')),
  level text not null,
  entity_key text not null,
  label text not null,
  brand text,
  value numeric,
  status text not null,
  source_column text not null,               -- q_cur | q_prev | ytd_cur | ytd_prev
  published_pct numeric,
  cell_id bigint references source_cells(id) on delete cascade,
  source_version_id uuid not null references source_versions(id) on delete cascade,
  evidence_id text not null
);
create index if not exists sales_obs_lookup on sales_observations (company_id, period, period_type, level);

create table if not exists filings (
  accession text primary key,
  company_id text not null references companies(id),
  form text not null,
  filing_date date not null,
  report_date date,
  primary_document text,
  acceptance_datetime timestamptz
);

create table if not exists financial_facts (
  id bigserial primary key,
  company_id text not null references companies(id),
  taxonomy text not null,
  concept text not null,
  unit text not null,
  scope text not null default 'consolidated',   -- companyfacts carries no segment axes; dimensional facts live in filings
  period_start date,
  period_end date not null,
  fy int, fp text, form text,
  accession text,
  filed date not null,
  value numeric not null,
  frame text
);
create index if not exists facts_lookup on financial_facts (company_id, concept, period_end, filed);

create table if not exists campaigns (
  campno text primary key,                   -- NHTSA campaign id
  make_texts text[] not null,
  mfgtxt text,
  rcltype text,
  report_received date,                      -- RCDATE (regulator receipt of Part 573)
  owner_notified date,                       -- ODATE
  record_created date,                       -- DATEA
  potaff_values numeric[] not null default '{}',   -- distinct POTAFF values; never summed across rows
  row_count int not null,
  defect_summary text,
  consequence_summary text,
  corrective_action text,
  fts tsvector generated always as (to_tsvector('english', coalesce(defect_summary,'') || ' ' || coalesce(corrective_action,''))) stored
);
create index if not exists campaigns_fts on campaigns using gin (fts);

create table if not exists campaign_vehicle_rows (
  record_id bigint primary key,              -- RECORD_ID (raw row id)
  campno text not null references campaigns(campno) on delete cascade,
  maketxt text not null,                     -- original text preserved
  modeltxt text not null,
  yeartxt text not null,
  compname text,
  bgman date, endman date,                   -- production interval
  potaff numeric,
  mfgcampno text,
  source_version_id uuid references source_versions(id)
);
create index if not exists cvr_campno on campaign_vehicle_rows (campno);
create index if not exists cvr_model on campaign_vehicle_rows (maketxt, modeltxt, yeartxt);

create table if not exists dealer_notices (
  id uuid primary key default gen_random_uuid(),
  source_version_id uuid not null references source_versions(id) on delete cascade,
  program_id text not null,                  -- 25B45 | 25S20
  nhtsa_campno text,                         -- 25V163000 when it is a safety recall
  notice_type text not null check (notice_type in ('customer_satisfaction_program','safety_recall','safety_recall_supplement')),
  new_vehicle_hold boolean not null default false,
  hold_wording text,
  published date,
  supersedes_id uuid references dealer_notices(id),
  population int,                            -- as stated in the notice, at its own scope
  population_scope text,
  scope_models text
);

create table if not exists notice_campaign_links (
  notice_id uuid not null references dealer_notices(id) on delete cascade,
  campno text not null references campaigns(campno) on delete cascade,
  basis text not null,                       -- how the match was made (explicit id in text | inferred by model family)
  primary key (notice_id, campno)
);

create table if not exists coverage_gaps (
  id bigserial primary key,
  company text,
  period text,
  metric text,
  source_type text,
  reason text not null,
  origin text not null check (origin in ('manifest_unretrieved','not_in_corpus','parse_failed','needs_review')),
  detail jsonb not null default '{}',
  run_id uuid references ingestion_runs(id)
);

-- RLS: authenticated users may read public-source tables; only the importer role writes them.
do $$
declare t text;
begin
  foreach t in array array['sources','ingestion_runs','source_versions','passages','source_tables','source_cells','companies','makes',
    'model_families','model_aliases','sales_observations','filings','financial_facts','campaigns','campaign_vehicle_rows','dealer_notices',
    'notice_campaign_links','coverage_gaps'] loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists "read %1$s" on %1$I', t);
    execute format('create policy "read %1$s" on %1$I for select to authenticated using (true)', t);
  end loop;
end $$;

-- Importer role: write access to public-source tables only (no access to conversations/messages).
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'investigator_importer') then
    create role investigator_importer nologin;
  end if;
end $$;
grant usage on schema public to investigator_importer;
do $$
declare t text;
begin
  foreach t in array array['sources','ingestion_runs','source_versions','passages','source_tables','source_cells','companies','makes',
    'model_families','model_aliases','sales_observations','filings','financial_facts','campaigns','campaign_vehicle_rows','dealer_notices',
    'notice_campaign_links','coverage_gaps'] loop
    execute format('grant select, insert, update, delete on %I to investigator_importer', t);
    execute format('create policy "importer all %1$s" on %1$I for all to investigator_importer using (true) with check (true)', t);
  end loop;
exception when duplicate_object then null;
end $$;
grant usage, select on all sequences in schema public to investigator_importer;
