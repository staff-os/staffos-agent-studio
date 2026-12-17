import type { PropsWithChildren, ReactNode } from 'react'
import { render, screen } from '@testing-library/react'
import { defaultRehypePlugins } from 'streamdown'
// Deliberately imported without importing the patch itself: these specs fail if the side-effect
// import in `streamdown-wrapper.tsx` goes away, which is the injection point being verified.
import StreamdownWrapper from '@/app/components/base/markdown/streamdown-wrapper'

type SanitizeSchema = { strip?: string[] }

const STYLE_AND_TABLE =
  '<style>.report-table td { padding: 6px; }</style>\n\n<table><tbody><tr><td>cell</td></tr></tbody></table>'

vi.mock('@/app/components/base/markdown-blocks', () => ({
  AudioBlock: ({ children }: PropsWithChildren) => <div>{children}</div>,
  Img: ({ alt }: { alt?: string }) => <span>{alt}</span>,
  Link: ({ children, href }: { children?: ReactNode; href?: string }) => (
    <a href={href}>{children}</a>
  ),
  MarkdownButton: ({ children }: PropsWithChildren) => <button>{children}</button>,
  MarkdownForm: ({ children }: PropsWithChildren) => <form>{children}</form>,
  Paragraph: ({ children }: PropsWithChildren) => <p>{children}</p>,
  PluginImg: ({ alt }: { alt?: string }) => <span>{alt}</span>,
  PluginParagraph: ({ children }: PropsWithChildren) => <p>{children}</p>,
  ScriptBlock: () => null,
  ThinkBlock: ({ children }: PropsWithChildren) => <details>{children}</details>,
  VideoBlock: ({ children }: PropsWithChildren) => <div>{children}</div>,
}))

vi.mock('@/app/components/base/markdown-blocks/code-block', () => ({
  CodeBlock: ({ children }: PropsWithChildren) => <code>{children}</code>,
}))

const sharedSchema = () => (defaultRehypePlugins.sanitize as [unknown, SanitizeSchema])[1]

describe('staffos markdown sanitize patch', () => {
  it('is applied by the markdown renderer it is injected into', () => {
    const { strip } = sharedSchema()

    expect(strip).toContain('style')
    // upstream's own entry must survive the append
    expect(strip).toContain('script')
    // the patch runs at module scope, so a second import must not pile up
    expect(strip?.filter((tag) => tag === 'style')).toHaveLength(1)
  })

  it('does not render the stylesheet as text', () => {
    render(<StreamdownWrapper latexContent={STYLE_AND_TABLE} />)

    expect(document.querySelector('style')).toBeNull()
    expect(screen.queryByText(/\.report-table td/)).toBeNull()
    // the table the block was meant to style still renders
    expect(screen.getByText('cell'))!.toBeInTheDocument()
  })

  it('still unwraps an unknown tag and keeps its text', () => {
    // The patch must stay narrow: `strip` only applies to the tags listed in it.
    render(<StreamdownWrapper latexContent="<custom-element>content</custom-element>" />)

    expect(document.querySelector('custom-element')).toBeNull()
    expect(screen.getByText('content'))!.toBeInTheDocument()
  })
})
