import type { BrandingModel } from '@dify/contracts/api/console/system-features/types.gen'
import { brandApplicationTitle } from '@/staffos/branding'

const DEFAULT_APPLICATION_TITLE = 'Dify'

// [staffos] injection point -- see docs/staffos/injection-points.md
// The one place the product name is resolved -- the tab title and the document metadata both
// come through here -- so the shipped name stands in for a backend that was handed none.
export const getApplicationTitle = (
  branding?: Pick<BrandingModel, 'application_title' | 'enabled'>,
) => brandApplicationTitle(branding ?? {}) ?? DEFAULT_APPLICATION_TITLE

export const formatDocumentTitle = (title: string, applicationTitle: string) =>
  title ? `${title} - ${applicationTitle}` : applicationTitle
