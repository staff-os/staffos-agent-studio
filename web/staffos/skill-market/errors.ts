import { useTranslation } from 'react-i18next'
import { knownMarketError } from './api'

/** The message for a failed market call: its own for the codes that have one, else the generic one. */
export function useMarketErrorText() {
  const { t } = useTranslation(['common'])
  return (error: unknown) => {
    const code = knownMarketError(error)
    return code
      ? t(($) => $[`staffos.skillMarket.errors.${code}`])
      : t(($) => $['staffos.skillMarket.errors.failed'])
  }
}
