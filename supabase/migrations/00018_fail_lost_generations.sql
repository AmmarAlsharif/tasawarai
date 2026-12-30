-- A Generation runs inside the backend process, so a restart can lose it midway
-- (see docs/adr/0002-generations-run-in-process.md). The backend calls this
-- before it reads a user's Generations or checks their limits.

CREATE FUNCTION public.fail_lost_generations(p_user_id uuid)
RETURNS void
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public
AS $$
DECLARE
  -- Not now(), which is when the transaction began: a caller may have waited
  -- for a lock since then.
  v_now timestamptz := clock_timestamp();
BEGIN
  UPDATE generations
  SET status = 'failed',
      error_code = 'LOST',
      error_message = 'This generation was interrupted before it finished. '
        'You may have been charged by the provider.',
      completed_at = v_now
  WHERE brand_id IN (SELECT id FROM brands WHERE owner_user_id = p_user_id)
    AND status IN ('pending', 'processing')
    AND created_at <= v_now - interval '5 minutes';
END;
$$;

COMMENT ON FUNCTION public.fail_lost_generations(uuid) IS
  'Marks the user''s Generations still unfinished after 5 minutes as failed';

REVOKE EXECUTE ON FUNCTION public.fail_lost_generations(uuid) FROM public, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.fail_lost_generations(uuid) TO service_role;
