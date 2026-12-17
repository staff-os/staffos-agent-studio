'use client'

import type { WebAppLoginRedirect } from '@/app/(webapp)/webapp-signin/login-redirect'
import { Button } from '@langgenius/dify-ui/button'
import { useTranslation } from 'react-i18next'
import { navigateAfterWebAppLogin } from '@/app/(webapp)/webapp-signin/login-redirect'
import { useRouter } from '@/next/navigation'
import { basePath } from '@/utils/var'

/**
 * [staffos] What a web app's sign-in page says when portal-access holds web apps to the portal.
 *
 * Upstream's page reads "web app sign-in is disabled" whenever Dify Enterprise's web app auth is
 * off, which it always is here. With `STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED`, though, the backend
 * sends people to this page whenever an App needs a portal session they do not have
 * (`web_sso_auth_required`, see `api/staffos/portal_access/webapp.py`). There is nothing to sign in
 * to on this page -- the portal sets the session -- so it says that, and offers to go back to the
 * App once they have signed in there. Whether to show it at all: `./webapp-portal-gate`.
 *
 * Going back, not reloading: the App's own page asks the backend afresh and lands on the right
 * answer -- open, still signed out (back here), or turned away with the reason. It goes back the
 * way upstream does after a successful sign-in on this page (`navigateAfterWebAppLogin`), which
 * knows about base paths and environment addresses.
 */
export function WebAppPortalSigninNotice({
  loginRedirect,
}: {
  loginRedirect: WebAppLoginRedirect
}) {
  const { t } = useTranslation(['app', 'common'])
  const router = useRouter()
  return (
    <div className="flex h-full flex-col items-center justify-center gap-y-4 px-6 text-center">
      <h1 className="system-xl-semibold text-text-primary">
        {t(($) => $['staffos.portalAccess.webapp.signin.title'], { ns: 'common' })}
      </h1>
      <p className="max-w-100 system-sm-regular text-text-tertiary">
        {t(($) => $['staffos.portalAccess.webapp.signin.description'], { ns: 'common' })}
      </p>
      <Button
        variant="primary"
        onClick={() => navigateAfterWebAppLogin(loginRedirect, router.replace, basePath)}
      >
        {t(($) => $['staffos.portalAccess.webapp.signin.retry'], { ns: 'common' })}
      </Button>
    </div>
  )
}
