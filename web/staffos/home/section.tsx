'use client'

import type { ReactNode } from 'react'
import { cn } from '@langgenius/dify-ui/cn'
import { useId } from 'react'
import Link from '@/next/link'

/**
 * [staffos] The heading every overview block wears: title, a quiet line saying whose data it is,
 * and one link out to the full list.
 *
 * The anatomy and type scale are copied from `explore/continue-work`, which the overview mounts
 * verbatim and therefore cannot restyle: matching it is what keeps the four blocks reading as one
 * surface rather than as an upstream component with three lookalikes stacked underneath.
 */

type HomeSectionProps = {
  title: string
  /** Whose data this is -- "你最近编辑的". Sits beside the title, deliberately unemphasised. */
  subtitle?: string
  /** The "see everything" escape hatch. Omitted on blocks that are already the whole list. */
  moreHref?: string
  moreLabel?: string
  className?: string
  children: ReactNode
}

export function HomeSection({
  title,
  subtitle,
  moreHref,
  moreLabel,
  className,
  children,
}: HomeSectionProps) {
  const titleId = useId()

  return (
    <section aria-labelledby={titleId} className={cn('flex flex-col gap-2.5', className)}>
      <div className="flex items-center justify-between gap-4">
        <div className="flex min-w-0 items-baseline gap-2">
          <h2 id={titleId} className="shrink-0 system-xl-medium text-text-primary">
            {title}
          </h2>
          {subtitle && (
            <span className="min-w-0 truncate system-xs-regular text-text-quaternary">
              {subtitle}
            </span>
          )}
        </div>
        {moreHref && moreLabel && (
          <Link
            href={moreHref}
            className="flex shrink-0 items-center gap-1 system-xs-medium text-text-tertiary"
          >
            {moreLabel}
            <span aria-hidden className="i-ri-arrow-right-line size-3 shrink-0" />
          </Link>
        )}
      </div>
      {children}
    </section>
  )
}
