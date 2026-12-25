import type { Cell } from './api'

const number = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 })

export const isNumber = (v: Cell): v is number => typeof v === 'number'

/** Ids and years are numbers, but 2,026 and 1,00,234 would be wrong for them. */
export function show(value: Cell, column = ''): string {
  if (value === null) return '–'
  if (isNumber(value)) return /(^|_| )(id|year|code|no)$/i.test(column) ? String(value) : number.format(value)
  return String(value)
}

export const title = (column: string) => {
  const text = column.replace(/_/g, ' ').trim()
  return text.charAt(0).toUpperCase() + text.slice(1)
}
