'use client'

import type { Trends } from './api'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { niceCeiling, useOpsLabels } from './labels'

/**
 * [staffos] The two charts on the operations overview, drawn as plain SVG.
 *
 * Not upstream's echarts wrappers: those are built around one app's statistics endpoints, and a
 * dependency on their props would put this page on the list of things an upstream refactor can
 * break. A stacked bar, a line and a sparkline are a few dozen lines each.
 *
 * Colours come from the theme's CSS variables so both themes and the enterprise skin apply.
 */

const ACCENT = 'var(--color-text-accent)'
const DESTRUCTIVE = 'var(--color-text-destructive)'
const WARNING = 'var(--color-text-warning)'
const GRID = 'var(--color-divider-subtle)'
const MUTED = 'var(--color-text-tertiary)'

const W = 760
const H = 220
const LEFT = 44
const RIGHT = 40
const TOP = 12
const BOTTOM = 26

export function TrendChart({ trends }: { trends: Trends }) {
  const { t } = useTranslation(['app', 'common'])
  const labels = useOpsLabels()
  const [hover, setHover] = useState<number | null>(null)
  const points = trends.points
  const plotW = W - LEFT - RIGHT
  const plotH = H - TOP - BOTTOM
  const yMax = niceCeiling(Math.max(...points.map((point) => point.runs), 0))
  const pMax = niceCeiling(Math.max(...points.map((point) => point.p95 ?? 0), 0))
  const slot = plotW / Math.max(points.length, 1)
  const barW = Math.max(2, slot * 0.62)
  const y = (value: number) => TOP + plotH - (value / yMax) * plotH
  const py = (value: number) => TOP + plotH - (value / pMax) * plotH
  const labelEvery = Math.ceil(points.length / 8)
  const tickLabel = (epoch: number) =>
    trends.granularity === 'hour' ? labels.clock(epoch) : labels.day(epoch)
  const line = points
    .map((point, index) =>
      point.p95 === null ? null : `${LEFT + index * slot + slot / 2},${py(point.p95)}`,
    )
    .filter(Boolean)
  const hovered = hover === null ? null : points[hover]
  const empty = points.every((point) => point.runs === 0)

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div className="flex flex-wrap gap-4 system-xs-regular text-text-tertiary">
        <Legend
          color={ACCENT}
          label={t(($) => $['staffos.ops.trend.succeeded'], { ns: 'common' })}
        />
        <Legend
          color={DESTRUCTIVE}
          label={t(($) => $['staffos.ops.trend.failed'], { ns: 'common' })}
        />
        <Legend
          color={WARNING}
          line
          label={t(($) => $['staffos.ops.trend.p95'], { ns: 'common' })}
        />
        {hovered ? (
          <span className="ms-auto text-text-secondary tabular-nums">
            {tickLabel(hovered.t)} · {labels.number(hovered.runs)} ·{' '}
            {labels.percent(hovered.success_rate)} · P95 {labels.seconds(hovered.p95)}
          </span>
        ) : null}
      </div>
      <div className="relative">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="h-auto w-full"
          role="img"
          aria-label={t(($) => $['staffos.ops.trend.title'], { ns: 'common' })}
          onMouseLeave={() => setHover(null)}
        >
          {[0, 0.5, 1].map((fraction) => (
            <g key={fraction}>
              <line
                x1={LEFT}
                x2={W - RIGHT}
                y1={y(yMax * fraction)}
                y2={y(yMax * fraction)}
                stroke={GRID}
              />
              <text
                x={LEFT - 6}
                y={y(yMax * fraction) + 4}
                textAnchor="end"
                fontSize="11"
                fill={MUTED}
              >
                {labels.compact(yMax * fraction)}
              </text>
              <text x={W - RIGHT + 6} y={py(pMax * fraction) + 4} fontSize="11" fill={MUTED}>
                {labels.seconds(pMax * fraction)}
              </text>
            </g>
          ))}
          {points.map((point, index) => {
            const x = LEFT + index * slot + (slot - barW) / 2
            const okH = (Math.max(point.runs - point.failed, 0) / yMax) * plotH
            const failH = (point.failed / yMax) * plotH
            return (
              <g key={point.t} onMouseEnter={() => setHover(index)}>
                <rect
                  x={LEFT + index * slot}
                  y={TOP}
                  width={slot}
                  height={plotH}
                  fill="transparent"
                />
                <rect
                  x={x}
                  y={TOP + plotH - okH}
                  width={barW}
                  height={okH}
                  fill={ACCENT}
                  opacity={hover === null || hover === index ? 0.85 : 0.45}
                />
                <rect
                  x={x}
                  y={TOP + plotH - okH - failH}
                  width={barW}
                  height={failH}
                  fill={DESTRUCTIVE}
                />
                {index % labelEvery === 0 ? (
                  <text x={x + barW / 2} y={H - 8} textAnchor="middle" fontSize="11" fill={MUTED}>
                    {tickLabel(point.t)}
                  </text>
                ) : null}
              </g>
            )
          })}
          {line.length > 1 ? (
            <polyline
              points={line.join(' ')}
              fill="none"
              stroke={WARNING}
              strokeWidth="2"
              strokeLinejoin="round"
            />
          ) : null}
        </svg>
        {empty ? (
          <p className="pointer-events-none absolute inset-0 flex items-center justify-center system-sm-regular text-text-tertiary">
            {t(($) => $['staffos.ops.trend.empty'], { ns: 'common' })}
          </p>
        ) : null}
      </div>
    </div>
  )
}

function Legend({ color, label, line }: { color: string; label: string; line?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span
        className={line ? 'h-0.5 w-3 rounded-full' : 'size-2.5 rounded-xs'}
        style={{ background: color }}
      />
      {label}
    </span>
  )
}

export function Sparkline({ values, tone }: { values: number[]; tone: 'accent' | 'destructive' }) {
  const width = 112
  const height = 24
  const pad = 2
  const max = Math.max(1, ...values)
  const color = tone === 'destructive' ? DESTRUCTIVE : ACCENT
  const coords = values.map((value, index): [number, number] => [
    pad + (index * (width - 2 * pad)) / Math.max(values.length - 1, 1),
    height - pad - (value / max) * (height - 2 * pad),
  ])
  const path = coords.map(([x, yValue]) => `${x.toFixed(1)},${yValue.toFixed(1)}`).join(' L')
  const last = coords.at(-1)

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden>
      <path
        d={`M${path} L${width - pad},${height - pad} L${pad},${height - pad} Z`}
        fill={color}
        opacity={0.12}
      />
      <path d={`M${path}`} fill="none" stroke={color} strokeWidth="1.4" strokeLinejoin="round" />
      {last ? <circle cx={last[0]} cy={last[1]} r="2" fill={color} /> : null}
    </svg>
  )
}
