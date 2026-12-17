'use client'

import { cn } from '@langgenius/dify-ui/cn'
import { Tabs, TabsList, TabsPanel, TabsTab } from '@langgenius/dify-ui/tabs'
import { useAtomValue } from 'jotai'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  currentWorkspaceLoadingAtom,
  isCurrentWorkspaceManagerAtom,
} from '@/context/workspace-state'
import { useAdminPageLayout } from '../admin-settings/embed'
import { ExportPanel } from './export-panel'
import { ImportPanel } from './import-panel'
import { TaskDrawer } from './task-drawer'
import { TaskList } from './task-list'

/**
 * [staffos] Resource migration: move apps, agents and skills between environments as one zip.
 *
 * Export picks resources from a tree and takes everything they need along with them; import reads
 * a package, says what it would create, update or leave alone here, and runs once confirmed. Both
 * run as server-side tasks with a persisted log (`api/staffos/migration/`), so the third tab is
 * the record of every run, with its packages and pre-import backups to download.
 *
 * Workspace administrators only, as on the server: an export can carry credentials, and an import
 * can overwrite anybody's app.
 */

type Tab = 'export' | 'import' | 'tasks'

export default function ResourceMigration() {
  const { t } = useTranslation(['app', 'common'])
  const isManager = useAtomValue(isCurrentWorkspaceManagerAtom)
  const loading = useAtomValue(currentWorkspaceLoadingAtom)
  const [tab, setTab] = useState<Tab>('export')
  const [openTask, setOpenTask] = useState<string | null>(null)
  const layout = useAdminPageLayout()
  const Main = layout.Main

  const showTask = (taskId: string) => {
    setTab('tasks')
    setOpenTask(taskId)
  }

  return (
    <div className={layout.root}>
      {!layout.embedded && (
        <header className="flex shrink-0 flex-col gap-1 px-12 pt-8 pb-2">
          <h1 className="system-xl-semibold text-text-primary">
            {t(($) => $['staffos.mainNav.resourceMigration'], { ns: 'common' })}
          </h1>
          <p className="system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.migration.description'], { ns: 'common' })}
          </p>
        </header>
      )}
      {loading ? null : !isManager ? (
        <p className={cn('py-6 system-sm-regular text-text-tertiary', layout.inset)}>
          {t(($) => $['staffos.migration.managersOnly'], { ns: 'common' })}
        </p>
      ) : (
        <Tabs
          value={tab}
          onValueChange={(value: Tab) => setTab(value)}
          className={cn('flex flex-col', !layout.embedded && 'min-h-0 flex-1')}
        >
          <TabsList className={cn('shrink-0 border-b border-divider-subtle', layout.inset)}>
            <TabsTab value="export">
              {t(($) => $['staffos.migration.tabs.export'], { ns: 'common' })}
            </TabsTab>
            <TabsTab value="import">
              {t(($) => $['staffos.migration.tabs.import'], { ns: 'common' })}
            </TabsTab>
            <TabsTab value="tasks">
              {t(($) => $['staffos.migration.tabs.tasks'], { ns: 'common' })}
            </TabsTab>
          </TabsList>
          <Main className={cn('pt-4 pb-10', layout.scroll, layout.inset)}>
            <TabsPanel value="export">
              <ExportPanel onCreated={(task) => showTask(task.id)} />
            </TabsPanel>
            <TabsPanel value="import">
              <ImportPanel onStarted={showTask} />
            </TabsPanel>
            <TabsPanel value="tasks">
              <TaskList onOpen={setOpenTask} />
            </TabsPanel>
          </Main>
        </Tabs>
      )}
      <TaskDrawer taskId={openTask} onOpenChange={(open) => !open && setOpenTask(null)} />
    </div>
  )
}
