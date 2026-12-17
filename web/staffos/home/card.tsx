'use client'

import type { ReactNode } from 'react'
import { useId } from 'react'

/**
 * [staffos] The panel the two bottom blocks share: a title bar, then rows separated by hairlines.
 *
 * "For me to handle" and "Team activity" sit side by side, so any difference in their padding or
 * divider weight reads as a mistake rather than a distinction. One shell keeps them honest.
 */

type HomeCardProps = {
  title: string
  /** Right-hand side of the title bar -- a count, or a link out. */
  aside?: ReactNode
  children: ReactNode
}

export function HomeCard({ title, aside, children }: HomeCardProps) {
  const titleId = useId()

  return (
    <section
      aria-labelledby={titleId}
      className="overflow-hidden rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg shadow-xs shadow-shadow-shadow-3"
    >
      <div className="flex h-12 items-center justify-between gap-4 px-4">
        <h2 id={titleId} className="min-w-0 truncate system-xl-medium text-text-primary">
          {title}
        </h2>
        {aside && <span className="shrink-0 system-xs-regular text-text-quaternary">{aside}</span>}
      </div>
      {children}
    </section>
  )
}

/** Empty state and error state look the same: one quiet line where the rows would have been. */
export function HomeCardMessage({ children }: { children: ReactNode }) {
  return (
    <p className="border-t border-divider-subtle px-4 py-6 text-center system-xs-regular text-text-quaternary">
      {children}
    </p>
  )
}
