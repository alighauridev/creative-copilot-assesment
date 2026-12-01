-- Creative Copilot schema. LangGraph's checkpoint tables are created separately
-- by AsyncPostgresSaver.setup().

create extension if not exists vector;
create extension if not exists pgcrypto;

-- Stored data: one row per ad, lifetime totals. Metrics (ROAS, CTR, ...) are
-- computed in SQL at query time, never stored and never estimated by the model.
create table if not exists ads (
  ad_id        text primary key,
  ad_name      text not null,
  campaign     text not null,
  format       text not null check (format in ('video', 'image')),
  duration_s   integer check (duration_s > 0),
  hook         text not null,
  cta          text not null,
  launched_on  date not null,
  spend        numeric(14, 2) not null check (spend >= 0),
  impressions  integer not null check (impressions >= 0),
  clicks       integer not null check (clicks >= 0),
  purchases    integer not null check (purchases >= 0),
  revenue      numeric(14, 2) not null check (revenue >= 0),
  check ((format = 'video') = (duration_s is not null)),
  check (clicks <= impressions),
  check (purchases <= clicks)
);

-- Uploaded material. The row doubles as the background job: the worker claims
-- queued rows with FOR UPDATE SKIP LOCKED, so jobs survive restarts.
create table if not exists documents (
  id            uuid primary key default gen_random_uuid(),
  filename      text not null,
  kind          text not null check (kind in ('pdf', 'text', 'video')),
  mime          text not null,
  bytes         bigint not null,
  sha256        text not null,
  storage_path  text not null,
  status        text not null default 'queued' check (status in ('queued', 'processing', 'ready', 'failed')),
  stage         text,                         -- extracting | chunking | embedding | summarising | analysing video
  attempts      integer not null default 0,
  heartbeat_at  timestamptz,
  error         text,
  pages         integer,
  duration_s    numeric,
  n_chunks      integer,
  summary       text,
  trace_id      text,
  cost_usd      numeric(12, 6),
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
create index if not exists documents_claim on documents (status, created_at);

create table if not exists chunks (
  id           bigserial primary key,
  document_id  uuid not null references documents(id) on delete cascade,
  ord          integer not null,
  page         integer,                       -- PDFs
  section      text,                          -- nearest heading
  line_start   integer,                       -- text files
  line_end     integer,
  t_start      numeric,                       -- videos, seconds
  t_end        numeric,
  text         text not null,
  embedding    vector(384) not null,
  tsv          tsvector generated always as (to_tsvector('english', coalesce(section, '') || ' ' || text)) stored
);
create index if not exists chunks_doc on chunks (document_id, ord);
create index if not exists chunks_embedding on chunks using hnsw (embedding vector_cosine_ops);
create index if not exists chunks_tsv on chunks using gin (tsv);

create table if not exists conversations (
  id          uuid primary key default gen_random_uuid(),
  title       text,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

-- One row per chat turn: what the UI shows next to each answer, and the link
-- into the trace. The messages themselves live in the LangGraph checkpoint.
create table if not exists turns (
  id               bigserial primary key,
  conversation_id  uuid not null references conversations(id) on delete cascade,
  question         text not null,
  answer           text,
  sources          jsonb not null default '[]',
  tool_calls       jsonb not null default '[]',
  checks           jsonb not null default '{}',
  llm_calls        integer not null default 0,
  input_tokens     integer not null default 0,
  output_tokens    integer not null default 0,
  cost_usd         numeric(12, 6) not null default 0,
  latency_ms       integer,
  trace_id         text,
  error            text,
  created_at       timestamptz not null default now()
);
create index if not exists turns_conv on turns (conversation_id, id);
