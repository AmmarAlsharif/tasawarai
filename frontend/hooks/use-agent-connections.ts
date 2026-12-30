'use client'

import { useCallback, useEffect, useState } from 'react'
import { ApiError, apiRequest } from '@/lib/api'
import { AgentConnection, AgentConnections } from '@/types'

export function useAgentConnections() {
  const [data, setData] = useState<AgentConnections | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refetch = useCallback(async () => {
    try {
      const latest = await apiRequest<AgentConnections>('/agent-connections')
      setData(latest)
      setError(null)
    } catch (err) {
      setData(null)
      // Turned off by the operator: there is nothing to show, not even an error.
      const isOff = err instanceof ApiError && err.code === 'AGENT_ACCESS_OFF'
      setError(isOff ? null : err instanceof Error ? err.message : 'Failed to load agents')
    }
  }, [])

  useEffect(() => {
    refetch()
  }, [refetch])

  const replace = useCallback((updated: AgentConnection) => {
    setData((current) =>
      current && {
        ...current,
        connections: current.connections.map((c) => (c.id === updated.id ? updated : c)),
      },
    )
  }, [])

  return { data, error, replace, refetch }
}
