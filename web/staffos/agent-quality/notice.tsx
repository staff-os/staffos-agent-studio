import type { ReactNode } from 'react'

/** [staffos] A quiet one-line state in the Agent quality panels: loading, empty, not on here. */
export function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-24 items-center justify-center rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-on-panel-item-bg px-6 py-6 text-center system-sm-regular text-text-tertiary">
      {children}
    </div>
  )
}
