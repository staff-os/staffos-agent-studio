import type { ReactNode } from 'react'
import { TextLink } from '@/app/components/base/text-link'
import { useDocLinkEnabled } from '@/staffos/doc-links'

export function DocsLink({ children, href }: { children?: ReactNode; href: string }) {
  // [staffos] Guarded here rather than at each <Trans> call site: every caller passes this as
  // the `docLink` component of a rich tip whose text reads "... <docLink>Learn more</docLink>",
  // so dropping the children removes the dangling label along with the link.
  const docLinkEnabled = useDocLinkEnabled()

  if (!docLinkEnabled) return null

  return (
    <TextLink href={href} target="_blank">
      {children}
    </TextLink>
  )
}
