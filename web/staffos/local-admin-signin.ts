/**
 * [staffos] The password form for local administrators, at `/signin?local=1`.
 *
 * With portal-access on, the sign-in page offers SSO and nothing else, and signs the user in by
 * itself (see `sso-auto-signin`). That is right for every portal user and leaves no way in for the
 * one person who needs the console when the integration is what is broken: the deployment's own
 * administrator, a local account with a password and no portal identity. The backend still lets
 * such accounts in -- workspace owners and admins no gateway user is linked to, see
 * `api/staffos/portal_access/local_admin.py` -- so the page only needs a door to the form.
 *
 * The door is an address, not a button: a portal user never sees it, and the page they get is
 * exactly the one they got before. It opens only where SSO is the only way in, which is how the
 * page knows portal-access is on; anywhere else the ordinary form is already there and the
 * parameter changes nothing. Whether the account may actually sign in is the backend's call --
 * this decides what is drawn, not who gets through.
 */

/** The query parameter, and its value, that ask for the form. */
export const LOCAL_ADMIN_SIGNIN_PARAM = 'local'

type LocalAdminSigninOptions = {
  /** No password, email code or social sign-in is offered: the page would show SSO alone. */
  ssoIsTheOnlyMethod: boolean
  /** The sign-in page's query string. */
  searchParams: Pick<URLSearchParams, 'get'>
}

export const wantsLocalAdminSignin = ({
  ssoIsTheOnlyMethod,
  searchParams,
}: LocalAdminSigninOptions): boolean =>
  ssoIsTheOnlyMethod && searchParams.get(LOCAL_ADMIN_SIGNIN_PARAM) === '1'
