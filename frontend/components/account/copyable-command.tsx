'use client'

import { useEffect, useState } from 'react'
import { Check, Copy } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useToast } from '@/hooks/use-toast'

interface CopyableCommandProps {
  /** What is copied, for screen readers, e.g. "address". */
  label: string
  value: string
}

export function CopyableCommand({ label, value }: CopyableCommandProps) {
  const { toast } = useToast()
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), 2000)
    return () => clearTimeout(timer)
  }, [copied])

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
    } catch {
      // Browsers only offer the clipboard on https and localhost.
      toast({
        title: "Couldn't copy",
        description: 'Select the text and copy it yourself.',
        variant: 'destructive',
      })
    }
  }

  return (
    <div className="relative flex items-start gap-2 rounded-md border border-border bg-secondary py-1.5 pl-3 pr-1.5">
      <pre className="min-w-0 flex-1 self-center whitespace-pre-wrap break-words font-mono text-[12px] leading-relaxed">
        {/* Wrapped lines are indented, so they don't look like commands of their own. */}
        {value.split('\n').map((line) => (
          <span key={line} className="block pl-4 -indent-4">
            {line}
          </span>
        ))}
      </pre>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        onClick={handleCopy}
        aria-label={`Copy ${label}`}
      >
        {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
        <span className="w-10 text-left">{copied ? 'Copied' : 'Copy'}</span>
      </Button>
      <span role="status" className="sr-only">
        {copied ? 'Copied' : ''}
      </span>
    </div>
  )
}
