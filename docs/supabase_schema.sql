-- Run this once in the Supabase SQL Editor.

create table public.users (
  id bigint generated always as identity (start with 1000) primary key,
  username text not null unique check (username = lower(username)),
  salt text not null,
  password_hash text not null,
  failed_attempts integer not null default 0,
  locked_until timestamptz,
  created_at timestamptz not null default now()
);

create table public.messages (
  id bigint generated always as identity primary key,
  user_id bigint not null references public.users(id) on delete cascade,
  conversation_id text not null,
  role text not null check (role in ('user', 'assistant')),
  content text not null,
  created_at timestamptz not null default now()
);

create index messages_lookup on public.messages (user_id, conversation_id, id desc);

-- Row level security blocks Supabase's public key from reading these tables.
-- The server uses the secret key, which bypasses it.
alter table public.users enable row level security;
alter table public.messages enable row level security;
