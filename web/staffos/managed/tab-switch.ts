import type { ManagedTabKey } from './section'
import { createContext } from 'react'

/**
 * Inside the settings dialog the section has no routes of its own -- following a tab's link would
 * leave the dialog -- so the dialog holds the current tab and hands it down through this instead.
 * Absent on the stand-alone pages, where the tabs stay links and the path says which is current.
 */
export const ManagedTabSwitchContext = createContext<{
  active: ManagedTabKey
  select: (tab: ManagedTabKey) => void
} | null>(null)
