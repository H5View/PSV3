-- Run after migrations as the schema owner with permission to create roles.
-- Add the two deployment logins separately and grant only the appropriate role.
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'phantom_reader') THEN
        CREATE ROLE phantom_reader NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'phantom_publisher') THEN
        CREATE ROLE phantom_publisher NOLOGIN;
    END IF;
END
$$;

REVOKE ALL ON SCHEMA phantom_public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA phantom_public FROM PUBLIC;
GRANT USAGE ON SCHEMA phantom_public TO phantom_reader, phantom_publisher;
GRANT SELECT ON phantom_public.events, phantom_public.sources TO phantom_reader;
GRANT SELECT, INSERT ON phantom_public.events, phantom_public.sources TO phantom_publisher;
GRANT UPDATE (category, published_at, updated_at, significance, payload)
    ON phantom_public.events TO phantom_publisher;
GRANT UPDATE (name, last_success_at) ON phantom_public.sources TO phantom_publisher;

COMMIT;
