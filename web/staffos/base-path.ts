/**
 * [staffos] The prefix this console is mounted at, applied to the assets the container ships.
 *
 * Next.js prepends `basePath` to its own routes and its own bundled assets, and to nothing else.
 * Anything named by a URL we write -- a logo in an `<img src>`, an icon URL stored on a row --
 * has to carry the prefix itself, or it 404s on a sub-path deployment and renders perfectly on
 * a root one, which is why this keeps being found late.
 *
 * ## Why it is read on every call
 *
 * Not hoisted to a module-level constant. Next.js builds a client bundle's environment from the
 * literal occurrences of `process.env.X` it can see in the source, so a value read through a
 * dynamic index is `undefined` inside one -- including while that bundle is being server-rendered.
 * A constant evaluated at module load also freezes whatever was available at import time, which
 * on the client is before the body dataset is guaranteed to be there. Both failures look the same:
 * the prefix silently comes out empty and the asset 404s. Reading per call costs a property
 * lookup and cannot go stale.
 */

const currentBasePath = () =>
  (typeof window === 'undefined'
    ? process.env.NEXT_PUBLIC_BASE_PATH
    : document.documentElement.dataset.basePath) ?? ''

/**
 * Put the base path in front of a root-relative path, once.
 *
 * Idempotent, because this is applied both to paths written in this source and to values an
 * operator typed or a row already holds; one that already carries the prefix must not come out
 * doubled. A root deployment has no prefix and gets the path back unchanged.
 */
export const withBasePath = (path: string) => {
  const basePath = currentBasePath()

  if (!basePath) return path
  if (path === basePath || path.startsWith(`${basePath}/`)) return path

  return `${basePath}${path}`
}
