'use client'

import type { SsoProtocol } from '@dify/contracts/api/console/system-features/types.gen'
import { zSsoProtocol } from '@dify/contracts/api/console/system-features/zod.gen'
import { Button } from '@langgenius/dify-ui/button'
import { ORPCError } from '@orpc/client'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { reportRequestError } from '@/app/query-error-toast'
import { useRouter, useSearchParams } from '@/next/navigation'
import { consoleClient } from '@/service/console'

type SSOAuthProps = {
  protocol: SsoProtocol
  /**
   * [staffos] injection point -- see docs/staffos/injection-points.md
   *
   * Press this button once on mount, without waiting for anybody to click it. Set by the console
   * sign-in page for a user the page framing it has already signed in; whether that is the case
   * is decided in staffos/sso-auto-signin, before this component is rendered at all.
   *
   * Off by default, and left off by the webapp sign-in page, which renders this component too: a
   * framed webapp is upstream's own feature and the page around it says nothing about who is
   * watching.
   */
  autoStart?: boolean
}

// A server message is more specific than the generic SSO failure.
const hasServerErrorMessage = (error: unknown) =>
  error instanceof ORPCError &&
  error.status !== 401 &&
  ((typeof error.data?.message === 'string' && !!error.data.message) ||
    (typeof error.data?.error === 'string' && !!error.data.error))

const SSOAuth = ({ protocol, autoStart = false }: SSOAuthProps) => {
  const router = useRouter()
  const { t } = useTranslation(['login'])
  const searchParams = useSearchParams()
  const invite_token = decodeURIComponent(searchParams.get('invite_token') || '')
  const autoStartedRef = useRef(false)
  const buttonRef = useRef<HTMLButtonElement>(null)

  const [isLoading, setIsLoading] = useState(false)

  const handleSSOError = (error: unknown) => {
    if (hasServerErrorMessage(error)) {
      reportRequestError(error)
      return
    }
    toast.error(t(($) => $['error.ssoFailed'], { ns: 'login' }))
  }

  const handleSSOLogin = () => {
    const ssoInput = invite_token ? { query: { invite_token } } : undefined
    setIsLoading(true)
    if (protocol === zSsoProtocol.enum.saml) {
      consoleClient.enterprise.consoleSso
        .samlLogin(ssoInput)
        .then((res) => {
          router.push(res.url)
        })
        .catch(handleSSOError)
        .finally(() => {
          setIsLoading(false)
        })
    } else if (protocol === zSsoProtocol.enum.oidc) {
      consoleClient.enterprise.consoleSso
        .oidcLogin(ssoInput)
        .then((res) => {
          document.cookie = `user-oidc-state=${res.state};Path=/`
          router.push(res.url)
        })
        .catch(handleSSOError)
        .finally(() => {
          setIsLoading(false)
        })
    } else if (protocol === zSsoProtocol.enum.oauth2) {
      consoleClient.enterprise.consoleSso
        .oAuth2Login(ssoInput)
        .then((res) => {
          document.cookie = `user-oauth2-state=${res.state};Path=/`
          router.push(res.url)
        })
        .catch(handleSSOError)
        .finally(() => {
          setIsLoading(false)
        })
    } else {
      toast.error(t(($) => $['error.invalidSSOProtocol'], { ns: 'login' }))
      setIsLoading(false)
    }
  }

  // [staffos] injection point -- see docs/staffos/injection-points.md
  // The click, made for a user the framing page already signed in -- and made by pressing the
  // button, so the automatic path is the deliberate one and cannot drift from it. The ref holds
  // it to a single press across re-renders.
  useEffect(() => {
    if (!autoStart || autoStartedRef.current) return

    autoStartedRef.current = true
    buttonRef.current?.click()
  }, [autoStart])

  return (
    <Button
      ref={buttonRef}
      tabIndex={0}
      onClick={() => {
        handleSSOLogin()
      }}
      disabled={isLoading}
      className="w-full"
    >
      <span
        aria-hidden
        className="i-custom-vender-solid-security-lock-01 size-5 text-text-accent-light-mode-only"
      />
      <span className="truncate">{t(($) => $.withSSO, { ns: 'login' })}</span>
    </Button>
  )
}

export default SSOAuth
