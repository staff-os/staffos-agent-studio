'use client'

import { cn } from '@langgenius/dify-ui/cn'
import { useTranslation } from 'react-i18next'
import './style.css'

type ILoadingProps = Readonly<{
  type?: 'area' | 'app'
  className?: string
}>

const Loading = (props?: ILoadingProps) => {
  const { type = 'area', className } = props || {}
  const { t } = useTranslation(['app', 'appApi'])

  return (
    <div
      className={cn(
        'flex w-full items-center justify-center',
        type === 'app' && 'h-full',
        className,
      )}
      role="status"
      aria-live="polite"
      aria-label={t(($) => $.loading, { ns: 'appApi' })}
    >
      {/* [staffos] injection point -- see docs/staffos/injection-points.md */}
      <svg
        width="24"
        height="24"
        viewBox="0 0 24 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className="spin-animation"
      >
        <circle
          cx="12"
          cy="12"
          r="9"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          opacity="0.15"
        />
        <path
          d="M12 3a9 9 0 0 1 6.36 2.64"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          className="spin-track"
          pathLength="100"
          strokeDasharray="30 70"
        />
      </svg>
    </div>
  )
}

export default Loading
