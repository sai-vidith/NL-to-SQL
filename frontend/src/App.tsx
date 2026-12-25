import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError, askQuestion, getDatabases, getDetails, getHistory, getStatus, setPassword,
  type Answer, type DatabaseInfo, type Details, type Past, type Progress, type Status,
} from './api'
import { AnswerView } from './AnswerView'
import { Sidebar } from './Sidebar'

interface Turn {
  id: number
  question: string
  followsOn: boolean
  progress: Progress[]
  answer?: Answer
  settledSql?: string
  error?: string
}

function Working({ progress }: { progress: Progress[] }) {
  const attempts = progress.filter((p) => p.step === 'attempt')
  const more = progress.some((p) => p.step === 'more')
  const review = progress.some((p) => p.step === 'review')
  const fixed = attempts.filter((a) => a.problems.length > 0).length
  return (
    <div className="working" role="status">
      <span className="dots" aria-hidden="true">
        {Array.from({ length: more ? 5 : 3 }, (_, i) => <i key={i} className={i < attempts.length ? 'on' : 'wait'} />)}
      </span>
      {review ? 'Checking the answer against your question.' : more ? 'The first versions did not agree, so it is writing more.' : 'Writing the query a few times to compare the answers.'}
      {fixed > 0 && !review && ` ${fixed} had to be corrected.`}
    </div>
  )
}

function SignIn({ onDone }: { onDone: () => void }) {
  const [value, setValue] = useState('')
  const [wrong, setWrong] = useState(false)
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setPassword(value)
    try {
      await getDatabases()
      onDone()
    } catch {
      setWrong(true)
    }
  }
  return (
    <form className="signin" onSubmit={submit}>
      <h1>Nexus</h1>
      <label className="field">
        Password
        <input type="password" autoComplete="current-password" value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
      </label>
      {wrong && <p className="error" role="alert">That password is not right.</p>}
      <button>Open</button>
    </form>
  )
}

export default function App() {
  const [status, setStatus] = useState<Status | null>(null)
  const [locked, setLocked] = useState(false)
  const [fatal, setFatal] = useState('')
  const [databases, setDatabases] = useState<DatabaseInfo[]>([])
  const [problems, setProblems] = useState<Record<string, string>>({})
  const [current, setCurrent] = useState('')
  const [details, setDetails] = useState<Details | null>(null)
  const [history, setHistory] = useState<Past[]>([])
  const [turns, setTurns] = useState<Turn[]>([])
  const [question, setQuestion] = useState('')
  const [menu, setMenu] = useState(false)
  const running = useRef<AbortController | null>(null)
  const nextId = useRef(1)
  const newest = useRef<HTMLElement>(null)
  const [detached, setDetached] = useState(0) // the turn the user chose not to follow on from

  const open = useCallback(async (name?: string) => {
    try {
      setStatus(await getStatus())
      const list = await getDatabases()
      setDatabases(list.databases)
      setProblems(list.problems)
      const target = name ?? list.databases[0]?.name
      if (!target) return
      running.current?.abort()
      setCurrent(target)
      setTurns([])
      setDetails(null)
      setMenu(false)
      const [d, h] = await Promise.all([getDetails(target), getHistory(target)])
      setDetails(d)
      setHistory(h)
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setLocked(true)
      else setFatal((e as Error).message)
    }
  }, [])

  useEffect(() => {
    void open()
    return () => running.current?.abort()
  }, [open])

  const busy = turns.some((t) => !t.answer && !t.error)
  useEffect(() => {
    newest.current?.scrollIntoView({ block: 'start' })
  }, [turns.length])

  const change = (id: number, update: (t: Turn) => Partial<Turn>) =>
    setTurns((all) => all.map((t) => (t.id === id ? { ...t, ...update(t) } : t)))

  const settled = turns.findLast((t) => t.settledSql)
  const last = settled && settled.id !== detached ? settled : undefined

  const ask = async (text: string) => {
    const asked = text.trim()
    if (asked.length < 3 || busy) return
    const previous = last && { question: last.question, sql: last.settledSql! }
    const id = nextId.current++
    const controller = new AbortController()
    running.current = controller
    setTurns((all) => [...all, { id, question: asked, followsOn: Boolean(previous), progress: [] }])
    setQuestion('')
    setMenu(false)
    try {
      const answer = await askQuestion(
        current, asked, previous,
        (p) => change(id, (t) => ({ progress: [...t.progress, p] })),
        controller.signal,
      )
      const sure = answer.status === 'agreed' || answer.status === 'confirmed'
      change(id, () => ({ answer, settledSql: sure ? answer.readings[0].sql : undefined }))
      setHistory(await getHistory(current))
    } catch (e) {
      if (!controller.signal.aborted) change(id, () => ({ error: (e as Error).message }))
      else change(id, () => ({ error: 'Stopped.' }))
    }
  }

  if (locked) return <SignIn onDone={() => { setLocked(false); void open() }} />
  if (fatal) return <main className="signin"><h1>Nexus</h1><p className="error" role="alert">{fatal}</p><button onClick={() => location.reload()}>Try again</button></main>

  return (
    <div className="app">
      <header>
        <button className="quiet menu" aria-expanded={menu} aria-controls="side" onClick={() => setMenu(!menu)}>Tables</button>
        <h1>Nexus</h1>
        <span>{status && (status.model ? `Model: ${status.model}` : 'No AI model set up')}</span>
      </header>
      <aside id="side" className={menu ? 'open' : ''}>
        <Sidebar {...{ databases, problems, current, details, history }} uploads={status?.uploads ?? false} onOpen={open} onAsk={ask} />
      </aside>
      <main>
        <div className="turns">
          {turns.length === 0 && (
            <div className="start">
              <h2>Ask {current || 'your database'} a question</h2>
              <p>Nexus writes the query more than once and compares the answers, then checks the result against your question. When something does not match, it tells you and shows you the choices.</p>
              {details && details.starters.length > 0 && (
                <ul>{details.starters.map((s) => <li key={s}><button className="starter" onClick={() => ask(s)}>{s}</button></li>)}</ul>
              )}
            </div>
          )}
          {turns.map((t) => (
            <article key={t.id} ref={t === turns.at(-1) ? newest : undefined}>
              <h2>{t.question}</h2>
              {t.answer ? (
                <AnswerView database={current} answer={t.answer} followsOn={t.followsOn} onSettled={(r) => change(t.id, () => ({ settledSql: r.sql }))} />
              ) : t.error ? (
                <p className="error" role="alert">{t.error}</p>
              ) : (
                <Working progress={t.progress} />
              )}
            </article>
          ))}
        </div>
        {last && (
          <p className="follows">
            <span>Follows on from: {last.question}</span>
            <button className="link" onClick={() => setDetached(last.id)}>Start fresh</button>
          </p>
        )}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); void ask(question) }}>
          <input aria-label="Your question" placeholder={last ? 'Ask a follow-up or something new' : 'For example: which category earned the most last month?'} value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={1000} />
          {busy ? <button type="button" onClick={() => running.current?.abort()}>Stop</button> : <button disabled={question.trim().length < 3 || !current}>Ask</button>}
        </form>
      </main>
    </div>
  )
}
