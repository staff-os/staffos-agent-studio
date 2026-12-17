import type { ReactElement } from 'react'
import { screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { userProfileQueryOptions } from '@/features/account-profile/client'
import { useRouter, useSearchParams } from '@/next/navigation'
import { createHttpError } from '@/service/http-error'
import { consoleQuery } from '@/service/console'
import { seedAccountProfileQuery } from '@/test/console/account-profile'
import { createConsoleQueryClient, renderWithConsoleQuery } from '@/test/console/query-data'
import NormalForm from '../normal-form'

vi.mock('@/next/navigation', () => ({
  useRouter: vi.fn(),
  useSearchParams: vi.fn(),
}))

const { getUserOAuth2SSOUrl } = vi.hoisted(() => ({
  getUserOAuth2SSOUrl: vi.fn(async () => ({
    url: 'https://gateway.example/authorize',
    state: 'state-value',
  })),
}))

vi.mock('@/service/console', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/console')>()
  const consoleClient = new Proxy(actual.consoleClient, {
    get(target, key, receiver) {
      const member = Reflect.get(target, key, receiver)
      if (key !== 'enterprise') return member
      return new Proxy(member, {
        get(enterprise, name, view) {
          if (name === 'consoleSso') return { oAuth2Login: getUserOAuth2SSOUrl }
          return Reflect.get(enterprise, name, view)
        },
      })
    },
  })
  return { ...actual, consoleClient }
})

const mockReplace = vi.fn()
const mockUseRouter = useRouter as unknown as ReturnType<typeof vi.fn>
const mockUseSearchParams = useSearchParams as unknown as ReturnType<typeof vi.fn>

const invitationQueryResult = {
  isPending: false,
  isError: false,
  data: {
    is_valid: true,
    data: {
      workspace_name: 'Acme',
      workspace_id: 'workspace-id',
      email: 'invitee@example.com',
      is_current_account: false,
    },
  },
}

const nonInviteQueryResult = {
  isPending: false,
  isError: false,
  data: undefined,
}

type QueryFixture = {
  data?: { profile?: { id: string; email: string } } | typeof invitationQueryResult.data
}
let profileResult: QueryFixture = {}
let inviteResult: QueryFixture = {}
const mockQueryResults = (profile: QueryFixture, invite: QueryFixture) => {
  profileResult = profile
  inviteResult = invite
}
const render = (ui: ReactElement, options: Parameters<typeof renderWithConsoleQuery>[1] = {}) => {
  const queryClient = createConsoleQueryClient()
  if (profileResult.data && 'profile' in profileResult.data) {
    seedAccountProfileQuery(queryClient, profileResult.data.profile)
  } else {
    const profileOptions = userProfileQueryOptions()
    queryClient.setQueryDefaults(profileOptions.queryKey, { retryOnMount: false })
    queryClient
      .getQueryCache()
      .build(queryClient, { queryKey: profileOptions.queryKey })
      .setState({
        status: 'error',
        fetchStatus: 'idle',
        error: createHttpError(new Response(null, { status: 401 }), { message: 'Not signed in' }),
      })
  }
  if (inviteResult.data && 'is_valid' in inviteResult.data)
    queryClient.setQueryData(consoleQuery.activate.check.get.queryKey({ input: { query: { token: 'invite-token' } } }), inviteResult.data)
  return renderWithConsoleQuery(ui, { ...options, queryClient, accountProfile: null })
}

describe('NormalForm', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockUseRouter.mockReturnValue({ replace: mockReplace })
    mockUseSearchParams.mockReturnValue(new URLSearchParams())
  })

  it('exposes the page title as the main heading', () => {
    mockQueryResults(nonInviteQueryResult, nonInviteQueryResult)

    render(<NormalForm />)

    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument()
  })

  describe('[staffos] automatic SSO sign-in inside a frame', () => {
    const ssoOffered = {
      systemFeatures: {
        sso_enforced_for_signin: true,
        // `as const` so this widens to SsoProtocol rather than to string: 1.17.1 types the
        // render helper's overrides, and a bare literal no longer fits the field.
        sso_enforced_for_signin_protocol: 'oauth2' as const,
      },
    }

    /** What the `<head>` probe writes: the deployment opted in, and something framed the page. */
    const pretendToBeEmbedded = () => {
      document.documentElement.setAttribute('data-staffos-embedded', '')
    }

    beforeEach(() => {
      document.documentElement.removeAttribute('data-staffos-embedded')
      sessionStorage.clear()
      // The automatic sign-in ends in a navigation, which the shared router mock has no verb for.
      mockUseRouter.mockReturnValue({ replace: mockReplace, push: vi.fn() })
      mockQueryResults(nonInviteQueryResult, nonInviteQueryResult)
    })

    it('shows the form, and waits, on a console somebody opened directly', () => {
      render(<NormalForm />, ssoOffered)

      expect(screen.getByRole('button', { name: 'login.withSSO' })).toBeInTheDocument()
      expect(getUserOAuth2SSOUrl).not.toHaveBeenCalled()
    })

    it('never paints the form it is about to take the user away from', async () => {
      pretendToBeEmbedded()

      render(<NormalForm />, ssoOffered)

      // Not hidden after a beat -- absent from the first render, which is the whole point.
      expect(screen.queryByRole('button', { name: 'login.withSSO' })).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'login.signBtn' })).not.toBeInTheDocument()
      await waitFor(() => expect(getUserOAuth2SSOUrl).toHaveBeenCalled())
    })

    it('leaves the form up when a failed sign-in sent the browser back here', () => {
      pretendToBeEmbedded()
      mockUseSearchParams.mockReturnValue(new URLSearchParams('message=Invalid%20SSO%20state.'))

      render(<NormalForm />, ssoOffered)

      expect(screen.getByRole('button', { name: 'login.withSSO' })).toBeInTheDocument()
      expect(getUserOAuth2SSOUrl).not.toHaveBeenCalled()
    })

    // With portal-access on, SSO is the only way in, so a console opened outside the portal's frame
    // -- a new window, a link, a session that lapsed -- signs in without a click as well.
    const ssoOnly = {
      systemFeatures: {
        ...ssoOffered.systemFeatures,
        enable_email_password_login: false,
        enable_email_code_login: false,
        enable_social_oauth_login: false,
      },
    }

    it('[staffos] 首次登录直接启动一次 SSO，不并发请求工作室资料', async () => {
      const queryClient = createConsoleQueryClient()
      renderWithConsoleQuery(<NormalForm probeProfile={false} />, {
        ...ssoOnly,
        queryClient,
        accountProfile: null,
      })

      await waitFor(() => expect(getUserOAuth2SSOUrl).toHaveBeenCalledTimes(1))
      expect(queryClient.getQueryState(userProfileQueryOptions().queryKey)).toMatchObject({
        fetchStatus: 'idle',
        status: 'pending',
      })
    })

    it('signs in outside a frame when SSO is the only way in', async () => {
      render(<NormalForm />, ssoOnly)

      expect(screen.queryByRole('button', { name: 'login.withSSO' })).not.toBeInTheDocument()
      await waitFor(() => expect(getUserOAuth2SSOUrl).toHaveBeenCalled())
    })

    it('still shows the button when an SSO-only sign-in already failed', () => {
      mockUseSearchParams.mockReturnValue(new URLSearchParams('message=Invalid%20SSO%20state.'))

      render(<NormalForm />, ssoOnly)

      expect(screen.getByRole('button', { name: 'login.withSSO' })).toBeInTheDocument()
      expect(getUserOAuth2SSOUrl).not.toHaveBeenCalled()
    })

    it('stays out of the way where SSO is not offered at all', () => {
      pretendToBeEmbedded()

      render(<NormalForm />)

      expect(screen.getByRole('button', { name: 'login.signBtn' })).toBeInTheDocument()
      expect(getUserOAuth2SSOUrl).not.toHaveBeenCalled()
    })

    // [staffos] `/signin?local=1`: the password form for a local administrator, see
    // staffos/local-admin-signin.
    it('shows only the password form at the local entry when SSO is the only way in', async () => {
      pretendToBeEmbedded()
      mockUseSearchParams.mockReturnValue(new URLSearchParams('local=1'))

      render(<NormalForm />, ssoOnly)

      expect(screen.getByRole('button', { name: 'login.signBtn' })).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'login.withSSO' })).not.toBeInTheDocument()
      // Neither started nor spent: the next load without the parameter still signs in by itself.
      await Promise.resolve()
      expect(getUserOAuth2SSOUrl).not.toHaveBeenCalled()
      expect(sessionStorage.getItem('staffos:sso-auto-attempt')).toBeNull()
    })

    it('changes nothing at the local entry where other methods are offered', () => {
      mockUseSearchParams.mockReturnValue(new URLSearchParams('local=1'))

      render(<NormalForm />, ssoOffered)

      expect(screen.getByRole('button', { name: 'login.withSSO' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'login.signBtn' })).toBeInTheDocument()
    })
  })
})
