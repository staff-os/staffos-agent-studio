import { describe, expect, it } from 'vite-plus/test'
import { wantsLocalAdminSignin } from '../local-admin-signin'

const params = (query: string) => new URLSearchParams(query)

describe('wantsLocalAdminSignin', () => {
  it('opens the form at ?local=1 where SSO is the only way in', () => {
    expect(
      wantsLocalAdminSignin({ ssoIsTheOnlyMethod: true, searchParams: params('local=1') }),
    ).toBe(true)
  })

  it('keeps the portal user page without the parameter', () => {
    expect(wantsLocalAdminSignin({ ssoIsTheOnlyMethod: true, searchParams: params('') })).toBe(
      false,
    )
    expect(
      wantsLocalAdminSignin({ ssoIsTheOnlyMethod: true, searchParams: params('local=true') }),
    ).toBe(false)
  })

  it('changes nothing where other methods are already offered', () => {
    expect(
      wantsLocalAdminSignin({ ssoIsTheOnlyMethod: false, searchParams: params('local=1') }),
    ).toBe(false)
  })
})
