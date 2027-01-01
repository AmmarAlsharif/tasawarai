import * as React from 'react'

import { cn } from '@/lib/utils'

interface SwitchProps
  extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'onChange'> {
  checked: boolean
  onCheckedChange: (checked: boolean) => void
}

export function Switch({ checked, onCheckedChange, className, ...props }: SwitchProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      // The second half of a double-click may have been aimed at whatever was here before.
      onClick={(e) => {
        if (e.detail <= 1) onCheckedChange(!checked)
      }}
      className={cn(
        'inline-flex h-6 w-11 shrink-0 items-center rounded-full border px-0.5 transition-colors duration-fast ease-out disabled:cursor-not-allowed disabled:opacity-50',
        // The off border is dark enough to show the control's edge (WCAG 1.4.11).
        checked ? 'border-brand bg-brand' : 'border-muted-foreground bg-secondary',
        className,
      )}
      {...props}
    >
      <span
        aria-hidden="true"
        className={cn(
          'h-[18px] w-[18px] rounded-full transition-transform duration-fast ease-out',
          checked ? 'translate-x-5 bg-brand-foreground' : 'bg-muted-foreground',
        )}
      />
    </button>
  )
}
