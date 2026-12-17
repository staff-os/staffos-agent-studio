'use client'

import type { HomeTodoItem, HomeTodoKind } from './api'
import { cn } from '@langgenius/dify-ui/cn'
import { useTranslation } from 'react-i18next'
import { useFormatTimeFromNow } from '@/hooks/use-format-time-from-now'
import Link from '@/next/link'
import { homeItemHref } from './api'
import { HomeCard, HomeCardMessage } from './card'

/**
 * [staffos] "For me to handle" -- the one list on the page that is about *this* person.
 *
 * Everything here is something the console already knows is outstanding but scatters across four
 * different screens: a workflow paused on a human-input step, an unresolved comment naming you,
 * thumbs-down answers waiting to be annotated, documents that failed to index. Gathering them is
 * the enterprise endpoint's job (`api/staffos/home/service.py`); this component only decides how
 * each kind reads and where it sends you.
 *
 * The tone is the row's only non-textual signal, so it stays coarse on purpose: red for something
 * that broke, amber for work queued on you, accent for another person waiting on you.
 */

const TONE_BY_KIND: Record<HomeTodoKind, string> = {
  document_error: 'bg-text-destructive',
  human_input_pending: 'bg-text-warning',
  annotation_pending: 'bg-text-warning',
  comment_mention: 'bg-text-accent',
}

const useTodoCopy = () => {
  const { t } = useTranslation(['app', 'common'])

  return (item: HomeTodoItem) => {
    const actor = item.actor_name ?? t(($) => $['staffos.home.unknownActor'], { ns: 'common' })

    switch (item.kind) {
      case 'human_input_pending':
        return {
          text: t(($) => $['staffos.home.todos.humanInputPending'], {
            ns: 'common',
            app: item.subject_name,
            total: item.count,
          }),
          action: t(($) => $['staffos.home.todos.action.fill'], { ns: 'common' }),
        }
      case 'comment_mention':
        return {
          text: item.detail
            ? t(($) => $['staffos.home.todos.commentMention'], {
                ns: 'common',
                actor,
                app: item.subject_name,
                detail: item.detail,
              })
            : t(($) => $['staffos.home.todos.commentMentionPlain'], {
                ns: 'common',
                actor,
                app: item.subject_name,
              }),
          action: t(($) => $['staffos.home.todos.action.view'], { ns: 'common' }),
        }
      case 'annotation_pending':
        return {
          text: t(($) => $['staffos.home.todos.annotationPending'], {
            ns: 'common',
            app: item.subject_name,
            total: item.count,
          }),
          action: t(($) => $['staffos.home.todos.action.annotate'], { ns: 'common' }),
        }
      case 'document_error':
        return {
          text: t(($) => $['staffos.home.todos.documentError'], {
            ns: 'common',
            dataset: item.subject_name,
            total: item.count,
          }),
          action: t(($) => $['staffos.home.todos.action.handle'], { ns: 'common' }),
        }
    }
  }
}

type HomeTodosProps = {
  /** Lifted so the header can say how many there are without running the query a second time. */
  items: HomeTodoItem[]
  isError: boolean
  isPending: boolean
}

export function HomeTodos({ items, isError, isPending }: HomeTodosProps) {
  const { t } = useTranslation(['app', 'common'])
  const { formatTimeFromNow } = useFormatTimeFromNow()
  const copyFor = useTodoCopy()

  return (
    <HomeCard
      title={t(($) => $['staffos.home.todos.title'], { ns: 'common' })}
      aside={
        items.length > 0
          ? t(($) => $['staffos.home.todos.total'], { ns: 'common', total: items.length })
          : undefined
      }
    >
      {isError && (
        <HomeCardMessage>
          {t(($) => $['staffos.home.todos.failed'], { ns: 'common' })}
        </HomeCardMessage>
      )}
      {!isError && !isPending && items.length === 0 && (
        <HomeCardMessage>
          {t(($) => $['staffos.home.todos.empty'], { ns: 'common' })}
        </HomeCardMessage>
      )}
      {items.map((item) => {
        const { text, action } = copyFor(item)

        return (
          <div
            key={item.key}
            className="flex items-center gap-2.5 border-t border-divider-subtle px-4 py-3"
          >
            <span
              aria-hidden
              className={cn('size-1.5 shrink-0 rounded-full', TONE_BY_KIND[item.kind])}
            />
            <span className="min-w-0 flex-1 system-sm-regular text-text-secondary">{text}</span>
            {item.happened_at !== null && (
              <span className="shrink-0 system-xs-regular text-text-quaternary">
                {formatTimeFromNow(item.happened_at * 1000)}
              </span>
            )}
            <Link
              href={homeItemHref(item)}
              className="shrink-0 system-xs-medium text-text-accent hover:text-text-accent-secondary"
            >
              {action}
            </Link>
          </div>
        )
      })}
    </HomeCard>
  )
}
