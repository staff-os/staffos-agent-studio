import { isEmbeddedDocument } from './embedded'

/**
 * [staffos] Signing in without being asked, when the portal already asked.
 *
 * The embedding portal frames this console and hands users a functional page. The user reached that
 * page by signing in to the portal, so by the time the console's sign-in page appears inside the
 * frame, the question it is asking has an answer -- the gateway session is right there in the
 * cookie jar, and the SSO button does nothing but go and fetch it. Single sign-on that still
 * needs a click is single sign-on the user can see.
 *
 * The same holds outside the frame whenever SSO is the only way in -- with portal-access on,
 * password, email code and social sign-in are all off, so the page would show one button and
 * nothing else. A user who opens the console from the portal in a new window, follows a link to
 * it, or lands back here after their session lapsed, would be made to press a button whose only
 * possible outcome is the one this page already knows. Integration is meant to be seamless from
 * the portal to the console; a page that waits for that click is not.
 *
 * So on the console sign-in page, inside a frame or when SSO is the only method, the click is
 * made for them -- by pressing the button, not by calling into it. There is no second
 * implementation of the redirect that could drift from the one a person's click runs.
 *
 * The page asks this while rendering, not from an effect, and shows a spinner in place of the
 * form when the answer is yes. An effect runs after the paint, and a form that appears for a
 * moment and is then taken away is the thing being fixed, not a smaller version of it.
 *
 * ## The thing this has to not do
 *
 * Loop. An automatic sign-in that fails lands the browser back on the sign-in page, which is
 * where the automatic sign-in starts -- and a page that redirects itself forever shows the user
 * nothing at all, not even the form they could have used instead. Two guards, in order of how
 * much they are trusted:
 *
 * 1. 查询串中的 `message` 表示 SSO 失败后返回本页，应停止自动重试。
 *    配置了门户登录地址时，会话失效改由后端桥接页前往门户，同时清除冷却记录；
 *    其他错误仍回到 `/signin?message=...`。
 * 2. One attempt per tab per cooldown, recorded in `sessionStorage`. This covers a bounce that
 *    carries no message -- a portal that takes the browser to its own login page and sends it
 *    back without a session -- and it expires, so a console left open for an afternoon still
 *    signs itself back in when its session ends rather than showing a button forever.
 *
 * A bounce that does carry a message ends the cooldown it started. Guard 1 has already stopped
 * that loop, and the attempt it recorded has nothing left to hold off -- while holding it would
 * cost the one load that matters most. Inside the portal the usual failure is a portal session
 * that lapsed overnight: the console's first request finds it gone, the automatic attempt fails
 * with "not signed in", and the user signs in to the portal seconds later. The portal then loads
 * the console again, and that load must try, not wait out a minute behind a button.
 *
 * Storage that refuses to answer is treated as an empty record, which allows the attempt: guard
 * 1 still covers every failure this console's own SSO controller can produce, and refusing to
 * try would break the feature for everyone whose browser is merely strict about storage.
 *
 * The cooldown covers one more case, which is not a loop: a request for the SSO URL that fails
 * outright leaves the page on its spinner, under upstream's error toast, with no form behind it.
 * The next load is inside the cooldown, so it shows the form and the button.
 */

/** Where the last automatic attempt is recorded. Per tab, which is the scope of one sign-in. */
const ATTEMPT_KEY = 'staffos:sso-auto-attempt'

/**
 * How long one automatic attempt speaks for the ones after it.
 *
 * Long enough to cover a bounce, which is one gateway round trip and lands within seconds. Short
 * enough that it is not still in force when a session expires under a user who is working, which
 * is the case this feature exists for.
 */
const COOLDOWN_MS = 60_000

const readLastAttempt = (): number => {
  try {
    return Number(sessionStorage.getItem(ATTEMPT_KEY)) || 0
  } catch {
    return 0
  }
}

const recordAttempt = (at: number) => {
  try {
    sessionStorage.setItem(ATTEMPT_KEY, String(at))
  } catch {
    // A browser that will not remember this still gets guard 1, which is the one that fires.
  }
}

const forgetAttempt = () => {
  try {
    sessionStorage.removeItem(ATTEMPT_KEY)
  } catch {
    // Nothing was remembered either, then.
  }
}

type AutomaticSsoSigninOptions = {
  /**
   * No password, email code or social sign-in is offered, so the SSO button is the page. Outside
   * a frame this is what allows the automatic attempt; inside one it is allowed regardless.
   */
  ssoIsTheOnlyMethod?: boolean
  /** `message` from the query string: set by every failure path in the SSO controller. */
  failureMessage?: string | null
  /** `invite_token` from the query string: an invitation names an account, so it is the user's. */
  inviteToken?: string | null
  /** When the attempt is being considered. Injected so the cooldown is testable. */
  now?: number
}

/**
 * Take the one automatic sign-in this tab is allowed right now, or answer that it has none.
 *
 * Deciding and recording are the same call on purpose: a caller that could ask without claiming
 * would eventually ask twice.
 */
export const claimAutomaticSsoSignin = ({
  ssoIsTheOnlyMethod = false,
  failureMessage,
  inviteToken,
  now = Date.now(),
}: AutomaticSsoSigninOptions = {}): boolean => {
  if (!ssoIsTheOnlyMethod && !isEmbeddedDocument()) return false
  // The bounce. Whatever went wrong, it went wrong on the way back from here -- and having said
  // so, it no longer needs the cooldown to stop it: the next load without a message may try.
  if (failureMessage) {
    forgetAttempt()
    return false
  }
  // An invitation is addressed to an email, which may not be the identity the gateway would
  // hand over. Let the person read who they are joining as.
  if (inviteToken && inviteToken !== 'null') return false

  const last = readLastAttempt()
  if (last && now - last < COOLDOWN_MS && now >= last) return false

  recordAttempt(now)
  return true
}
