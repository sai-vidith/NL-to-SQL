import { useRef, useState } from 'react'
import { uploadFile, type DatabaseInfo, type Details, type Past } from './api'
import { show } from './format'

interface Props {
  databases: DatabaseInfo[]
  problems: Record<string, string>
  current: string
  details: Details | null
  history: Past[]
  uploads: boolean
  onOpen: (name: string) => void
  onAsk: (question: string) => void
}

export function Sidebar({ databases, problems, current, details, history, uploads, onOpen, onAsk }: Props) {
  const picker = useRef<HTMLInputElement>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const upload = async (file: File | undefined) => {
    if (!file) return
    setError('')
    setBusy(true)
    try {
      onOpen(await uploadFile(file))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
      if (picker.current) picker.current.value = ''
    }
  }

  return (
    <div className="side">
      <label className="field">
        Database
        <select value={current} onChange={(e) => onOpen(e.target.value)}>
          {databases.map((d) => <option key={d.name}>{d.name}</option>)}
        </select>
      </label>
      {uploads && (
        <>
          <input ref={picker} type="file" accept=".csv,.sqlite,.db,.sqlite3" hidden onChange={(e) => upload(e.target.files?.[0])} />
          <button className="quiet" onClick={() => picker.current?.click()} disabled={busy}>
            {busy ? 'Reading the file…' : 'Add a CSV or SQLite file'}
          </button>
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {Object.entries(problems).map(([name, why]) => <p key={name} className="error">{name} did not open: {why}</p>)}

      <h2>Tables</h2>
      <ul className="tables">
        {details?.tables.map((t) => (
          <li key={t.name}>
            <details>
              <summary>{t.name}{t.rows !== null && <small>{show(t.rows)}</small>}</summary>
              <ul>
                {t.columns.map((c) => {
                  const link = t.links.find((l) => l.column === c.name)
                  return (
                    <li key={c.name}>
                      <span>{c.name}</span>
                      <small>{c.pk ? 'key' : link ? `→ ${link.to}` : c.type.toLowerCase()}</small>
                    </li>
                  )
                })}
              </ul>
            </details>
          </li>
        ))}
      </ul>

      {history.length > 0 && (
        <>
          <h2>Asked before</h2>
          <ul className="past">
            {history.slice(0, 12).map((h) => (
              <li key={h.id}><button className="link" onClick={() => onAsk(h.question)}>{h.question}</button></li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}
