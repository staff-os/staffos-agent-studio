'use client'

import type { PermissionSettingKey } from '@/app/components/integrations/permission-quick-panel'
import type { IntegrationSection } from '@/app/components/integrations/routes'
import type {
  Permissions,
  PermissionType,
  PluginCategoryEnum,
} from '@/app/components/plugins/types'
import { cn } from '@langgenius/dify-ui/cn'
import { SegmentedControl, SegmentedControlItem } from '@langgenius/dify-ui/segmented-control'
import { useTranslation } from 'react-i18next'
import {
  IntegrationSidebarActions,
  IntegrationSidebarUtilityActions,
} from '@/app/components/integrations/sidebar-actions'
import {
  toolsContentFrameClassNames,
  toolsContentInsetClassNames,
} from '@/app/components/tools/content-inset'

/**
 * [staffos] Replaces the "集成" sidebar on the pages the main navigation now links to.
 *
 * Which pages those are lives in `integrations-sidebar`; this file is what stands in its
 * place. It carries the two things the column held that have nowhere else to go -- the
 * install entry point and the plugin permission panel -- plus the tool tabs below.
 */

/**
 * The four kinds of tool, as tabs.
 *
 * Upstream models these as four sibling rows nested under a collapsible "工具" row in the
 * sidebar; they are four views of one page, which is what a tab strip says and what a tree
 * does not. Each tab is a section, so every tab stays a real URL -- deep links, bookmarks and
 * the back button all keep working, and the highlight rule in main-nav-routes still matches.
 *
 * Labels come from the overlay rather than from the sidebar's keys: the sidebar says
 * "工具插件" and "Swagger API 作为工具" because it has to disambiguate rows that sit next to
 * data sources and triggers. Inside a strip that is already titled "工具", the disambiguation
 * is noise -- 插件 / MCP / 工作流 / OpenAPI is what is left when it is removed.
 */
const TOOL_TABS = [
  { section: 'builtin', labelKey: 'staffos.integrations.toolTabs.plugin' },
  { section: 'mcp', labelKey: 'staffos.integrations.toolTabs.mcp' },
  { section: 'workflow-tool', labelKey: 'staffos.integrations.toolTabs.workflow' },
  { section: 'custom-tool', labelKey: 'staffos.integrations.toolTabs.openapi' },
] as const satisfies readonly { section: IntegrationSection; labelKey: string }[]

const TOOL_TAB_SECTIONS = new Set<string>(TOOL_TABS.map((tab) => tab.section))

const isToolTabSection = (value: string): value is IntegrationSection =>
  TOOL_TAB_SECTIONS.has(value)

type IntegrationsSectionChromeProps = {
  canDebugger: boolean
  canInstallPlugin: boolean
  installContextCategory?: PluginCategoryEnum
  onPermissionChange: (key: PermissionSettingKey, value: PermissionType) => void
  onSelectSection: (section: IntegrationSection) => void
  onSwitchToMarketplace: () => void
  permission?: Permissions
  section: IntegrationSection
  showPermissionQuickPanel: boolean
}

export function IntegrationsSectionChrome({
  canDebugger,
  canInstallPlugin,
  installContextCategory,
  onPermissionChange,
  onSelectSection,
  onSwitchToMarketplace,
  permission,
  section,
  showPermissionQuickPanel,
}: IntegrationsSectionChromeProps) {
  const { t } = useTranslation(['app', 'plugin', 'common'])
  const showToolTabs = isToolTabSection(section)
  const showUtilityActions = canDebugger || showPermissionQuickPanel

  if (!showToolTabs && !canInstallPlugin && !showUtilityActions) return null

  return (
    <div
      className={cn(
        'flex shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 pt-3',
        toolsContentFrameClassNames.compact,
        toolsContentInsetClassNames.compact,
      )}
    >
      {showToolTabs ? (
        <SegmentedControl<IntegrationSection>
          aria-label={t(($) => $['category.tools'], { ns: 'plugin' })}
          value={section}
          onValueChange={(value) => onSelectSection(value)}
        >
          {TOOL_TABS.map((tab) => (
            <SegmentedControlItem key={tab.section} value={tab.section}>
              {t(($) => $[tab.labelKey], { ns: 'common' })}
            </SegmentedControlItem>
          ))}
        </SegmentedControl>
      ) : (
        <span />
      )}
      <div className="flex items-center gap-2">
        {canInstallPlugin && (
          /* The install control is laid out for a 184px sidebar column (`w-full` trigger with
             the task indicator beside it), so it is given a column-width box here rather than
             a variant of its own -- a prop added upstream would be a second injection point
             for what is only a width. */
          <div className="w-[168px]">
            <IntegrationSidebarActions
              canManagement={canInstallPlugin}
              installContextCategory={installContextCategory}
              onSwitchToMarketplace={onSwitchToMarketplace}
            />
          </div>
        )}
        {showUtilityActions && (
          /* Same reasoning, the other direction: the utility actions stack vertically and
             reserve the column's width. Flattening them here keeps the strip one row high
             without upstream having to know it can be rendered horizontally. */
          <div className="[&>div]:w-auto [&>div]:flex-row [&>div]:items-center [&>div]:gap-1 [&>div]:py-0">
            <IntegrationSidebarUtilityActions
              canDebugger={canDebugger}
              permission={permission}
              showPermissionQuickPanel={showPermissionQuickPanel}
              onPermissionChange={onPermissionChange}
            />
          </div>
        )}
      </div>
    </div>
  )
}

export default IntegrationsSectionChrome
