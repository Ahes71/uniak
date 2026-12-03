-- ÜniAK Yönetim Merkezi: profile/team visibility compatibility migration
-- Safe to re-run. Does not delete or rewrite existing account data.
-- Run hosted_postgres.sql first, then static_client_migration.sql.

ALTER TABLE public.users
  ADD COLUMN IF NOT EXISTS phone text NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS instagram text NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS x_profile text NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS linkedin text NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_users_org_status_role
  ON public.users (org_unit_id, status, role);

CREATE INDEX IF NOT EXISTS idx_users_status_updated
  ON public.users (status, updated_at DESC);

-- Do not grant direct table access to browser roles. The static client uses
-- SECURITY DEFINER RPC functions with explicit authorization checks.
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.users FROM anon, authenticated;
