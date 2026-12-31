-- ========================================
-- Generations Started by Agents
-- ========================================

CREATE TYPE generation_source_t AS ENUM ('web', 'agent');

-- agent_user_id repeats the Brand's owner because request identifiers are unique per
-- user, and generations otherwise knows only the brand.
ALTER TABLE generations
  ADD COLUMN source generation_source_t NOT NULL DEFAULT 'web',
  ADD COLUMN agent_user_id UUID REFERENCES profiles(user_id) ON DELETE CASCADE,
  ADD COLUMN agent_connection_id UUID REFERENCES agent_connections(id) ON DELETE SET NULL,
  ADD COLUMN agent_request_id TEXT,
  ADD CONSTRAINT chk_generations_source
    CHECK (
      (
        source = 'web' AND
        agent_user_id IS NULL AND
        agent_connection_id IS NULL AND
        agent_request_id IS NULL
      ) OR (
        source = 'agent' AND
        agent_user_id IS NOT NULL AND
        agent_request_id IS NOT NULL
      )
    ),
  ADD CONSTRAINT chk_generations_agent_request_id_length
    CHECK (LENGTH(agent_request_id) BETWEEN 1 AND 200),
  ADD CONSTRAINT uq_generations_agent_request UNIQUE (agent_user_id, agent_request_id);

COMMENT ON COLUMN generations.source IS 'Where it was requested: the web app or an Agent';
COMMENT ON COLUMN generations.agent_user_id IS 'The user whose Agent started it. NULL for web';
COMMENT ON COLUMN generations.agent_connection_id IS 'The Agent Connection that started it. NULL for web, or once the connection is gone';
COMMENT ON COLUMN generations.agent_request_id IS 'Chosen by the Agent and unique per user, so a repeated request never makes a second image. NULL for web';

-- For counting what a user's Agents started recently.
CREATE INDEX idx_generations_agent_user_created
  ON generations(agent_user_id, created_at DESC)
  WHERE agent_user_id IS NOT NULL;

-- The answer start_agent_generation gives when a limit is reached. Rounded up to whole
-- seconds, so that trying again at that moment isn't too early.
CREATE FUNCTION public.agent_limit_reached(
  p_outcome text, p_retry_at timestamptz, p_now timestamptz
)
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = public
AS $$
  SELECT jsonb_build_object(
    'outcome', p_outcome,
    'retry_at', to_timestamp(ceil(extract(epoch FROM p_retry_at))),
    'retry_in_seconds', ceil(extract(epoch FROM p_retry_at - p_now))::int
  );
$$;

COMMENT ON FUNCTION public.agent_limit_reached(text, timestamptz, timestamptz) IS
  'Builds the answer for an Agent that reached an Agent Limit';

REVOKE EXECUTE ON FUNCTION public.agent_limit_reached(text, timestamptz, timestamptz)
  FROM public, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.agent_limit_reached(text, timestamptz, timestamptz)
  TO service_role;

-- The one atomic step that starts a Generation for an Agent. p_request holds the new
-- row's values, named like the columns, and the Agent Limits: how many Generations all of
-- a user's Agents together may have unfinished at once ("max_unfinished"), and start per
-- rolling 24 hours ("max_daily"). The limits are the backend's settings.
--
-- Returns {"outcome": ..., "generation": row}. The outcome is "created", or a reason
-- why nothing was created: "existing" (with the Generation that already has this
-- request identifier), "no_spending_permission", "disconnected", "brand_not_found",
-- "daily_limit" or "unfinished_limit". The last two come with "retry_at" and
-- "retry_in_seconds" instead of a Generation.
CREATE FUNCTION public.start_agent_generation(p_request jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public
AS $$
DECLARE
  v_new generations := jsonb_populate_record(NULL::generations, p_request);
  v_row generations;
  v_can_generate boolean;
  v_max_unfinished int := p_request->>'max_unfinished';
  v_max_daily int := p_request->>'max_daily';
  v_now timestamptz;
  v_blocking_since timestamptz;
BEGIN
  -- Without this, a missing limit would silently mean no limit.
  IF v_max_unfinished IS NULL OR v_max_daily IS NULL THEN
    RAISE EXCEPTION 'max_unfinished and max_daily are required';
  END IF;

  -- Held until the transaction ends, so a user's Agents start one Generation at a time
  -- and each request sees what the one before it created.
  PERFORM 1 FROM profiles WHERE user_id = v_new.agent_user_id FOR NO KEY UPDATE;

  -- Checked here again, and locked, because the user may have disconnected the Agent
  -- or turned off its Spending Permission since the request came in.
  SELECT can_generate INTO v_can_generate
  FROM agent_connections
  WHERE id = v_new.agent_connection_id
    AND user_id = v_new.agent_user_id
    AND disconnected_at IS NULL
  FOR SHARE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('outcome', 'disconnected');
  END IF;

  PERFORM 1 FROM brands
  WHERE id = v_new.brand_id AND owner_user_id = v_new.agent_user_id
  FOR KEY SHARE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('outcome', 'brand_not_found');
  END IF;

  -- Before the checks that apply only to new Generations: a repeat costs nothing.
  SELECT * INTO v_row
  FROM generations
  WHERE agent_user_id = v_new.agent_user_id
    AND agent_request_id = v_new.agent_request_id;
  IF FOUND THEN
    RETURN jsonb_build_object('outcome', 'existing', 'generation', to_jsonb(v_row));
  END IF;

  IF NOT v_can_generate THEN
    RETURN jsonb_build_object('outcome', 'no_spending_permission');
  END IF;

  PERFORM fail_lost_generations(v_new.agent_user_id);

  -- Not now(), which is when the transaction began, before it waited for the lock.
  v_now := clock_timestamp();

  -- Web Generations have no agent_user_id, so they never count. With a limit of N, the
  -- Nth newest Generation that counts is the one in the way: if there is one, the limit
  -- is reached, and once it stops counting there is room again.
  SELECT created_at INTO v_blocking_since
  FROM generations
  WHERE agent_user_id = v_new.agent_user_id
    AND created_at > v_now - interval '24 hours'
  ORDER BY created_at DESC
  OFFSET v_max_daily - 1 LIMIT 1;
  IF FOUND THEN
    RETURN agent_limit_reached('daily_limit', v_blocking_since + interval '24 hours', v_now);
  END IF;

  SELECT created_at INTO v_blocking_since
  FROM generations
  WHERE agent_user_id = v_new.agent_user_id
    AND status IN ('pending', 'processing')
  ORDER BY created_at DESC
  OFFSET v_max_unfinished - 1 LIMIT 1;
  IF FOUND THEN
    -- At the latest: by then it has finished, or fail_lost_generations ends it.
    RETURN agent_limit_reached('unfinished_limit', v_blocking_since + interval '5 minutes', v_now);
  END IF;

  INSERT INTO generations (
    id, brand_id, prompt, provider, model, platform_preset, width, height, logo_mode,
    status, created_at, source, agent_user_id, agent_connection_id, agent_request_id
  )
  VALUES (
    v_new.id, v_new.brand_id, v_new.prompt, v_new.provider, v_new.model,
    v_new.platform_preset, v_new.width, v_new.height, v_new.logo_mode,
    'pending', clock_timestamp(), 'agent',
    v_new.agent_user_id, v_new.agent_connection_id, v_new.agent_request_id
  )
  RETURNING * INTO v_row;
  RETURN jsonb_build_object('outcome', 'created', 'generation', to_jsonb(v_row));
END;
$$;

COMMENT ON FUNCTION public.start_agent_generation(jsonb) IS
  'Checks an Agent''s request and the Agent Limits, and creates its Generation, in one atomic step';

REVOKE EXECUTE ON FUNCTION public.start_agent_generation(jsonb) FROM public, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.start_agent_generation(jsonb) TO service_role;
