import { useState } from 'react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Result } from './api'
import { isNumber, show, title } from './format'

const STEP = 50

function Chart({ result }: { result: Result }) {
  const { type, x, y } = result.chart!
  const key = y[0]
  const data = result.rows.map((row) => ({ label: show(row[x], result.columns[x]), value: row[key] }))
  const name = title(result.columns[key])
  const compact = new Intl.NumberFormat('en-IN', { notation: 'compact', maximumFractionDigits: 1 })
  const tooltip = (
    <Tooltip
      cursor={{ fill: 'var(--soft)', stroke: 'var(--line)' }}
      formatter={(v) => [show(v as number), name]}
      contentStyle={{ background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 6, color: 'var(--ink)' }}
    />
  )
  const axis = { stroke: 'var(--muted)', fontSize: 12, tickLine: false, axisLine: false } as const
  const label = `${name} by ${title(result.columns[x]).toLowerCase()}`
  return (
    <figure className="chart" aria-label={`${type} chart: ${label}`}>
      <figcaption>{label}</figcaption>
      <ResponsiveContainer width="100%" height={type === 'line' ? 240 : Math.max(120, data.length * 34 + 30)}>
        {type === 'line' ? (
          <LineChart data={data} margin={{ left: 0, right: 16, top: 8 }}>
            <CartesianGrid vertical={false} stroke="var(--line)" />
            <XAxis dataKey="label" minTickGap={28} {...axis} />
            <YAxis tickFormatter={(v) => compact.format(v)} width={56} {...axis} />
            {tooltip}
            <Line dataKey="value" stroke="var(--accent)" strokeWidth={2} dot={data.length < 32 ? { r: 3 } : false} isAnimationActive={false} />
          </LineChart>
        ) : (
          <BarChart data={data} layout="vertical" margin={{ left: 0, right: 16 }}>
            <CartesianGrid horizontal={false} stroke="var(--line)" />
            <XAxis type="number" tickFormatter={(v) => compact.format(v)} {...axis} />
            <YAxis type="category" dataKey="label" width={130} interval={0} {...axis} />
            {tooltip}
            <Bar dataKey="value" fill="var(--accent)" radius={[0, 3, 3, 0]} maxBarSize={20} isAnimationActive={false} />
          </BarChart>
        )}
      </ResponsiveContainer>
    </figure>
  )
}

function toCsv(result: Result): string {
  const cell = (v: unknown) => {
    let text = v === null ? '' : String(v)
    // A spreadsheet runs text that starts like a formula, so mark it as plain text.
    if (typeof v === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`
    return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  return [result.columns, ...result.rows].map((row) => row.map(cell).join(',')).join('\r\n')
}

function download(result: Result) {
  const url = URL.createObjectURL(new Blob(['\ufeff', toCsv(result)], { type: 'text/csv' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'nexus-result.csv'
  link.click()
  URL.revokeObjectURL(url)
}

export function ResultView({ result, small = false }: { result: Result; small?: boolean }) {
  const [limit, setLimit] = useState(small ? 6 : 10)
  const { columns, rows } = result

  if (rows.length === 0) return <p className="empty">No rows match. That can be the true answer, or a filter that is too strict.</p>
  if (rows.length === 1 && columns.length === 1)
    return (
      <p className="single">
        <strong>{show(rows[0][0], columns[0])}</strong>
        <span>{title(columns[0])}</span>
      </p>
    )
  const numeric = columns.map((_, i) => rows.some((r) => isNumber(r[i])))
  return (
    <>
      {result.chart && !small && <Chart result={result} />}
      <div className="table" tabIndex={0} role="region" aria-label="Result table">
        <table>
          <thead>
            <tr>{columns.map((c, i) => <th key={i} className={numeric[i] ? 'num' : ''}>{title(c)}</th>)}</tr>
          </thead>
          <tbody>
            {rows.slice(0, limit).map((row, r) => (
              <tr key={r}>
                {row.map((v, i) => <td key={i} className={numeric[i] ? 'num' : ''}>{show(v, columns[i])}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="below">
        <span>
          {rows.length > limit ? `First ${limit} of ` : ''}
          {show(rows.length)}{result.truncated ? '+' : ''} {rows.length === 1 ? 'row' : 'rows'}
          {result.truncated && '. The result was longer and was cut here'}
        </span>
        {rows.length > limit && <button className="link" onClick={() => setLimit(limit + STEP)}>Show more</button>}
        {!small && <button className="link" onClick={() => download(result)}>Download CSV</button>}
      </p>
    </>
  )
}
