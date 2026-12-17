import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import AppIcon from '@/app/components/base/app-icon'

describe('AppIcon with a link icon', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'Image',
      class {
        onload: (() => void) | null = null
        private current = ''
        get src() {
          return this.current
        }
        set src(value: string) {
          this.current = value
          queueMicrotask(() => this.onload?.())
        }
      },
    )
  })
  afterEach(() => vi.unstubAllGlobals())

  it('draws the shipped link URL without a signed image URL', async () => {
    const { container } = render(
      <AppIcon icon={{ icon_type: 'link', icon: '/staffos/app-icon-workflow.svg' }} />,
    )
    await waitFor(() =>
      expect(container.querySelector('img')).toHaveAttribute(
        'src',
        '/staffos/app-icon-workflow.svg',
      ),
    )
  })

  it('uses the signed URL for uploaded images', async () => {
    const { container } = render(
      <AppIcon
        icon={{ icon_type: 'image', icon: 'file-id', icon_url: 'https://files.example.com/signed' }}
      />,
    )
    await waitFor(() =>
      expect(container.querySelector('img')).toHaveAttribute(
        'src',
        'https://files.example.com/signed',
      ),
    )
  })

  it('leaves emoji icons rendering as emoji', () => {
    render(<AppIcon icon={{ icon_type: 'emoji', icon: '🤖', icon_background: '#FFEAD5' }} />)
    expect(screen.getByText('🤖')).toBeInTheDocument()
  })
})
