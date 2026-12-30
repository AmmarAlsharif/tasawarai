import type { GenerationSource } from '@/types'
import { Badge } from '@/components/ui/badge'

interface ViaAgentBadgeProps {
  source: GenerationSource
  agentName: string | null
}

/** Marks a generation an agent started. Shows nothing for web generations. */
export function ViaAgentBadge({ source, agentName }: ViaAgentBadgeProps) {
  if (source !== 'agent') return null
  return (
    // The size is repeated because the variant's text color drops the badge's own.
    <Badge
      variant="muted"
      className="max-w-full self-center text-[11px] normal-case tracking-normal [overflow-wrap:anywhere]"
    >
      via agent{agentName && ` · ${agentName}`}
    </Badge>
  )
}
