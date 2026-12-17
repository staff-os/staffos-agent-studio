import { afterEach, describe, expect, it } from 'vite-plus/test'
import { claimAutomaticSsoSignin } from '../sso-auto-signin'

/** What the `<head>` probe writes when the deployment opted in and something framed the page. */
const pretendToBeEmbedded = () => {
  document.documentElement.setAttribute('data-staffos-embedded', '')
}

describe('automatic SSO sign-in', () => {
  afterEach(() => {
    document.documentElement.removeAttribute('data-staffos-embedded')
    sessionStorage.clear()
  })

  it('leaves a console somebody opened directly to its button', () => {
    expect(claimAutomaticSsoSignin()).toBe(false)
  })

  it('signs in for a user the framing page already signed in', () => {
    pretendToBeEmbedded()

    expect(claimAutomaticSsoSignin()).toBe(true)
  })

  it('signs in outside a frame when SSO is the only way in', () => {
    expect(claimAutomaticSsoSignin({ ssoIsTheOnlyMethod: true })).toBe(true)
  })

  it('keeps the loop guards when SSO is the only way in', () => {
    expect(claimAutomaticSsoSignin({ ssoIsTheOnlyMethod: true, failureMessage: 'x' })).toBe(false)
    expect(claimAutomaticSsoSignin({ ssoIsTheOnlyMethod: true, inviteToken: 'abc' })).toBe(false)
    expect(claimAutomaticSsoSignin({ ssoIsTheOnlyMethod: true })).toBe(true)
    // The cooldown: a bounce with no message does not start a second round.
    expect(claimAutomaticSsoSignin({ ssoIsTheOnlyMethod: true })).toBe(false)
  })

  it('does not start again on the page a failure sent the browser back to', () => {
    pretendToBeEmbedded()

    // Every failure in controllers/staffos_sso ends at /signin?message=...
    expect(claimAutomaticSsoSignin({ failureMessage: 'Invalid SSO state.' })).toBe(false)
  })

  it('leaves an invitation to the person it names', () => {
    pretendToBeEmbedded()

    expect(claimAutomaticSsoSignin({ inviteToken: 'abc' })).toBe(false)
  })

  it('reads the string an absent invite token actually arrives as', () => {
    pretendToBeEmbedded()

    // `decodeURIComponent(searchParams.get('invite_token') || '')` upstream, and the sign-in page
    // treats the literal 'null' as no invitation too.
    expect(claimAutomaticSsoSignin({ inviteToken: '' })).toBe(true)
    sessionStorage.clear()
    expect(claimAutomaticSsoSignin({ inviteToken: 'null' })).toBe(true)
  })

  describe('the cooldown, for a bounce that carries no message', () => {
    it('refuses a second attempt straight after the first', () => {
      pretendToBeEmbedded()

      expect(claimAutomaticSsoSignin({ now: 1_000 })).toBe(true)
      expect(claimAutomaticSsoSignin({ now: 2_000 })).toBe(false)
      expect(claimAutomaticSsoSignin({ now: 60_000 })).toBe(false)
    })

    it('expires, so a session that ends under a working user signs itself back in', () => {
      pretendToBeEmbedded()

      expect(claimAutomaticSsoSignin({ now: 1_000 })).toBe(true)
      expect(claimAutomaticSsoSignin({ now: 1_000 + 60_000 })).toBe(true)
    })

    it('ends at a bounce that reported itself, so signing in to the portal is enough', () => {
      pretendToBeEmbedded()

      // The portal session lapsed overnight: the attempt fails and says so.
      expect(claimAutomaticSsoSignin({ now: 1_000 })).toBe(true)
      expect(claimAutomaticSsoSignin({ now: 2_000, failureMessage: '用户未登录' })).toBe(false)
      // Seconds later the user has signed in to the portal, which loads the console again.
      expect(claimAutomaticSsoSignin({ now: 11_000 })).toBe(true)
      // A bounce after that which says nothing is still held off.
      expect(claimAutomaticSsoSignin({ now: 12_000 })).toBe(false)
    })

    it('is not held open by a clock that went backwards', () => {
      pretendToBeEmbedded()

      expect(claimAutomaticSsoSignin({ now: 10_000 })).toBe(true)
      expect(claimAutomaticSsoSignin({ now: 5_000 })).toBe(true)
    })

    it('allows the attempt when storage refuses to answer', () => {
      pretendToBeEmbedded()
      const getItem = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
        throw new Error('access denied')
      })
      const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
        throw new Error('access denied')
      })

      // The message guard still covers every failure this console's SSO controller produces.
      expect(claimAutomaticSsoSignin()).toBe(true)

      getItem.mockRestore()
      setItem.mockRestore()
    })
  })
})
