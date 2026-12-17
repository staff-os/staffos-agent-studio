import type {
  ImportResult,
  LogLevel,
  MigrationTask,
  ResourceType,
  Strategy,
  TaskCounts,
  TaskKind,
  TaskStatus,
} from './api'
import { useTranslation } from 'react-i18next'

/**
 * [staffos] The words every resource migration panel shares; the badges are in `./badges`.
 *
 * One switch per vocabulary rather than template keys (`$[\`...${type}\`]`), so each key is
 * spelled out where the type checker and the overlay's key check can see it.
 */

export function useMigrationLabels() {
  const { t } = useTranslation(['common'])

  const typeLabel = (type: ResourceType) => {
    switch (type) {
      case 'app':
        return t(($) => $['staffos.migration.type.app'], { ns: 'common' })
      case 'agent':
        return t(($) => $['staffos.migration.type.agent'], { ns: 'common' })
      case 'skill':
        return t(($) => $['staffos.migration.type.skill'], { ns: 'common' })
      case 'workflow_tool':
        return t(($) => $['staffos.migration.type.workflowTool'], { ns: 'common' })
      case 'mcp':
        return t(($) => $['staffos.migration.type.mcp'], { ns: 'common' })
      case 'tool_credential':
        return t(($) => $['staffos.migration.type.toolCredential'], { ns: 'common' })
      case 'model_credential':
        return t(($) => $['staffos.migration.type.modelCredential'], { ns: 'common' })
      case 'dataset':
        return t(($) => $['staffos.migration.type.dataset'], { ns: 'common' })
      default:
        return t(($) => $['staffos.migration.type.apiTool'], { ns: 'common' })
    }
  }

  const statusLabel = (status: TaskStatus) => {
    switch (status) {
      case 'pending':
        return t(($) => $['staffos.migration.status.pending'], { ns: 'common' })
      case 'analyzed':
        return t(($) => $['staffos.migration.status.analyzed'], { ns: 'common' })
      case 'running':
        return t(($) => $['staffos.migration.status.running'], { ns: 'common' })
      case 'succeeded':
        return t(($) => $['staffos.migration.status.succeeded'], { ns: 'common' })
      case 'partial':
        return t(($) => $['staffos.migration.status.partial'], { ns: 'common' })
      case 'failed':
        return t(($) => $['staffos.migration.status.failed'], { ns: 'common' })
      default:
        return t(($) => $['staffos.migration.status.cancelled'], { ns: 'common' })
    }
  }

  const kindLabel = (kind: TaskKind) =>
    kind === 'export'
      ? t(($) => $['staffos.migration.kind.export'], { ns: 'common' })
      : t(($) => $['staffos.migration.kind.import'], { ns: 'common' })

  /** `matched` tells skipping a resource that exists here (reuse it) from one that does not. */
  const strategyLabel = (strategy: Strategy, matched: boolean) => {
    switch (strategy) {
      case 'create':
        return t(($) => $['staffos.migration.strategy.create'], { ns: 'common' })
      case 'overwrite':
        return t(($) => $['staffos.migration.strategy.overwrite'], { ns: 'common' })
      case 'copy':
        return t(($) => $['staffos.migration.strategy.copy'], { ns: 'common' })
      case 'auto':
        return t(($) => $['staffos.migration.strategy.auto'], { ns: 'common' })
      default:
        return matched
          ? t(($) => $['staffos.migration.strategy.reuse'], { ns: 'common' })
          : t(($) => $['staffos.migration.strategy.skip'], { ns: 'common' })
    }
  }

  const actionLabel = (action: ImportResult['action']) => {
    switch (action) {
      case 'created':
        return t(($) => $['staffos.migration.action.created'], { ns: 'common' })
      case 'overwritten':
        return t(($) => $['staffos.migration.action.overwritten'], { ns: 'common' })
      case 'copied':
        return t(($) => $['staffos.migration.action.copied'], { ns: 'common' })
      case 'skipped':
        return t(($) => $['staffos.migration.action.skipped'], { ns: 'common' })
      default:
        return t(($) => $['staffos.migration.action.failed'], { ns: 'common' })
    }
  }

  return { typeLabel, statusLabel, kindLabel, strategyLabel, actionLabel }
}

export function useCountsText() {
  const { t } = useTranslation(['common'])
  return (task: Pick<MigrationTask, 'kind' | 'counts'>) => {
    const counts: TaskCounts = task.counts ?? {}
    if (task.kind === 'export') {
      return t(($) => $['staffos.migration.tasks.exportCounts'], {
        ns: 'common',
        exported: counts.exported ?? 0,
        failed: counts.failed ?? 0,
      })
    }
    return t(($) => $['staffos.migration.tasks.importCounts'], {
      ns: 'common',
      created: counts.created ?? 0,
      overwritten: counts.overwritten ?? 0,
      copied: counts.copied ?? 0,
      skipped: counts.skipped ?? 0,
      failed: counts.failed ?? 0,
    })
  }
}

export const LOG_TONE: Record<LogLevel, string> = {
  info: 'text-text-secondary',
  warning: 'text-util-colors-warning-warning-600',
  error: 'text-text-destructive-secondary',
}

export const formatTimestamp = (seconds: number | null | undefined) =>
  seconds ? new Date(seconds * 1000).toLocaleString() : '-'
