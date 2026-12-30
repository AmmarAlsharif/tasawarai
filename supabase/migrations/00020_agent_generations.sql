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

-- The one atomic step that starts a Generation for an Agent. p_request holds the new
-- row's values, named like the columns. It is a single jsonb argument so that a later
-- migration can pass more with CREATE OR REPLACE, which can't add arguments.
--
-- Returns {"outcome": ..., "generation": row}. The outcome is "created", or a reason
-- why nothing was created: "existing" (with the Generation that already has this
-- request identifier), "no_spending_permission", "disconnected" or "brand_not_found".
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
BEGIN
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

  INSERT INTO generations (
    id, brand_id, prompt, provider, model, platform_preset, width, height, logo_mode,
    status, created_at, source, agent_user_id, agent_connection_id, agent_request_id
  )
  VALUES (
    v_new.id, v_new.brand_id, v_new.prompt, v_new.provider, v_new.model,
    v_new.platform_preset, v_new.width, v_new.height, v_new.logo_mode,
    -- Not now(), which is when the transaction began, before it waited for the lock.
    'pending', clock_timestamp(), 'agent',
    v_new.agent_user_id, v_new.agent_connection_id, v_new.agent_request_id
  )
  RETURNING * INTO v_row;
  RETURN jsonb_build_object('outcome', 'created', 'generation', to_jsonb(v_row));
END;
$$;

COMMENT ON FUNCTION public.start_agent_generation(jsonb) IS
  'Checks an Agent''s request and creates its Generation, in one atomic step';

REVOKE EXECUTE ON FUNCTION public.start_agent_generation(jsonb) FROM public, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.start_agent_generation(jsonb) TO service_role;
