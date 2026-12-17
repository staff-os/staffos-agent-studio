import type { ManagedToken } from '../managed/api'
import { screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { createReactI18nextMock } from '@/test/i18n-mock'
import { tokenState } from '../managed/api'
import ManagedTokensPage from '../managed/tokens'

/**
 * [staffos] What the token page says in each of its states.
 *
 * The three empty-ish renderings are the point. "Switched off", "none minted yet" and "the
 * request failed" all produce a page with no rows, and they call for three different actions
 * from whoever is reading -- so the test that matters is that they are told apart, not that a
 * table renders.
 */

const get = vi.hoisted(() => vi.fn())

vi.mock('@/service/base', () => ({ get, post: vi.fn() }))

// The page is framed by `ManagedSection`, whose tab strip asks which one is current.
vi.mock('@/next/navigation', () => ({ usePathname: () => '/managed-agents/tokens' }))

vi.mock('react-i18next', () =>
  createReactI18nextMock({
    'staffos.mainNav.managedAgents': 'Managed Agents',
    'staffos.managed.tabs.tokens': 'Tokens',
    'staffos.managed.tabs.webhooks': 'Webhooks',
    'staffos.managed.tokens.title': 'Managed API tokens',
    'staffos.managed.tokens.subtitle': 'Credentials for the Managed Agents API',
    'staffos.managed.tokens.create': 'New token',
    'staffos.managed.tokens.empty': 'No tokens yet',
    'staffos.managed.tokens.emptyHint': 'Create one to call /v1/managed',
    'staffos.managed.tokens.disabled': 'Managed Agents is not enabled',
    'staffos.managed.tokens.disabledHint': 'Ask an administrator to turn it on',
    'staffos.managed.tokens.failed': 'The token list did not load',
    'staffos.managed.tokens.failedHint': 'Reload to try again',
    'staffos.managed.tokens.column.name': 'Name',
    'staffos.managed.tokens.column.prefix': 'Prefix',
    'staffos.managed.tokens.column.state': 'State',
    'staffos.managed.tokens.column.lastUsed': 'Last used',
    'staffos.managed.tokens.column.expires': 'Expires',
    'staffos.managed.tokens.state.active': 'Active',
    'staffos.managed.tokens.state.revoked': 'Revoked',
    'staffos.managed.tokens.state.expired': 'Expired',
    'staffos.managed.tokens.never': 'Never',
    'staffos.managed.tokens.unused': 'Never used',
    'staffos.managed.tokens.revoke': 'Revoke',
  }),
)

const token = (overrides: Partial<ManagedToken> = {}): ManagedToken => ({
  id: 'tok-1',
  object: 'token',
  name: 'CI pipeline',
  prefix: 'evsk-a1b2c3d',
  created_by: null,
  last_used_at: null,
  expires_at: null,
  revoked_at: null,
  created_at: '2026-09-01T00:00:00+00:00',
  ...overrides,
})

const renderPage = () => renderWithConsoleQuery(<ManagedTokensPage />)

describe('the managed token page', () => {
  beforeEach(() => {
    get.mockReset()
  })

  it('explains a 404 as the feature being off, not as a failure', async () => {
    get.mockRejectedValue({ status: 404 })

    renderPage()

    expect(await screen.findByText('Managed Agents is not enabled')).toBeInTheDocument()
    expect(screen.queryByText('The token list did not load')).toBeNull()
    // Offering to mint a token against an endpoint that answers 404 is a dead end.
    expect(screen.queryByRole('button', { name: 'New token' })).toBeNull()
  })

  it('reports any other failure as a failure, so an outage does not read as "no tokens"', async () => {
    get.mockRejectedValue({ status: 500 })

    renderPage()

    expect(await screen.findByText('The token list did not load')).toBeInTheDocument()
    expect(screen.queryByText('No tokens yet')).toBeNull()
  })

  it('offers the create button when the surface is on but empty', async () => {
    get.mockResolvedValue({ data: [] })

    renderPage()

    expect(await screen.findByText('No tokens yet')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /New token/ })).toBeInTheDocument()
  })

  it('lists a token by name and prefix, never by its secret', async () => {
    get.mockResolvedValue({ data: [token()] })

    renderPage()

    expect(await screen.findByText('CI pipeline')).toBeInTheDocument()
    expect(screen.getByText(/evsk-a1b2c3d/)).toBeInTheDocument()
    expect(screen.getByText('Active')).toBeInTheDocument()
    // Nothing was ever used or given an expiry; both are states worth naming.
    expect(screen.getByText('Never used')).toBeInTheDocument()
    expect(screen.getByText('Never')).toBeInTheDocument()
  })

  it('offers revocation only on a token that is still granting something', async () => {
    get.mockResolvedValue({
      data: [
        token(),
        token({ id: 'tok-2', name: 'Retired', revoked_at: '2026-09-10T00:00:00+00:00' }),
      ],
    })

    renderPage()

    await waitFor(() => expect(screen.getByText('Retired')).toBeInTheDocument())
    // Revoking twice is a no-op on the server, so a second button would only imply the first failed.
    expect(screen.getAllByRole('button', { name: 'Revoke' })).toHaveLength(1)
  })
})

describe('tokenState', () => {
  const NOW = Date.parse('2026-09-16T00:00:00Z')

  it('reads a revoked token as revoked even when it had not expired', () => {
    expect(
      tokenState(
        token({ revoked_at: '2026-09-10T00:00:00+00:00', expires_at: '2027-01-01T00:00:00+00:00' }),
        NOW,
      ),
    ).toBe('revoked')
  })

  it('reads an elapsed expiry as expired', () => {
    expect(tokenState(token({ expires_at: '2026-09-15T23:59:59+00:00' }), NOW)).toBe('expired')
  })

  it('treats the expiry as an instant in UTC rather than in the reader timezone', () => {
    // The server stamps +00:00 for exactly this reason: read as local time on a UTC+8 machine,
    // a token expiring in four hours would be eight hours in the past.
    expect(tokenState(token({ expires_at: '2026-09-16T04:00:00+00:00' }), NOW)).toBe('active')
  })

  it('reads no expiry as no expiry', () => {
    expect(tokenState(token(), NOW)).toBe('active')
  })
})
