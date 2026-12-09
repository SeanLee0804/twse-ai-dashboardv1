-- TWSE Pro cross-device Google-account watchlist storage
-- Run this once in Supabase Dashboard -> SQL Editor.
create table if not exists public.twse_user_watchlists (
  google_sub text primary key,
  email text not null,
  codes jsonb not null default '[]'::jsonb,
  updated_at timestamptz not null default now(),
  constraint twse_user_watchlists_codes_array check (jsonb_typeof(codes) = 'array')
);

alter table public.twse_user_watchlists enable row level security;
revoke all on table public.twse_user_watchlists from anon, authenticated;
grant all on table public.twse_user_watchlists to service_role;
