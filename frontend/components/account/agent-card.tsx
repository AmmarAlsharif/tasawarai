'use client'

import { useRef, useState } from 'react'
import { apiRequest } from '@/lib/api'
import { AgentConnection } from '@/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { useToast } from '@/hooks/use-toast'

interface AgentCardProps {
  connection: AgentConnection
  onChange: (updated: AgentConnection) => void
  onFailure: () => void
}

/** Agents name themselves, so the page also shows where that name comes from. */
function publisherOf(clientId: string): string {
  try {
    return new URL(clientId).hostname || clientId
  } catch {
    return clientId
  }
}

function formatDateTime(value: string): string {
  return new Date(value).toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}

export function AgentCard({ connection, onChange, onFailure }: AgentCardProps) {
  const { toast } = useToast()
  const headingRef = useRef<HTMLHeadingElement>(null)
  const [saving, setSaving] = useState(false)

  const { id, name } = connection
  const isDisconnected = connection.disconnected_at !== null
  const nameId = `agent-${id}-name`
  const switchLabelId = `agent-${id}-can-generate`

  async function change(path: string, options: RequestInit): Promise<boolean> {
    if (saving) return false
    setSaving(true)
    try {
      onChange(await apiRequest<AgentConnection>(`/agent-connections/${id}${path}`, options))
      return true
    } catch (err) {
      toast({
        title: `Couldn't update ${name}`,
        description: err instanceof Error ? err.message : 'Please try again.',
        variant: 'destructive',
      })
      // It may have been changed in another tab.
      onFailure()
      return false
    } finally {
      setSaving(false)
    }
  }

  async function handleDisconnect() {
    if (!(await change('/disconnect', { method: 'POST' }))) return
    // The button that had focus is gone.
    headingRef.current?.focus()
    toast({ title: `${name} disconnected`, description: 'Its next request will be refused.' })
  }

  async function handleAllowAgain() {
    if (!(await change('/allow-again', { method: 'POST' }))) return
    headingRef.current?.focus()
    toast({ title: `${name} allowed again`, description: 'It can’t generate images until you turn that on.' })
  }

  return (
    <li className="space-y-3 rounded-lg border border-border px-4 py-[15px]" aria-busy={saving}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 id={nameId} ref={headingRef} tabIndex={-1} className="break-words text-[14px] font-medium">
            {name}
          </h3>
          <p className="break-all text-[12px] text-muted-foreground">
            From {publisherOf(connection.client_id)}
          </p>
          <p className="text-[12px] text-muted-foreground">
            Last used{' '}
            <time dateTime={connection.last_used_at}>{formatDateTime(connection.last_used_at)}</time>
          </p>
        </div>
        {isDisconnected && (
          <Badge variant="muted" className="text-[11px] normal-case tracking-normal">
            Disconnected
          </Badge>
        )}
      </div>

      {isDisconnected ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleAllowAgain}
            aria-label={`Allow again: ${name}`}
          >
            Allow again
          </Button>
          <p className="text-[12px] text-muted-foreground">
            Blocked, even if it signs in again.
          </p>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Switch
              checked={connection.can_generate}
              onCheckedChange={(checked) =>
                change('', { method: 'PATCH', body: JSON.stringify({ can_generate: checked }) })
              }
              aria-labelledby={`${switchLabelId} ${nameId}`}
            />
            <span id={switchLabelId} className="text-[13px]">
              Can generate images
            </span>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={handleDisconnect}
            aria-label={`Disconnect ${name}`}
            className="text-destructive hover:bg-destructive/10 hover:text-destructive"
          >
            Disconnect
          </Button>
        </div>
      )}
    </li>
  )
}
