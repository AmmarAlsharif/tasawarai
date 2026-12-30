-- ========================================
-- Agent Connections Table
-- ========================================
-- Which Agents may act for a user (ADR 0001). A row is recorded on an Agent's first
-- use and checked on every request. Tokens are never stored.

CREATE TABLE agent_connections (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(user_id) ON DELETE CASCADE,
  client_id TEXT NOT NULL,
  name TEXT NOT NULL,
  can_generate BOOLEAN NOT NULL DEFAULT FALSE,
  disconnected_at TIMESTAMPTZ,
  first_used_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  last_used_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CONSTRAINT uq_agent_connections_user_client UNIQUE (user_id, client_id),
  CONSTRAINT chk_agent_connections_client_id_length
    CHECK (LENGTH(client_id) BETWEEN 1 AND 2048),
  CONSTRAINT chk_agent_connections_name_length
    CHECK (LENGTH(TRIM(name)) BETWEEN 1 AND 100),
  -- Disconnecting turns spending off, so allowing an Agent again can't restore it.
  CONSTRAINT chk_agent_connections_disconnected_cannot_generate
    CHECK (disconnected_at IS NULL OR NOT can_generate)
);

COMMENT ON TABLE agent_connections IS 'A user''s authorization of one Agent, covering all their brands';
COMMENT ON COLUMN agent_connections.client_id IS 'OAuth client_id identifying the Agent app (JWT client_id claim)';
COMMENT ON COLUMN agent_connections.name IS 'What the Agent calls itself. Self-declared, not proof of who it is';
COMMENT ON COLUMN agent_connections.can_generate IS 'Spending Permission: may this Agent start generations';
COMMENT ON COLUMN agent_connections.disconnected_at IS 'When the user disconnected the Agent. NULL while it may connect';

-- Only the backend touches this table: no policies, and nothing for the browser's roles.
ALTER TABLE agent_connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_connections FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.agent_connections FROM anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.agent_connections TO service_role;
