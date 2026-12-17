'use client'

import type { ModelRow } from './api'
import { cn } from '@langgenius/dify-ui/cn'
import { useTranslation } from 'react-i18next'
import { useOpsLabels } from './labels'
import { LoadFailed, Panel } from './panels'

/**
 * [staffos] Calls per model over the range: which models the workspace leans on, which of them
 * fail, and what they cost in tokens and time.
 *
 * Chat-app messages, LLM-type workflow nodes and agent nodes (through their configuration
 * snapshot) all count; see `api/staffos/ops/model_usage.py`. Calls whose model could not be read
 * come back as one row with no name, and are shown as such rather than dropped, so the column
 * totals still match the workspace.
 */

const FAILURE_WARNING = 0.1

export function ModelsPanel({ rows, failed }: { rows?: ModelRow[]; failed: boolean }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const head = (label: string, align: 'left' | 'right' = 'left') => (
    <th
      className={cn(
        'px-3 py-2 system-xs-medium whitespace-nowrap text-text-tertiary',
        align === 'right' ? 'text-end' : 'text-start',
      )}
    >
      {label}
    </th>
  )

  return (
    <Panel
      title={t(($) => $['staffos.ops.models.title'], { ns: 'common' })}
      hint={t(($) => $['staffos.ops.models.hint'], { ns: 'common' })}
    >
      {failed && !rows ? <LoadFailed /> : null}
      {rows && rows.length === 0 ? (
        <p className="py-4 system-sm-regular text-text-tertiary">
          {t(($) => $['staffos.ops.models.empty'], { ns: 'common' })}
        </p>
      ) : null}
      {rows && rows.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[40rem] border-collapse">
            <thead className="border-b border-divider-subtle">
              <tr>
                {head(t(($) => $['staffos.ops.models.column.model'], { ns: 'common' }))}
                {head(
                  t(($) => $['staffos.ops.models.column.calls'], { ns: 'common' }),
                  'right',
                )}
                {head(
                  t(($) => $['staffos.ops.models.column.failureRate'], { ns: 'common' }),
                  'right',
                )}
                {head(
                  t(($) => $['staffos.ops.models.column.tokens'], { ns: 'common' }),
                  'right',
                )}
                {head(
                  t(($) => $['staffos.ops.models.column.p95'], { ns: 'common' }),
                  'right',
                )}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const unknown = !row.model
                return (
                  <tr
                    key={`${row.provider}/${row.model}`}
                    className="border-t border-divider-subtle first:border-t-0"
                  >
                    <td className="max-w-80 px-3 py-2">
                      {unknown ? (
                        <span className="system-sm-regular text-text-tertiary">
                          {t(($) => $['staffos.ops.models.unknown'], { ns: 'common' })}
                        </span>
                      ) : (
                        <div className="flex min-w-0 items-center gap-2">
                          <span className="truncate system-sm-medium text-text-primary">
                            {row.model}
                          </span>
                          <span
                            className="shrink-0 truncate rounded-md bg-background-section px-1.5 py-0.5 system-2xs-medium text-text-tertiary"
                            title={row.provider}
                          >
                            {labels.providerLabel(row.provider)}
                          </span>
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2 text-end system-xs-regular text-text-secondary tabular-nums">
                      {labels.number(row.calls)}
                    </td>
                    <td
                      className={cn(
                        'px-3 py-2 text-end system-xs-regular tabular-nums',
                        (row.failure_rate ?? 0) >= FAILURE_WARNING
                          ? 'text-text-destructive'
                          : 'text-text-secondary',
                      )}
                    >
                      {labels.percent(row.failure_rate)}
                    </td>
                    <td className="px-3 py-2 text-end system-xs-regular text-text-secondary tabular-nums">
                      {labels.compact(row.tokens)}
                    </td>
                    <td className="px-3 py-2 text-end system-xs-regular text-text-secondary tabular-nums">
                      {labels.seconds(row.p95)}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : null}
    </Panel>
  )
}
