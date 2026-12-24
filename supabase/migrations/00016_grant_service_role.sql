-- Grant the backend's role access to the application tables.
-- Projects that don't automatically expose new tables give service_role no
-- table privileges, so the API fails with 42501 "permission denied for table".
-- service_role bypasses RLS, but still needs these table-level grants.
-- anon and authenticated get nothing here: all access goes through the backend.

GRANT USAGE ON SCHEMA public TO service_role;

GRANT SELECT, INSERT, UPDATE, DELETE
  ON public.profiles, public.brands, public.brand_kits, public.provider_keys, public.generations
  TO service_role;
