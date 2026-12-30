'use client'

import { useAgentConnections } from '@/hooks/use-agent-connections'
import { AgentCard } from '@/components/account/agent-card'
import { CopyableCommand } from '@/components/account/copyable-command'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader } from '@/components/ui/card'
import { Notice } from '@/components/ui/notice'

function setupCommands(mcpUrl: string) {
  return [
    {
      agent: 'Claude Code',
      command: `claude mcp add --transport http tasawar ${mcpUrl}\nclaude mcp login tasawar`,
      note: (
        <>
          This connects the current project only. To connect all your projects, add{' '}
          <code className="font-mono">--scope user</code> after <code className="font-mono">add</code>.
        </>
      ),
    },
    {
      agent: 'Codex',
      command: `codex mcp add tasawar --url ${mcpUrl}\ncodex mcp login tasawar`,
      note: 'Needs Codex 0.148.0 or later.',
    },
  ]
}

/** Shows nothing while Agent access is turned off, or until that is known. */
export function ConnectedAgents() {
  const { data, error, replace, refetch } = useAgentConnections()

  if (!data && !error) return null

  return (
    <Card>
      <CardHeader>
        <h2 className="text-[16px] font-semibold leading-none tracking-tight">Connected agents</h2>
        <p className="text-[13px] text-muted-foreground">
          Let AI agents work with your brands. An agent can see all your brands, create and rename
          them, and edit their kits. It can’t generate images unless you allow it.
        </p>
      </CardHeader>
      <CardContent className="space-y-6">
        {error && (
          <Notice variant="danger" className="flex items-center justify-between gap-3">
            <span>Couldn’t load your agents: {error}</span>
            <Button type="button" variant="outline" size="sm" onClick={refetch}>
              Try again
            </Button>
          </Notice>
        )}

        {data && (
          <>
            {data.connections.length === 0 ? (
              <Notice>No agents connected yet. Add one with the steps below.</Notice>
            ) : (
              <ul className="space-y-2.5">
                {data.connections.map((connection) => (
                  <AgentCard
                    key={connection.id}
                    connection={connection}
                    onChange={replace}
                    onFailure={refetch}
                  />
                ))}
              </ul>
            )}

            <div className="space-y-4">
              <div className="space-y-2">
                <h3 className="text-[14px] font-medium">Connect an agent</h3>
                <p className="text-[13px] text-muted-foreground">
                  Add this address to your agent, then sign in with your Tasawar AI account.
                </p>
                <CopyableCommand label="address" value={data.mcp_url} />
              </div>
              {setupCommands(data.mcp_url).map(({ agent, command, note }) => (
                <div key={agent} className="space-y-2">
                  <h4 className="text-[13px] font-medium">{agent}</h4>
                  <CopyableCommand label={`${agent} commands`} value={command} />
                  <p className="text-[12px] text-muted-foreground">{note}</p>
                </div>
              ))}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  )
}
