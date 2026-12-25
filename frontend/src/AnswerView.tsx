import { useState } from 'react'
import { confirmReading, runSql, unconfirmReading, type Answer, type Reading } from './api'
import { ResultView } from './ResultView'

function Explains({ reading, marked = [] }: { reading: Reading; marked?: string[] }) {
  return (
    <dl className="explains">
      {Object.entries(reading.explains).map(([heading, items]) => (
        <div key={heading} className={marked.includes(heading) ? 'marked' : ''}>
          <dt>{heading}</dt>
          <dd>{items.map((item, i) => <code key={i}>{item}</code>)}</dd>
        </div>
      ))}
    </dl>
  )
}

function Verdict({ answer }: { answer: Answer }) {
  if (answer.status === 'confirmed')
    return <p className="verdict agreed"><b>Confirmed query.</b> Someone checked this one, so no AI was used.</p>
  const votes = answer.readings[0]?.votes ?? 0
  const dots = (
    <span className="dots" aria-hidden="true">
      {Array.from({ length: answer.tries }, (_, i) => <i key={i} className={i < votes ? 'on' : ''} />)}
    </span>
  )
  if (answer.status === 'agreed')
    return (
      <p className="verdict agreed">
        {dots}
        {votes === answer.tries
          ? `The AI wrote this query ${votes} times and got the same answer each time.`
          : `${votes} of ${answer.tries} versions gave this answer.`}
        {answer.review && ' A second check found it fits your question.'}
      </p>
    )
  return (
    <p className="verdict unsure">
      {dots}
      <b>Not sure.</b> {answer.readings.length > 1 ? 'The versions did not settle on one answer. Pick the one you meant.' : votes < answer.tries ? `Only ${votes} of ${answer.tries} versions worked, so check this one.` : 'Every version gave this answer, but a second check did not accept it.'}
    </p>
  )
}

interface Props {
  database: string
  answer: Answer
  /** A follow-up such as "only for Pune" means nothing alone, so its query is not remembered. */
  followsOn: boolean
  onSettled: (reading: Reading) => void
}

/** One answer: how sure Nexus is, the result, and the query behind it. */
export function AnswerView({ database, answer, followsOn, onSettled }: Props) {
  const [chosen, setChosen] = useState<Reading | null>(answer.status === 'unsure' && answer.readings.length > 1 ? null : answer.readings[0] ?? null)
  const [draft, setDraft] = useState(chosen?.sql ?? '')
  const [saved, setSaved] = useState(answer.status === 'confirmed')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const attempt = async (work: () => Promise<void>) => {
    setError('')
    setBusy(true)
    try {
      await work()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const pick = (reading: Reading) =>
    attempt(async () => {
      if (!followsOn) await confirmReading(database, answer.question, reading.sql)
      setChosen(reading)
      setDraft(reading.sql)
      setSaved(!followsOn)
      onSettled(reading)
    })
  const rerun = () =>
    attempt(async () => {
      const reading = await runSql(database, draft)
      setChosen(reading)
      setSaved(false)
      onSettled(reading)
    })
  const undo = () =>
    attempt(async () => {
      await unconfirmReading(database, answer.question)
      setSaved(false)
    })

  if (answer.status === 'failed')
    return (
      <div className="answer">
        <p className="verdict unsure"><b>No answer.</b> None of the {answer.tries} versions could be run.</p>
        <p className="reason">{answer.message}</p>
      </div>
    )

  if (!chosen)
    return (
      <div className="answer">
        <Verdict answer={answer} />
        <div className="readings">
          {answer.readings.map((r, i) => {
            const marked = i === 0 ? answer.readings.slice(1).flatMap((o) => o.differs_in ?? []) : r.differs_in ?? []
            return (
              <section key={r.sql} aria-label={`Reading ${i + 1}`}>
                <h3>Reading {i + 1} <small>{r.votes} of {answer.tries}</small></h3>
                <ResultView result={r.result} small />
                <Explains reading={r} marked={marked} />
                <button onClick={() => pick(r)} disabled={busy}>This is what I meant</button>
              </section>
            )
          })}
        </div>
        {answer.review && (
          <p className="hint">
            {answer.review.picked ? `The second check preferred reading ${answer.review.picked}: ` : 'The second check accepted none of these: '}
            {answer.review.reason}
          </p>
        )}
        <p className="hint">Highlighted lines are where the readings differ. If none of them fits, ask again with more detail.</p>
        {error && <p className="error" role="alert">{error}</p>}
      </div>
    )

  return (
    <div className="answer">
      {!answer.readings.includes(chosen) ? (
        <p className="verdict">Your edited query.</p>
      ) : answer.status === 'unsure' && answer.readings.length > 1 ? (
        <p className="verdict">The reading you picked.</p>
      ) : (
        <Verdict answer={answer} />
      )}
      {answer.status === 'unsure' && answer.review?.picked === 0 && !saved && <p className="reason">The check said: {answer.review.reason}</p>}
      <ResultView key={chosen.sql} result={chosen.result} />
      {!followsOn && <div className="actions">
        {saved ? (
          <span className="saved">Saved as right. The same question will use this query. <button className="link" onClick={undo} disabled={busy}>Undo</button></span>
        ) : (
          <button className="quiet" onClick={() => pick(chosen)} disabled={busy}>This is right, remember it</button>
        )}
      </div>}
      <details>
        <summary>How this was worked out</summary>
        <Explains reading={chosen} />
        <label className="sql">
          Query
          <textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={Math.min(16, draft.split('\n').length + 1)} spellCheck={false} />
        </label>
        <p className="below">
          <button className="quiet" onClick={rerun} disabled={busy || !draft.trim() || draft === chosen.sql}>Run my changes</button>
          <span>Took {chosen.result.ms < 1 ? 'under 1' : Math.round(chosen.result.ms)} ms</span>
        </p>
      </details>
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  )
}
