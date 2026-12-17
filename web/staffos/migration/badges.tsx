'use client'

import type { TaskStatus } from './api'
import { useMigrationLabels } from './labels'

/** [staffos] The small badges the resource migration panels share. */

const STATUS_TONE: Record<TaskStatus, string> = {
  pending: 'bg-background-section text-text-tertiary',
  analyzed: 'bg-util-colors-blue-blue-50 text-util-colors-blue-blue-600',
  running: 'bg-util-colors-blue-blue-50 text-util-colors-blue-blue-600',
  succeeded: 'bg-util-colors-green-green-50 text-util-colors-green-green-600',
  partial: 'bg-util-colors-warning-warning-50 text-util-colors-warning-warning-600',
  failed: 'bg-util-colors-red-red-50 text-util-colors-red-red-600',
  cancelled: 'bg-background-section text-text-tertiary',
}

export function StatusBadge({ status }: { status: TaskStatus }) {
  const { statusLabel } = useMigrationLabels()
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 system-xs-medium ${STATUS_TONE[status]}`}
    >
      {status === 'running' && (
        <span aria-hidden className="i-ri-loader-4-line size-3 animate-spin" />
      )}
      {statusLabel(status)}
    </span>
  )
}

export function Tag({
  children,
  tone = 'neutral',
}: {
  children: React.ReactNode
  tone?: 'neutral' | 'accent' | 'warning'
}) {
  const toneClass = {
    neutral: 'bg-background-section text-text-tertiary',
    accent: 'bg-util-colors-blue-blue-50 text-util-colors-blue-blue-600',
    warning: 'bg-util-colors-warning-warning-50 text-util-colors-warning-warning-600',
  }[tone]
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-md px-1.5 py-0.5 system-2xs-medium ${toneClass}`}
    >
      {children}
    </span>
  )
}
