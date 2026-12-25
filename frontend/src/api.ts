export type Cell = string | number | boolean | null

export interface Result {
  columns: string[]
  rows: Cell[][]
  truncated: boolean
  ms: number
  chart: { type: 'line' | 'bar'; x: number; y: number[] } | null
}

export interface Reading {
  sql: string
  votes: number
  explains: Record<string, string[]>
  differs_in?: string[]
  result: Result
}

export interface Answer {
  status: 'agreed' | 'unsure' | 'failed' | 'confirmed'
  question: string
  readings: Reading[]
  tries: number
  tables: string[]
  message: string
  /** The second look: which reading it chose, 1-based, or 0 for none of them. */
  review: { picked: number; reason: string } | null
}

export type Progress =
  | { step: 'tables'; tables: string[]; of: number }
  | { step: 'attempt'; done: number; ok: boolean; problems: string[] }
  | { step: 'more' }
  | { step: 'review' }

export interface Status {
  model: string | null
  needs_password: boolean
  uploads: boolean
}

export interface DatabaseInfo {
  name: string
  engine: string
  tables: number
  uploaded: boolean
}

export interface Details {
  name: string
  engine: string
  starters: string[]
  tables: {
    name: string
    rows: number | null
    columns: { name: string; type: string; pk: boolean; values: string[] }[]
    links: { column: string; to: string }[]
  }[]
}

export interface Past {
  id: number
  question: string
  status: Answer['status']
  sql: string | null
  votes: number
  attempts: number
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

let password = sessionStorage.getItem('nexus-password') ?? ''

export function setPassword(value: string) {
  password = value
  sessionStorage.setItem('nexus-password', value)
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      headers: { ...init.headers, ...(password ? { Authorization: `Bearer ${password}` } : {}) },
    })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw new ApiError(0, 'The Nexus server did not answer. Check that it is running.')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = typeof body?.detail === 'string' ? body.detail : `The server answered with error ${response.status}.`
    throw new ApiError(response.status, detail)
  }
  return response
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

const at = (database: string) => `/databases/${encodeURIComponent(database)}`

export const getStatus = async (): Promise<Status> => (await send('/status')).json()

export const getDatabases = async (): Promise<{ databases: DatabaseInfo[]; problems: Record<string, string> }> =>
  (await send('/databases')).json()

export const getDetails = async (database: string): Promise<Details> => (await send(at(database))).json()

export const getHistory = async (database: string): Promise<Past[]> => (await send(`${at(database)}/history`)).json()

export const runSql = async (database: string, sql: string): Promise<Reading> =>
  (await send(`${at(database)}/run`, json({ sql }))).json()

export const confirmReading = (database: string, question: string, sql: string) =>
  send(`${at(database)}/confirm`, json({ question, sql }))

export const unconfirmReading = (database: string, question: string) =>
  send(`${at(database)}/unconfirm`, json({ question }))

export async function uploadFile(file: File): Promise<string> {
  const form = new FormData()
  form.append('file', file)
  return (await (await send('/databases', { method: 'POST', body: form })).json()).name
}

export async function askQuestion(
  database: string,
  question: string,
  previous: { question: string; sql: string } | undefined,
  onProgress: (p: Progress) => void,
  signal: AbortSignal,
): Promise<Answer> {
  const response = await send(`${at(database)}/ask`, { ...json({ question, previous }), signal })
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += value
    const events = buffer.split('\n\n')
    buffer = events.pop()!
    for (const text of events) {
      const event = JSON.parse(text.slice('data: '.length))
      if (event.type === 'progress') onProgress(event)
      else if (event.type === 'answer') return event
      else throw new ApiError(0, event.message)
    }
  }
  throw new ApiError(0, 'The answer was cut off. Please ask again.')
}
