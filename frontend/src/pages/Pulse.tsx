import { useState } from 'react'
import { post, useResource, type Pulse, type PulseSummary, type Review, type Theme } from '../api'
import { Badge, ErrorNote, useAction } from '../ui'

function ThemeCard({ theme }: { theme: Theme }) {
  const [open, setOpen] = useState(false)
  const reviews = useResource<Review[]>(open ? `/themes/${theme.id}/reviews` : null)
  return (
    <article className="card">
      <div className="row">
        {theme.rank && <Badge tone="good">Top {theme.rank}</Badge>}
        <h2>{theme.label}</h2>
        <span className="muted">{theme.review_count} reviews</span>
      </div>
      <p>{theme.description}</p>
      <button onClick={() => setOpen(!open)}>{open ? 'Hide reviews' : 'Show reviews'}</button>
      <ErrorNote message={reviews.error} />
      {open && (
        <ul>
          {reviews.data?.map((r) => (
            <li key={r.id}>
              {r.text}{' '}
              <span className="muted">
                ({r.rating}★, {r.date})
              </span>
            </li>
          ))}
        </ul>
      )}
    </article>
  )
}

function PulseView({ id }: { id: number }) {
  const { data, error, reload } = useResource<Pulse>(`/pulses/${id}`)
  const [draft, setDraft] = useState<string | null>(null)
  const [warnings, setWarnings] = useState<string[]>([])
  const action = useAction(reload)
  if (!data) return <ErrorNote message={error} />

  async function save() {
    const saved = await action.run(async () => {
      const result = await post<Pulse>(`/pulses/${id}/edit`, { content: draft })
      setWarnings(result.warnings ?? [])
    })
    if (saved) setDraft(null)
  }

  return (
    <>
      <div className="card">
        <div className="row">
          <Badge>{data.status}</Badge>
          <span className="muted">{data.words} of 250 words</span>
          {data.flags.map((flag) => (
            <Badge key={flag} tone="warn">
              {flag}
            </Badge>
          ))}
        </div>
        {draft === null ? (
          <pre>{data.content}</pre>
        ) : (
          <textarea rows={22} aria-label="Pulse text" value={draft} onChange={(e) => setDraft(e.target.value)} />
        )}
        {warnings.map((warning) => (
          <p key={warning} className="warning">
            {warning}
          </p>
        ))}
        <ErrorNote message={action.error} />
        {data.status !== 'superseded' && (
          <div className="row">
            {draft === null ? (
              <>
                {data.status === 'pending' && (
                  <button
                    className="primary"
                    disabled={action.pending}
                    onClick={() => action.run(() => post(`/pulses/${id}/approve`))}
                  >
                    Approve
                  </button>
                )}
                <button onClick={() => setDraft(data.content)}>Edit</button>
              </>
            ) : (
              <>
                <button className="primary" disabled={action.pending} onClick={save}>
                  Save
                </button>
                <button onClick={() => setDraft(null)}>Cancel</button>
              </>
            )}
          </div>
        )}
      </div>
      <h2>Themes behind this pulse</h2>
      {data.themes.map((theme) => (
        <ThemeCard key={theme.id} theme={theme} />
      ))}
    </>
  )
}

export default function PulsePage() {
  const { data, error } = useResource<PulseSummary[]>('/pulses')
  const [chosen, setChosen] = useState<number | null>(null)
  const id = chosen ?? data?.[0]?.id ?? null
  return (
    <section>
      <h1>Weekly pulse</h1>
      <ErrorNote message={error} />
      {data?.length === 0 && <p className="muted">No pulse yet. Upload reviews and start a run.</p>}
      {data && data.length > 0 && (
        <label>
          Version
          <select value={id ?? ''} onChange={(e) => setChosen(Number(e.target.value))}>
            {data.map((p) => (
              <option key={p.id} value={p.id}>
                {p.iso_week}, version {p.version} ({p.status})
              </option>
            ))}
          </select>
        </label>
      )}
      {id !== null && <PulseView key={id} id={id} />}
    </section>
  )
}
